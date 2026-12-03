#!/usr/bin/env python3
"""Audit a stationary three-robot slot-selection contention run from verified logs."""
import argparse
import json
from pathlib import Path

from f4_2_audit import audit as protocol_audit, read_run


def audit(root):
    root = Path(root)
    protocol = protocol_audit(root)
    data, integrity = read_run(root)
    issues = list(integrity)
    if set(data) != {'R1', 'R2', 'R5'}:
        issues.append('three_required_robots_missing')
    rows = {rid: data[rid]['rows'] for rid in data}
    if not all(rid in rows for rid in ('R1', 'R2', 'R5')):
        return {'passed': False, 'issues': issues, 'protocol': protocol}

    def get(rid, event, tx=None, job=None):
        return [x for x in rows[rid] if x['event'] == event and
                (tx is None or x.get('transaction_id') == tx) and
                (job is None or x.get('job_id') == job)]

    candidates = []
    for accepted in get('R2', 'MOVE_ACCEPTED'):
        tx = accepted['transaction_id']
        trial_jobs = get('R2', 'TEST_CONTENTION_JOB_RELEASED', tx)
        if not trial_jobs:
            continue
        job = trial_jobs[0]['job_id']
        waited = [x for x in get('R2', 'MOVE_WAIT_DRAIN', tx)
                  if job in x.get('active_transfer_ids', []) and
                  x.get('active', 0) > 0 and x.get('bytes_unacked', 0) > 0 and
                  x.get('queue_empty') is False]
        trial_ack = get('R2', 'TEST_CONTENTION_ACK', tx, job)
        image_ack = get('R2', 'IMAGE_ACK', job=job)
        quiescent = [x for x in get('R2', 'MOVE_LOCAL_QUIESCENT', tx)
                     if x.get('queue_empty') is True and
                     not x.get('active_transfer_ids') and
                     x.get('bytes_unacked') == 0]
        permit = get('R2', 'MOVE_PERMIT_ACK', tx)
        commit = get('R5', 'MOVE_COMMIT_RX', tx)
        detach = get('R5', 'MOVE_DETACH_REQUESTED', tx)
        verified = get('R5', 'MOVE_APP_VERIFY', tx)
        move_image = get('R5', 'MOVE_IMAGE_ACK', tx)
        rx = get('R5', 'IMAGE_RX_VERIFIED', job=job)
        delay = get('R5', 'TEST_IMAGE_ACK_DELAY', job=job)
        checks = {
            'old_group_image_verified': bool(rx and image_ack and trial_ack),
            'transfer_active_at_slot_check': bool(waited),
            'ack_before_quiescent_and_permit': bool(
                trial_ack and quiescent and permit and
                accepted['seq'] < trial_jobs[0]['seq'] < trial_ack[0]['seq'] <
                quiescent[0]['seq'] < permit[0]['seq']),
            'lease_live_at_quiescent': bool(quiescent and
                quiescent[0].get('reservation_expiry_utc_ms', 0) * 1_000_000 >
                quiescent[0]['utc_ns']),
            'client_detach_after_commit': bool(commit and detach and
                commit[0]['seq'] < detach[0]['seq']),
            'target_app_verified_then_demand_acked': bool(verified and move_image and
                verified[0]['seq'] < move_image[0]['seq']),
            'controlled_ack_delay_observed': bool(delay),
        }
        candidates.append({'transaction_id': tx, 'contention_job_id': job,
                           'checks': checks,
                           'wait_drain_events': len(waited),
                           'drain_wait_s': ((quiescent[0]['monotonic_ns'] -
                                             waited[0]['monotonic_ns']) / 1e9
                                            if waited and quiescent else None),
                           'old_group_image_bytes': trial_jobs[0].get('bytes')})
    passed = protocol['passed'] and any(all(c['checks'].values()) for c in candidates)
    if not protocol['passed']:
        issues.extend(protocol['issues'])
    if not candidates:
        issues.append('no_contention_trial_after_move_accept')
    elif not passed:
        issues.extend(k for c in candidates for k, v in c['checks'].items() if not v)
    return {'run_id': root.name, 'passed': passed,
            'issues': sorted(set(issues)), 'candidates': candidates,
            'protocol_passed': protocol['passed'],
            'protocol_summary': {k: protocol[k] for k in ('sd', 'images', 'moves')}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    p.add_argument('--out', required=True, type=Path)
    args = p.parse_args()
    result = audit(args.run)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['passed'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
