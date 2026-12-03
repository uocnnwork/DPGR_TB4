#!/usr/bin/env python3
"""Verify five-robot collection, common build/config, clocks and heartbeat gaps."""
import argparse
import json
from pathlib import Path
import statistics


def audit(root, clock_path):
    collection = json.loads((root / 'collection-audit.json').read_text())
    clocks = json.loads(clock_path.read_text())['robots']
    issues = []
    robots = {}
    manifests = []
    if not collection.get('complete'):
        issues.append('collection_hash_incomplete')
    for number in range(1, 6):
        rid = f'R{number}'
        folder = root / rid
        m = json.loads((folder / 'manifest.json').read_text())
        manifests.append(m)
        if m.get('run_id') != root.name or m.get('robot_id') != rid:
            issues.append(rid + '_manifest_identity')
        if not collection.get('robots', {}).get(rid, {}).get('verified'):
            issues.append(rid + '_remote_hash_unverified')
        rows = []
        for stream in folder.glob('*.jsonl'):
            rows.extend(json.loads(line) for line in stream.read_text().splitlines())
        rows.sort(key=lambda row: row['seq'])
        if [r['seq'] for r in rows] != list(range(1, len(rows) + 1)):
            issues.append(rid + '_sequence_gap')
        if any(r.get('run_id') != root.name or r.get('robot_id') != rid for r in rows):
            issues.append(rid + '_row_identity')
        heartbeats = [r for r in rows if r.get('event') == 'HEARTBEAT']
        gaps = [(b['monotonic_ns'] - a['monotonic_ns']) / 1e9
                for a, b in zip(heartbeats, heartbeats[1:])]
        max_gap = max(gaps, default=None)
        if len(heartbeats) < 3 or (max_gap is not None and max_gap > 10):
            issues.append(rid + '_heartbeat_gap')
        best = clocks[rid]['best']
        run_boot_offset = statistics.median(r['utc_ns'] - r['monotonic_ns'] for r in rows)
        probe_boot_offset = best['remote_utc_ns'] - best['remote_mono_ns']
        stepped_s = (probe_boot_offset - run_boot_offset) / 1e9
        if abs(stepped_s) > .1:
            issues.append(rid + '_clock_step_between_run_and_probe')
        robots[rid] = {
            'rows': len(rows), 'heartbeats': len(heartbeats),
            'heartbeat_max_gap_s': max_gap,
            'heartbeat_median_gap_s': statistics.median(gaps) if gaps else None,
            'clock_offset_from_collector_s': best['offset_ns'] / 1e9,
            'clock_offset_uncertainty_s': best['uncertainty_ns'] / 1e9,
            'clock_step_between_run_and_probe_s': stepped_s,
            'ntp': best['ntp'],
            'requires_system_clock_repair': best['ntp'] != 'NTPSynchronized=yes'
                                            or abs(best['offset_ns']) > 2e9,
        }
    if len({m['code_sha256'] for m in manifests}) != 1:
        issues.append('code_hashes_differ')
    if len({json.dumps(m['config_sha256'], sort_keys=True) for m in manifests}) != 1:
        issues.append('config_hashes_differ')
    return {'run_id': root.name, 'collection_valid': not issues,
            'issues': sorted(set(issues)),
            'common_code_sha256': manifests[0]['code_sha256'],
            'common_config_sha256': manifests[0]['config_sha256'],
            'robots': robots,
            'interpretation': 'Use per-robot monotonic time for gaps. Cross-robot UTC '
                              'requires subtracting measured offset; uncertainty includes '
                              'half SSH RTT. Unsynchronized system clocks must be repaired '
                              'before a live protocol run.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run', type=Path)
    p.add_argument('--clock', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    result = audit(a.run, a.clock)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'collection_valid': result['collection_valid'],
                      'issues': result['issues'], 'robots': result['robots']}, indent=2))
    return 0 if result['collection_valid'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
