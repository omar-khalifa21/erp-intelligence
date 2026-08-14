from pathlib import Path

import pytest
from pydantic import ValidationError

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import AckStatus, BusinessEvent, EventType, SyncBatch, new_event
from sugarmesh.gateway import SyncGateway


def databases(tmp_path: Path) -> tuple[BranchDatabase, CentralDatabase, SyncGateway]:
    branch = BranchDatabase(tmp_path / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    return branch, central, SyncGateway(central, maximum_batch_size=2)


def request(branch: BranchDatabase, number: int) -> BusinessEvent:
    return branch.create_stock_request(
        source_command_id=f"command-{number}",
        item_id="croissant",
        quantity=number,
        actor_id="operator-a",
        shift_id="shift-1",
    )


def test_bounded_batches_resume_from_durable_cursor(tmp_path: Path) -> None:
    branch, central, gateway = databases(tmp_path)
    for number in (1, 2, 3):
        request(branch, number)
    client = BranchSyncClient(branch, batch_size=2)
    first = client.synchronize(gateway)
    second = client.synchronize(gateway)
    assert len(first.acknowledgements) == 2
    assert len(second.acknowledgements) == 1
    assert branch.metadata_value("accepted_cursor") == 3
    assert branch.counts()["pending"] == 0
    branch.close()
    central.close()


def test_sequence_gap_is_rejected_and_audited(tmp_path: Path) -> None:
    branch, central, gateway = databases(tmp_path)
    event = request(branch, 1).model_copy(update={"branch_sequence": 2})
    response = gateway.synchronize(
        SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=0, events=(event,))
    )
    assert response.acknowledgements[0].status is AckStatus.REJECTED
    assert response.acknowledgements[0].reason == "sequence_gap_expected_1"
    assert central.connection.execute("SELECT COUNT(*) FROM rejected_events").fetchone()[0] == 1
    branch.close()
    central.close()


def test_revoked_and_cross_branch_devices_are_rejected(tmp_path: Path) -> None:
    branch, central, gateway = databases(tmp_path)
    event = request(branch, 1)
    central.revoke_device("device-a")
    revoked = BranchSyncClient(branch).synchronize(gateway)
    assert revoked.acknowledgements[0].reason == "unknown_or_revoked_device"
    central.register_device("device-a", "shop-b")
    crossed = gateway.synchronize(
        SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=0, events=(event,))
    )
    assert crossed.acknowledgements[0].reason == "cross_branch_submission"
    branch.close()
    central.close()


def test_schema_version_rejection_remains_visible(tmp_path: Path) -> None:
    branch, central, gateway = databases(tmp_path)
    event = request(branch, 1).model_copy(update={"schema_version": 2})
    response = gateway.synchronize(
        SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=0, events=(event,))
    )
    branch.apply_acknowledgements(response.acknowledgements, response.accepted_cursor)
    status, reason = branch.outbox_status(event.event_id)
    assert status == "rejected"
    assert reason == "unsupported_schema_version"
    branch.close()
    central.close()


def test_inbound_master_data_is_durable_idempotent_and_versioned(tmp_path: Path) -> None:
    branch, central, gateway = databases(tmp_path)
    event = new_event(
        branch_id="central",
        device_id="central-master",
        branch_sequence=1,
        event_type=EventType.MASTER_DATA_VERSIONED,
        aggregate_id="product-1",
        aggregate_version=1,
        actor_id="manager",
        shift_id="central",
        source_command_id="catalog-1",
        payload={
            "entity_id": "product-1",
            "entity_type": "product",
            "version": 1,
            "name": "Synthetic croissant",
        },
    )
    central.queue_outbound("shop-a", event)
    client = BranchSyncClient(branch)
    first = client.synchronize(gateway)
    second = client.synchronize(gateway)
    assert len(first.inbound_events) == 1
    assert len(second.inbound_events) == 0
    assert branch.metadata_value("inbound_cursor") == 1
    stored = branch.connection.execute(
        "SELECT version FROM master_data WHERE entity_id='product-1'"
    ).fetchone()
    assert stored[0] == 1
    branch.close()
    central.close()


def test_tampered_payload_checksum_is_rejected_before_ingestion(tmp_path: Path) -> None:
    branch, central, _ = databases(tmp_path)
    event = request(branch, 1)
    payload = event.model_dump(mode="json")
    payload["payload"]["requested_quantity"] = 999
    with pytest.raises(ValidationError, match="checksum"):
        BusinessEvent.model_validate(payload)
    branch.close()
    central.close()


def test_gateway_bounds_batch_size(tmp_path: Path) -> None:
    branch, central, gateway = databases(tmp_path)
    events = tuple(request(branch, number) for number in (1, 2, 3))
    with pytest.raises(ValueError, match="maximum"):
        gateway.synchronize(
            SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=0, events=events)
        )
    branch.close()
    central.close()
