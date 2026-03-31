"""Tests for DataQualityValidator — schema tests, singular tests, reconciliation."""

import pytest
from data_quality_validator import (
    DataQualityValidator, NotNullTest, UniqueTest, AcceptedValuesTest,
    ValueRangeTest, RowCountReconciliationTest, FreshnessTest,
    TestCategory, TestStatus
)


@pytest.fixture
def trade_data():
    return [
        {"trade_id": 1, "price": 150.5, "status": "EXECUTED", "quantity": 100},
        {"trade_id": 2, "price": 200.0, "status": "PENDING", "quantity": 50},
        {"trade_id": 3, "price": 99.9, "status": "EXECUTED", "quantity": 200},
    ]


# --- NotNullTest ---

class TestNotNullTest:
    def test_passes_when_no_nulls(self, trade_data):
        t = NotNullTest("nn_trade_id", TestCategory.SCHEMA, "trades", column="trade_id")
        status = t.run(trade_data)
        assert status == TestStatus.PASSED
        assert t.failures == 0

    def test_fails_when_nulls_present(self, trade_data):
        data = trade_data + [{"trade_id": None, "price": 50.0, "status": "FAILED", "quantity": 10}]
        t = NotNullTest("nn_price", TestCategory.SCHEMA, "trades", column="trade_id")
        status = t.run(data)
        assert status == TestStatus.FAILED
        assert t.failures == 1

    def test_errors_without_column(self, trade_data):
        t = NotNullTest("nn_no_col", TestCategory.SCHEMA, "trades")
        status = t.run(trade_data)
        assert status == TestStatus.ERRORED

    def test_pass_rate_100_when_no_nulls(self, trade_data):
        t = NotNullTest("nn", TestCategory.SCHEMA, "trades", column="price")
        t.run(trade_data)
        assert t.pass_rate == 100.0

    def test_pass_rate_partial(self, trade_data):
        data = [{"trade_id": None}, {"trade_id": 2}]
        t = NotNullTest("nn", TestCategory.SCHEMA, "trades", column="trade_id")
        t.run(data)
        assert t.pass_rate == 50.0


# --- UniqueTest ---

class TestUniqueTest:
    def test_passes_when_all_unique(self, trade_data):
        t = UniqueTest("unique_trade_id", TestCategory.SCHEMA, "trades", column="trade_id")
        status = t.run(trade_data)
        assert status == TestStatus.PASSED

    def test_fails_with_duplicates(self, trade_data):
        data = trade_data + [{"trade_id": 1, "price": 300.0, "status": "PENDING", "quantity": 5}]
        t = UniqueTest("unique_trade_id", TestCategory.SCHEMA, "trades", column="trade_id")
        status = t.run(data)
        assert status == TestStatus.FAILED
        assert 1 in t.details["duplicate_values"]

    def test_nulls_excluded_from_unique_check(self):
        data = [{"trade_id": None}, {"trade_id": None}, {"trade_id": 1}]
        t = UniqueTest("unique_trade_id", TestCategory.SCHEMA, "trades", column="trade_id")
        status = t.run(data)
        assert status == TestStatus.PASSED


# --- AcceptedValuesTest ---

class TestAcceptedValuesTest:
    def test_passes_with_valid_values(self, trade_data):
        t = AcceptedValuesTest(
            "av_status", TestCategory.SCHEMA, "trades", column="status",
            accepted=["EXECUTED", "PENDING", "CANCELLED"]
        )
        status = t.run(trade_data)
        assert status == TestStatus.PASSED

    def test_fails_with_invalid_value(self, trade_data):
        data = trade_data + [{"trade_id": 4, "price": 100.0, "status": "UNKNOWN", "quantity": 10}]
        t = AcceptedValuesTest(
            "av_status", TestCategory.SCHEMA, "trades", column="status",
            accepted=["EXECUTED", "PENDING", "CANCELLED"]
        )
        status = t.run(data)
        assert status == TestStatus.FAILED
        assert "UNKNOWN" in t.details["invalid_values"]

    def test_nulls_ignored_in_accepted_values(self):
        data = [{"status": None}, {"status": "EXECUTED"}]
        t = AcceptedValuesTest(
            "av", TestCategory.SCHEMA, "trades", column="status",
            accepted=["EXECUTED"]
        )
        status = t.run(data)
        assert status == TestStatus.PASSED


# --- ValueRangeTest ---

class TestValueRangeTest:
    def test_passes_when_all_in_range(self, trade_data):
        t = ValueRangeTest(
            "range_price", TestCategory.SINGULAR, "trades", column="price",
            min_val=0.0, max_val=1000.0
        )
        status = t.run(trade_data)
        assert status == TestStatus.PASSED

    def test_fails_below_min(self):
        data = [{"price": -5.0}, {"price": 100.0}]
        t = ValueRangeTest("range_price", TestCategory.SINGULAR, "trades", column="price", min_val=0.0)
        status = t.run(data)
        assert status == TestStatus.FAILED
        assert t.failures == 1

    def test_fails_above_max(self):
        data = [{"price": 999999.0}, {"price": 100.0}]
        t = ValueRangeTest("range_price", TestCategory.SINGULAR, "trades", column="price", max_val=10000.0)
        status = t.run(data)
        assert status == TestStatus.FAILED

    def test_nulls_excluded_from_range_check(self):
        data = [{"price": None}, {"price": 100.0}]
        t = ValueRangeTest("range_price", TestCategory.SINGULAR, "trades", column="price", min_val=0.0)
        status = t.run(data)
        assert status == TestStatus.PASSED


# --- RowCountReconciliationTest ---

class TestRowCountReconciliationTest:
    def test_passes_within_tolerance(self):
        t = RowCountReconciliationTest(
            "recon_trades", TestCategory.RECONCILIATION, "trades",
            source_count=1000, target_count=999, tolerance_pct=0.01
        )
        status = t.run()
        assert status == TestStatus.PASSED

    def test_warns_at_double_tolerance(self):
        t = RowCountReconciliationTest(
            "recon_trades", TestCategory.RECONCILIATION, "trades",
            source_count=1000, target_count=985, tolerance_pct=0.01
        )
        status = t.run()
        assert status == TestStatus.WARNED

    def test_fails_beyond_tolerance(self):
        t = RowCountReconciliationTest(
            "recon_trades", TestCategory.RECONCILIATION, "trades",
            source_count=1000, target_count=900, tolerance_pct=0.01
        )
        status = t.run()
        assert status == TestStatus.FAILED
        assert t.failures == 100

    def test_errors_on_zero_source(self):
        t = RowCountReconciliationTest(
            "recon_trades", TestCategory.RECONCILIATION, "trades",
            source_count=0, target_count=100
        )
        status = t.run()
        assert status == TestStatus.ERRORED

    def test_details_contain_diff_pct(self):
        t = RowCountReconciliationTest(
            "recon", TestCategory.RECONCILIATION, "trades",
            source_count=1000, target_count=950, tolerance_pct=0.01
        )
        t.run()
        assert "diff_pct" in t.details
        assert t.details["diff_pct"] == pytest.approx(5.0, abs=0.01)


# --- FreshnessTest ---

class TestFreshnessTest:
    def test_passes_within_threshold(self):
        t = FreshnessTest("freshness_trades", TestCategory.FRESHNESS, "trades", max_age_hours=24)
        status = t.run(age_hours=12.0)
        assert status == TestStatus.PASSED

    def test_warns_at_1_5x_threshold(self):
        t = FreshnessTest("freshness_trades", TestCategory.FRESHNESS, "trades", max_age_hours=24)
        status = t.run(age_hours=30.0)
        assert status == TestStatus.WARNED

    def test_fails_beyond_1_5x_threshold(self):
        t = FreshnessTest("freshness_trades", TestCategory.FRESHNESS, "trades", max_age_hours=24)
        status = t.run(age_hours=40.0)
        assert status == TestStatus.FAILED


# --- DataQualityValidator ---

class TestDataQualityValidator:
    def test_empty_validator(self):
        v = DataQualityValidator()
        s = v.summary()
        assert s["total"] == 0
        assert s["pass_rate_pct"] == 0.0

    def test_summary_after_tests(self, trade_data):
        v = DataQualityValidator()
        v.add_test(NotNullTest("nn1", TestCategory.SCHEMA, "trades", column="trade_id"))
        v.add_test(UniqueTest("u1", TestCategory.SCHEMA, "trades", column="trade_id"))
        for t in v._tests:
            if hasattr(t, "run") and t.category in (TestCategory.SCHEMA,):
                t.run(trade_data)
        s = v.summary()
        assert s["total"] == 2

    def test_has_failures_false_when_all_pass(self, trade_data):
        v = DataQualityValidator()
        t1 = NotNullTest("nn1", TestCategory.SCHEMA, "trades", column="trade_id")
        t1.run(trade_data)
        v.add_test(t1)
        assert v.has_failures() is False

    def test_has_failures_true_when_failed(self, trade_data):
        v = DataQualityValidator()
        data = trade_data + [{"trade_id": 1, "price": 50.0, "status": "X", "quantity": 1}]
        t1 = UniqueTest("u1", TestCategory.SCHEMA, "trades", column="trade_id")
        t1.run(data)
        v.add_test(t1)
        assert v.has_failures() is True

    def test_critical_failures_identifies_schema_failures(self, trade_data):
        v = DataQualityValidator()
        data = trade_data + [{"trade_id": 1, "price": 50.0, "status": "X", "quantity": 1}]
        t1 = UniqueTest("u1", TestCategory.SCHEMA, "trades", column="trade_id")
        t1.run(data)
        v.add_test(t1)
        assert len(v.critical_failures()) == 1

    def test_warned_tests_not_in_failed(self):
        v = DataQualityValidator()
        t = RowCountReconciliationTest(
            "recon", TestCategory.RECONCILIATION, "trades",
            source_count=1000, target_count=985, tolerance_pct=0.01
        )
        t.run()
        v.add_test(t)
        assert len(v.warned()) == 1
        assert len(v.failed()) == 0
