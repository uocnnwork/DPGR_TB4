#!/usr/bin/env python3
"""Attended two-robot DPGR smoke with motion and synthetic main demands.

R1 is GO and R2 is Client. The same full-experiment radio, control, role,
coverage and mobility paths are used, without Pi5 or camera subscriptions.
"""
import argparse
import json
import os
from pathlib import Path
import time

import yaml

import f2_3_trial as base
import run_pi5_selective_live as live
from run_wfd_scenario import deploy_and_build
from f1_4_remote import password_prompt

ROOT = Path(__file__).resolve().parents[1]
NODES = ('R1', 'R2')
RESULTS = ROOT / 'runs' / 'pair_full_synthetic'


def robot_manifest():
    data = yaml.safe_load(live.robot_manifest(full_experiment=True, go_id='R1'))
    data['robots'] = [r for r in data['robots'] if r['robot_id'] in NODES]
    for robot in data['robots']:
        robot.pop('camera_topic', None)
        robot.pop('camera_type', None)
        robot.pop('camera_qos', None)
    return yaml.safe_dump(data, sort_keys=False)


def runtimes(duration_s):
    values = live.runtimes(duration_s, full_experiment=True)
    result = {}
    for rid in NODES:
        runtime = yaml.safe_load(values[rid])
        runtime['pair_smoke'] = True
        runtime['live']['enabled'] = False
        runtime['job'].update(payload_mode='synthetic',
                              synthetic_payload_bytes=65536,
                              mean_interval_s=25,
                              deadline_s=120,
                              trial_destination='R2' if rid == 'R1' else 'R1')
        runtime['coverage_policy']['max_group_robots'] = 2
        result[rid] = yaml.safe_dump(runtime, sort_keys=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--run-id', default='pair-full-' + time.strftime('%Y%m%d-%H%M%S'))
    parser.add_argument('--duration-s', type=int, default=180)
    parser.add_argument('--motion-audit', type=Path)
    args = parser.parse_args()
    if not 120 <= args.duration_s <= 600:
        parser.error('duration must be 120..600 seconds')
    manifest = yaml.safe_load(robot_manifest())
    runtime = {rid: yaml.safe_load(row) for rid, row in runtimes(args.duration_s).items()}
    if not args.run:
        print(json.dumps({'mode': 'check_only', 'robots': list(NODES),
                          'initial_group': {'GO': 'R1', 'Client': 'R2'},
                          'pi5': False, 'camera': False,
                          'payload_bytes': 65536, 'duration_s': args.duration_s,
                          'motion': True, 'move': True, 'relay': True,
                          'role_change': True,
                          'virtual_range_m': runtime['R1']['radio'][
                              'virtual_coverage']['range_m'],
                          'invitation_required': runtime['R2']['radio'][
                              'initial_join_invitation_required']}, indent=2))
        return
    live.NODES = NODES
    base.NODES = NODES
    live.check_motion_audit(args.motion_audit, require_full_speed=True)
    folder = RESULTS / args.run_id
    folder.mkdir(parents=True, exist_ok=False)
    password = password_prompt()
    os.environ['DPGR_SSH_PASSWORD'] = password
    try:
        deploy_and_build(password, NODES, folder)
        base.runtimes = lambda _duration, _mode: runtimes(args.duration_s)
        base.robots_text = robot_manifest
        args.out = folder
        args.mode = 'pair_full_synthetic'
        base.prepare(args)
        live.dispatch(args.run_id, args.duration_s, password,
                      startup_wait=runtime['R1']['startup_gate']['max_wait_s'],
                      delays_override={'R1': 10, 'R2': 25})
        (folder / 'dispatch.json').write_text(json.dumps({
            'run_id': args.run_id, 'robots': list(NODES),
            'duration_s': args.duration_s, 'pi5': False, 'camera': False,
            'motion_audit': str(args.motion_audit), 'manifest': manifest,
            'runtime': runtime}, indent=2) + '\n')
        print('R1/R2 workers dispatched; inspect robot logs after restore.', flush=True)
    finally:
        os.environ.pop('DPGR_SSH_PASSWORD', None)


if __name__ == '__main__':
    main()
