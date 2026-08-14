from pathlib import Path

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.gateway import SyncGateway
from sugarmesh.reconciliation import compare_sales_shadow


def setup(tmp_path: Path) -> tuple[BranchDatabase, CentralDatabase, SyncGateway]:
    branch = BranchDatabase(tmp_path / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(tmp_path / "central.sqlite3")
    central.register_device("device-a", "shop-a", "shop")
    return branch, central, SyncGateway(central)


def record(branch: BranchDatabase, command: str = "sale-1"):  # type: ignore[no-untyped-def]
    return branch.record_sale(
        source_command_id=command,
        item_id="croissant",
        quantity=2,
        unit_price_minor=350,
        payment_method="cash",
        actor_id="operator",
        shift_id="shift-1",
    )


def test_sale_and_payment_emit_atomically_and_idempotently(tmp_path: Path) -> None:
    branch, central, _ = setup(tmp_path)
    first = record(branch)
    second = record(branch)
    assert [event.event_id for event in first] == [event.event_id for event in second]
    assert branch.connection.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1
    assert branch.connection.execute("SELECT COUNT(*) FROM payments").fetchone()[0] == 1
    assert branch.connection.execute("SELECT COUNT(*) FROM outbox").fetchone()[0] == 2
    branch.close()
    central.close()


def test_shadow_matches_authoritative_report_after_partition(tmp_path: Path) -> None:
    branch, central, gateway = setup(tmp_path)
    record(branch, "sale-1")
    record(branch, "sale-2")
    before = compare_sales_shadow(branch, central)
    assert before["matches"] is False
    BranchSyncClient(branch, batch_size=2).synchronize_until_idle(gateway)
    after = compare_sales_shadow(branch, central)
    assert after["matches"] is True
    assert after["shadow_net_sales_minor"] == 1400
    branch.close()
    central.close()


def test_void_is_compensating_event_and_does_not_mutate_payment(tmp_path: Path) -> None:
    branch, central, gateway = setup(tmp_path)
    sale, _ = record(branch)
    BranchSyncClient(branch).synchronize_until_idle(gateway)
    payment_before = branch.connection.execute(
        "SELECT amount_minor,method FROM payments WHERE sale_id=?", (sale.aggregate_id,)
    ).fetchone()
    branch.void_sale(
        sale_id=sale.aggregate_id,
        source_command_id="void-1",
        reason="synthetic operator correction",
        actor_id="manager",
        shift_id="shift-1",
    )
    BranchSyncClient(branch).synchronize_until_idle(gateway)
    payment_after = branch.connection.execute(
        "SELECT amount_minor,method FROM payments WHERE sale_id=?", (sale.aggregate_id,)
    ).fetchone()
    assert tuple(payment_before) == tuple(payment_after) == (700, "cash")
    assert compare_sales_shadow(branch, central)["matches"] is True
    movements = central.connection.execute(
        "SELECT SUM(quantity_delta) FROM inventory_movements WHERE item_id='croissant'"
    ).fetchone()[0]
    assert movements == 0
    branch.close()
    central.close()

