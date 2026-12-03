#!/usr/bin/env python3
"""Audit a three-Pi software pilot copied under evidence/<run_id>/P1..P3.

The remote sha256 files must be obtained independently from each Pi before
running this tool. A PASS here never means ROS, camera, or WFD was exercised.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dpgr_tb4.ops import audit


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(evidence_root, run_id):
    evidence_root = Path(evidence_root).resolve()
    folder = evidence_root / run_id
    result = {'run_id': run_id, 'complete': True, 'robots': {}}
    source_hashes = set()
    config_hashes = set()
    for rid in ('P1', 'P2', 'P3'):
        remote_file = folder / f'{rid}-remote-sha256.txt'
        expected = {}
        if remote_file.exists():
            for line in remote_file.read_text().splitlines():
                digest, name = line.split(maxsplit=1)
                if name not in ('manifest.json', 'events.jsonl', 'metrics.jsonl'):
                    raise ValueError(f'unexpected file in remote hash list: {name}')
                expected[name] = digest
        local = folder / rid
        actual = {p.name: sha256(p) for p in local.iterdir() if p.is_file()} if local.is_dir() else {}
        manifest = json.loads((local / 'manifest.json').read_text()) if (local / 'manifest.json').exists() else {}
        source_hashes.add(manifest.get('source_sha256'))
        config_hashes.add(manifest.get('config_sha256'))
        scope_ok = (manifest.get('scope') == 'pi_f1_loopback_software_only' and
                    manifest.get('wfd_tested') is False and
                    manifest.get('ros_tested') is False and
                    manifest.get('camera_tested') is False)
        events = [json.loads(line) for line in (local / 'events.jsonl').read_text().splitlines()] \
            if (local / 'events.jsonl').exists() else []
        names = {row.get('event') for row in events}
        verified = (len(expected) == 3 and expected == actual and scope_ok and
                    {'IMAGE_SPOOLED', 'IMAGE_TX', 'IMAGE_ACK', 'PI_SMOKE_PASS'} <= names)
        result['robots'][rid] = {
            'verified': verified, 'files': len(actual),
            'sha256': expected if verified else {},
            'reason': '' if verified else 'hash_or_scope_mismatch'}
        result['complete'] &= verified
    if len(source_hashes) != 1 or None in source_hashes or len(config_hashes) != 1 or None in config_hashes:
        result['complete'] = False
        result['version_consistent'] = False
    else:
        result['version_consistent'] = True
        result['source_sha256'] = next(iter(source_hashes))
        result['config_sha256'] = next(iter(config_hashes))
    (folder / 'collection-audit.json').write_text(json.dumps(result, indent=2) + '\n')
    settings = type('PiSettings', (), {'run_id': run_id,
        'robots': tuple({'robot_id': rid} for rid in ('P1', 'P2', 'P3'))})()
    parsed = audit(settings, evidence_root)
    summary = {'collection_complete': result['complete'],
               'event_audit_complete': parsed['complete'],
               'version_consistent': result['version_consistent'],
               'source_sha256': result.get('source_sha256'),
               'config_sha256': result.get('config_sha256'),
               'scope': 'pi_f1_loopback_software_only', 'run_id': run_id}
    (folder / 'pi-pilot-summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence-root', default=str(ROOT / 'evidence'))
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    answer = run(args.evidence_root, args.run_id)
    print(json.dumps(answer, indent=2))
    sys.exit(0 if answer['collection_complete'] and answer['event_audit_complete'] else 2)
