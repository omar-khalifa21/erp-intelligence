"""Deterministic network and failure simulator using isolated SQLite replicas."""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from sugarmesh.client import BranchSyncClient
from sugarmesh.database import BranchDatabase, CentralDatabase
from sugarmesh.domain import AckStatus, EventType, SyncBatch, new_event
from sugarmesh.gateway import SyncGateway
from sugarmesh.reconciliation import compare_sales_shadow

Observation = dict[str, int | str | bool | float]


class ScenarioResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    seed: int
    passed: bool
    observations: Observation
    error: str | None = None


def _record_sale(branch: BranchDatabase, command: str) -> None:
    branch.record_sale(
        source_command_id=command,
        item_id="croissant",
        quantity=1,
        unit_price_minor=350,
        payment_method="cash",
        actor_id="operator",
        shift_id="shift-1",
    )


def scenario_long_partition(root: Path, seed: int) -> Observation:
    central = CentralDatabase(root / "central.sqlite3")
    branches = [
        BranchDatabase(root / "shop-a.sqlite3", "shop-a", "device-a"),
        BranchDatabase(root / "shop-b.sqlite3", "shop-b", "device-b"),
    ]
    central.register_device("device-a", "shop-a")
    central.register_device("device-b", "shop-b")
    for branch in branches:
        for index in range(20):
            _record_sale(branch, f"{branch.branch_id}-sale-{index}")
        branch.create_stock_request(
            source_command_id=f"{branch.branch_id}-request",
            item_id="croissant",
            quantity=20,
            actor_id="operator",
            shift_id="shift-1",
        )
    assert central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0] == 0
    gateway = SyncGateway(central, maximum_batch_size=7)
    for branch in branches:
        BranchSyncClient(branch, batch_size=7).synchronize_until_idle(gateway)
        assert compare_sales_shadow(branch, central)["matches"] is True
        assert branch.counts()["pending"] == 0
    accepted = int(
        central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0]
    )
    assert accepted == 82
    for branch in branches:
        branch.close()
    central.close()
    return {"offline_business_commands": 42, "accepted_events": accepted, "converged": True}


def scenario_lost_ack_duplicate(root: Path, seed: int) -> Observation:
    branch_path = root / "branch.sqlite3"
    central_path = root / "central.sqlite3"
    branch = BranchDatabase(branch_path, "shop-a", "device-a")
    central = CentralDatabase(central_path)
    central.register_device("device-a", "shop-a")
    event = branch.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=10,
        actor_id="operator",
        shift_id="shift-1",
    )
    gateway = SyncGateway(central)
    first = BranchSyncClient(branch).synchronize(gateway, lose_acknowledgement=True)
    branch.close()
    central.close()
    branch = BranchDatabase(branch_path, "shop-a", "device-a")
    central = CentralDatabase(central_path)
    second = BranchSyncClient(branch).synchronize(SyncGateway(central))
    assert first.acknowledgements[0].status is AckStatus.ACCEPTED
    assert second.acknowledgements[0].status is AckStatus.DUPLICATE
    assert branch.outbox_status(event.event_id)[0] == "accepted"
    accepted = int(
        central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0]
    )
    assert accepted == 1
    branch.close()
    central.close()
    return {"delivery_attempts": 2, "logical_events": accepted, "duplicate_safe": True}


def scenario_reordered_delivery(root: Path, seed: int) -> Observation:
    branch = BranchDatabase(root / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(root / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    for index in range(1, 4):
        branch.create_stock_request(
            source_command_id=f"request-{index}",
            item_id="croissant",
            quantity=index,
            actor_id="operator",
            shift_id="shift-1",
        )
    events = tuple(branch.pending_events(10))
    gateway = SyncGateway(central)
    reversed_response = gateway.synchronize(
        SyncBatch(
            branch_id="shop-a",
            device_id="device-a",
            after_sequence=0,
            events=tuple(reversed(events)),
        )
    )
    assert [ack.status for ack in reversed_response.acknowledgements].count(AckStatus.REJECTED) == 2
    remaining = tuple(event for event in events if event.branch_sequence > 1)
    corrected = gateway.synchronize(
        SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=1, events=remaining)
    )
    assert all(ack.status is AckStatus.ACCEPTED for ack in corrected.acknowledgements)
    projected = int(
        central.connection.execute("SELECT COUNT(*) FROM stock_request_projection").fetchone()[0]
    )
    assert projected == 3
    rejected = int(
        central.connection.execute("SELECT COUNT(*) FROM rejected_events").fetchone()[0]
    )
    branch.close()
    central.close()
    return {"reorder_rejections": rejected, "projected_requests": projected, "converged": True}


class CrashDuringProjectionGateway(SyncGateway):
    def _project(self, event):  # type: ignore[no-untyped-def]
        raise RuntimeError("simulated central crash before projection commit")


def scenario_crash_and_restart(root: Path, seed: int) -> Observation:
    branch_path = root / "branch.sqlite3"
    central_path = root / "central.sqlite3"
    branch = BranchDatabase(branch_path, "shop-a", "device-a")
    central = CentralDatabase(central_path)
    central.register_device("device-a", "shop-a")
    event = branch.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=8,
        actor_id="operator",
        shift_id="shift-1",
    )
    batch = SyncBatch(
        branch_id="shop-a", device_id="device-a", after_sequence=0, events=(event,)
    )
    crashed = False
    try:
        CrashDuringProjectionGateway(central).synchronize(batch)
    except RuntimeError:
        crashed = True
    assert crashed
    assert central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0] == 0
    branch.close()
    central.close()
    branch = BranchDatabase(branch_path, "shop-a", "device-a")
    central = CentralDatabase(central_path)
    response = BranchSyncClient(branch).synchronize(SyncGateway(central))
    assert response.acknowledgements[0].status is AckStatus.ACCEPTED
    assert central.projection(event.aggregate_id) is not None
    branch.close()
    central.close()
    return {"simulated_crash": True, "rolled_back_partial_commit": True, "restart_converged": True}


def scenario_clock_skew(root: Path, seed: int) -> Observation:
    central = CentralDatabase(root / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    now = datetime.now(UTC)
    events = (
        new_event(
            branch_id="shop-a",
            device_id="device-a",
            branch_sequence=1,
            event_type=EventType.TRANSFER_REQUESTED,
            aggregate_id="request-future",
            aggregate_version=1,
            actor_id="operator",
            shift_id="shift",
            source_command_id="future",
            payload={
                "request_id": "request-future",
                "item_id": "croissant",
                "requested_quantity": 1,
                "destination_branch_id": "shop-a",
            },
            occurred_at=now + timedelta(days=30),
        ),
        new_event(
            branch_id="shop-a",
            device_id="device-a",
            branch_sequence=2,
            event_type=EventType.TRANSFER_REQUESTED,
            aggregate_id="request-past",
            aggregate_version=1,
            actor_id="operator",
            shift_id="shift",
            source_command_id="past",
            payload={
                "request_id": "request-past",
                "item_id": "croissant",
                "requested_quantity": 1,
                "destination_branch_id": "shop-a",
            },
            occurred_at=now - timedelta(days=30),
        ),
    )
    response = SyncGateway(central).synchronize(
        SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=0, events=events)
    )
    assert all(ack.status is AckStatus.ACCEPTED for ack in response.acknowledgements)
    order = [
        row[0]
        for row in central.connection.execute(
            "SELECT branch_sequence FROM accepted_events ORDER BY central_sequence"
        )
    ]
    assert order == [1, 2]
    central.close()
    return {"clock_skew_days": 60, "sequence_order_preserved": True}


def scenario_schema_mismatch(root: Path, seed: int) -> Observation:
    branch = BranchDatabase(root / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(root / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    event = branch.create_stock_request(
        source_command_id="request-1",
        item_id="croissant",
        quantity=1,
        actor_id="operator",
        shift_id="shift",
    ).model_copy(update={"schema_version": 2})
    response = SyncGateway(central).synchronize(
        SyncBatch(branch_id="shop-a", device_id="device-a", after_sequence=0, events=(event,))
    )
    assert response.acknowledgements[0].reason == "unsupported_schema_version"
    assert central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0] == 0
    branch.close()
    central.close()
    return {"rejected_visible": True, "accepted_events": 0}


def scenario_transfer_and_adjustment(root: Path, seed: int) -> Observation:
    shops = {
        name: BranchDatabase(root / f"{name}.sqlite3", name, f"{name}-device")
        for name in ("shop-a", "shop-b")
    }
    kitchen = BranchDatabase(root / "kitchen.sqlite3", "kitchen", "kitchen-device")
    manager = BranchDatabase(root / "manager.sqlite3", "kitchen", "manager-device")
    central = CentralDatabase(root / "central.sqlite3")
    for name in shops:
        central.register_device(f"{name}-device", name, "shop")
    central.register_device("kitchen-device", "kitchen", "kitchen")
    central.register_device("manager-device", "kitchen", "manager")
    gateway = SyncGateway(central)
    requests: dict[str, str] = {}
    for name, shop in shops.items():
        event = shop.create_stock_request(
            source_command_id=f"{name}-request",
            item_id="croissant",
            quantity=10,
            actor_id="operator",
            shift_id="shift",
        )
        requests[name] = event.aggregate_id
        BranchSyncClient(shop).synchronize(gateway)
    dispatches: dict[str, str] = {}
    for name, request_id in requests.items():
        kitchen.record_transfer_action(
            event_type=EventType.TRANSFER_APPROVED,
            request_id=request_id,
            quantity=10,
            source_command_id=f"{name}-approve",
            actor_id="kitchen",
            shift_id="shift",
        )
        dispatched = kitchen.record_transfer_action(
            event_type=EventType.TRANSFER_DISPATCHED,
            request_id=request_id,
            quantity=10,
            source_command_id=f"{name}-dispatch",
            actor_id="kitchen",
            shift_id="shift",
            destination_branch_id=name,
        )
        dispatches[name] = str(dispatched.payload["dispatch_id"])
    BranchSyncClient(kitchen).synchronize_until_idle(gateway)
    for name, shop in shops.items():
        shop.record_transfer_action(
            event_type=EventType.TRANSFER_RECEIVED,
            request_id=requests[name],
            quantity=10 if name == "shop-a" else 9,
            source_command_id=f"{name}-receipt",
            actor_id="operator",
            shift_id="shift",
            dispatch_id=dispatches[name],
        )
        BranchSyncClient(shop).synchronize(gateway)
    manager.record_stock_adjustment(
        source_command_id="damage-adjustment",
        item_id="croissant",
        quantity_delta=-1,
        reason="synthetic damage",
        actor_id="manager",
        shift_id="shift",
    )
    BranchSyncClient(manager).synchronize(gateway)
    conflicts = int(
        central.connection.execute("SELECT COUNT(*) FROM reconciliation_conflicts").fetchone()[0]
    )
    movements = int(
        central.connection.execute("SELECT COUNT(*) FROM inventory_movements").fetchone()[0]
    )
    assert conflicts == 1 and movements == 5
    for shop in shops.values():
        shop.close()
    kitchen.close()
    manager.close()
    central.close()
    return {"movements": movements, "visible_conflicts": conflicts, "silent_merges": 0}


def scenario_seeded_random(root: Path, seed: int) -> Observation:
    rng = random.Random(seed)
    branch = BranchDatabase(root / "branch.sqlite3", "shop-a", "device-a")
    central = CentralDatabase(root / "central.sqlite3")
    central.register_device("device-a", "shop-a")
    gateway = SyncGateway(central, maximum_batch_size=5)
    expected_events = 0
    request_count = 0
    for index in range(20):
        if rng.random() < 0.65:
            _record_sale(branch, f"seed-{seed}-sale-{index}")
            expected_events += 2
        else:
            branch.create_stock_request(
                source_command_id=f"seed-{seed}-request-{index}",
                item_id="croissant",
                quantity=rng.randint(1, 20),
                actor_id="operator",
                shift_id="shift",
            )
            expected_events += 1
            request_count += 1
        if rng.random() < 0.2:
            BranchSyncClient(branch, batch_size=5).synchronize(
                gateway, lose_acknowledgement=True
            )
    BranchSyncClient(branch, batch_size=5).synchronize_until_idle(gateway)
    accepted = int(
        central.connection.execute("SELECT COUNT(*) FROM accepted_events").fetchone()[0]
    )
    projected_requests = int(
        central.connection.execute("SELECT COUNT(*) FROM stock_request_projection").fetchone()[0]
    )
    assert accepted == expected_events
    assert projected_requests == request_count
    assert compare_sales_shadow(branch, central)["matches"] is True
    branch.close()
    central.close()
    return {
        "commands": 20,
        "accepted_events": accepted,
        "projected_requests": projected_requests,
        "converged": True,
    }


NAMED_SCENARIOS: tuple[
    tuple[str, Callable[[Path, int], Observation]], ...
] = (
    ("long_partition", scenario_long_partition),
    ("lost_ack_duplicate", scenario_lost_ack_duplicate),
    ("reordered_delivery", scenario_reordered_delivery),
    ("crash_and_restart", scenario_crash_and_restart),
    ("clock_skew", scenario_clock_skew),
    ("schema_mismatch", scenario_schema_mismatch),
    ("transfer_and_adjustment", scenario_transfer_and_adjustment),
)


def run_suite(work_root: Path, randomized_seeds: tuple[int, ...]) -> list[ScenarioResult]:
    work_root.mkdir(parents=True, exist_ok=True)
    scenarios = list(NAMED_SCENARIOS) + [
        (f"seeded_random_{seed}", scenario_seeded_random) for seed in randomized_seeds
    ]
    results: list[ScenarioResult] = []
    for index, (name, scenario) in enumerate(scenarios):
        if index >= len(NAMED_SCENARIOS):
            seed = randomized_seeds[index - len(NAMED_SCENARIOS)]
        else:
            seed = 0
        scenario_root = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=work_root))
        try:
            observations = scenario(scenario_root, seed)
            results.append(
                ScenarioResult(
                    name=name, seed=seed, passed=True, observations=observations
                )
            )
        except Exception as error:
            results.append(
                ScenarioResult(
                    name=name,
                    seed=seed,
                    passed=False,
                    observations={},
                    error=f"{type(error).__name__}: {error}",
                )
            )
    return results


def render_report(results: list[ScenarioResult]) -> str:
    passed = sum(result.passed for result in results)
    lines = [
        "# SugarMesh deterministic simulator report",
        "",
        "> Synthetic isolated SQLite evidence only; no production system was tested.",
        "",
        f"Result: **{passed}/{len(results)} scenarios passed**.",
        "",
        "| Scenario | Seed | Result | Observations |",
        "|---|---:|---|---|",
    ]
    for result in results:
        observations = json.dumps(result.observations, sort_keys=True, separators=(",", ":"))
        lines.append(
            f"| {result.name} | {result.seed} | {'pass' if result.passed else 'fail'} | "
            f"`{observations}` |"
        )
    lines.extend(
        [
            "",
            "## Limitations",
            "",
            "The simulator validates protocol and business invariants against synthetic SQLite",
            "replicas. It does not validate app/database integration or real device security,",
            "network throughput, deployment, operator behavior, or production recovery.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", default="11,23,37,51,73,101,131,173")
    args = parser.parse_args()
    seeds = tuple(int(item) for item in args.seeds.split(",") if item)
    results = run_suite(args.work, seeds)
    args.output.mkdir(parents=True, exist_ok=True)
    raw = {
        "schema_version": 1,
        "scope": "synthetic-isolated-sqlite",
        "results": [result.model_dump(mode="json") for result in results],
    }
    (args.output / "raw-results.json").write_text(
        json.dumps(raw, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (args.output / "report.md").write_text(render_report(results), encoding="utf-8")
    if not all(result.passed for result in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
