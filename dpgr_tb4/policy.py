"""Pure, explainable demand decision; F2 wires MOVE to real admission/SD."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    target_go: str = ''


@dataclass(frozen=True)
class TransferChoice:
    case: int
    mover: str
    target_go: str
    reason: str


def choose_transfer(source, destination, old_go, target_go, local_members,
                    remote_members, local_positions, remote_positions,
                    busy_clients, *, now_ms, deadline_ms, range_m, margin_m,
                    max_age_ms, min_budget_ms, trial_force_case4=False):
    """Conservative ordering using only delivered position reports."""
    if destination in local_members:
        return TransferChoice(1, '', old_go, 'same_group')
    if destination not in remote_members or deadline_ms - now_ms < min_budget_ms:
        return TransferChoice(5, '', target_go, 'owner_or_time_unavailable')
    if range_m <= margin_m or max_age_ms <= 0:
        return TransferChoice(5, '', target_go, 'invalid_link_budget')

    def reachable(robot, go, snapshots):
        a, b = snapshots.get(robot), snapshots.get(go)
        if not a or not b:
            return False
        if any(len(row) not in (4, 6) or not all(math.isfinite(v) for v in row)
               for row in (a, b)):
            return False
        if any(now_ms < row[2] or now_ms - row[2] > max_age_ms or row[3] < 0
               for row in (a, b)):
            return False
        if any(len(row) == 6 and math.hypot(row[4], row[5]) > 0.5
               for row in (a, b)):
            return False
        uncertainty = math.sqrt(a[3]) + math.sqrt(b[3])
        limit = range_m - margin_m
        if math.hypot(a[0] - b[0], a[1] - b[1]) + uncertainty > limit:
            return False
        # A short prediction rejects candidates already moving out of coverage.
        # Missing velocity in an older STATUS is treated as stationary.
        horizon_s = min(3.0, max(0.0, (deadline_ms - now_ms) / 1000.0))
        ax = a[0] + (a[4] if len(a) == 6 else 0.0) * horizon_s
        ay = a[1] + (a[5] if len(a) == 6 else 0.0) * horizon_s
        bx = b[0] + (b[4] if len(b) == 6 else 0.0) * horizon_s
        by = b[1] + (b[5] if len(b) == 6 else 0.0) * horizon_s
        return math.hypot(ax - bx, ay - by) + uncertainty <= limit

    combined = {**local_positions, **remote_positions}
    if source != old_go and reachable(source, target_go, combined):
        return TransferChoice(2, source, target_go, 'source_can_join_target')
    if destination != target_go and reachable(destination, old_go, combined):
        return TransferChoice(3, destination, old_go, 'destination_can_join_source')
    for candidate in sorted(local_members):
        if (candidate in (source, old_go) or candidate in busy_clients or
                (not trial_force_case4 and candidate not in local_positions)):
            continue
        if trial_force_case4 or reachable(candidate, target_go, combined):
            return TransferChoice(4, candidate, target_go,
                                  'labelled_trial_force' if trial_force_case4
                                  else 'idle_client_can_carry')
    return TransferChoice(5, '', target_go, 'no_safe_mover')


def decide_image_job(destination, membership, remote_roster, direct_go_ids,
                     now_ms=None):
    if membership.role == 'DISCONNECTED' or not membership.group_id:
        return Decision('HOLD', 'source_disconnected')
    if membership.same_group(destination):
        return Decision('KEEP', 'destination_in_current_group')
    owner = remote_roster.owner(destination, now_ms)
    if owner is None:
        return Decision('HOLD', 'destination_owner_unknown_or_expired')
    target_go = owner[0]
    if membership.role != 'CLIENT':
        return Decision('HOLD', 'go_role_change_not_enabled_in_f1', target_go)
    if target_go not in direct_go_ids:
        return Decision('HOLD', 'no_direct_go_sd_edge', target_go)
    return Decision('MOVE_CANDIDATE', 'target_go_directly_discovered', target_go)


def decide_client_job_at_go(source, destination, membership, remote_roster,
                            direct_go_ids, now_ms=None):
    """GO evaluates a Client's demand using its own received SD knowledge.

    This is an assessment only. F2 must obtain target admission and slot,
    recheck the exact group, then permit detachment through a transaction.
    """
    if membership.role != 'GO' or source not in membership.members:
        return Decision('HOLD', 'source_not_observed_in_local_go_group')
    if membership.same_group(destination):
        return Decision('KEEP', 'destination_in_current_group')
    owner = remote_roster.owner(destination, now_ms)
    if owner is None or owner[0] == membership.go_id:
        return Decision('HOLD', 'destination_owner_unknown_or_expired')
    if owner[0] not in direct_go_ids:
        return Decision('HOLD', 'no_direct_go_sd_edge', owner[0])
    return Decision('MOVE_CANDIDATE', 'target_go_directly_discovered', owner[0])
