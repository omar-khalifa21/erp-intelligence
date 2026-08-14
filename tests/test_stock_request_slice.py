from pathlib import Path

import pytest

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import AckStatus, BusinessEvent
from sugarmesh.gateway import SyncGateway


def setup(tmp_path: Path) -> tuple[BranchDatabase, CentralDatabase, SyncGateway]:
    branch = BranchDatabase(tmp_path / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    return branch, central, SyncGateway(central)


def create_request(branch: BranchDatabase, command: str = "command-1") -> BusinessEvent:
    return branch.create_stock_request(
        source_command_id=command,
        item_id="croissant",
        quantity=12,
        actor_id="operator-a",
        shift_id="shift-1",
    )


def test_local_request_and_outbox_are_atomic_and_idempotent(tmp_path: Path) -> None:
    branch, central, _ = setup(tmp_path)
    first = create_request(branch)
    second = create_request(branch)
    assert first.event_id == second.event_id
    assert branch.counts() == {"stock_requests": 1, "outbox": 1, "pending": 1}
    branch.close()
    central.close()


def test_sync_projects_and_acknowledges_stock_request(tmp_path: Path) -> None:
    branch, central, gateway = setup(tmp_path)
    event = create_request(branch)
    response = BranchSyncClient(branch).synchronize(gateway)
    assert response.acknowledgements[0].status is AckStatus.ACCEPTED
    assert branch.outbox_status(event.event_id) == ("accepted", None)
    projection = central.projection(event.aggregate_id)
    assert projection is not None
    assert projection["requested_quantity"] == 12
    branch.close()
    central.close()


def test_lost_acknowledgement_retries_without_duplicate_projection(tmp_path: Path) -> None:
    branch, central, gateway = setup(tmp_path)
    event = create_request(branch)
    first = BranchSyncClient(branch).synchronize(gateway, lose_acknowledgement=True)
    second = BranchSyncClient(branch).synchronize(gateway)
    assert first.acknowledgements[0].status is AckStatus.ACCEPTED
    assert second.acknowledgements[0].status is AckStatus.DUPLICATE
    assert branch.outbox_status(event.event_id) == ("accepted", None)
    count = central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0]
    assert count == 1
    branch.close()
    central.close()


def test_invalid_quantity_rolls_back_without_outbox(tmp_path: Path) -> None:
    branch, central, _ = setup(tmp_path)
    with pytest.raises(ValueError, match="positive"):
        branch.create_stock_request(
            source_command_id="bad",
            item_id="croissant",
            quantity=0,
            actor_id="operator-a",
            shift_id="shift-1",
        )
    assert branch.counts() == {"stock_requests": 0, "outbox": 0, "pending": 0}
    branch.close()
    central.close()

