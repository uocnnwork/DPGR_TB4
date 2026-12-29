#!/usr/bin/env python3
"""Stage a bounded five-robot DPGR run with Pi5 as a wired-view WFD Client.

The radio is never started by the default --check mode. --run requires a
fresh five-robot motion audit for the selected map and an on-site operator.
"""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
import socket
import concurrent.futures
import shlex
from urllib.request import urlopen

import pexpect
import yaml

import f2_3_trial as base
from f1_4_remote import python_remote, remote, sudo_remote
from run_wfd_scenario import deploy_and_build


ROOT = Path(__file__).resolve().parents[1]
NODES = ('R2', 'R1', 'R5', 'R3', 'R4')
DELAYS = {'R2': 10, 'R1': 12, 'R5': 35, 'R3': 65, 'R4': 120}
RESULTS = ROOT / 'runs' / 'pi5_selective_live'


def ensure_nav2_active(password, nodes=None):
    """Recover Nav2 after localization is available, before disconnecting Wi-Fi.

    A running systemd unit is insufficient: its lifecycle manager can fail to
    activate the planner while map TF is still starting. In that state the
    action server is visible but rejects every mobility goal.
    """
    def check(rid):
        ip = base.ROBOTS[rid]['ip']
        number = rid[1:]
        probe = ('source /etc/turtlebot4/setup.bash; '
                 'export ROS2CLI_DISABLE_DAEMON=1; '
                 f'timeout 9 ros2 lifecycle get /robot{number}/bt_navigator')
        command = 'bash -lc ' + shlex.quote(probe)

        def active():
            result = remote(ip, password, command, timeout=18)
            return result['rc'] == 0 and 'active [3]' in result['out']

        if active():
            return rid, 'active'
        restarted = sudo_remote(ip, password,
                                ['systemctl', 'restart',
                                 f'dpgr-preflight-nav-{rid.lower()}.service'],
                                timeout=30)
        if restarted['rc'] != 0:
            raise RuntimeError(f'{rid}: Nav2 restart failed')
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            time.sleep(5)
            if active():
                return rid, 'restarted_and_active'
        raise RuntimeError(f'{rid}: Nav2 remains inactive; WFD run not started')

    checked_nodes = tuple(nodes) if nodes is not None else NODES
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(checked_nodes)) as pool:
        states = dict(pool.map(check, checked_nodes))
    print('Nav2 lifecycle:', json.dumps(states, sort_keys=True), flush=True)
def pi5_route():
    """Prefer uoc02's management IP and the dedicated Ethernet link to Pi5."""
    if os.environ.get('DPGR_PI5_SSH_TARGET'):
        return os.environ['DPGR_PI5_SSH_TARGET'], os.environ.get('DPGR_PI5_SSH_PROXY')
    try:
        with socket.create_connection(('10.11.50.183', 22), timeout=2):
            return 'pi5@192.168.250.2', 'uoc-02@10.11.50.183'
    except OSError:
        return 'pi5@100.108.7.78', None


PI5_SSH_TARGET, PI5_SSH_PROXY = pi5_route()
PI5_SSH_OPTIONS = (['-o', 'ProxyCommand=ssh -o ConnectTimeout=8 '
                     '-o StrictHostKeyChecking=accept-new -W %h:%p '
                     + PI5_SSH_PROXY] if PI5_SSH_PROXY else [])
base.ROBOTS['R4'] = {'ip': '10.11.57.174', 'serial': '100000006fcd8c34'}


def robot_manifest(pilot=False, go_id='R2', raw=False, full_experiment=False):
    data = yaml.safe_load((ROOT / 'config/robots.yaml').read_text())
    for robot in data['robots']:
        rid = robot['robot_id']
        if rid == go_id or (rid == 'R1' and not pilot):
            robot['initial_role'] = 'GO'
            robot.pop('initial_go_id', None)
        else:
            robot['initial_role'] = 'CLIENT'
            robot['initial_go_id'] = go_id if pilot or rid == 'R5' else 'R1'
        robot['nav2_action'] = f'/robot{rid[1:]}/navigate_to_pose'
        robot['pose_topic'] = f'/robot{rid[1:]}/amcl_pose'
        robot['pose_frame'] = 'map'
        if (pilot or full_experiment) and not raw and rid != 'R1':
            # Use OAK-D's already compressed JPEG stream, avoiding a second
            # encode in the agent. R1 currently advertises only the raw topic;
            # keep its Image subscription and encode locally if it recovers.
            robot['camera_topic'] += '/compressed'
            robot['camera_type'] = 'sensor_msgs/msg/CompressedImage'
    return yaml.safe_dump(data, sort_keys=False)


def runtimes(duration, stationary=False, pilot=False, raw=False,
             default_tx_power=False, full_experiment=False,
             synthetic_pair=False, mobile_robot=None, wired_go_id=None):
    template = yaml.safe_load((ROOT / 'config/runtime.yaml').read_text())
    template['run_duration_s'] = duration
    template['transport']['enabled'] = True
    template['radio'].update(enabled=True, auto_form_initial_group=True,
                             mode='private', p2p_device='p2p-dev-wlan0',
                             frequency_mhz=5200, discovery_mode='channel_hint')
    if default_tx_power:
        # Only this pilot: retain the radio's normal power instead of the
        # 1 dBm setting used for the small-arena range experiment.
        template['radio']['tx_power_dbm'] = None
    template['features'].update(mobility=not stationary, move=not pilot,
                                relay=not pilot,
                                role_change=full_experiment)
    template['safety'].update(
        motion_verified=not stationary,
        restore_audit_path='~/DPGR_TB4/state/f2-3-restore-audit.json')
    template['live']['enabled'] = True
    if pilot:
        template['live'].update(pilot_photo_enabled=True,
                                pilot_robot_ids=list(NODES),
                                photo_min_interval_s=9,
                                photo_max_interval_s=18,
                                native_jpeg=not raw,
                                fps=10)
    if raw:
        template['live']['raw_transport'] = True
        template['live']['fps'] = 10  # source camera, not a 2 fps network timer, limits the rate
    template['job'].update(enabled=not pilot, mean_interval_s=45)
    if full_experiment:
        study = yaml.safe_load((ROOT / 'config/full_experiment.yaml').read_text())
        template['startup_gate'] = study['startup_gate']
        template['coverage_policy'] = study['coverage_policy']
        template['radio']['virtual_coverage'] = {
            'range_m': study['virtual_coverage_range_m'],
            'rejoin_m': study['virtual_coverage_rejoin_m'],
            'position_max_age_s': study['virtual_coverage_position_max_age_s'],
            'exit_samples': study['virtual_coverage_exit_samples'],
        }
        template['relay']['radio_range_m'] = study['virtual_coverage_range_m']
        template['job'].update(enabled=True, payload_mode='camera',
                               mean_interval_s=study['main_job_mean_interval_s'],
                               deadline_s=study['main_job_deadline_s'])
        template['live'].update(observer_photo_enabled=True,
                                photo_min_interval_s=study['observer_photo_min_interval_s'],
                                photo_max_interval_s=study['observer_photo_max_interval_s'],
                                fps=study['observer_video_fps'],
                                width=study['observer_video_width'],
                                jpeg_quality=study['observer_video_jpeg_quality'],
                                native_jpeg=True)
        template['radio'].update(go_sd_holdoff_s=study['go_sd_holdoff_s'],
                                 sd_timeout_s=study['sd_timeout_s'],
                                 initial_join_invitation_required=study[
                                     'initial_join_invitation_required'],
                                 tx_power_dbm=study['tx_power_dbm'])
    if pilot:
        # A manual-stop pilot has duration=0, which otherwise starts GO
        # P2P_FIND after just 60 s and repeatedly interrupts the video radio.
        # This camera-only run needs no inter-GO SD discovery.
        discovery_holdoff = 10800 if duration == 0 else duration + 60
        template['radio'].update(go_sd_holdoff_s=discovery_holdoff,
                                 sd_find_period_s=discovery_holdoff)
    if synthetic_pair:
        # Bounded, camera-free integration check: the same main agent and WFD
        # transport, with one 64 KiB demand released only after association.
        template['features'].update(mobility=False, move=False,
                                    relay=False, role_change=False)
        template['safety']['motion_verified'] = False
        template['live']['enabled'] = False
        template['job'].update(payload_mode='synthetic',
                               synthetic_payload_bytes=65536,
                               deadline_s=75)
        template['radio'].update(tx_power_dbm=None,
                                 go_sd_holdoff_s=duration + 60,
                                 sd_find_period_s=duration + 60)
        template['radio'].pop('virtual_coverage', None)
        result = {}
        for rid in NODES:
            node = yaml.safe_load(yaml.safe_dump(template))
            if rid == 'R2':
                node['job'].update(enabled=True, trial_destinations=['R1'],
                                   trial_initial_delay_s=85)
            else:
                node['job']['enabled'] = False
            result[rid] = yaml.safe_dump(node, sort_keys=False)
        return result
    result = {}
    for rid in NODES:
        node = yaml.safe_load(yaml.safe_dump(template))
        if rid == wired_go_id:
            node['live']['pi5_wfd_ip'] = '192.168.250.2'
            node['live']['wired_observer'] = True
        if mobile_robot is not None and rid != mobile_robot:
            # Keep all DPGR traffic/roles active; suppress only Nav2 motion.
            node['features']['mobility'] = False
            node['safety']['motion_verified'] = False
        result[rid] = yaml.safe_dump(node, sort_keys=False)
    return result


def check_motion_audit(path, require_full_speed=False):
    if path is None:
        raise RuntimeError('fresh five-robot motion audit is required before --run')
    data = json.loads(Path(path).read_text())
    image = ROOT / 'maps/map_r1.pgm'
    if not image.exists():
        raise RuntimeError('map_r1 image absent from project')
    expected = hashlib.sha256(image.read_bytes()).hexdigest()
    if data.get('map_image_sha256') != expected or set(data.get('robots', {})) != set(NODES):
        raise RuntimeError('motion audit has a different map or robot set')
    if any(data['robots'][rid].get('passed') is not True for rid in NODES):
        raise RuntimeError('at least one robot has not passed local motion audit')
    if require_full_speed:
        speed = yaml.safe_load((ROOT / 'config/arena.yaml').read_text())['max_linear_speed_mps']
        for rid in NODES:
            profile = ROOT / 'config' / f'nav2_full_experiment_{rid.lower()}.yaml'
            expected_profile = hashlib.sha256(profile.read_bytes()).hexdigest()
            observed = data['robots'][rid]
            if (observed.get('nav2_profile_sha256') != expected_profile or
                    observed.get('nav2_speed_mps') != speed):
                raise RuntimeError(f'{rid}: full-experiment Nav2 profile/speed not audited')


def pi5_call(argv, password, timeout=35):
    child = pexpect.spawn(argv[0], argv[1:], encoding='utf-8', timeout=timeout)
    child.setecho(False)
    chunks = []
    try:
        while True:
            index = child.expect([r'(?i)password[^:]*:', pexpect.EOF, pexpect.TIMEOUT])
            chunks.append(child.before)
            if index == 0:
                child.sendline(password)
            elif index == 1:
                break
            else:
                raise TimeoutError('Pi5 command timed out')
        child.close()
        if child.exitstatus != 0:
            raise RuntimeError('Pi5 command failed: ' + ''.join(chunks)[-350:])
        return ''.join(chunks)[-500:]
    finally:
        if child.isalive():
            child.close(force=True)


def pi5_ssh(command, password, sudo=False):
    return pi5_call(['ssh', '-tt' if sudo else '-T', '-o', 'ConnectTimeout=8',
                     '-o', 'StrictHostKeyChecking=accept-new',
                     '-o', 'UserKnownHostsFile=' + str(ROOT / 'known_hosts'),
                     *PI5_SSH_OPTIONS, PI5_SSH_TARGET, command], password)


def stage_token(token, robot_password, pi5_password):
    with tempfile.NamedTemporaryFile(mode='w', delete=True) as stream:
        stream.write(token + '\n')
        stream.flush()
        remote = '/home/pi5/DPGR_TB4/'
        for name in ('pi5_gallery_receiver.py', 'pi5_live_control.py',
                     'pi5_wfd_gateway.py', 'pi5_stop_request.py'):
            pi5_call(['scp', '-o', 'ConnectTimeout=8',
                      '-o', 'StrictHostKeyChecking=accept-new',
                      '-o', 'UserKnownHostsFile=' + str(ROOT / 'known_hosts'),
                      *PI5_SSH_OPTIONS,
                      str(ROOT / 'tools' / name),
                      f'{PI5_SSH_TARGET}:{remote}src/DPGR_TB4/tools/{name}'],
                     pi5_password)
        pi5_call(['scp', '-o', 'ConnectTimeout=8',
                  '-o', 'StrictHostKeyChecking=accept-new',
                  '-o', 'UserKnownHostsFile=' + str(ROOT / 'known_hosts'),
                  *PI5_SSH_OPTIONS,
                  stream.name, PI5_SSH_TARGET + ':' + remote + 'state/pi5-live-token'],
                 pi5_password)
    pi5_ssh('chmod 600 /home/pi5/DPGR_TB4/state/pi5-live-token && '
             'sudo systemctl restart dpgr-pi5-live.service && '
             'systemctl is-active dpgr-pi5-live.service', pi5_password, sudo=True)
    for rid in NODES:
        ip = base.ROBOTS[rid]['ip']
        script = ('from pathlib import Path\n'
                  "p=Path('/home/ubuntu/DPGR_TB4/state/pi5-live-token')\n"
                  f"p.write_text({token!r}+'\\n')\n"
                  'p.chmod(0o600)\n')
        result = python_remote(ip, robot_password, script, timeout=20)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: live token staging failed')


def check_pi5_idle(password):
    output = pi5_ssh('python3 /home/pi5/DPGR_TB4/src/DPGR_TB4/tools/'
                     'pi5_wfd_gateway.py status', password)
    record = next((json.loads(line) for line in output.splitlines()
                   if line.startswith('{')), None)
    if record is None or record.get('reservation') or record.get('group_interfaces'):
        raise RuntimeError('Pi5 has an active or unconfirmed WFD session')
    if '192.168.250.2' not in record.get('wired', ''):
        raise RuntimeError('Pi5 Ethernet link to uoc02 is not configured/up')


def check_local_gallery():
    """Prevent a full run without the observer page the operator expects."""
    try:
        with urlopen('http://127.0.0.1:18088/status', timeout=4) as response:
            if response.status == 200 and isinstance(json.load(response), dict):
                return
    except (OSError, ValueError):
        pass
    raise RuntimeError('Pi5 web is unavailable on localhost:18088; '
                       'start python3 tools/open_pi5_web.py in another terminal')


def check_r4_wired(password):
    """Keep R4's existing eth0 address and add the observer subnet."""
    ip = base.ROBOTS['R4']['ip']
    result = sudo_remote(ip, password,
                         ['ip', 'address', 'replace', '192.168.250.1/30',
                          'dev', 'eth0'], timeout=20)
    if result['rc'] != 0:
        raise RuntimeError('R4 Ethernet observer address could not be set')
    result = remote(ip, password,
                    'ping -I eth0 -c 2 -W 2 192.168.250.2', timeout=12)
    if result['rc'] != 0:
        raise RuntimeError('R4 cannot reach Pi5 over Ethernet')


def dispatch(run_id, duration, password, pilot=False, startup_wait=0,
             delays_override=None):
    delays = ({rid: 10 + 45 * index for index, rid in enumerate(NODES)}
              if pilot else delays_override or DELAYS)
    # Timers are armed before staggered workers launch. Keep the restore
    # guard beyond the latest worker's startup wait and active interval.
    failsafe = (10800 if duration == 0 else
                max(delays.values()) + duration + startup_wait + 90)
    for rid in NODES:
        ip = base.ROBOTS[rid]['ip']
        suffix = hashlib.sha256((run_id + rid).encode()).hexdigest()[:8]
        baseline = f'/home/ubuntu/DPGR_TB4/state/{run_id}-{rid}.json'
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=dpgr-live-restore-' + suffix,
            f'--on-active={failsafe}s', '--timer-property=AccuracySec=1s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_restore.py', baseline],
            timeout=25)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: restore timer could not be armed')
    for rid in NODES:
        ip = base.ROBOTS[rid]['ip']
        suffix = hashlib.sha256((run_id + rid).encode()).hexdigest()[:8]
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=dpgr-live-worker-' + suffix,
            f'--on-active={delays[rid]}s', '--timer-property=AccuracySec=1s',
            f'--property=TimeoutStartSec={failsafe+90}s',
            '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/f1_4_agent_worker.py',
            rid, run_id], timeout=25)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: worker could not be armed')


def schedule_pilot_photos(run_id, password):
    for rid in NODES:
        image = ('/home/ubuntu/DPGR_TB4/state/f3_2_r2_payload.jpg' if rid == 'R2'
                 else f'/home/ubuntu/DPGR_TB4/state/{run_id}-{rid}.jpg')
        suffix = hashlib.sha256((run_id + ':photo:' + rid).encode()).hexdigest()[:8]
        result = sudo_remote(base.ROBOTS[rid]['ip'], password, [
            'systemd-run', '--collect', '--unit=dpgr-pilot-photo-' + suffix,
            '--on-active=90s', '--timer-property=AccuracySec=1s',
            '--property=TimeoutStartSec=210s', '/usr/bin/python3',
            '/home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/pi5_static_photo_sender.py',
            '--robot-id', rid, '--run-id', run_id, '--image', image,
            '--wait-s', '180'], timeout=25)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: photo sender timer could not be armed')


def schedule_lidar_roam(run_id, password, five_robot=False):
    """Start attended low-speed movement after WFD clients have joined R3.

    lidar_roam.py itself requires a fresh scan, fresh odometry and this exact
    WFD run's group address before it publishes nonzero velocity.
    """
    moving = ('R1', 'R2', 'R3', 'R4', 'R5') if five_robot else ('R1', 'R2')
    start_delay = 250 if five_robot else 185
    move_duration = 120 if five_robot else 210
    robots = {row['robot_id']: row for row in
              yaml.safe_load((ROOT / 'config/robots.yaml').read_text())['robots']}
    for rid in moving:
        ip = base.ROBOTS[rid]['ip']
        robot = robots[rid]
        suffix = hashlib.sha256((run_id + ':roam:' + rid).encode()).hexdigest()[:8]
        logfile = f'/home/ubuntu/DPGR_TB4/logs/{run_id}/{rid}.roam.log'
        fastdds = ('export ROS_SUPER_CLIENT=True FASTDDS_BUILTIN_TRANSPORTS=UDPv4; '
                   if robot['rmw_implementation'] == 'rmw_fastrtps_cpp' else '')
        shell = (f'export HOME=/home/ubuntu; source /etc/turtlebot4/setup.bash; '
                 f'export RMW_IMPLEMENTATION={robot["rmw_implementation"]} '
                 f'ROS_DOMAIN_ID={robot["ros_domain_id"]} ROS2CLI_DISABLE_DAEMON=1; '
                 f'{fastdds}'
                 f'python3 /home/ubuntu/DPGR_TB4/src/DPGR_TB4/tools/lidar_roam.py '
                 f'--robot-id {rid} --go-id R3 --run-id {run_id} '
                 f'--duration-s {move_duration} --latch-on-stale '
                 f'>> {logfile} 2>&1')
        result = sudo_remote(ip, password, [
            'systemd-run', '--collect', '--unit=dpgr-lidar-roam-' + suffix,
            f'--on-active={start_delay}s', '--timer-property=AccuracySec=1s',
            f'--property=RuntimeMaxSec={move_duration+40}s',
            '/usr/bin/bash', '-lc', shell],
            timeout=25)
        if result['rc'] != 0:
            raise RuntimeError(f'{rid}: LiDAR roam timer could not be armed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', default='pi5-live-' + time.strftime('%Y%m%d-%H%M%S'))
    parser.add_argument('--duration-s', type=int,
                        help='run length; profile default applies when omitted')
    parser.add_argument('--run', action='store_true', help='start the WFD run after all safety gates')
    parser.add_argument('--motion-audit', type=Path)
    parser.add_argument('--stationary', action='store_true',
                        help='run five robots and Pi5 with all robot motion disabled')
    parser.add_argument('--pilot', action='store_true',
                        help='one static GO; no motion, demands, MOVE or relay')
    parser.add_argument('--one-group-wired', action='store_true',
                        help='five stationary robots in one WFD group, Pi5 Ethernet observer, manual stop')
    parser.add_argument('--r4-wired-bridge', action='store_true',
                        help='R4 WFD GO, R1/R2/R5 Clients, Pi5 wired gallery on management Wi-Fi')
    parser.add_argument('--manual-stop', action='store_true',
                        help='pilot runs until uoc02 stop command; three-hour emergency restore')
    parser.add_argument('--three-robot', action='store_true',
                        help='pilot with R3 GO and only R4/R5 Clients; R1/R2 untouched')
    parser.add_argument('--r3-only', action='store_true',
                        help='single R3 GO plus Pi5 Client; no other robots')
    parser.add_argument('--four-robot', action='store_true',
                        help='R3 GO, R1/R2/R5 Clients plus Pi5; excludes R4')
    parser.add_argument('--five-robot-roam', action='store_true',
                        help='pilot R3 GO, R1/R2/R4/R5 and Pi5 Clients; all five roam with sensor interlocks')
    parser.add_argument('--raw', action='store_true',
                        help='transfer uncompressed BGR8 photos and live frames (R3-only pilot)')
    parser.add_argument('--full-experiment', action='store_true',
                        help='two initial GOs, five mobile robots, main camera jobs and separate Pi5 observer media')
    parser.add_argument('--mobile-only', choices=('R1', 'R2', 'R3', 'R4', 'R5'),
                        help='full experiment with Nav2 mobility enabled only on this robot')
    parser.add_argument('--synthetic-pair', action='store_true',
                        help='R1 GO, R2 Client, Pi5 observer; one synthetic demand and no camera or motion')
    args = parser.parse_args()
    if args.one_group_wired or args.r4_wired_bridge:
        if (args.three_robot or args.r3_only or args.four_robot or
                args.five_robot_roam or args.full_experiment or args.synthetic_pair or
                args.raw or args.mobile_only or
                (args.one_group_wired and args.r4_wired_bridge)):
            parser.error('wired observer cannot be combined with another run variant')
        args.pilot = True
        args.manual_stop = True
        args.stationary = True
    if (args.three_robot or args.r3_only or args.four_robot or
            args.five_robot_roam) and not args.pilot:
        parser.error('robot pilot variants require --pilot')
    if sum((args.three_robot, args.r3_only, args.four_robot,
            args.five_robot_roam)) > 1:
        parser.error('choose only one robot subset')
    if args.raw and not (args.r3_only and args.pilot):
        parser.error('--raw requires --pilot --r3-only')
    if args.full_experiment and args.pilot:
        parser.error('--full-experiment cannot be combined with the pilot profile')
    if args.mobile_only and not args.full_experiment:
        parser.error('--mobile-only requires --full-experiment')
    if args.synthetic_pair and (args.pilot or args.full_experiment or args.raw or
                                args.five_robot_roam or args.four_robot or
                                args.three_robot or args.r3_only):
        parser.error('--synthetic-pair cannot be combined with other variants')
    global NODES
    go_id = ('R4' if args.r4_wired_bridge else
             'R3' if args.three_robot or args.r3_only or args.four_robot or
             args.five_robot_roam else 'R1' if args.synthetic_pair else 'R2')
    if args.r4_wired_bridge:
        NODES = ('R4', 'R1', 'R2', 'R5')
        global PI5_SSH_TARGET, PI5_SSH_OPTIONS
        PI5_SSH_TARGET = os.environ.get('DPGR_PI5_SSH_TARGET', 'pi5@10.11.58.233')
        PI5_SSH_OPTIONS = []
    elif args.three_robot:
        NODES = ('R3', 'R4', 'R5')
    elif args.r3_only:
        NODES = ('R3',)
    elif args.four_robot:
        NODES = ('R3', 'R5', 'R1', 'R2')
    elif args.five_robot_roam:
        NODES = ('R3', 'R5', 'R1', 'R2', 'R4')
    elif args.synthetic_pair:
        NODES = ('R1', 'R2')
        args.stationary = True
    if args.manual_stop and not args.pilot:
        parser.error('--manual-stop requires --pilot')
    if args.duration_s is None:
        args.duration_s = (int(yaml.safe_load(
            (ROOT / 'config/full_experiment.yaml').read_text())['duration_s'])
                           if args.full_experiment else 600)
    if not args.manual_stop and not 120 <= args.duration_s <= 3600:
        parser.error('duration must be 120..3600 seconds')
    if args.manual_stop:
        args.duration_s = 0
    if not args.run:
        gate = (yaml.safe_load((ROOT / 'config/full_experiment.yaml').read_text())
                .get('startup_gate', {}) if args.full_experiment else {})
        print(json.dumps({'mode': 'check_only', 'robots': list(NODES),
                          'initial_go': [go_id] if args.pilot else ['R1', 'R2'],
                          'pi5_group': None if args.r4_wired_bridge else go_id,
                          'wired_observer_go': go_id if args.r4_wired_bridge else None,
                          'mobility': (args.mobile_only if args.mobile_only else
                                       'external LiDAR roam on R1-R5' if args.five_robot_roam
                                       else 'external LiDAR roam on R1/R2' if args.four_robot
                                       else 'disabled' if args.stationary or args.pilot
                                       else 'requires five-robot map motion audit'),
                          'random_jobs': not args.pilot and not args.synthetic_pair,
                          'synthetic_pair': args.synthetic_pair,
                          'observer_photos': args.full_experiment,
                          'periodic_camera_photos': args.pilot,
                          'photo_interval_s': [9, 18] if args.pilot else None,
                          'video_fps_cap': 10 if args.pilot else None,
                          'observer_link': ('R4 WFD GO + Ethernet to Pi5 + Pi5 management Wi-Fi to server'
                                            if args.r4_wired_bridge else
                                            'Pi5 WFD + Ethernet to uoc02 + management Wi-Fi to server'
                                            if args.one_group_wired else None),
                          'role_change': args.full_experiment,
                          'startup_gate': gate,
                          'active_duration_s': args.duration_s,
                          'web': 'http://127.0.0.1:18088/'}, indent=2))
        return
    if args.pilot:
        args.stationary = True
    if not args.stationary:
        check_motion_audit(args.motion_audit, require_full_speed=args.full_experiment)
    folder = RESULTS / args.run_id
    folder.mkdir(parents=True, exist_ok=False)
    robot_password = getpass.getpass('TurtleBot SSH/sudo password: ')
    pi5_password = getpass.getpass('Pi5 SSH/sudo password: ')
    os.environ['DPGR_SSH_PASSWORD'] = robot_password
    try:
        base.NODES = NODES
        base.runtimes = lambda _duration, _mode: runtimes(
            args.duration_s, stationary=args.stationary, pilot=args.pilot,
            raw=args.raw, default_tx_power=(args.one_group_wired or args.r4_wired_bridge or args.four_robot or
                                            args.five_robot_roam),
            full_experiment=args.full_experiment,
            synthetic_pair=args.synthetic_pair,
            mobile_robot=args.mobile_only,
            wired_go_id='R4' if args.r4_wired_bridge else None)
        base.robots_text = lambda: robot_manifest(
            args.pilot, go_id, args.raw, args.full_experiment)
        check_pi5_idle(pi5_password)
        if args.r4_wired_bridge:
            check_r4_wired(robot_password)
        if args.full_experiment or args.one_group_wired or args.r4_wired_bridge:
            check_local_gallery()
        deploy_and_build(robot_password, NODES, folder)
        if args.full_experiment and not args.stationary:
            ensure_nav2_active(robot_password,
                               (args.mobile_only,) if args.mobile_only else NODES)
        token = secrets.token_hex(24)
        stage_token(token, robot_password, pi5_password)
        args.out = folder
        args.mode = 'pi5_selective_live'
        base.prepare(args)
        if args.r4_wired_bridge:
            command = ('sudo /usr/bin/python3 /home/pi5/DPGR_TB4/src/DPGR_TB4/'
                       'tools/pi5_wfd_gateway.py start-wired-observer --run-id '
                       + shlex.quote(args.run_id) + ' --go-id R4')
            pi5_ssh(command, pi5_password, sudo=True)
        # Arm all five motion timers while management SSH is still available.
        # A failed radio dispatch cannot cause movement: each controller also
        # requires this run's active WFD marker and group address.
        if args.five_robot_roam:
            schedule_lidar_roam(args.run_id, robot_password, five_robot=True)
        startup_wait = (int(yaml.safe_load((ROOT / 'config/full_experiment.yaml').read_text())
                            ['startup_gate']['max_wait_s']) if args.full_experiment else 0)
        dispatch(args.run_id, args.duration_s, robot_password,
                 pilot=args.pilot, startup_wait=startup_wait,
                 delays_override={'R1': 10, 'R2': 35} if args.synthetic_pair else None)
        # The delayed job survives Pi5's Wi-Fi management disconnection.
        command = ('sudo systemd-run --quiet --collect --unit=dpgr-pi5-join-'
                   + hashlib.sha256(args.run_id.encode()).hexdigest()[:8]
                   + (' --on-active=180s' if args.full_experiment else
                      ' --on-active=70s' if args.synthetic_pair else
                      ' --on-active=20s') + ' --timer-property=AccuracySec=1s '
                   + '/usr/bin/python3 /home/pi5/DPGR_TB4/src/DPGR_TB4/tools/pi5_wfd_gateway.py '
                   + 'start-client --run-id ' + args.run_id
                   + ' --go-id ' + go_id + ' --duration-s ' + str(args.duration_s + startup_wait)
                   + (' --manual-stop' if args.manual_stop else '')
                   + (' --default-tx-power' if args.full_experiment or
                      args.one_group_wired else ''))
        if not args.r4_wired_bridge:
            pi5_ssh(command, pi5_password, sudo=True)
        if args.four_robot:
            schedule_lidar_roam(args.run_id, robot_password)
        (folder / 'dispatch.json').write_text(json.dumps({
            'run_id': args.run_id, 'robots': list(NODES),
            'pi5_go': None if args.r4_wired_bridge else go_id,
            'wired_observer_go': go_id if args.r4_wired_bridge else None,
            'duration_s': args.duration_s, 'token_staged': True,
            'restore_armed': True, 'stationary': args.stationary,
            'pilot': args.pilot, 'manual_stop': args.manual_stop,
            'one_group_wired': args.one_group_wired,
            'r4_wired_bridge': args.r4_wired_bridge,
            'full_experiment': args.full_experiment,
            'synthetic_pair': args.synthetic_pair,
            'mobile_robot': args.mobile_only,
            'tx_power': ('radio_default' if args.one_group_wired or args.r4_wired_bridge or args.synthetic_pair or args.four_robot or args.five_robot_roam or
                         (args.full_experiment and yaml.safe_load(
                             (ROOT / 'config/full_experiment.yaml').read_text())['tx_power_dbm'] is None)
                         else 'configured'),
            'lidar_roam': (['R1', 'R2', 'R3', 'R4', 'R5'] if args.five_robot_roam
                           else ['R1', 'R2'] if args.four_robot else []),
            'movement_mode': 'LiDAR obstacle avoidance without map'
                             if args.four_robot or args.five_robot_roam else 'agent'}, indent=2) + '\n')
        if args.raw:
            (folder / 'raw-pilot.json').write_text(json.dumps({
                'transport': 'uncompressed BGR8 over WFD',
                'web_preview': 'lossless PNG generated only after Pi5 reception',
                'robots': list(NODES)}, indent=2) + '\n')
        print('Dispatched; view the five buttons at http://127.0.0.1:18088/')
    finally:
        os.environ.pop('DPGR_SSH_PASSWORD', None)


if __name__ == '__main__':
    main()
