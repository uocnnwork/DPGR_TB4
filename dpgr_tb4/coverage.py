"""Local, packet-derived coverage choices for the one-radio hardware network.

These decisions are proposals only. A target GO must still admit the Client
through the existing SD reservation and the Client must pass the idle guard.
"""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class CoverageChoice:
    action: str = 'HOLD'
    client: str = ''
    target_go: str = ''
    gain_m: float = 0.0
    reason: str = 'no_safe_candidate'
    follower: str = ''


def fresh_position(row, now_ms, max_age_ms, max_covariance):
    if (not isinstance(row, (tuple, list)) or len(row) not in (4, 6) or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in row) or
            row[3] < 0 or row[3] > max_covariance or
            not 0 <= now_ms - row[2] <= max_age_ms):
        return False
    return len(row) != 6 or math.hypot(row[4], row[5]) <= 0.5


def predicted_distance(a, b, horizon_s):
    ax = a[0] + (a[4] if len(a) == 6 else 0) * horizon_s
    ay = a[1] + (a[5] if len(a) == 6 else 0) * horizon_s
    bx = b[0] + (b[4] if len(b) == 6 else 0) * horizon_s
    by = b[1] + (b[5] if len(b) == 6 else 0) * horizon_s
    return math.hypot(ax - bx, ay - by)


def safe_link(a, b, now_ms, *, range_m, margin_m, max_age_ms,
              max_covariance, horizon_s):
    if not (fresh_position(a, now_ms, max_age_ms, max_covariance) and
            fresh_position(b, now_ms, max_age_ms, max_covariance)):
        return False
    age_m = max(0, now_ms - a[2]) / 1000 * 0.05 + \
        max(0, now_ms - b[2]) / 1000 * 0.05
    uncertainty = math.sqrt(a[3]) + math.sqrt(b[3]) + age_m
    limit = range_m - margin_m
    return (math.dist(a[:2], b[:2]) + uncertainty < limit and
            predicted_distance(a, b, horizon_s) + uncertainty < limit)


def choose_reassignment(go_id, local_members, local_positions, neighbors,
                        busy, now_ms, *, range_m, margin_m=0.5,
                        max_age_ms=5000, max_covariance=0.5,
                        horizon_s=3.0, gain_m=0.5, capacity=5):
    """Choose one improvement from fresh GO STATUS and delivered GO SD only.

    ``neighbors`` maps discovered GO IDs to (positions, member IDs). Neither
    global simulator state nor an unobserved GO is accepted.
    """
    old_go = local_positions.get(go_id)
    if not fresh_position(old_go, now_ms, max_age_ms, max_covariance):
        return CoverageChoice(reason='old_go_pose_unavailable')
    best = CoverageChoice()
    for client in sorted(local_members):
        if client == go_id or client in busy:
            continue
        source = local_positions.get(client)
        if not fresh_position(source, now_ms, max_age_ms, max_covariance):
            continue
        old_distance = math.dist(source[:2], old_go[:2])
        old_future = predicted_distance(source, old_go, horizon_s)
        for target, (positions, roster) in sorted(neighbors.items()):
            if target == go_id or len(roster) >= capacity:
                continue
            target_pose = positions.get(target)
            if not safe_link(source, target_pose, now_ms, range_m=range_m,
                             margin_m=margin_m, max_age_ms=max_age_ms,
                             max_covariance=max_covariance,
                             horizon_s=horizon_s):
                continue
            new_distance = math.dist(source[:2], target_pose[:2])
            new_future = predicted_distance(source, target_pose, horizon_s)
            improvement = max(old_distance - new_distance,
                              old_future - new_future)
            forecast_exit = old_future >= range_m - margin_m
            if (improvement >= gain_m and
                    (new_distance + gain_m < old_distance or
                     (forecast_exit and new_future + gain_m < old_future)) and
                    improvement > best.gain_m):
                best = CoverageChoice('REASSIGN', client, target,
                                      improvement, 'geometry_improved')
    return best


def choose_promotion(go_id, local_members, positions, busy, now_ms, *,
                     range_m, margin_m=0.5, max_age_ms=5000,
                     max_covariance=0.5, horizon_s=3.0, gain_m=0.5):
    """Promote a capable idle Client only when a follower gains a safe GO."""
    old = positions.get(go_id)
    if not fresh_position(old, now_ms, max_age_ms, max_covariance):
        return CoverageChoice(reason='old_go_pose_unavailable')
    best = CoverageChoice()
    for leader in sorted(set(local_members) - {go_id} - set(busy)):
        lead_pose = positions.get(leader)
        if not safe_link(old, lead_pose, now_ms, range_m=range_m,
                         margin_m=margin_m, max_age_ms=max_age_ms,
                         max_covariance=max_covariance, horizon_s=horizon_s):
            continue
        for follower in sorted(set(local_members) - {go_id, leader} - set(busy)):
            follow_pose = positions.get(follower)
            if not safe_link(follow_pose, lead_pose, now_ms, range_m=range_m,
                             margin_m=margin_m, max_age_ms=max_age_ms,
                             max_covariance=max_covariance, horizon_s=horizon_s):
                continue
            improvement = (math.dist(follow_pose[:2], old[:2]) -
                           math.dist(follow_pose[:2], lead_pose[:2]))
            if improvement >= gain_m and improvement > best.gain_m:
                best = CoverageChoice('PROMOTE', leader, '', improvement,
                                      'follower_coverage_improved', follower)
    return best


def choose_merge(go_id, local_members, local_positions, neighbors, now_ms, *,
                 range_m, margin_m=0.5, max_age_ms=5000,
                 max_covariance=0.5, horizon_s=3.0, capacity=5):
    """Demote only a redundant GO with zero followers and a verified target."""
    if set(local_members) != {go_id}:
        return CoverageChoice(reason='followers_must_move_first')
    old = local_positions.get(go_id)
    if not fresh_position(old, now_ms, max_age_ms, max_covariance):
        return CoverageChoice(reason='go_pose_unavailable')
    for target, (positions, roster) in sorted(neighbors.items()):
        if (target != go_id and len(roster) < capacity and
                safe_link(old, positions.get(target), now_ms,
                          range_m=range_m, margin_m=margin_m,
                          max_age_ms=max_age_ms,
                          max_covariance=max_covariance, horizon_s=horizon_s)):
            return CoverageChoice('MERGE', go_id, target, 0,
                                  'redundant_empty_go')
    return CoverageChoice(reason='no_safe_target_go')
