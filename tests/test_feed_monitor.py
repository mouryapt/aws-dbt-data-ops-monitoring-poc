"""Tests for FeedMonitor — feed delivery tracking, schema drift, SLA compliance."""

import pytest
from datetime import time
from feed_monitor import (
    FeedMonitor, FeedDelivery, FeedType, DeliveryMode,
    FeedStatus, FeedSchema, SLAWindow, SeverityLevel
)


@pytest.fixture
def simple_schema():
    return FeedSchema(columns={"trade_id": "int", "price": "float", "symbol": "str", "trade_date": "date"})


@pytest.fixture
def sla_09_00():
    return SLAWindow(expected_delivery=time(9, 0), tolerance_minutes=30)


@pytest.fixture
def market_feed(simple_schema, sla_09_00):
    return FeedDelivery(
        feed_name="MARKET_PRICES",
        feed_type=FeedType.SFTP,
        delivery_mode=DeliveryMode.SCHEDULED,
        sla_window=sla_09_00,
        expected_schema=simple_schema,
        vendor="Bloomberg",
    )


# --- FeedSchema tests ---

class TestFeedSchema:
    def test_no_diff_when_identical(self, simple_schema):
        other = FeedSchema(columns=dict(simple_schema.columns))
        diff = simple_schema.diff(other)
        assert diff == {"added": {}, "removed": {}, "type_changed": {}}

    def test_detects_added_column(self, simple_schema):
        other = FeedSchema(columns={**simple_schema.columns, "exchange": "str"})
        diff = simple_schema.diff(other)
        assert "exchange" in diff["added"]

    def test_detects_removed_column(self, simple_schema):
        cols = dict(simple_schema.columns)
        del cols["price"]
        other = FeedSchema(columns=cols)
        diff = simple_schema.diff(other)
        assert "price" in diff["removed"]

    def test_detects_type_change(self, simple_schema):
        cols = dict(simple_schema.columns)
        cols["trade_id"] = "str"  # changed from int to str
        other = FeedSchema(columns=cols)
        diff = simple_schema.diff(other)
        assert "trade_id" in diff["type_changed"]
        assert diff["type_changed"]["trade_id"]["expected"] == "int"
        assert diff["type_changed"]["trade_id"]["actual"] == "str"

    def test_breaking_change_on_removal(self, simple_schema):
        cols = dict(simple_schema.columns)
        del cols["trade_id"]
        other = FeedSchema(columns=cols)
        assert simple_schema.has_breaking_changes(other) is True

    def test_breaking_change_on_type_change(self, simple_schema):
        cols = dict(simple_schema.columns)
        cols["price"] = "str"
        other = FeedSchema(columns=cols)
        assert simple_schema.has_breaking_changes(other) is True

    def test_non_breaking_addition_only(self, simple_schema):
        other = FeedSchema(columns={**simple_schema.columns, "new_col": "str"})
        assert simple_schema.has_breaking_changes(other) is False


# --- SLAWindow tests ---

class TestSLAWindow:
    def test_on_time_arrival(self, sla_09_00):
        assert sla_09_00.is_breach(time(9, 20)) is False

    def test_late_arrival_within_tolerance(self, sla_09_00):
        # 30 min tolerance — exactly at boundary
        assert sla_09_00.is_breach(time(9, 30)) is False

    def test_late_arrival_beyond_tolerance(self, sla_09_00):
        assert sla_09_00.is_breach(time(9, 31)) is True

    def test_missing_is_breach(self, sla_09_00):
        assert sla_09_00.is_breach(None) is True

    def test_severity_p1_missing(self, sla_09_00):
        assert sla_09_00.severity(None) == SeverityLevel.P1

    def test_severity_p2_moderately_late(self, sla_09_00):
        assert sla_09_00.severity(time(10, 30)) == SeverityLevel.P2

    def test_severity_p1_very_late(self, sla_09_00):
        assert sla_09_00.severity(time(11, 30)) == SeverityLevel.P1

    def test_severity_p3_within_tolerance(self, sla_09_00):
        # 25 minutes late — within tolerance window, P3
        assert sla_09_00.severity(time(9, 25)) == SeverityLevel.P3


# --- FeedDelivery tests ---

class TestFeedDelivery:
    def test_on_time_arrival(self, market_feed, simple_schema):
        status = market_feed.record_arrival(time(8, 50), 1000, simple_schema)
        assert status == FeedStatus.ON_TIME
        assert market_feed.row_count == 1000

    def test_late_arrival(self, market_feed, simple_schema):
        status = market_feed.record_arrival(time(9, 45), 1000, simple_schema)
        assert status == FeedStatus.LATE

    def test_schema_change_detected(self, market_feed):
        breaking_schema = FeedSchema(columns={"trade_id": "str", "price": "float", "symbol": "str"})
        status = market_feed.record_arrival(time(8, 50), 1000, breaking_schema)
        assert status == FeedStatus.SCHEMA_CHANGED
        assert bool(market_feed.schema_diff)

    def test_mark_missing(self, market_feed):
        status = market_feed.mark_missing()
        assert status == FeedStatus.MISSING

    def test_mark_failed(self, market_feed):
        status = market_feed.mark_failed("SFTP connection refused")
        assert status == FeedStatus.FAILED
        assert "connection refused" in market_feed.error_message

    def test_severity_p1_on_missing(self, market_feed):
        market_feed.mark_missing()
        assert market_feed.get_severity() == SeverityLevel.P1

    def test_should_alert_on_missing(self, market_feed):
        market_feed.mark_missing()
        assert market_feed.should_alert() is True

    def test_no_alert_when_on_time(self, market_feed, simple_schema):
        market_feed.record_arrival(time(8, 50), 1000, simple_schema)
        assert market_feed.should_alert() is False

    def test_no_alert_on_pending(self, market_feed):
        assert market_feed.should_alert() is False

    def test_severity_p2_schema_change(self, market_feed):
        breaking_schema = FeedSchema(columns={"trade_id": "str", "price": "float", "symbol": "str"})
        market_feed.record_arrival(time(8, 50), 1000, breaking_schema)
        assert market_feed.get_severity() == SeverityLevel.P2


# --- FeedMonitor tests ---

class TestFeedMonitor:
    def test_register_and_get(self, market_feed):
        monitor = FeedMonitor()
        monitor.register(market_feed)
        assert monitor.get("MARKET_PRICES") is market_feed

    def test_sla_compliance_100_when_all_on_time(self, simple_schema, sla_09_00):
        monitor = FeedMonitor()
        for i in range(3):
            feed = FeedDelivery(
                feed_name=f"FEED_{i}",
                feed_type=FeedType.S3,
                delivery_mode=DeliveryMode.SCHEDULED,
                sla_window=sla_09_00,
                expected_schema=simple_schema,
            )
            feed.record_arrival(time(8, 30), 500, simple_schema)
            monitor.register(feed)
        assert monitor.sla_compliance_pct() == 100.0

    def test_sla_compliance_partial(self, simple_schema, sla_09_00):
        monitor = FeedMonitor()
        for i in range(2):
            feed = FeedDelivery(
                feed_name=f"FEED_{i}",
                feed_type=FeedType.S3,
                delivery_mode=DeliveryMode.SCHEDULED,
                sla_window=sla_09_00,
                expected_schema=simple_schema,
            )
            feed.record_arrival(time(8, 30), 500, simple_schema)
            monitor.register(feed)
        late_feed = FeedDelivery(
            feed_name="FEED_LATE",
            feed_type=FeedType.SFTP,
            delivery_mode=DeliveryMode.SCHEDULED,
            sla_window=sla_09_00,
            expected_schema=simple_schema,
        )
        late_feed.record_arrival(time(9, 45), 500, simple_schema)
        monitor.register(late_feed)
        # 2 on-time out of 3 delivered = 66.67%
        assert monitor.sla_compliance_pct() == pytest.approx(66.67, abs=0.01)

    def test_critical_feeds_p1_only(self, market_feed, simple_schema, sla_09_00):
        monitor = FeedMonitor()
        market_feed.mark_missing()
        monitor.register(market_feed)
        ok_feed = FeedDelivery(
            feed_name="OK_FEED",
            feed_type=FeedType.API,
            delivery_mode=DeliveryMode.TRIGGERED,
            sla_window=sla_09_00,
            expected_schema=simple_schema,
        )
        ok_feed.record_arrival(time(8, 30), 100, simple_schema)
        monitor.register(ok_feed)
        critical = monitor.critical_feeds()
        assert len(critical) == 1
        assert critical[0].feed_name == "MARKET_PRICES"

    def test_feeds_by_status(self, market_feed):
        monitor = FeedMonitor()
        monitor.register(market_feed)
        market_feed.mark_missing()
        missing = monitor.feeds_by_status(FeedStatus.MISSING)
        assert len(missing) == 1

    def test_dashboard_summary_structure(self, market_feed):
        monitor = FeedMonitor()
        monitor.register(market_feed)
        summary = monitor.dashboard_summary()
        assert "total_feeds" in summary
        assert "sla_compliance_pct" in summary
        assert "status_breakdown" in summary
        assert "critical_count" in summary

    def test_empty_monitor_100_pct_compliance(self):
        monitor = FeedMonitor()
        assert monitor.sla_compliance_pct() == 100.0

    def test_pending_feeds_excluded_from_sla_calculation(self, market_feed):
        monitor = FeedMonitor()
        monitor.register(market_feed)
        # Feed is still PENDING — should not drag down SLA
        assert monitor.sla_compliance_pct() == 100.0
