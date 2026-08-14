from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import EventType
from sugarmesh.gateway import SyncGateway
from sugarmesh.observability import collect_metrics, evaluate_alerts, trace_record
from sugarmesh.recovery import (
    create_encrypted_backup,
    projection_snapshot,
    rebuild_central_projections,
    restore_encrypted_backup,
)


def setup(tmp_path: Path) -> tuple[BranchDatabase, CentralDatabase]:
    branch = BranchDatabase(tmp_path / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    return branch, central


def test_metrics_alerts_and_redacted_trace(tmp_path: Path) -> None:
    branch, central = setup(tmp_path)
    event = branch.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=10,
        actor_id="private-actor",
        shift_id="private-shift",
    )
    metrics = collect_metrics(branch, central)
    alerts = evaluate_alerts(metrics, maximum_outbox_depth=0)
    assert metrics["outbox_depth"] == 1
    assert "unsent_queue_growing" in alerts
    assert "prolonged_disconnect" in alerts
    trace = trace_record(event, "outbox", "pending")
    assert trace["correlation_id"] == event.correlation_id
    assert "payload" not in trace and "actor_id" not in trace and "shift_id" not in trace
    branch.close()
    central.close()


def test_encrypted_backup_restore_and_wrong_key_rejection(tmp_path: Path) -> None:
    branch, central = setup(tmp_path)
    branch.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=10,
        actor_id="operator",
        shift_id="shift",
    )
    key = Fernet.generate_key()
    backup = tmp_path / "branch.backup.enc"
    manifest = create_encrypted_backup(branch.connection, backup, key, "shop-a")
    assert manifest["encrypted"] is True
    restored_path = tmp_path / "restored.sqlite3"
    restore_encrypted_backup(backup, restored_path, key)
    restored = BranchDatabase(restored_path, "shop-a", "device-a")
    assert restored.counts()["stock_requests"] == 1
    with pytest.raises(ValueError, match="invalid"):
        restore_encrypted_backup(backup, tmp_path / "wrong.sqlite3", Fernet.generate_key())
    restored.close()
    branch.close()
    central.close()


def test_projection_rebuild_matches_source(tmp_path: Path) -> None:
    branch, central = setup(tmp_path)
    kitchen = BranchDatabase(tmp_path / "kitchen.sqlite3", "kitchen", "kitchen-device")
    central.register_device("kitchen-device", "kitchen", "kitchen")
    branch.record_sale(
        source_command_id="sale-1",
        item_id="croissant",
        quantity=2,
        unit_price_minor=350,
        payment_method="cash",
        actor_id="operator",
        shift_id="shift",
    )
    request = branch.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=10,
        actor_id="operator",
        shift_id="shift",
    )
    BranchSyncClient(branch).synchronize_until_idle(SyncGateway(central))
    kitchen.record_transfer_action(
        event_type=EventType.TRANSFER_APPROVED,
        request_id=request.aggregate_id,
        quantity=8,
        source_command_id="approve-1",
        actor_id="kitchen",
        shift_id="shift",
    )
    dispatch = kitchen.record_transfer_action(
        event_type=EventType.TRANSFER_DISPATCHED,
        request_id=request.aggregate_id,
        quantity=8,
        source_command_id="dispatch-1",
        actor_id="kitchen",
        shift_id="shift",
    )
    BranchSyncClient(kitchen).synchronize_until_idle(SyncGateway(central))
    branch.record_transfer_action(
        event_type=EventType.TRANSFER_RECEIVED,
        request_id=request.aggregate_id,
        quantity=8,
        source_command_id="receipt-1",
        actor_id="operator",
        shift_id="shift",
        dispatch_id=str(dispatch.payload["dispatch_id"]),
    )
    BranchSyncClient(branch).synchronize_until_idle(SyncGateway(central))
    rebuilt = rebuild_central_projections(central, tmp_path / "rebuilt.sqlite3")
    assert projection_snapshot(rebuilt) == projection_snapshot(central)
    rebuilt.close()
    kitchen.close()
    branch.close()
    central.close()
