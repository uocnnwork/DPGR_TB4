#!/usr/bin/env python3
"""Audit real F2 GO/GO SD and GO/Client load evidence from collected agent logs.

This tool never drives a radio. A supplicant request handle alone cannot pass.
"""
import argparse
import json
from pathlib import Path
import statistics


def read_events(root, run_id, robot_id):
    folder = Path(root) / run_id / robot_id
    manifest = json.loads((folder / 'manifest.json').read_text())
    if manifest.get('run_id') != run_id or manifest.get('robot_id') != robot_id:
        raise ValueError(f'{robot_id}: manifest identity mismatch')
    files = [folder / 'events.jsonl'] + sorted(folder.glob('events.[0-9][0-9][0-9][0-9].jsonl'))
    rows = []
    for file in files:
        with file.open() as stream:
            for line in stream:
                row = json.loads(line)
                if row.get('run_id') != run_id or row.get('robot_id') != robot_id:
                    raise ValueError(f'{robot_id}: event identity mismatch')
                rows.append(row)
    if not rows or any(b['seq'] <= a['seq'] for a, b in zip(rows, rows[1:])):
        raise ValueError(f'{robot_id}: missing or unordered events')
    return manifest, rows


def sd_direction(source_id, target_id, source, target):
    scheduled = [e for e in source if e['event'] == 'SD_REQUEST_SCHEDULED'
                 and e.get('peer') == target_id and e.get('kind') == 'GO_HELLO']
    received = {e.get('message_id'): e for e in target
                if e['event'] == 'SD_RX' and e.get('peer') == source_id
                and e.get('kind') == 'GO_HELLO' and e.get('outcome') == 'accepted'
                and e.get('sd_event_type') == 'request'}
    matched = {e.get('message_id'): e for e in source
               if e['event'] == 'SD_RESPONSE_MATCHED' and e.get('peer') == target_id}
    submitted = {e.get('message_id') for e in target
                 if e['event'] == 'SD_RESPONSE_SUBMITTED' and e.get('peer') == source_id}
    response_received = {e.get('message_id') for e in source
                         if e['event'] == 'SD_RX' and e.get('peer') == target_id
                         and e.get('kind') == 'GO_HELLO'
                         and e.get('outcome') == 'accepted'
                         and e.get('sd_event_type') in ('response', 'mirror')}
    timeouts = {e.get('message_id') for e in source
                if e['event'] == 'SD_TIMEOUT' and e.get('peer') == target_id}
    valid = [e for e in scheduled if e.get('message_id') in received
             and e.get('message_id') in matched
             and e.get('message_id') in submitted
             and e.get('message_id') in response_received]
    failed = [e for e in scheduled if e.get('message_id') in timeouts
              and e.get('message_id') not in matched]
    censored = len(scheduled) - len(valid) - len(failed)
    completed = len(valid) + len(failed)
    rtt = [matched[e['message_id']]['rtt_ms'] for e in valid]
    mirrored = sum(matched[e['message_id']].get('carrier') == 'sd_mirror_request'
                   for e in valid)
    return {'source': source_id, 'target': target_id,
            'scheduled': len(scheduled), 'peer_request_received': sum(
                e.get('message_id') in received for e in scheduled),
            'response_received_and_matched': len(valid),
            'matched_via_mirror': mirrored,
            'timeout': len(failed),
            'censored_at_run_end': censored,
            'loss_fraction': len(failed) / completed if completed else None,
            'loss_denominator_completed_attempts': completed,
            'rtt_ms_median': statistics.median(rtt) if rtt else None,
            'rtt_ms_max': max(rtt) if rtt else None}


def audit(root, run_id, go_a, go_b, client=None):
    ids = [go_a, go_b] + ([client] if client else [])
    data = {rid: read_events(root, run_id, rid) for rid in ids}
    issues = []
    code_values = [data[rid][0].get('code_sha256') for rid in ids]
    if any(not value for value in code_values) or len(set(code_values)) != 1:
        issues.append('code_sha256: missing or differs between nodes')
    for field in ('robots', 'arena', 'runtime'):
        # A camera-producing client has job.enabled=true while both GO
        # runtimes are identical. Check common topology and the GO pair.
        compare_ids = (go_a, go_b) if client and field == 'runtime' else ids
        values = [data[rid][0].get('config_sha256', {}).get(field)
                  for rid in compare_ids]
        if any(not value for value in values) or len(set(values)) != 1:
            issues.append(f'config_sha256.{field}: missing or differs between nodes')
    if client and not data[client][0].get('config_sha256', {}).get('runtime'):
        issues.append('client config_sha256.runtime missing')
    for rid in (go_a, go_b):
        rows = data[rid][1]
        if not any(e['event'] == 'GROUP_OBSERVED' and e.get('role') == 'GO'
                   for e in rows):
            issues.append(f'{rid}: no observed GO group')
    directions = [sd_direction(go_a, go_b, data[go_a][1], data[go_b][1]),
                  sd_direction(go_b, go_a, data[go_b][1], data[go_a][1])]
    for item in directions:
        if item['scheduled'] == 0 or item['response_received_and_matched'] == 0:
            issues.append(f"{item['source']}->{item['target']}: no end-to-end SD exchange")
    result = {'run_id': run_id, 'go_a': go_a, 'go_b': go_b,
              'sd_directions': directions, 'client': client,
              'f2_1_evidence_complete': not issues, 'issues': issues}
    if client:
        cr = data[client][1]
        ar = data[go_a][1]
        statuses = [e for e in ar if e['event'] == 'STATUS_RX'
                    and e.get('source') == client]
        image_acks = [e for e in cr if e['event'] == 'IMAGE_ACK']
        image_tx = {e.get('job_id'): e for e in cr if e['event'] == 'IMAGE_TX'}
        goodputs = []
        for ack in image_acks:
            tx = image_tx.get(ack.get('job_id'))
            if tx and isinstance(tx.get('monotonic_ns'), int) and isinstance(
                    ack.get('monotonic_ns'), int) and isinstance(tx.get('bytes'), int):
                seconds = (ack['monotonic_ns'] - tx['monotonic_ns']) / 1e9
                if seconds > 0:
                    goodputs.append(tx['bytes'] * 8 / seconds / 1000)
        image_rx = [e for e in ar if e['event'] == 'IMAGE_RX_VERIFIED'
                    and e.get('source') == client]
        image_starts = [e for e in ar if e['event'] == 'WFD_SOCKET_RX'
                        and e.get('message_type') == 'IMAGE'
                        and isinstance(e.get('monotonic_ns'), int)]
        sd_activity = [e for e in ar if e['event'] in
                       ('SD_RX', 'SD_RESPONSE_MATCHED')
                       and isinstance(e.get('monotonic_ns'), int)]
        overlap = 0
        for start in image_starts:
            end = next((e for e in image_rx if e.get('seq', 0) > start.get('seq', 0)
                        and isinstance(e.get('monotonic_ns'), int)), None)
            if end and any(start['monotonic_ns'] <= sd['monotonic_ns'] <= end['monotonic_ns']
                           for sd in sd_activity):
                overlap += 1
        group_interfaces = {e.get('interface') for e in cr + ar
                            if e['event'] == 'GROUP_OBSERVED'}
        sockets = [e for e in cr + ar if e['event'] in ('WFD_SOCKET_TX', 'WFD_SOCKET_RX')]
        socket_provenance_ok = bool(sockets) and all(
            e.get('interface') in group_interfaces and
            e.get('interface') not in ('wlan0', 'tailscale0', 'eth0')
            for e in sockets)
        if not statuses:
            issues.append('client STATUS not received by GO A')
        if not image_acks or not image_rx:
            issues.append('client image lacks GO RX/hash and APP_ACK')
        if not overlap:
            issues.append('no GO SD event overlaps a client image receive interval')
        if not socket_provenance_ok:
            issues.append('WFD socket/interface provenance incomplete')
        result['load'] = {'status_rx': len(statuses),
                          'image_ack': len(image_acks),
                          'image_rx_verified_at_go': len(image_rx),
                          'image_sd_overlap_intervals': overlap,
                          'image_goodput_kbps_median': (statistics.median(goodputs)
                                                        if goodputs else None),
                          'wfd_socket_events': len(sockets),
                          'wfd_socket_provenance_ok': socket_provenance_ok}
        result['f2_2_evidence_complete'] = not issues
    result['issues'] = issues
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--logs-root', required=True)
    p.add_argument('--run-id', required=True)
    p.add_argument('--go-a', required=True)
    p.add_argument('--go-b', required=True)
    p.add_argument('--client')
    p.add_argument('--output', required=True)
    args = p.parse_args()
    report = audit(args.logs_root, args.run_id, args.go_a, args.go_b, args.client)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        p.error('output exists; preserve prior evidence')
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(output)
    return 0 if not report['issues'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
