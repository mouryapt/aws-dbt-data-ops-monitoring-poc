"""
Data Quality Validator — SQL-style data quality checks for pipeline tables.
Implements dbt-inspired test categories: schema tests, singular tests,
freshness assertions, and reconciliation checks.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Any


class TestCategory(Enum):
    SCHEMA = "schema"           # not_null, unique, accepted_values, relationships
    SINGULAR = "singular"       # custom business rule SQL tests
    FRESHNESS = "freshness"     # data arrival timeliness
    RECONCILIATION = "reconciliation"  # source vs target row count / sum checks


class TestStatus(Enum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    WARNED = "WARNED"
    ERRORED = "ERRORED"
    SKIPPED = "SKIPPED"


@dataclass
class QualityTest:
    name: str
    category: TestCategory
    table: str
    column: Optional[str] = None
    description: str = ""

    # Result
    status: TestStatus = TestStatus.SKIPPED
    failures: int = 0
    total_rows: int = 0
    error_message: Optional[str] = None
    details: dict = field(default_factory=dict)

    @property
    def pass_rate(self) -> float:
        if self.total_rows == 0:
            return 100.0
        return round((self.total_rows - self.failures) / self.total_rows * 100, 2)

    def run(self, data: list[dict]) -> TestStatus:
        raise NotImplementedError("Subclasses implement run()")


class NotNullTest(QualityTest):
    """Fails if any row has a NULL/None value in the target column."""

    def run(self, data: list[dict]) -> TestStatus:
        self.total_rows = len(data)
        if not self.column:
            self.status = TestStatus.ERRORED
            self.error_message = "NotNullTest requires a column name"
            return self.status
        nulls = [r for r in data if r.get(self.column) is None]
        self.failures = len(nulls)
        self.details["null_rows"] = self.failures
        self.status = TestStatus.PASSED if self.failures == 0 else TestStatus.FAILED
        return self.status


class UniqueTest(QualityTest):
    """Fails if any value in the target column appears more than once."""

    def run(self, data: list[dict]) -> TestStatus:
        self.total_rows = len(data)
        if not self.column:
            self.status = TestStatus.ERRORED
            self.error_message = "UniqueTest requires a column name"
            return self.status
        values = [r[self.column] for r in data if r.get(self.column) is not None]
        seen = set()
        duplicates = set()
        for v in values:
            if v in seen:
                duplicates.add(v)
            seen.add(v)
        self.failures = len(duplicates)
        self.details["duplicate_values"] = list(duplicates)
        self.status = TestStatus.PASSED if self.failures == 0 else TestStatus.FAILED
        return self.status


class AcceptedValuesTest(QualityTest):
    """Fails if any row contains a value not in the accepted list."""

    def __init__(self, *args, accepted: list, **kwargs):
        super().__init__(*args, **kwargs)
        self.accepted = set(accepted)

    def run(self, data: list[dict]) -> TestStatus:
        self.total_rows = len(data)
        if not self.column:
            self.status = TestStatus.ERRORED
            self.error_message = "AcceptedValuesTest requires a column name"
            return self.status
        invalid = [
            r[self.column] for r in data
            if r.get(self.column) is not None and r[self.column] not in self.accepted
        ]
        self.failures = len(invalid)
        self.details["invalid_values"] = list(set(invalid))
        self.status = TestStatus.PASSED if self.failures == 0 else TestStatus.FAILED
        return self.status


class ValueRangeTest(QualityTest):
    """Fails if numeric values fall outside [min_val, max_val]."""

    def __init__(self, *args, min_val: Optional[float] = None, max_val: Optional[float] = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.min_val = min_val
        self.max_val = max_val

    def run(self, data: list[dict]) -> TestStatus:
        self.total_rows = len(data)
        if not self.column:
            self.status = TestStatus.ERRORED
            return self.status
        out_of_range = []
        for r in data:
            v = r.get(self.column)
            if v is None:
                continue
            if self.min_val is not None and v < self.min_val:
                out_of_range.append(v)
            elif self.max_val is not None and v > self.max_val:
                out_of_range.append(v)
        self.failures = len(out_of_range)
        self.details["out_of_range_count"] = self.failures
        self.status = TestStatus.PASSED if self.failures == 0 else TestStatus.FAILED
        return self.status


class RowCountReconciliationTest(QualityTest):
    """Reconciles source row count vs target row count within a tolerance."""

    def __init__(self, *args, source_count: int, target_count: int, tolerance_pct: float = 0.01, **kwargs):
        super().__init__(*args, **kwargs)
        self.source_count = source_count
        self.target_count = target_count
        self.tolerance_pct = tolerance_pct

    def run(self, data: list[dict] = None) -> TestStatus:
        if self.source_count == 0:
            self.status = TestStatus.ERRORED
            self.error_message = "Source count is 0 — cannot reconcile"
            return self.status
        diff_pct = abs(self.source_count - self.target_count) / self.source_count
        self.details["source_count"] = self.source_count
        self.details["target_count"] = self.target_count
        self.details["diff_pct"] = round(diff_pct * 100, 3)
        self.details["tolerance_pct"] = self.tolerance_pct * 100
        if diff_pct <= self.tolerance_pct:
            self.status = TestStatus.PASSED
        elif diff_pct <= self.tolerance_pct * 2:
            self.status = TestStatus.WARNED
        else:
            self.failures = abs(self.source_count - self.target_count)
            self.status = TestStatus.FAILED
        return self.status


class FreshnessTest(QualityTest):
    """Checks that the most recent record in a table is within the freshness threshold."""

    def __init__(self, *args, max_age_hours: float, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_age_hours = max_age_hours

    def run(self, age_hours: float) -> TestStatus:
        self.details["age_hours"] = age_hours
        self.details["max_age_hours"] = self.max_age_hours
        if age_hours <= self.max_age_hours:
            self.status = TestStatus.PASSED
        elif age_hours <= self.max_age_hours * 1.5:
            self.status = TestStatus.WARNED
        else:
            self.failures = 1
            self.status = TestStatus.FAILED
        return self.status


class DataQualityValidator:
    """Orchestrates execution of a test suite and reports results."""

    def __init__(self):
        self._tests: list[QualityTest] = []

    def add_test(self, test: QualityTest) -> None:
        self._tests.append(test)

    def tests_by_category(self, category: TestCategory) -> list[QualityTest]:
        return [t for t in self._tests if t.category == category]

    def tests_by_status(self, status: TestStatus) -> list[QualityTest]:
        return [t for t in self._tests if t.status == status]

    def passed(self) -> list[QualityTest]:
        return self.tests_by_status(TestStatus.PASSED)

    def failed(self) -> list[QualityTest]:
        return self.tests_by_status(TestStatus.FAILED)

    def warned(self) -> list[QualityTest]:
        return self.tests_by_status(TestStatus.WARNED)

    def summary(self) -> dict:
        total = len(self._tests)
        executed = [t for t in self._tests if t.status != TestStatus.SKIPPED]
        return {
            "total": total,
            "executed": len(executed),
            "passed": len(self.passed()),
            "failed": len(self.failed()),
            "warned": len(self.warned()),
            "errored": len(self.tests_by_status(TestStatus.ERRORED)),
            "pass_rate_pct": round(
                len(self.passed()) / len(executed) * 100, 2
            ) if executed else 0.0,
        }

    def has_failures(self) -> bool:
        return bool(self.failed())

    def critical_failures(self) -> list[QualityTest]:
        """Schema and reconciliation failures are treated as critical."""
        return [
            t for t in self.failed()
            if t.category in (TestCategory.SCHEMA, TestCategory.RECONCILIATION)
        ]
