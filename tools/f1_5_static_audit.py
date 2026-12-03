#!/usr/bin/env python3
"""Audit stationary F1.5 evidence without claiming Nav2/mobility coverage."""
import argparse
from collections import Counter
import json
from pathlib import Path


def audit_robot(folder):
    issues = []
    manifest = json.loads((folder / 'manifest.json').read_text())
    for key in ('run_id', 'robot_id', 'config_sha256', 'code_sha256', 'feature_flags'):
        if not manifest.get(key):
            issues.append('manifest_missing_' + key)
    if manifest.get('robot_id') != folder.name:
        issues.append('manifest_robot_mismatch')
    rows = []
    for kind in ('events', 'metrics'):
        for file in sorted(folder.glob(kind + '*.jsonl')):
            for line in file.read_text().splitlines():
                rows.append(json.loads(line))
    rows.sort(key=lambda row: row.get('seq', -1))
    if not rows:
        issues.append('no_rows')
    previous_mono = 0
    for expected, row in enumerate(rows, 1):
        if row.get('seq') != expected:
            issues.append('sequence_gap_or_duplicate')
        if row.get('run_id') != manifest.get('run_id') or row.get('robot_id') != folder.name:
            issues.append('row_identity_mismatch')
        if type(row.get('utc_ns')) is not int or row['utc_ns'] <= 0:
            issues.append('invalid_utc_ns')
        mono = row.get('monotonic_ns')
        if type(mono) is not int or mono < previous_mono:
            issues.append('invalid_or_reversed_monotonic_ns')
        if type(mono) is int:
            previous_mono = mono
    released = {r['job_id']: r for r in rows if r.get('event') == 'JOB_RELEASED'
                and r.get('job_id')}
    for job in released.values():
        if not job.get('sha256') or not job.get('bytes') or not job.get('capture_utc_ns'):
            issues.append('incomplete_job_release')
    for ack in (r for r in rows if r.get('event') == 'IMAGE_ACK'):
        if ack.get('job_id') not in released:
            issues.append('ack_without_local_release')
    counts = Counter(row.get('event') for row in rows)
    return {'valid': not issues, 'issues': sorted(set(issues)), 'rows': len(rows),
            'events': dict(sorted(counts.items())), 'manifest_code_sha256': manifest.get('code_sha256')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', nargs='+', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = {}
    for run in args.runs:
        result[str(run)] = {folder.name: audit_robot(folder)
                            for folder in sorted(run.iterdir())
                            if folder.is_dir() and (folder / 'manifest.json').exists()}
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({run: {rid: {'valid': value['valid'], 'rows': value['rows'],
                                 'issues': value['issues']}
                            for rid, value in robots.items()}
                      for run, robots in result.items()}, indent=2))
    return 0 if all(value['valid'] for robots in result.values()
                    for value in robots.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
