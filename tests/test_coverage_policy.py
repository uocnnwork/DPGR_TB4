"""Offline geometry and arbitration checks for the hardware coverage flow."""
import time

from dpgr_tb4.coverage import (choose_reassignment, choose_promotion,
                               choose_merge, safe_link)


def pose(x, y, stamp, vx=0, vy=0):
    return (x, y, stamp, 0.01, vx, vy)


def test_idle_client_reassigns_only_to_verified_better_go():
    now = int(time.time() * 1000)
    local = {'R1': pose(0, 0, now), 'R3': pose(4, 0, now)}
    neighbors = {'R2': ({'R2': pose(5, 0, now)}, {'R2', 'R5'})}
    found = choose_reassignment('R1', {'R1', 'R3'}, local, neighbors,
                                set(), now, range_m=6)
    assert (found.action, found.client, found.target_go) == ('REASSIGN', 'R3', 'R2')
    assert choose_reassignment('R1', {'R1', 'R3'}, local, neighbors,
                               {'R3'}, now, range_m=6).action == 'HOLD'
    assert choose_reassignment('R1', {'R1', 'R3'}, local,
                               {'R2': ({'R2': pose(5, 0, now - 60_000)},
                                       {'R2', 'R5'})},
                               set(), now, range_m=6).action == 'HOLD'
    assert choose_reassignment('R1', {'R1', 'R3'}, local,
                               {'R2': (neighbors['R2'][0], set('abcde'))},
                               set(), now, range_m=6).action == 'HOLD'


def test_promotion_requires_reachable_follower_who_gains_coverage():
    now = int(time.time() * 1000)
    positions = {'R1': pose(0, 0, now), 'R3': pose(2.5, 0, now),
                 'R4': pose(4, 0, now)}
    choice = choose_promotion('R1', positions, positions, set(), now, range_m=6)
    assert (choice.action, choice.client) == ('PROMOTE', 'R3')
    assert choose_promotion('R1', positions, positions, {'R4'},
                            now, range_m=6).action == 'HOLD'


def test_merge_waits_until_all_followers_leave_and_target_is_safe():
    now = int(time.time() * 1000)
    local = {'R1': pose(0, 0, now)}
    peers = {'R2': ({'R2': pose(2, 0, now)}, {'R2', 'R5'})}
    assert choose_merge('R1', {'R1'}, local, peers,
                        now, range_m=6).action == 'MERGE'
    assert choose_merge('R1', {'R1', 'R3'}, local, peers,
                        now, range_m=6).action == 'HOLD'
    assert not safe_link(local['R1'], pose(7, 0, now), now,
                         range_m=6, margin_m=.5, max_age_ms=5000,
                         max_covariance=.5, horizon_s=3)
