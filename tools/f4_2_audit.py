#!/usr/bin/env python3
"""Cross-robot protocol auditor; never treats an SD handle as delivery proof."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path


ERROR_EVENTS = {
    'camera': ('CAMERA_', 'JOB_REJECTED'),
    'pose': ('MOBILITY_HOLD', 'POSE_'),
    'nav2': ('NAV2_', 'WAYPOINT_TIMEOUT'),
    'sd': ('SD_TIMEOUT', 'SD_REQUEST_REPLY_TIMEOUT', 'SD_RESPONSE_REPLY_TIMEOUT',
           'SD_SEND_FAILED', 'SD_FIND_ERROR', 'SD_RESPONSE_REJECTED'),
    'join': ('MOVE_DETACH_ERROR', 'MOVE_TARGET_FIND_ERROR', 'GROUP_NOT_READY',
             'WFD_INITIAL_JOIN_REPLY_TIMEOUT'),
    'app': ('IMAGE_RETRY', 'IMAGE_SEND_FAILED', 'JOB_EXPIRED',
            'STATUS_SEND_FAILED', 'WFD_RX_REJECTED'),
    'logging': ('LOG_FAILED', 'TELEMETRY_FAILURE'),
    'policy': ('MOVE_HOLD', 'MOVE_DENIED', 'JOB_DECISION'),
}


def read_run(root):
    collection = json.loads((root / 'collection-audit.json').read_text())
    issues = []
    if collection.get('run_id') != root.name or not collection.get('complete'):
        issues.append('collection_not_verified')
    data = {}
    for folder in sorted(root.glob('R[0-9]*')):
        if not folder.is_dir() or not (folder / 'manifest.json').exists():
            continue
        rid = folder.name
        manifest = json.loads((folder / 'manifest.json').read_text())
        if not collection.get('robots', {}).get(rid, {}).get('verified'):
            issues.append(f'{rid}:hash_not_verified')
        expected = collection.get('robots', {}).get(rid, {}).get('sha256') or \
                   collection.get('robots', {}).get(rid, {}).get('hashes')
        actual = {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in folder.rglob('*') if path.is_file()}
        if not isinstance(expected, dict) or expected != actual:
            issues.append(f'{rid}:collected_hash_changed')
        if (manifest.get('run_id'), manifest.get('robot_id')) != (root.name, rid):
            issues.append(f'{rid}:manifest_identity')
        rows = []
        for kind in ('events', 'metrics'):
            for file in sorted(folder.glob(kind + '*.jsonl')):
                rows.extend(json.loads(line) for line in file.read_text().splitlines())
        rows.sort(key=lambda row: row.get('seq', -1))
        if [row.get('seq') for row in rows] != list(range(1, len(rows) + 1)):
            issues.append(f'{rid}:seq_gap_or_duplicate')
        if any(row.get('robot_id') != rid or row.get('run_id') != root.name
               for row in rows):
            issues.append(f'{rid}:row_identity')
        if any(type(row.get('utc_ns')) is not int or
               type(row.get('monotonic_ns')) is not int for row in rows):
            issues.append(f'{rid}:missing_time')
        if any(b['monotonic_ns'] < a['monotonic_ns']
               for a, b in zip(rows, rows[1:])):
            issues.append(f'{rid}:monotonic_reversal')
        data[rid] = {'manifest': manifest, 'rows': rows}
    if not data:
        issues.append('no_robot_logs')
    if len({d['manifest'].get('code_sha256') for d in data.values()}) > 1:
        issues.append('code_hash_mismatch')
    return data, issues


def group_states(rows, rid, issues):
    """State at each event, based only on that robot's logged radio events."""
    current = None
    states = {}
    for row in rows:
        event = row['event']
        if event == 'WFD_GROUP_REMOVED':
            current = None
        elif event == 'GROUP_OBSERVED':
            proposed = (row.get('group_id'), row.get('role'), row.get('go_id'),
                        row.get('interface'))
            if current and current[0] != proposed[0]:
                issues.append(f'{rid}:overlapping_membership:{row["seq"]}')
            current = proposed
        states[row['seq']] = current
        if event in ('WFD_SOCKET_TX', 'WFD_SOCKET_RX'):
            interface = row.get('interface')
            if (not current or interface != current[3] or
                    interface in ('wlan0', 'eth0', 'tailscale0')):
                issues.append(f'{rid}:socket_without_wfd_membership:{row["seq"]}')
        if event in ('SD_REQUEST_SCHEDULED', 'SD_RX', 'SD_RESPONSE_SUBMITTED',
                     'SD_RESPONSE_MATCHED') and (not current or current[1] != 'GO'):
            issues.append(f'{rid}:sd_without_go_role:{row["seq"]}')
    return states


def index_events(data):
    return {rid: defaultdict(list, ((name, [r for r in item['rows']
                                      if r['event'] == name])
                                     for name in {r['event'] for r in item['rows']}))
            for rid, item in data.items()}


def check_sd(data, events, states, issues):
    counters = Counter()
    for rid, item in data.items():
        for row in events[rid]['SD_RX']:
            if row.get('outcome') != 'accepted':
                continue
            peer = row.get('peer')
            message_id = row.get('message_id')
            if peer not in data:
                issues.append(f'{rid}:sd_peer_log_missing:{message_id}')
                continue
            peer_rows = events[peer]
            if row.get('sd_event_type') == 'request':
                counterpart = peer_rows['SD_REQUEST_SCHEDULED']
                counters['accepted_requests'] += 1
            else:
                counterpart = peer_rows['SD_RESPONSE_SUBMITTED']
                counters['accepted_responses'] += 1
            if not any(r.get('message_id') == message_id and r.get('peer') == rid
                       for r in counterpart):
                issues.append(f'{rid}:sd_rx_without_peer_tx:{message_id}')
            else:
                counters['paired_rx'] += 1
            # Direct GO-to-GO SD: both ends must have an observed GO group.
            if not any(s and s[1] == 'GO' for s in states[peer].values()):
                issues.append(f'{rid}:sd_peer_not_go:{peer}')
        for row in events[rid]['SD_RESPONSE_MATCHED']:
            peer, message_id = row.get('peer'), row.get('message_id')
            if not any(r.get('message_id') == message_id and r.get('peer') == peer
                       for r in events[rid]['SD_REQUEST_SCHEDULED']):
                issues.append(f'{rid}:sd_match_without_request:{message_id}')
            if peer not in data or not any(
                    r.get('message_id') == message_id and
                    r.get('sd_event_type') == 'response' and
                    r.get('outcome') == 'accepted' for r in events[rid]['SD_RX']):
                issues.append(f'{rid}:sd_match_without_rx:{message_id}')
            if peer in data and not any(r.get('message_id') == message_id
                                        for r in events[peer]['SD_RESPONSE_SUBMITTED']):
                issues.append(f'{rid}:sd_match_without_peer_response:{message_id}')
            counters['response_matched'] += 1
    return dict(counters)


def check_images(data, events, states, issues):
    releases = {}
    for rid in data:
        for row in events[rid]['JOB_RELEASED']:
            job = row.get('job_id')
            if job in releases:
                issues.append(f'duplicate_job_id:{job}')
            releases[job] = (rid, row)
    verified = defaultdict(list)
    for rid in data:
        for row in events[rid]['IMAGE_RX_VERIFIED']:
            verified[row.get('job_id')].append((rid, row))
    counts = Counter(released=len(releases))
    delivered_jobs = set()
    for job, receipts in verified.items():
        if job not in releases:
            issues.append(f'image_rx_without_job_release:{job}')
            continue
        src, release = releases[job]
        for dst, rx in receipts:
            carrier = rx.get('source')
            origin = rx.get('origin_source', carrier)
            custody_tx = rx.get('custody_tx')
            custody_valid = True
            if origin == src and carrier != src and custody_tx:
                records = [r for r in events[carrier]['CUSTODY_VERIFIED']
                           if r.get('job_id') == job and
                           r.get('transaction_id') == custody_tx and
                           r.get('sha256') == release.get('sha256') and
                           r.get('bytes') == release.get('bytes')]
                if not records:
                    issues.append(f'relay_image_without_custody:{job}')
                    custody_valid = False
                source_txs = [tx for tx in events[carrier]['IMAGE_TX']
                              if tx.get('job_id') == job]
            else:
                source_txs = [tx for tx in events[src]['IMAGE_TX']
                              if tx.get('job_id') == job]
            source_groups = {states[carrier if custody_tx else src].get(
                tx['seq'], (None,))[0] for tx in source_txs}
            rx_group = states[dst].get(rx['seq'], (None,))[0]
            if (dst != release.get('destination') or origin != src or
                    rx.get('sha256') != release.get('sha256') or
                    rx.get('bytes') != release.get('bytes') or
                    not custody_valid or not rx_group or
                    rx_group not in source_groups):
                issues.append(f'image_rx_not_same_group_or_hash:{job}:{dst}')
            else:
                delivered_jobs.add(job)
    counts['delivered_at_destination'] = len(delivered_jobs)
    for rid in data:
        for relay in events[rid]['IMAGE_RELAY']:
            job = relay.get('job_id')
            if job not in releases:
                issues.append(f'image_relay_without_job:{job}')
                continue
            src, release = releases[job]
            group = states[rid].get(relay['seq'], (None,))[0]
            carrier = relay.get('source')
            source_groups = {states[carrier].get(tx['seq'], (None,))[0]
                             for tx in events.get(carrier, {}).get('IMAGE_TX', [])
                             if tx.get('job_id') == job} if carrier in states else set()
            if (not group or group not in source_groups or
                    relay.get('origin_source', carrier) != src or
                    relay.get('destination') != release.get('destination')):
                issues.append(f'image_relay_outside_group:{job}')
    for rid in data:
        for ack in events[rid]['IMAGE_ACK']:
            job = ack.get('job_id')
            counts['ack_claimed'] += 1
            relay_records = [r for r in events[rid]['CUSTODY_VERIFIED']
                             if r.get('job_id') == job]
            if relay_records:
                receipts = [(dst, rx) for dst, rx in verified[job]
                            if rx.get('source') == rid and
                            rx.get('origin_source') == releases.get(
                                job, ('', {}))[0] and
                            rx.get('custody_tx') == relay_records[0].get('transaction_id')]
                if not receipts or not any(tx.get('job_id') == job and
                                           tx['seq'] < ack['seq']
                                           for tx in events[rid]['IMAGE_TX']):
                    issues.append(f'{rid}:relay_ack_without_destination_receipt:{job}')
                else:
                    counts['relay_ack_proven'] += 1
                continue
            if job not in releases or releases[job][0] != rid:
                issues.append(f'{rid}:ack_without_local_job:{job}')
                continue
            release = releases[job][1]
            destination = release.get('destination')
            matches = [(dst, rx) for dst, rx in verified[job]
                       if dst == destination and rx.get('source') == rid and
                       rx.get('sha256') == release.get('sha256') and
                       rx.get('bytes') == release.get('bytes')]
            if not matches or ack.get('bytes') != release.get('bytes'):
                issues.append(f'{rid}:ack_without_matching_rx_hash:{job}')
                continue
            txs = [tx for tx in events[rid]['IMAGE_TX'] if tx.get('job_id') == job
                   and tx['seq'] < ack['seq']]
            if not txs:
                issues.append(f'{rid}:ack_without_tx:{job}')
                continue
            source_groups = {states[rid].get(tx['seq'], (None,))[0] for tx in txs}
            receiver_groups = {states[destination].get(rx['seq'], (None,))[0]
                               for _, rx in matches}
            ack_group = states[rid].get(ack['seq'], (None,))[0]
            if (not source_groups.intersection(receiver_groups) or
                    ack_group not in receiver_groups or None in source_groups):
                issues.append(f'{rid}:inter_group_image:{job}')
                continue
            counts['ack_proven'] += 1
    for job, (rid, release) in releases.items():
        source_expired = any(e.get('job_id') == job
                             for e in events[rid]['JOB_EXPIRED'])
        if job in delivered_jobs:
            if source_expired:
                counts['source_expired_after_delivery'] += 1
        elif source_expired:
            counts['expired'] += 1
        elif not any(
                e.get('job_id') == job for e in events[rid]['IMAGE_ACK']):
            counts['pending_or_censored'] += 1
    return dict(counts)


def check_moves(data, events, states, issues):
    requests = [(rid, row) for rid in data for row in events[rid]['MOVE_REQUEST']]
    transactions = {}
    for old_go, request in requests:
        tx = request.get('transaction_id')
        transactions.setdefault(tx, (old_go, request))
    counts = Counter(requests=len(transactions))
    for tx, (old_go, request) in transactions.items():
        client, target, job = (request.get('client'), request.get('target_go'),
                               request.get('job_id'))
        if client not in data or target not in data:
            issues.append(f'move_missing_robot_log:{tx}')
            continue
        def rows(rid, event):
            return [r for r in events[rid][event] if r.get('transaction_id') == tx]
        denied = rows(target, 'MOVE_DENIED')
        detach = rows(client, 'MOVE_DETACH_REQUESTED')
        if denied and detach:
            issues.append(f'move_denied_but_detached:{tx}')
        if denied:
            counts['denied'] += 1
        if not detach:
            if denied or rows(old_go, 'MOVE_HOLD'):
                counts['hold_without_detach'] += 1
            continue
        counts['detached'] += 1
        permit = rows(client, 'MOVE_PERMIT_RX')
        commit = rows(client, 'MOVE_COMMIT_RX')
        quiescent = rows(old_go, 'MOVE_LOCAL_QUIESCENT')
        ack = rows(old_go, 'MOVE_PERMIT_ACK')
        accepted = rows(old_go, 'MOVE_ACCEPTED')
        reserved = rows(target, 'MOVE_RESERVED')
        if not (reserved and accepted and quiescent and ack and permit and commit):
            issues.append(f'move_detach_without_full_authorization:{tx}')
            continue
        if not any(q.get('active') == 0 and q.get('bytes_unacked') == 0 and
                   accepted[0]['seq'] < q['seq'] < ack[0]['seq']
                   for q in quiescent):
            issues.append(f'move_detach_without_idle_guard:{tx}')
        if not (permit[0]['seq'] < commit[0]['seq'] < detach[0]['seq']):
            issues.append(f'move_detach_before_permit_commit:{tx}')
        if request.get('case') == 4:
            source = request.get('source')
            custody = rows(client, 'CUSTODY_VERIFIED')
            go_custody = rows(old_go, 'CUSTODY_GO_VERIFIED')
            if (not custody or not go_custody or
                    not any(r.get('job_id') == job and
                            r.get('sha256') == go_custody[0].get('sha256') and
                            r['seq'] < detach[0]['seq'] for r in custody) or
                    go_custody[0]['seq'] >= quiescent[0]['seq'] or
                    source not in data):
                issues.append(f'relay_detach_without_verified_custody:{tx}')
        rollback_start = rows(client, 'MOVE_ROLLBACK_STARTED')
        rollback_done = rows(client, 'MOVE_ROLLBACK_COMPLETE')
        if rollback_start:
            counts['rollback_started'] += 1
            if not rollback_done or rollback_done[0]['seq'] <= rollback_start[0]['seq']:
                issues.append(f'move_rollback_unconfirmed:{tx}')
            elif (rollback_done[0]['monotonic_ns'] - rollback_start[0]['monotonic_ns']) > 120e9:
                issues.append(f'move_rollback_over_120s:{tx}')
            else:
                counts['rollback_complete'] += 1
            continue
        app = rows(client, 'MOVE_APP_VERIFY')
        joined = [r for r in events[client]['GROUP_OBSERVED']
                  if r.get('go_id') == target and r['seq'] > detach[0]['seq']]
        if not app or not joined or app[0]['seq'] <= joined[0]['seq']:
            issues.append(f'move_without_target_app_verify:{tx}')
            continue
        target_app = rows(target, 'MOVE_TARGET_APP_VERIFY')
        if not target_app:
            issues.append(f'move_without_target_go_verify:{tx}')
        image_ack = rows(client, 'MOVE_IMAGE_ACK')
        if request.get('case') == 4:
            relay_ack = rows(client, 'RELAY_DEST_ACK')
            if relay_ack:
                first_tx = next((r for r in events[client]['IMAGE_TX']
                                 if r.get('job_id') == job), None)
                if (not first_tx or not app[0]['seq'] < first_tx['seq'] <
                        relay_ack[0]['seq']):
                    issues.append(f'relay_image_before_target_verify:{tx}')
                else:
                    counts['relay_delivery_proven'] += 1
            else:
                counts['relay_joined_without_delivery'] += 1
            continue
        if image_ack:
            first_ack = next((r for r in events[client]['IMAGE_ACK']
                              if r.get('job_id') == job), None)
            first_tx = next((r for r in events[client]['IMAGE_TX']
                             if r.get('job_id') == job), None)
            if (not first_ack or not first_tx or
                    not app[0]['seq'] < first_tx['seq'] < first_ack['seq'] < image_ack[0]['seq']):
                issues.append(f'move_image_before_verify_or_false_ack:{tx}')
            else:
                counts['move_image_proven'] += 1
        else:
            counts['joined_and_verified_no_image_ack'] += 1
    return dict(counts)


def classify(data):
    output = {}
    for category, names in ERROR_EVENTS.items():
        found = Counter()
        for item in data.values():
            for row in item['rows']:
                event = row.get('event', '')
                if any(event == name or (name.endswith('_') and event.startswith(name))
                       for name in names):
                    if category == 'policy' and event == 'JOB_DECISION' and row.get('action') != 'HOLD':
                        continue
                    found[event] += 1
        output[category] = dict(found)
    return output


def audit(root, require_five=False):
    root = Path(root)
    data, issues = read_run(root)
    if require_five and set(data) != {f'R{i}' for i in range(1, 6)}:
        issues.append('five_robot_logs_required')
    events = index_events(data)
    states = {rid: group_states(item['rows'], rid, issues)
              for rid, item in data.items()}
    sd = check_sd(data, events, states, issues)
    images = check_images(data, events, states, issues)
    moves = check_moves(data, events, states, issues)
    categories = classify(data)
    logging_issues = [item for item in issues if any(
        token in item for token in ('hash', 'seq', 'identity', 'missing_time', 'monotonic'))]
    if logging_issues:
        categories['logging']['audit_integrity_failure'] = len(logging_issues)
    return {'run_id': root.name, 'robots': sorted(data), 'passed': not issues,
            'issues': sorted(set(issues)), 'sd': sd, 'images': images,
            'moves': moves, 'error_categories': categories,
            'coverage': {'sd': 'observed' if sd.get('accepted_requests') else 'not_exercised',
                         'images': 'observed' if images.get('released') else 'not_exercised',
                         'move': 'observed' if moves.get('requests') else 'not_exercised',
                         'rollback': 'observed' if moves.get('rollback_started')
                                     else 'not_exercised'},
            'limits': ['STATUS has no message_id; exact STATUS TX/RX pairing is unavailable',
                       'Protocol checks require original logs from every participating robot',
                       'Cross-robot ordering relies on IDs and local sequence, not raw UTC']}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--require-five', action='store_true')
    a = p.parse_args()
    result = audit(a.run, a.require_five)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({k: result[k] for k in ('run_id', 'passed', 'issues',
                                            'coverage', 'sd', 'images', 'moves')}, indent=2))
    return 0 if result['passed'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
