"""Side-effect-free MOVE guard. Radio operations are invoked only by F2 orchestration."""
from dataclasses import dataclass
import time


@dataclass
class MoveTransaction:
    transaction_id: str
    client_id: str
    old_go: str
    target_go: str
    old_epoch: int
    target_epoch: int
    lease_until_utc_ms: int
    state: str = 'PROPOSED'
    slot_utc_ms: int = 0
    detached: bool = False

    def apply(self, event, *, transaction_id, source_go, old_epoch,
              target_epoch, lease_until_utc_ms, now_utc_ms=None,
              slot_utc_ms=0):
        now = int(time.time() * 1000) if now_utc_ms is None else now_utc_ms
        if (transaction_id != self.transaction_id or
            source_go != self.target_go or old_epoch != self.old_epoch or
            target_epoch != self.target_epoch or
            lease_until_utc_ms != self.lease_until_utc_ms or
            now > self.lease_until_utc_ms):
            return 'REJECT_STALE_OR_MISMATCH'
        transitions = {
            ('PROPOSED', 'ADMIT'): 'ADMITTED',
            ('ADMITTED', 'SLOT_ACK'): 'SLOT_RESERVED',
            ('SLOT_RESERVED', 'PRECHECK_OK'): 'PRECHECKED',
            ('PRECHECKED', 'PERMIT'): 'PERMITTED',
            ('PERMITTED', 'DETACH'): 'DETACHED',
            ('DETACHED', 'APP_VERIFY'): 'VERIFIED',
        }
        new_state = transitions.get((self.state, event))
        if new_state is None:
            return 'REJECT_OUT_OF_ORDER'
        if event == 'SLOT_ACK':
            if slot_utc_ms <= now or slot_utc_ms >= self.lease_until_utc_ms:
                return 'REJECT_SLOT_OUTSIDE_LEASE'
            self.slot_utc_ms = slot_utc_ms
        if event == 'DETACH':
            if not self.slot_utc_ms or now < self.slot_utc_ms:
                return 'REJECT_EARLY_DETACH'
            self.detached = True
        self.state = new_state
        return 'ACCEPTED'

    def fail(self, reason):
        self.state = 'RECOVERY_REQUIRED' if self.detached else 'HOLD_OLD_GROUP'
        return {'state': self.state, 'reason': reason,
                'detached': self.detached}


@dataclass
class EarlyIdleMoveGuard:
    """Pilot guard for a single SD admission and local early detach.

    The caller owns the radio, the real transfer ledger and the GO B admission
    table. This object cannot infer that a GO B association will succeed.
    """
    transaction_id: str
    client_id: str
    old_go: str
    target_go: str
    old_epoch: int
    target_epoch: int
    lease_until_utc_ms: int
    state: str = 'REQUESTED'
    permit_after_utc_ms: int = 0
    detached: bool = False

    def accept(self, *, transaction_id, target_go, target_epoch,
               lease_until_utc_ms, now_utc_ms, join_budget_ms):
        if (self.state != 'REQUESTED' or transaction_id != self.transaction_id or
            target_go != self.target_go or target_epoch != self.target_epoch or
            lease_until_utc_ms != self.lease_until_utc_ms or
            now_utc_ms + join_budget_ms >= self.lease_until_utc_ms):
            return 'REJECT_STALE_OR_MISMATCH'
        self.state = 'ADMITTED'
        return 'ACCEPTED'

    def permit(self, *, now_utc_ms, queue_report_utc_ms, inbound_active,
               outbound_active, bytes_unacked, guard_ms=5000,
               max_report_age_ms=3000, join_budget_ms=0):
        if self.state != 'ADMITTED':
            return 'REJECT_OUT_OF_ORDER'
        if (queue_report_utc_ms > now_utc_ms or
            now_utc_ms - queue_report_utc_ms > max_report_age_ms):
            return 'HOLD_STALE_QUEUE'
        if inbound_active or outbound_active or bytes_unacked:
            return 'HOLD_ACTIVE_TRANSFER'
        if now_utc_ms + guard_ms + join_budget_ms >= self.lease_until_utc_ms:
            return 'HOLD_LEASE_TOO_SHORT'
        self.permit_after_utc_ms = now_utc_ms + guard_ms
        self.state = 'PERMITTED'
        return 'ACCEPTED'

    def detach(self, *, now_utc_ms, inbound_active, outbound_active,
               bytes_unacked, target_epoch, old_epoch):
        if self.state != 'PERMITTED':
            return 'REJECT_OUT_OF_ORDER'
        if now_utc_ms < self.permit_after_utc_ms:
            return 'REJECT_EARLY_DETACH'
        if (now_utc_ms >= self.lease_until_utc_ms or
            target_epoch != self.target_epoch or old_epoch != self.old_epoch or
            inbound_active or outbound_active or bytes_unacked):
            self.state = 'HOLD_OLD_GROUP'
            return 'HOLD_RECHECK_FAILED'
        self.state = 'DETACHED'
        self.detached = True
        return 'ACCEPTED'

    def verify(self, *, target_go, target_epoch, association_verified,
               app_verified, image_ack, hash_match):
        if self.state != 'DETACHED' or target_go != self.target_go or\
                target_epoch != self.target_epoch or not association_verified or\
                not app_verified or not image_ack or not hash_match:
            return 'REJECT_UNVERIFIED'
        self.state = 'VERIFIED'
        return 'ACCEPTED'

    def fail(self, reason):
        self.state = 'RECOVERY_REQUIRED' if self.detached else 'HOLD_OLD_GROUP'
        return {'state': self.state, 'reason': reason, 'detached': self.detached}
