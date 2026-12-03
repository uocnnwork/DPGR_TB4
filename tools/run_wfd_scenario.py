#!/usr/bin/env python3
"""One-command, stationary TurtleBot 4 WFD scenarios with bounded restoration."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

import yaml

import f2_3_trial as base
import gate2_relay_trial as relay
from f1_4_remote import remote, python_remote, sudo_remote
from f2_1_trial import _rsync_pull
from f2_audit import read_events


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'runs' / 'wfd_scenarios'
SOURCE = 'R3'
NODES = {1: ('R2', 'R1', 'R3'),
         2: ('R2', 'R1', 'R3'),
         3: ('R2', 'R1', 'R3', 'R4')}
DURATION = {1: 240, 2: 330, 3: 390}
DELAYS = {1: {'R2': 10, 'R3': 35, 'R1': 65},
          2: {'R2': 10, 'R1': 12, 'R3': 35},
          3: {'R2': 10, 'R1': 12, 'R3': 35, 'R4': 85}}
base.ROBOTS['R4'] = {'ip': '10.11.57.174', 'serial': '100000006fcd8c34'}


def select_source(source):
    global SOURCE, NODES, DELAYS
    if source not in ('R3', 'R5'):
        raise ValueError('camera source must be R3 or R5')
    SOURCE = source
    NODES = {1: ('R2', 'R1', source), 2: ('R2', 'R1', source),
             3: ('R2', 'R1', source, 'R4')}
    DELAYS = {1: {'R2': 10, source: 35, 'R1': 65},
              2: {'R2': 10, 'R1': 12, source: 35},
              3: {'R2': 10, 'R1': 12, source: 35, 'R4': 85}}


def runtime_texts(scenario, duration):
    raw = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    raw['run_duration_s'] = duration
    raw['transport']['enabled'] = True
    raw['radio'].update(enabled=True, auto_form_initial_group=True,
                        mode='private', p2p_device='p2p-dev-wlan0',
                        frequency_mhz=5200, discovery_mode='channel_hint',
                        go_sd_holdoff_s=90 if scenario == 1 else 60,
                        sd_find_period_s=15, sd_timeout_s=40,
                        sd_initiator_id=None)
    raw['features'].update(mobility=False, move=scenario != 1,
                           role_change=False, relay=False)
    raw['safety'].update(restore_audit_path='~/DPGR_TB4/state/f2-3-restore-audit.json',
                         motion_verified=False)
    raw['job']['enabled'] = False
    result = {}
    for rid in NODES[scenario]:
        cfg = yaml.safe_load(yaml.safe_dump(raw))
        if rid == SOURCE:
            cfg['job'].update(enabled=True, deadline_s=180 if scenario == 1 else 280)
            if scenario == 1:
                cfg['job'].update(single_shot=False, mean_interval_s=12,
                                  trial_destinations=['R1', 'R1', 'R1'],
                                  trial_initial_delay_s=12,
                                  trial_inter_job_gap_s=4)
                cfg['trial'] = {'stop_after_n_source_images': 3,
                                'spin_between_source_images': {
                                    'angular_speed': 0.12,
                                    'duration_s': 3.0,
                                    'min_clearance_m': 0.8}}
            else:
                cfg['job'].update(mean_interval_s=10,
                                  trial_destinations=['R2', 'R1'],
                                  trial_initial_delay_s=12,
                                  trial_inter_job_gap_s=6)
                cfg['trial'] = {'mode': 'two_frames_two_go',
                                'stop_after_n_source_images': 2}
        elif rid == 'R1' and scenario != 1:
            cfg['trial'] = {'stop_after_first_image': True}
        result[rid] = yaml.safe_dump(cfg, sort_keys=False)
    return result


def robots_text(scenario):
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for row in data['robots']:
        rid = row['robot_id']
        if rid == 'R2' or (rid == 'R1' and scenario == 2):
            row['initial_role'] = 'GO'
            row.pop('initial_go_id', None)
        else:
            row['initial_role'] = 'CLIENT'
            row['initial_go_id'] = 'R2'
    return yaml.safe_dump(data, sort_keys=False)


def relay_robots_text():
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for row in data['robots']:
        if row['robot_id'] in ('R1', 'R2'):
            row['initial_role'] = 'GO'
            row.pop('initial_go_id', None)
        else:
            row['initial_role'] = 'CLIENT'
            row['initial_go_id'] = 'R2'
    return yaml.safe_dump(data, sort_keys=False)


def assert_camera(password, folder):
    ip = base.ROBOTS[SOURCE]['ip']
    namespace = f'/robot{SOURCE[1:]}'
    command = ('bash -lc '\
               "'source /etc/turtlebot4/setup.bash; "
               'export ROS_LOG_DIR=$HOME/DPGR_TB4/logs/f0 '
               'ROS2CLI_DISABLE_DAEMON=1 ROS_SUPER_CLIENT=True; '
               f'timeout 20 ros2 service call {namespace}/oakd/start_camera '
               'std_srvs/srv/Trigger "{}"' + "'")
    start = remote(ip, password, command, timeout=28)
    (folder / 'camera-start.json').write_text(json.dumps(start, indent=2) + '\n')
    # The service may report "already running"; live frames are the gate.
    import f0_1_camera_probe as camera
    probe = camera.ssh_probe.probe(ip, 'ubuntu', password, ROOT / 'known_hosts')
    (folder / 'camera-probe.json').write_text(json.dumps(probe, indent=2) + '\n')
    sample = probe.get('probe', {}).get('sample', {})
    try:
        detail = json.loads(sample.get('out', '').strip().splitlines()[-1])
    except (ValueError, IndexError):
        detail = {}
    if sample.get('rc') != 0 or detail.get('raw_distinct', 0) < 2:
        usb = probe.get('probe', {}).get('usb', {}).get('out', '').strip()
        reason = (f'OAK-D is absent from {SOURCE} USB enumeration; check camera power/cable'
                  if not usb else 'OAK-D is visible on USB but publishes no fresh ROS frames')
        raise RuntimeError(
            f'{SOURCE} camera preflight failed: {reason}; '
            f'start_camera rc={start.get("rc")}, '
            f'raw frames={detail.get("raw_distinct", 0)}. '
            f'See {folder / "camera-start.json"} and {folder / "camera-probe.json"}')


def deploy_and_build(password, nodes, folder):
    env = {**os.environ, 'DPGR_SSH_PASSWORD': password}
    ips = [base.ROBOTS[rid]['ip'] for rid in nodes]
    deployment = folder / 'deploy'
    command = ['python3', str(ROOT / 'tools/f0_deploy_isolated.py'),
               '--out', str(deployment), *ips]
    subprocess.run(command, cwd=ROOT, env=env, check=True)
    if not all(json.loads((deployment / (ip + '.json')).read_text()).get('deployed')
               for ip in ips):
        raise RuntimeError('source deployment incomplete')
    build_cmd = ("bash -lc 'source /etc/turtlebot4/setup.bash; "
                 'cd $HOME/DPGR_TB4; '
                 'colcon --log-base $HOME/DPGR_TB4/logs/scenario-build '
                 'build --base-paths $HOME/DPGR_TB4/src/DPGR_TB4 '
                 '--packages-select dpgr_tb4 --build-base $HOME/DPGR_TB4/build '
                 "--install-base $HOME/DPGR_TB4/install'")
    with ThreadPoolExecutor(max_workers=len(nodes)) as pool:
        results = dict(zip(nodes, pool.map(lambda rid: remote(
            base.ROBOTS[rid]['ip'], password, build_cmd, timeout=150), nodes)))
    (folder / 'build.json').write_text(json.dumps(results, indent=2) + '\n')
    for rid, result in results.items():
        print(rid, 'build', result['rc'], flush=True)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: build failed: {result["out"][-300:]}')


def scenario_audit(args, scenario):
    run_dir = args.logs_root / args.run_id
    events = {rid: read_events(args.logs_root, args.run_id, rid)[1]
              for rid in NODES[scenario]}
    released = [e for e in events[SOURCE] if e['event'] == 'JOB_RELEASED']
    expected = ['R1', 'R1', 'R1'] if scenario == 1 else ['R2', 'R1']
    matches = []
    used = set()
    for destination in expected:
        for e in released:
            if e.get('job_id') in used:
                continue
            if e.get('destination') != destination:
                continue
            received = [x for x in events[destination]
                        if x['event'] == 'IMAGE_RX_VERIFIED' and
                        x.get('job_id') == e.get('job_id') and
                        x.get('sha256') == e.get('sha256') and
                        x.get('bytes') == e.get('bytes')]
            ack = any(x['event'] == 'IMAGE_ACK' and
                      x.get('job_id') == e.get('job_id') for x in events[SOURCE])
            if received and ack:
                matches.append({'job_id': e['job_id'], 'destination': destination,
                                'sha256': e['sha256'], 'bytes': e['bytes']})
                used.add(e['job_id'])
                break
    checks = {'destinations': [m['destination'] for m in matches] == expected}
    if scenario == 1:
        relays = {x.get('job_id') for x in events['R2']
                  if x['event'] == 'IMAGE_RELAY'}
        checks['go_relay'] = all(m['job_id'] in relays for m in matches)
        spins = [x for x in events[SOURCE] if x['event'] == 'TRIAL_SPIN_COMPLETE']
        checks['two_confirmed_turns'] = (len(spins) == 2 and
                                          all(abs(x.get('angle_rad', 0)) >= .12
                                              for x in spins))
        checks['distinct_frames'] = len({m['sha256'] for m in matches}) == 3
        checks['no_spin_failure'] = not any(
            x['event'] == 'TRIAL_SPIN_FAILED' for x in events[SOURCE])
        if len(matches) == 3 and len(spins) == 2:
            checks['spin_between_frames'] = all(
                any(x['event'] == 'IMAGE_ACK' and
                    x.get('job_id') == matches[i]['job_id'] and x['seq'] < spins[i]['seq']
                    for x in events[SOURCE]) and
                spins[i]['seq'] < next(x['seq'] for x in released
                                       if x['job_id'] == matches[i+1]['job_id'])
                for i in range(2))
        else:
            checks['spin_between_frames'] = False
    else:
        checks['move_request'] = any(x['event'] == 'MOVE_REQUEST'
                                     for x in events['R2'])
        checks['target_join'] = any(x['event'] == 'GROUP_OBSERVED' and
                                     x.get('go_id') == 'R1' for x in events[SOURCE])
        checks['detach'] = any(x['event'] == 'MOVE_DETACH_REQUESTED'
                               for x in events[SOURCE])
    report = {'run_id': args.run_id, 'scenario': scenario,
              'passed': all(checks.values()), 'checks': checks, 'frames': matches}
    (run_dir / 'scenario-audit.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)
    return 0 if report['passed'] else 2


def collect_frames(password, args, scenario):
    out = args.logs_root / args.run_id / 'frames'
    out.mkdir(exist_ok=True)
    report = {}
    for rid in NODES[scenario]:
        ip = base.ROBOTS[rid]['ip']
        destination = out / rid
        destination.mkdir(exist_ok=True)
        spool = f'/home/ubuntu/DPGR_TB4/spool/{args.run_id}/{rid}'
        present = remote(ip, password, 'test -d ' + spool, timeout=12)
        if present['rc'] == 1:
            report[rid] = {}
            continue
        if present['rc'] != 0:
            raise RuntimeError(f'{rid}: cannot inspect frame archive: {present["out"]}')
        pull = _rsync_pull(ip, password,
                           spool + '/',
                           str(destination) + '/')
        if pull['rc'] != 0:
            raise RuntimeError(f'{rid}: frame archive transfer failed: {pull["out"]}')
        source = '''import hashlib,json,pathlib
root=pathlib.Path.home()/"DPGR_TB4/spool"/''' + repr(args.run_id) + '/' + repr(rid) + '''
print(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest()
 for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".jpg",".jpeg")}))'''
        check = python_remote(ip, password, source, timeout=25)
        if check['rc'] != 0:
            raise RuntimeError(f'{rid}: cannot hash remote frames')
        remote_hashes = json.loads(check['out'].strip().splitlines()[-1])
        local_hashes = {str(p.relative_to(destination)): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in destination.rglob('*') if p.is_file() and
                        p.suffix.lower() in ('.jpg', '.jpeg')}
        if local_hashes != remote_hashes:
            raise RuntimeError(f'{rid}: frame archive hash mismatch')
        report[rid] = local_hashes
    (out / 'sha256.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def wait_for_restore(password, args, scenario):
    # Every participant's independent watchdog is armed before WFD starts.
    earliest = time.monotonic() + max(DELAYS[scenario].values()) + 8
    while time.monotonic() < earliest:
        time.sleep(min(5, earliest - time.monotonic()))
    deadline = time.monotonic() + args.duration_s + 165
    while time.monotonic() < deadline:
        def check_restored(rid):
            try:
                return remote(base.ROBOTS[rid]['ip'], password,
                              'test ! -e /tmp/dpgr-' + args.run_id + '-' + rid +
                              '.pid && test ! -e ~/DPGR_TB4/state/private-wfd-active.json',
                              timeout=12)
            except TimeoutError:
                return {'rc': 124, 'out': 'management SSH not yet reachable'}
        with ThreadPoolExecutor(max_workers=len(NODES[scenario])) as pool:
            results = dict(zip(NODES[scenario], pool.map(check_restored, NODES[scenario])))
        if all(v['rc'] == 0 for v in results.values()):
            break
        time.sleep(6)
    else:
        raise TimeoutError('not all robots restored management SSH; inspect on site')
    # The agent already restored wlan0. Run the independent proof now so the
    # operator need not wait for its later watchdog deadline; retain watchdog
    # until this proof passes, then cancel only this run's transient timers.
    for rid in NODES[scenario]:
        ip = base.ROBOTS[rid]['ip']
        baseline = f'/home/ubuntu/DPGR_TB4/state/{args.run_id}-{rid}.json'
        proof = sudo_remote(ip, password, ['/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py', baseline], timeout=110)
        if proof['rc'] != 0:
            raise RuntimeError(f'{rid}: management restore proof failed: {proof["out"][-300:]}')
        unit_id = hashlib.sha256(args.run_id.encode()).hexdigest()[:10]
        outer = f'dpgr-gate2-{rid.lower()}-restore-{unit_id}.timer'
        manifest = f'/home/ubuntu/DPGR_TB4/state/wfd-{args.run_id}-{rid}.json'
        private = ('dpgr-wfd-' + hashlib.sha256(manifest.encode()).hexdigest()[:10]
                   + '-restore.timer')
        for timer in (outer, private):
            sudo_remote(ip, password, ['systemctl', 'stop', timer], timeout=20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', type=int, choices=(1, 2, 3))
    parser.add_argument('--source', choices=('R3', 'R5'), default='R3',
                        help='camera client; R3 is the default')
    parser.add_argument('--run-id')
    parser.add_argument('--skip-deploy', action='store_true')
    args = parser.parse_args()
    select_source(args.source)
    scenario = args.scenario
    args.run_id = args.run_id or f'wfd-s{scenario}-{time.strftime("%Y%m%d-%H%M%S")}'
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', args.run_id):
        parser.error('run ID must be 1–48 letters, digits, _ or -')
    args.duration_s = DURATION[scenario]
    args.mode = 'relay' if scenario == 3 else 'scenario'
    args.out = RESULTS
    args.logs_root = RESULTS
    args.out.mkdir(parents=True, exist_ok=True)
    folder = args.out / args.run_id
    folder.mkdir(exist_ok=False)
    password = getpass.getpass('SSH/sudo password for TurtleBot 4: ')
    os.environ['DPGR_SSH_PASSWORD'] = password
    nodes = NODES[scenario]
    try:
        if not args.skip_deploy:
            deploy_and_build(password, nodes, folder)
        assert_camera(password, folder)
        if scenario == 3:
            relay.configure(True)
            args.four = True
            relay.NODES = nodes
            relay.DELAYS = DELAYS[scenario]
            original = relay.runtimes
            def shortened(duration, mode):
                configs = original(duration, mode)
                cfg = yaml.safe_load(configs[SOURCE])
                cfg['job'].update(enabled=True, single_shot=True,
                                  mean_interval_s=20, deadline_s=350,
                                  trial_destination='R1')
                configs[SOURCE] = yaml.safe_dump(cfg, sort_keys=False)
                return configs
            relay.runtimes = shortened
            relay.robots_text = relay_robots_text
            relay.prepare(args)
            relay.dispatch(args)
        else:
            base.NODES = nodes
            base.runtimes = lambda duration, mode: runtime_texts(scenario, duration)
            base.robots_text = lambda: robots_text(scenario)
            base.prepare(args)
            relay.NODES = nodes
            relay.DELAYS = DELAYS[scenario]
            relay.dispatch(args)
        print('WFD active; waiting for independent management restore...', flush=True)
        wait_for_restore(password, args, scenario)
        collection_error = None
        try:
            if scenario == 3:
                rc = relay.collect(args)
            else:
                base.audit_local = lambda audit_args: scenario_audit(audit_args, scenario)
                rc = base.collect(args)
        except Exception as exc:
            collection_error = exc
            rc = 2
        # Archive the JPEGs even when a protocol audit fails; failed runs are
        # often the ones for which the operator most needs the original frame.
        images = collect_frames(password, args, scenario)
        print('Frames preserved on robots and copied to', folder / 'frames', flush=True)
        print('JPEG counts:', {rid: len(rows) for rid, rows in images.items()}, flush=True)
        if collection_error is not None:
            raise RuntimeError('log collection failed after frames were saved') from collection_error
        if rc:
            raise RuntimeError('scenario did not pass audit; inspect collected logs')
        print('PASS:', args.run_id, flush=True)
    finally:
        os.environ.pop('DPGR_SSH_PASSWORD', None)


if __name__ == '__main__':
    main()
