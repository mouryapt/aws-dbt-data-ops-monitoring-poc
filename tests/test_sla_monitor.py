"""Tests for SLAMonitor — incident lifecycle, escalation, MTTR, compliance."""

import pytest
from datetime import datetime, timedelta
from sla_monitor import (
    SLAMonitor, Incident, SLADefinition, SLABreachType,
    IncidentStatus, EscalationTier
)


@pytest.fixture
def sftp_sla():
    return SLADefinition(
        feed_name="MARKET_PRICES",
        breach_type=SLABreachType.MISSING_FEED,
        resolve_sla_minutes=60,
        vendor_name="Bloomberg",
        escalation_chain=[
            EscalationTier.DATA_OPS,
            EscalationTier.ENGINEERING,
            EscalationTier.VENDOR,
            EscalationTier.MANAGEMENT,
        ],
    )


@pytest.fixture
def open_incident(sftp_sla):
    return Incident(
        incident_id="INC-001",
        feed_name="MARKET_PRICES",
        breach_type=SLABreachType.MISSING_FEED,
        severity="P1",
        opened_at=datetime.utcnow() - timedelta(minutes=10),
        sla_definition=sftp_sla,
        description="MARKET_PRICES SFTP feed missing — expected at 09:00",
    )


@pytest.fixture
def resolved_incident(sftp_sla):
    opened = datetime.utcnow() - timedelta(minutes=45)
    inc = Incident(
        incident_id="INC-002",
        feed_name="MARKET_PRICES",
        breach_type=SLABreachType.MISSING_FEED,
        severity="P1",
        opened_at=opened,
        sla_definition=sftp_sla,
    )
    inc.resolved_at = opened + timedelta(minutes=35)
    inc.status = IncidentStatus.RESOLVED
    inc.resolution_notes = "Vendor re-sent file after SFTP connection error"
    return inc


# --- Incident lifecycle ---

class TestIncident:
    def test_initial_status_open(self, open_incident):
        assert open_incident.status == IncidentStatus.OPEN

    def test_escalate_moves_to_engineering(self, open_incident):
        next_tier = open_incident.escalate("DATA_OPS team unable to resolve")
        assert next_tier == EscalationTier.ENGINEERING
        assert open_incident.current_tier == EscalationTier.ENGINEERING
        assert open_incident.status == IncidentStatus.ESCALATED

    def test_escalate_records_history(self, open_incident):
        open_incident.escalate("reason 1")
        assert len(open_incident.escalation_history) == 1
        assert open_incident.escalation_history[0]["from"] == "DATA_OPS"
        assert open_incident.escalation_history[0]["to"] == "ENGINEERING"

    def test_escalate_full_chain(self, open_incident):
        open_incident.escalate("r1")
        open_incident.escalate("r2")
        open_incident.escalate("r3")
        result = open_incident.escalate("r4")
        assert result is None  # already at top of chain

    def test_resolve_sets_status(self, open_incident):
        open_incident.resolve("Feed re-delivered by vendor")
        assert open_incident.status == IncidentStatus.RESOLVED
        assert open_incident.resolved_at is not None

    def test_time_to_resolve_none_when_open(self, open_incident):
        assert open_incident.time_to_resolve_minutes() is None

    def test_time_to_resolve_after_resolution(self, resolved_incident):
        ttr = resolved_incident.time_to_resolve_minutes()
        assert ttr == pytest.approx(35.0, abs=0.1)

    def test_sla_not_breached_when_within_window(self, open_incident):
        # 10 minutes old, 60 min SLA — should not be breached
        assert open_incident.is_sla_breached() is False

    def test_sla_breached_when_overdue(self, sftp_sla):
        old_incident = Incident(
            incident_id="INC-OLD",
            feed_name="MARKET_PRICES",
            breach_type=SLABreachType.MISSING_FEED,
            severity="P1",
            opened_at=datetime.utcnow() - timedelta(minutes=90),
            sla_definition=sftp_sla,
        )
        assert old_incident.is_sla_breached() is True

    def test_resolved_within_sla_not_breached(self, resolved_incident):
        # Resolved in 35 min, SLA is 60 min
        assert resolved_incident.is_sla_breached() is False

    def test_age_minutes_approximate(self, open_incident):
        age = open_incident.age_minutes()
        assert 9 <= age <= 11  # approximately 10 minutes


# --- SLAMonitor ---

class TestSLAMonitor:
    def test_register_and_open(self, sftp_sla, open_incident):
        monitor = SLAMonitor()
        monitor.register_sla(sftp_sla)
        monitor.open_incident(open_incident)
        assert monitor.get_incident("INC-001") is open_incident

    def test_open_incidents_excludes_resolved(self, open_incident, resolved_incident, sftp_sla):
        monitor = SLAMonitor()
        monitor.open_incident(open_incident)
        monitor.open_incident(resolved_incident)
        open_list = monitor.open_incidents()
        assert len(open_list) == 1
        assert open_list[0].incident_id == "INC-001"

    def test_p1_incidents(self, open_incident, sftp_sla):
        monitor = SLAMonitor()
        p2_inc = Incident(
            incident_id="INC-P2",
            feed_name="REF_DATA",
            breach_type=SLABreachType.LATE_DELIVERY,
            severity="P2",
            opened_at=datetime.utcnow() - timedelta(minutes=5),
            sla_definition=sftp_sla,
        )
        monitor.open_incident(open_incident)
        monitor.open_incident(p2_inc)
        p1s = monitor.p1_incidents()
        assert len(p1s) == 1
        assert p1s[0].incident_id == "INC-001"

    def test_mttr_none_with_no_resolved(self, open_incident):
        monitor = SLAMonitor()
        monitor.open_incident(open_incident)
        assert monitor.mttr() is None

    def test_mttr_calculation(self, resolved_incident):
        monitor = SLAMonitor()
        monitor.open_incident(resolved_incident)
        mttr = monitor.mttr()
        assert mttr == pytest.approx(35.0, abs=0.5)

    def test_mttr_average_multiple(self, sftp_sla):
        monitor = SLAMonitor()
        for minutes in (20, 40, 60):
            opened = datetime.utcnow() - timedelta(minutes=minutes + 10)
            inc = Incident(
                incident_id=f"INC-{minutes}",
                feed_name="X",
                breach_type=SLABreachType.PIPELINE_FAILURE,
                severity="P2",
                opened_at=opened,
                sla_definition=sftp_sla,
            )
            inc.resolved_at = opened + timedelta(minutes=minutes)
            inc.status = IncidentStatus.RESOLVED
            monitor.open_incident(inc)
        assert monitor.mttr() == pytest.approx(40.0, abs=0.1)

    def test_compliance_by_severity_all_pass(self, resolved_incident):
        monitor = SLAMonitor()
        monitor.open_incident(resolved_incident)
        compliance = monitor.compliance_by_severity()
        assert compliance["P1"]["within_sla"] == 1
        assert compliance["P1"]["pct"] == 100.0

    def test_compliance_by_severity_breach(self, sftp_sla):
        monitor = SLAMonitor()
        opened = datetime.utcnow() - timedelta(minutes=120)
        inc = Incident(
            incident_id="INC-BREACH",
            feed_name="X",
            breach_type=SLABreachType.MISSING_FEED,
            severity="P1",
            opened_at=opened,
            sla_definition=sftp_sla,
        )
        inc.resolved_at = opened + timedelta(minutes=90)  # 90 min, SLA is 60
        inc.status = IncidentStatus.RESOLVED
        monitor.open_incident(inc)
        compliance = monitor.compliance_by_severity()
        assert compliance["P1"]["within_sla"] == 0
        assert compliance["P1"]["pct"] == 0.0

    def test_dashboard_summary_structure(self, open_incident):
        monitor = SLAMonitor()
        monitor.open_incident(open_incident)
        summary = monitor.dashboard_summary()
        assert "open_incidents" in summary
        assert "p1_open" in summary
        assert "mttr_minutes" in summary
        assert "sla_compliance_by_severity" in summary

    def test_empty_monitor_summary(self):
        monitor = SLAMonitor()
        summary = monitor.dashboard_summary()
        assert summary["open_incidents"] == 0
        assert summary["total_incidents"] == 0
        assert summary["mttr_minutes"] is None

    def test_breached_sla_incidents(self, sftp_sla):
        monitor = SLAMonitor()
        old = Incident(
            incident_id="OLD",
            feed_name="X",
            breach_type=SLABreachType.MISSING_FEED,
            severity="P1",
            opened_at=datetime.utcnow() - timedelta(minutes=120),
            sla_definition=sftp_sla,
        )
        monitor.open_incident(old)
        breached = monitor.breached_sla_incidents()
        assert len(breached) == 1
