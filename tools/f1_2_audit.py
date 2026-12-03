#!/usr/bin/env python3
"""Audit F1.2 state/wire evidence from immutable three-robot logs."""
import argparse
import hashlib
import json
from pathlib import Path

from f2_audit import audit as sd_audit, read_events


def collected_hashes_match(run_dir, robot_id, expected):
    folder = Path(run_dir) / robot_id
    actual = {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in folder.rglob('*') if path.is_file()}
    return bool(expected) and actual == expected


def audit(logs_root, run_id, go_a='R2', go_b='R1', client='R5'):
    root = Path(logs_root) / run_id
    collection = json.loads((root / 'collection-audit.json').read_text())
    rows = {rid: read_events(logs_root, run_id, rid)[1]
            for rid in (go_a, go_b, client)}
    issues = []
    if collection.get('complete') is not True or any(
            collection.get('robots', {}).get(rid, {}).get('verified') is not True
            for rid in rows):
        issues.append('original logs or restore not verified on all three robots')
    for rid in rows:
        expected = collection.get('robots', {}).get(rid, {}).get('hashes')
        if not collected_hashes_match(root, rid, expected):
            issues.append(f'{rid}: collected log bytes differ from verified hash')
    sd = sd_audit(logs_root, run_id, go_a, go_b, client)
    if not sd['f2_1_evidence_complete']:
        issues.append('no matched GO-to-GO SD exchange in both directions')
    if not any(e['event'] == 'GROUP_OBSERVED' and e.get('role') == 'CLIENT'
               and e.get('go_id') == go_a for e in rows[client]):
        issues.append('client group association not observed')
    statuses = [e for e in rows[go_a] if e['event'] == 'STATUS_RX'
                and e.get('source') == client]
    demands = [e for e in rows[go_a] if e['event'] == 'CLIENT_DEMAND_RX'
               and e.get('source') == client]
    if not statuses or not any(e.get('job_count', 0) > 0 for e in statuses):
        issues.append('no real nonempty client STATUS at GO A')
    if (len(statuses) != len(demands) or
            any(a.get('digest') != b.get('digest') or
                a.get('job_count') != b.get('job_count') or
                b['seq'] <= a['seq'] or b['seq'] - a['seq'] > 2
                for a, b in zip(statuses, demands))):
        issues.append('STATUS digest/count does not match GO demand callback')
    learned = {}
    for rid, peer in ((go_a, go_b), (go_b, go_a)):
        events = rows[rid]
        accepted = [e for e in events if e['event'] == 'SD_RX' and
                    e.get('peer') == peer and e.get('outcome') == 'accepted']
        from_peer = [e for e in events if e['event'] == 'ROSTER_LEARNED_FROM_SD'
                     and e.get('source') == peer]
        learned[rid] = len(from_peer)
        if not from_peer:
            issues.append(f'{rid}: no roster learned from {peer}')
        for item in from_peer:
            if not any(0 < item['seq'] - rx['seq'] <= 3 for rx in accepted):
                issues.append(f'{rid}: roster update without preceding accepted SD RX')
                break
        if rid == go_b and not any(client in e.get('members', []) for e in from_peer):
            issues.append(f'{go_b}: remote roster never included {client}')
    socket_status = [e for rid in (client, go_a) for e in rows[rid]
                     if e['event'] in ('WFD_SOCKET_TX', 'WFD_SOCKET_RX') and
                     e.get('message_type') == 'STATUS']
    if not socket_status or any(not str(e.get('interface', '')).startswith('p2p-')
                                for e in socket_status):
        issues.append('STATUS socket did not use observed WFD group interface')
    assessments = [e for e in rows[go_a] if e['event'] == 'GO_DEMAND_ASSESSMENT'
                   and e.get('source') == client]
    if not assessments or any(e.get('detach_permitted') is not False
                              for e in assessments):
        issues.append('GO demand assessment missing or implicitly permits detach')
    if any(e['event'] in ('PERMIT', 'DETACH', 'MOVE_DETACH')
           for events in rows.values() for e in events):
        issues.append('unexpected detach/permit in state-wire-only trial')
    return {'run_id': run_id, 'passed': not issues, 'issues': issues,
            'status_rx': len(statuses),
            'nonempty_status_rx': sum(e.get('job_count', 0) > 0 for e in statuses),
            'go_demand_assessments': len(assessments),
            'roster_learned_from_real_sd': learned,
            'sd_directions': sd['sd_directions'],
            'wfd_status_socket_events': len(socket_status),
            'collected_and_restored': collection.get('complete') is True}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--logs-root', required=True, type=Path)
    p.add_argument('--run-id', required=True)
    p.add_argument('--output', required=True, type=Path)
    a = p.parse_args()
    report = audit(a.logs_root, a.run_id)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    if a.output.exists():
        p.error('output exists; original audit evidence must not be overwritten')
    a.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report['passed'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
