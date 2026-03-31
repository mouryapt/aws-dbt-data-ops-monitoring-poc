"""
Feed Monitor — tracks data feed delivery status, schema drift, and SLA compliance
for AWS-based data pipelines (S3/SFTP/API/DATABASE sources).
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
from datetime import datetime, time


class FeedType(Enum):
    SFTP = "SFTP"
    S3 = "S3"
    API = "API"
    DATABASE = "DATABASE"
    WEBHOOK = "WEBHOOK"


class DeliveryMode(Enum):
    SCHEDULED = "SCHEDULED"
    TRIGGERED = "TRIGGERED"
    STREAMING = "STREAMING"


class FeedStatus(Enum):
    ON_TIME = "ON_TIME"
    LATE = "LATE"
    MISSING = "MISSING"
    SCHEMA_CHANGED = "SCHEMA_CHANGED"
    FAILED = "FAILED"
    RECEIVED = "RECEIVED"
    PENDING = "PENDING"


class SeverityLevel(Enum):
    P1 = "P1"  # Critical — feed missing, breach > 2h
    P2 = "P2"  # High — feed late 30–120 min
    P3 = "P3"  # Medium — schema change detected


@dataclass
class SLAWindow:
    expected_delivery: time
    tolerance_minutes: int = 30  # grace period before LATE

    def is_breach(self, actual_delivery: Optional[time]) -> bool:
        if actual_delivery is None:
            return True
        expected_dt = datetime.combine(datetime.today(), self.expected_delivery)
        actual_dt = datetime.combine(datetime.today(), actual_delivery)
        delta = (actual_dt - expected_dt).total_seconds() / 60
        return delta > self.tolerance_minutes

    def severity(self, actual_delivery: Optional[time]) -> SeverityLevel:
        if actual_delivery is None:
            return SeverityLevel.P1
        expected_dt = datetime.combine(datetime.today(), self.expected_delivery)
        actual_dt = datetime.combine(datetime.today(), actual_delivery)
        delay_minutes = (actual_dt - expected_dt).total_seconds() / 60
        if delay_minutes > 120:
            return SeverityLevel.P1
        elif delay_minutes > 30:
            return SeverityLevel.P2
        return SeverityLevel.P3


@dataclass
class FeedSchema:
    columns: dict  # {column_name: dtype}

    def diff(self, other: "FeedSchema") -> dict:
        """Returns schema changes between self (expected) and other (actual)."""
        added = {k: v for k, v in other.columns.items() if k not in self.columns}
        removed = {k: v for k, v in self.columns.items() if k not in other.columns}
        changed = {
            k: {"expected": self.columns[k], "actual": other.columns[k]}
            for k in self.columns
            if k in other.columns and self.columns[k] != other.columns[k]
        }
        return {"added": added, "removed": removed, "type_changed": changed}

    def has_breaking_changes(self, other: "FeedSchema") -> bool:
        diff = self.diff(other)
        return bool(diff["removed"] or diff["type_changed"])


@dataclass
class FeedDelivery:
    feed_name: str
    feed_type: FeedType
    delivery_mode: DeliveryMode
    sla_window: SLAWindow
    expected_schema: FeedSchema
    vendor: Optional[str] = None

    # Runtime state
    status: FeedStatus = FeedStatus.PENDING
    actual_delivery_time: Optional[time] = None
    actual_schema: Optional[FeedSchema] = None
    row_count: int = 0
    error_message: Optional[str] = None
    schema_diff: dict = field(default_factory=dict)

    def record_arrival(
        self,
        arrival_time: time,
        row_count: int,
        actual_schema: FeedSchema,
    ) -> FeedStatus:
        self.actual_delivery_time = arrival_time
        self.row_count = row_count
        self.actual_schema = actual_schema

        # Check schema drift first
        self.schema_diff = self.expected_schema.diff(actual_schema)
        if self.expected_schema.has_breaking_changes(actual_schema):
            self.status = FeedStatus.SCHEMA_CHANGED
            return self.status

        # Check SLA
        if self.sla_window.is_breach(arrival_time):
            self.status = FeedStatus.LATE
        else:
            self.status = FeedStatus.ON_TIME

        return self.status

    def mark_missing(self) -> FeedStatus:
        self.status = FeedStatus.MISSING
        return self.status

    def mark_failed(self, error: str) -> FeedStatus:
        self.status = FeedStatus.FAILED
        self.error_message = error
        return self.status

    def get_severity(self) -> Optional[SeverityLevel]:
        if self.status in (FeedStatus.MISSING, FeedStatus.FAILED):
            return SeverityLevel.P1
        if self.status == FeedStatus.SCHEMA_CHANGED:
            if self.expected_schema.has_breaking_changes(self.actual_schema):
                return SeverityLevel.P2
            return SeverityLevel.P3
        if self.status == FeedStatus.LATE:
            return self.sla_window.severity(self.actual_delivery_time)
        return None

    def should_alert(self) -> bool:
        return self.status not in (FeedStatus.ON_TIME, FeedStatus.RECEIVED, FeedStatus.PENDING)


class FeedMonitor:
    def __init__(self):
        self._feeds: dict[str, FeedDelivery] = {}
        self._incidents: list[dict] = []

    def register(self, feed: FeedDelivery) -> None:
        self._feeds[feed.feed_name] = feed

    def get(self, feed_name: str) -> Optional[FeedDelivery]:
        return self._feeds.get(feed_name)

    def all_feeds(self) -> list[FeedDelivery]:
        return list(self._feeds.values())

    def feeds_by_status(self, status: FeedStatus) -> list[FeedDelivery]:
        return [f for f in self._feeds.values() if f.status == status]

    def sla_compliance_pct(self) -> float:
        """Percentage of feeds that arrived ON_TIME."""
        delivered = [
            f for f in self._feeds.values()
            if f.status in (FeedStatus.ON_TIME, FeedStatus.LATE, FeedStatus.SCHEMA_CHANGED)
        ]
        if not delivered:
            return 100.0
        on_time = [f for f in delivered if f.status == FeedStatus.ON_TIME]
        return round(len(on_time) / len(delivered) * 100, 2)

    def critical_feeds(self) -> list[FeedDelivery]:
        """Returns all feeds requiring P1 attention."""
        return [
            f for f in self._feeds.values()
            if f.get_severity() == SeverityLevel.P1
        ]

    def dashboard_summary(self) -> dict:
        statuses = {}
        for s in FeedStatus:
            statuses[s.value] = len(self.feeds_by_status(s))
        return {
            "total_feeds": len(self._feeds),
            "sla_compliance_pct": self.sla_compliance_pct(),
            "status_breakdown": statuses,
            "critical_count": len(self.critical_feeds()),
        }
