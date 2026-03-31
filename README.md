# AWS dbt Data Operations Monitoring POC

Python proof-of-concept demonstrating a data operations monitoring framework for AWS-based data pipelines — built to showcase skills for a **Data Operations Engineer** contract role.

## What This Demonstrates

| Capability | Implementation |
|-----------|---------------|
| Feed delivery monitoring | `FeedMonitor` + `FeedDelivery` — tracks SFTP/S3/API/DATABASE feed arrivals |
| Schema drift detection | `FeedSchema.diff()` + `has_breaking_changes()` — detects column removals and type changes |
| SLA compliance tracking | `SLAWindow` — expected delivery windows, tolerance, P1/P2/P3 severity classification |
| Data quality validation | `DataQualityValidator` — dbt-inspired not_null, unique, accepted_values, value_range tests |
| Row count reconciliation | `RowCountReconciliationTest` — source vs target with configurable tolerance % |
| Data freshness assertions | `FreshnessTest` — max age threshold with WARNED/FAILED states |
| Incident lifecycle | `SLAMonitor` + `Incident` — OPEN→ESCALATED→RESOLVED workflow with escalation chain |
| MTTR tracking | `SLAMonitor.mttr()` — mean time to resolve across all incidents |
| Escalation workflows | `Incident.escalate()` — DATA_OPS → ENGINEERING → VENDOR → MANAGEMENT chain |

## Tech Stack

- **Language:** Python 3.10+
- **Testing:** pytest (85 tests)
- **Patterns:** dbt-inspired test categories, Grafana-ready dashboard summaries

## Architecture

```
aws-dbt-data-ops-monitoring-poc/
├── feed_monitor.py          # Feed delivery, schema drift, SLA compliance
├── data_quality_validator.py # Data quality test suite (dbt-inspired)
├── sla_monitor.py           # Incident lifecycle, escalation, MTTR
└── tests/
    ├── test_feed_monitor.py          # 30 tests
    ├── test_data_quality_validator.py # 30 tests
    └── test_sla_monitor.py           # 25 tests
```

## Running Tests

```bash
pip install pytest
pytest tests/ -v
```

## Key Classes

### FeedMonitor
Tracks data feed delivery across SFTP, S3, API, DATABASE, and WEBHOOK sources with:
- Feed-level SLA windows (expected delivery time + tolerance)
- Schema drift detection (column additions, removals, type changes)
- P1/P2/P3 severity classification
- Dashboard summary for Grafana integration

### DataQualityValidator
dbt-inspired test execution engine with:
- **Schema tests:** `NotNullTest`, `UniqueTest`, `AcceptedValuesTest`, `ValueRangeTest`
- **Reconciliation tests:** `RowCountReconciliationTest` with tolerance %
- **Freshness tests:** `FreshnessTest` with WARNED/FAILED thresholds
- Pass rate, critical failure detection, test categorisation

### SLAMonitor
Incident management with:
- Configurable escalation chains per feed/breach type
- MTTR calculation across all resolved incidents
- SLA compliance % by severity (P1/P2/P3)
- Breach detection for both open and resolved incidents
