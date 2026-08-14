"""Branch synchronization client using bounded, ordered at-least-once batches."""

from __future__ import annotations

from sugarmesh.database import BranchDatabase
from sugarmesh.domain import SyncBatch, SyncResponse
from sugarmesh.gateway import SyncGateway


class BranchSyncClient:
    def __init__(self, database: BranchDatabase, batch_size: int = 50) -> None:
        if batch_size <= 0 or batch_size > 100:
            raise ValueError("batch size must be between 1 and 100")
        self.database = database
        self.batch_size = batch_size

    def synchronize(self, gateway: SyncGateway, lose_acknowledgement: bool = False) -> SyncResponse:
        events = tuple(self.database.pending_events(self.batch_size))
        response = gateway.synchronize(
            SyncBatch(
                branch_id=self.database.branch_id,
                device_id=self.database.device_id,
                after_sequence=self.database.metadata_value("accepted_cursor"),
                inbound_cursor=self.database.metadata_value("inbound_cursor"),
                events=events,
            )
        )
        if not lose_acknowledgement:
            self.database.apply_acknowledgements(
                response.acknowledgements, response.accepted_cursor
            )
            self.database.persist_and_apply_inbound(
                response.inbound_events, response.inbound_cursor
            )
            rejected = [ack.reason for ack in response.acknowledgements if ack.reason]
            self.database.record_sync_health(not rejected, ",".join(rejected) or None)
        return response

    def synchronize_until_idle(
        self, gateway: SyncGateway, maximum_rounds: int = 100
    ) -> list[SyncResponse]:
        responses: list[SyncResponse] = []
        for _ in range(maximum_rounds):
            pending_before = len(self.database.pending_events(1))
            response = self.synchronize(gateway)
            responses.append(response)
            pending_after = len(self.database.pending_events(1))
            if pending_before == 0 and pending_after == 0 and not response.inbound_events:
                return responses
        raise RuntimeError("synchronization did not become idle")
