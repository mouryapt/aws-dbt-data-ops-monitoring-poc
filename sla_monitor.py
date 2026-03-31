"""
SLA Monitor — tracks SLA compliance, breach escalation workflows,
and incident lifecycle for data operations pipelines.
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
from datetime import datetime


class IncidentStatus(Enum):
    OPEN = "OPEN"
    INVESTIGATING = "INVESTIGATING"
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"
    CLOSED = "CLOSED"


class EscalationTier(Enum):
    DATA_OPS = "DATA_OPS"        # L1 — data ops team
    ENGINEERING = "ENGINEERING"  # L2 — data engineering team
    VENDOR = "VENDOR"            # L3 — vendor/external provider
    MANAGEMENT = "MANAGEMENT"    # L4 — management escalation


class SLABreachType(Enum):
    LATE_DELIVERY = "LATE_DELIVERY"
    MISSING_FEED = "MISSING_FEED"
    SCHEMA_CHANGE = "SCHEMA_CHANGE"
    DATA_QUALITY_FAILURE = "DATA_QUALITY_FAILURE"
    PIPELINE_FAILURE = "PIPELINE_FAILURE"


@dataclass
class SLADefinition:
    feed_name: str
    breach_type: SLABreachType
    resolve_sla_minutes: int        # time to resolve before escalation
    vendor_name: Optional[str] = None
    escalation_chain: list[EscalationTier] = field(
        default_factory=lambda: [
            EscalationTier.DATA_OPS,
            EscalationTier.ENGINEERING,
            EscalationTier.VENDOR,
        ]
    )


@dataclass
class Incident:
    incident_id: str
    feed_name: str
    breach_type: SLABreachType
    severity: str  # P1/P2/P3
    opened_at: datetime
    sla_definition: SLADefinition

    description: str = ""
    status: IncidentStatus = IncidentStatus.OPEN
    current_tier: EscalationTier = EscalationTier.DATA_OPS
    resolved_at: Optional[datetime] = None
    escalation_history: list[dict] = field(default_factory=list)
    resolution_notes: str = ""

    def escalate(self, reason: str) -> Optional[EscalationTier]:
        """Move to the next escalation tier. Returns None if already at top."""
        chain = self.sla_definition.escalation_chain
        try:
            current_idx = chain.index(self.current_tier)
        except ValueError:
            return None
        if current_idx + 1 >= len(chain):
            return None
        next_tier = chain[current_idx + 1]
        self.escalation_history.append({
            "from": self.current_tier.value,
            "to": next_tier.value,
            "reason": reason,
            "timestamp": datetime.utcnow().isoformat(),
        })
        self.current_tier = next_tier
        self.status = IncidentStatus.ESCALATED
        return next_tier

    def resolve(self, notes: str) -> None:
        self.status = IncidentStatus.RESOLVED
        self.resolved_at = datetime.utcnow()
        self.resolution_notes = notes

    def time_to_resolve_minutes(self) -> Optional[float]:
        if self.resolved_at is None:
            return None
        delta = (self.resolved_at - self.opened_at).total_seconds() / 60
        return round(delta, 2)

    def is_sla_breached(self) -> bool:
        if self.resolved_at:
            return self.time_to_resolve_minutes() > self.sla_definition.resolve_sla_minutes
        elapsed = (datetime.utcnow() - self.opened_at).total_seconds() / 60
        return elapsed > self.sla_definition.resolve_sla_minutes

    def age_minutes(self) -> float:
        end = self.resolved_at or datetime.utcnow()
        return round((end - self.opened_at).total_seconds() / 60, 2)


class SLAMonitor:
    def __init__(self):
        self._incidents: dict[str, Incident] = {}
        self._sla_definitions: dict[str, SLADefinition] = {}

    def register_sla(self, sla: SLADefinition) -> None:
        key = f"{sla.feed_name}:{sla.breach_type.value}"
        self._sla_definitions[key] = sla

    def open_incident(self, incident: Incident) -> str:
        self._incidents[incident.incident_id] = incident
        return incident.incident_id

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        return self._incidents.get(incident_id)

    def open_incidents(self) -> list[Incident]:
        return [
            i for i in self._incidents.values()
            if i.status not in (IncidentStatus.RESOLVED, IncidentStatus.CLOSED)
        ]

    def p1_incidents(self) -> list[Incident]:
        return [i for i in self.open_incidents() if i.severity == "P1"]

    def breached_sla_incidents(self) -> list[Incident]:
        return [i for i in self._incidents.values() if i.is_sla_breached()]

    def mttd(self) -> Optional[float]:
        """Mean time to detect — approximated by incident open time (placeholder)."""
        # In a real system, mttd would be detection_time - actual_event_time
        return None

    def mttr(self) -> Optional[float]:
        """Mean time to resolve across all resolved incidents."""
        resolved = [
            i for i in self._incidents.values()
            if i.status in (IncidentStatus.RESOLVED, IncidentStatus.CLOSED)
            and i.time_to_resolve_minutes() is not None
        ]
        if not resolved:
            return None
        return round(
            sum(i.time_to_resolve_minutes() for i in resolved) / len(resolved), 2
        )

    def compliance_by_severity(self) -> dict:
        result = {}
        for severity in ("P1", "P2", "P3"):
            sev_incidents = [i for i in self._incidents.values() if i.severity == severity]
            if not sev_incidents:
                result[severity] = {"total": 0, "within_sla": 0, "pct": 100.0}
                continue
            within = [i for i in sev_incidents if not i.is_sla_breached()]
            result[severity] = {
                "total": len(sev_incidents),
                "within_sla": len(within),
                "pct": round(len(within) / len(sev_incidents) * 100, 2),
            }
        return result

    def dashboard_summary(self) -> dict:
        return {
            "open_incidents": len(self.open_incidents()),
            "p1_open": len(self.p1_incidents()),
            "total_incidents": len(self._incidents),
            "mttr_minutes": self.mttr(),
            "sla_compliance_by_severity": self.compliance_by_severity(),
            "escalated_count": len(
                [i for i in self.open_incidents() if i.status == IncidentStatus.ESCALATED]
            ),
        }
