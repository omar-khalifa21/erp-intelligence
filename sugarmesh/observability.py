"""Operational metrics, alerts, and redacted correlated trace records."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import BusinessEvent


def collect_metrics(
    branch: BranchDatabase, central: CentralDatabase
) -> dict[str, int | float | str | bool]:
    health = branch.connection.execute(
        "SELECT last_success_at,last_error FROM sync_health WHERE singleton=1"
    ).fetchone()
    last_success = str(health[0]) if health and health[0] else "never"
    if last_success == "never":
        sync_age_seconds = -1.0
    else:
        sync_age_seconds = max(
            0.0, (datetime.now(UTC) - datetime.fromisoformat(last_success)).total_seconds()
        )
    next_sequence = branch.metadata_value("next_sequence")
    accepted_cursor = branch.metadata_value("accepted_cursor")
    return {
        "branch_id": branch.branch_id,
        "device_id": branch.device_id,
        "outbox_depth": branch.counts()["pending"],
        "rejected_outbox_events": int(
            branch.connection.execute(
                "SELECT COUNT(*) FROM outbox WHERE sync_status='rejected'"
            ).fetchone()[0]
        ),
        "central_rejected_events": int(
            central.connection.execute("SELECT COUNT(*) FROM rejected_events").fetchone()[0]
        ),
        "unresolved_conflicts": int(
            central.connection.execute(
                "SELECT COUNT(*) FROM reconciliation_conflicts WHERE resolved=0"
            ).fetchone()[0]
        ),
        "projection_lag_events": max(0, next_sequence - 1 - accepted_cursor),
        "inbound_cursor": branch.metadata_value("inbound_cursor"),
        "last_success_at": last_success,
        "sync_age_seconds": sync_age_seconds,
        "last_error": str(health[1]) if health and health[1] else "none",
    }


def evaluate_alerts(
    metrics: dict[str, int | float | str | bool],
    *,
    maximum_outbox_depth: int = 50,
    maximum_sync_age_seconds: float = 900,
    maximum_rejections: int = 3,
) -> list[str]:
    alerts: list[str] = []
    if int(metrics["outbox_depth"]) > maximum_outbox_depth:
        alerts.append("unsent_queue_growing")
    age = float(metrics["sync_age_seconds"])
    if age < 0 or age > maximum_sync_age_seconds:
        alerts.append("prolonged_disconnect")
    if int(metrics["central_rejected_events"]) > maximum_rejections:
        alerts.append("repeated_rejection")
    if int(metrics["unresolved_conflicts"]) > 0:
        alerts.append("reconciliation_required")
    if "sequence_gap" in str(metrics["last_error"]):
        alerts.append("sequence_gap")
    return alerts


def trace_record(event: BusinessEvent, stage: str, status: str) -> dict[str, str | int]:
    return {
        "event_id": event.event_id,
        "branch_id": event.branch_id,
        "device_id": event.device_id,
        "branch_sequence": event.branch_sequence,
        "event_type": event.event_type.value,
        "correlation_id": event.correlation_id,
        "stage": stage,
        "status": status,
    }


def render_dashboard(metrics: dict[str, int | float | str | bool]) -> str:
    return json.dumps(
        {"metrics": metrics, "alerts": evaluate_alerts(metrics)},
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ) + "\n"

