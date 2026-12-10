#!/usr/bin/env python3
"""Bounded, stationary R1/R2/R4/R5 two-group main-agent smoke."""
import argparse
import json
import os
from pathlib import Path
import time

import yaml

import f2_3_trial as base
import run_pi5_selective_live as live
from f1_4_remote import password_prompt
from run_wfd_scenario import deploy_and_build


ROOT = Path(__file__).resolve().parents[1]
NODES = ('R1', 'R2', 'R4', 'R5')
PARTNER = {'R1': 'R4', 'R4': 'R1', 'R2': 'R5', 'R5': 'R2'}


def robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for robot in data['robots']:
        rid = robot['robot_id']
        if rid == 'R3':
            # Settings requires the production five-ID manifest. R3 is not
            # launched in this smoke, so the gate below checks only local WFD.
            continue
        if rid in ('R1', 'R2'):
            robot['initial_role'] = 'GO'
            robot.pop('initial_go_id', None)
        else:
            robot['initial_role'] = 'CLIENT'
            robot['initial_go_id'] = 'R1' if rid == 'R4' else 'R2'
    return yaml.safe_dump(data, sort_keys=False)


def runtimes(duration_s):
    template = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    template['run_duration_s'] = duration_s
    template['startup_gate'] = {'enabled': True, 'mode': 'local_wfd',
                                'stable_s': 1, 'max_wait_s': 180}
    template['transport']['enabled'] = True
    template['radio'].update(enabled=True, auto_form_initial_group=True,
                             mode='private', p2p_device='p2p-dev-wlan0',
                             frequency_mhz=5200, discovery_mode='channel_hint',
                             tx_power_dbm=None, go_sd_holdoff_s=120,
                             sd_find_period_s=20,
                             initial_join_invitation_required=False,
                             cross_run_profile_enabled=False)
    template['features'].update(mobility=False, move=False, relay=False,
                                role_change=False)
    template['safety'].update(motion_verified=False,
                              restore_audit_path='~/DPGR_TB4/state/f2-3-restore-audit.json')
    template['live']['enabled'] = False
    template['job'].update(enabled=True, payload_mode='synthetic',
                           synthetic_payload_bytes=16384,
                           mean_interval_s=20, deadline_s=90)
    configs = {}
    for rid in NODES:
        runtime = yaml.safe_load(yaml.safe_dump(template))
        runtime['job']['trial_destination'] = PARTNER[rid]
        configs[rid] = yaml.safe_dump(runtime, sort_keys=False)
    return configs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--duration-s', type=int, default=180)
    parser.add_argument('--run-id', default='four-smoke-' + time.strftime('%Y%m%d-%H%M%S'))
    args = parser.parse_args()
    if not 120 <= args.duration_s <= 600:
        parser.error('duration must be 120..600 seconds')
    if not args.run:
        print(json.dumps({'robots': NODES, 'groups': {'R1': ['R1', 'R4'],
                          'R2': ['R2', 'R5']}, 'duration_s': args.duration_s,
                          'payload_bytes': 16384, 'camera': False,
                          'mobility': False, 'restore': 'automatic'}, indent=2))
        return
    folder = ROOT / 'runs' / 'reimage_smoke' / args.run_id
    folder.mkdir(parents=True, exist_ok=False)
    password = password_prompt()
    base.NODES = NODES
    base.robots_text = robots_text
    config = runtimes(args.duration_s)
    base.runtimes = lambda _duration, _mode: config
    live.NODES = NODES
    args.out = folder
    args.mode = 'four_stationary_synthetic'
    os.environ['DPGR_SSH_PASSWORD'] = password
    try:
        deploy_and_build(password, NODES, folder)
        base.prepare(args)
        (folder / 'config.json').write_text(json.dumps({
            'run_id': args.run_id, 'robots': NODES,
            'manifest': yaml.safe_load(robots_text()),
            'runtimes': {rid: yaml.safe_load(row) for rid, row in config.items()},
        }, indent=2) + '\n')
        live.dispatch(args.run_id, args.duration_s, password,
                      startup_wait=180,
                      delays_override={'R1': 10, 'R2': 12, 'R4': 35, 'R5': 37})
        print('DISPATCHED', args.run_id, folder, flush=True)
    finally:
        os.environ.pop('DPGR_SSH_PASSWORD', None)


if __name__ == '__main__':
    main()
