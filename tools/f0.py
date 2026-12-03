#!/usr/bin/env python3
"""F0 inventory and fail-closed configuration/restore audit for one TB4.

Run locally on each robot. No command in this tool modifies the radio or moves a robot.
"""
import argparse
import json
import math
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import time

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROBOT_FIELDS = ('hostname', 'ssh_user', 'serial', 'management_ip', 'wfd_interface',
                'camera_topic', 'camera_type', 'camera_qos', 'nav2_action', 'pose_frame',
                'pose_topic', 'battery_topic')
ARENA_FIELDS = ('frame_id', 'robot_radius_m', 'safety_margin_m', 'max_linear_speed_mps',
                'waypoint_timeout_s', 'rest_interval_s', 'pose_max_age_s',
                'pose_max_covariance_xy_m2')


def run(*argv, timeout=5):
    if not shutil.which(argv[0]):
        return {'available': False, 'returncode': None, 'output': ''}
    try:
        p = subprocess.run(argv, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=timeout, check=False)
        return {'available': True, 'returncode': p.returncode, 'output': p.stdout.strip()[:8000]}
    except subprocess.TimeoutExpired:
        return {'available': True, 'returncode': None, 'output': 'TIMEOUT'}


def load_config(robots_path=None):
    with Path(robots_path or ROOT / 'config/robots.yaml').open() as f:
        robots = yaml.safe_load(f)
    with (ROOT / 'config/arena.yaml').open() as f:
        arena = yaml.safe_load(f)
    return robots, arena


def config_audit(robots, arena):
    issues = []
    nodes = robots.get('robots', [])
    ids = [r.get('robot_id') for r in nodes]
    if len(nodes) != 5 or len(set(ids)) != 5:
        issues.append('exactly_five_unique_robot_ids_required')
    if sorted(r.get('initial_role') for r in nodes) != ['CLIENT'] * 3 + ['GO'] * 2:
        issues.append('initial_roles_must_be_two_go_three_client')
    for key in ('ros_distro', 'dpgr_revision', 'turtlebot4_image'):
        if not (robots.get('software') or {}).get(key):
            issues.append(f'software.{key}_unverified')
    for r in nodes:
        for key in ROBOT_FIELDS:
            if not r.get(key):
                issues.append(f'{r.get("robot_id", "unknown")}.{key}_unverified')
    for key in ARENA_FIELDS:
        if arena.get(key) is None or arena.get(key) == '':
            issues.append(f'arena.{key}_unverified')
    polygon = arena.get('polygon_m') or []
    valid_polygon = len(polygon) >= 3 and all(
        isinstance(p, list) and len(p) == 2 and
        all(isinstance(v, (int, float)) and math.isfinite(v) for v in p)
        for p in polygon)
    if not valid_polygon:
        issues.append('arena.polygon_m_unverified')
    for key in ARENA_FIELDS[1:]:
        value = arena.get(key)
        if value is not None and (not isinstance(value, (int, float)) or
                                  not math.isfinite(value) or value <= 0):
            issues.append(f'arena.{key}_must_be_positive_finite')
    if arena.get('requires_operator_estop') is not True:
        issues.append('operator_estop_required')
    if set((arena.get('initial_pose') or {}).keys()) != set(ids):
        issues.append('initial_pose_ids_mismatch')
    else:
        for rid, pose in arena['initial_pose'].items():
            if (not isinstance(pose, list) or len(pose) != 3 or
                any(not isinstance(v, (int, float)) or not math.isfinite(v)
                    for v in pose)):
                issues.append(f'{rid}.initial_pose_unverified')
            elif valid_polygon and not inside_polygon(pose[:2], polygon):
                issues.append(f'{rid}.initial_pose_outside_arena')
    return sorted(set(issues))


def inside_polygon(point, polygon):
    x, y = point
    inside = False
    for i, (xi, yi) in enumerate(polygon):
        xj, yj = polygon[i - 1]
        if (yi > y) != (yj > y):
            crossing = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < crossing:
                inside = not inside
    return inside


def inventory(robot_id, robots):
    matches = [r for r in robots['robots'] if r.get('robot_id') == robot_id]
    if len(matches) != 1:
        raise ValueError(f'unknown robot_id: {robot_id}')
    r = matches[0]
    iface = r.get('wfd_interface') or 'wlan0'
    host = socket.gethostname()
    # ROS graph calls must be bounded; an unavailable ROS daemon is an explicit unknown.
    commands = {
        'os_release': run('cat', '/etc/os-release'),
        'ros_distro': {'value': os.environ.get('ROS_DISTRO')},
        'ros_version': run('ros2', '--version'),
        'radio_driver': run('readlink', '-f', f'/sys/class/net/{iface}/device/driver'),
        'radio_interface': run('nmcli', '-f', 'DEVICE,TYPE,STATE,CONNECTION', 'device', 'status'),
        'active_connection_uuid': run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', iface),
        'networkctl_status': run('networkctl', 'status', iface, '--no-pager'),
        'iw_interfaces': run('iw', 'dev'),
        'camera_topics': run('ros2', 'topic', 'list', '-t', timeout=8),
        'camera_qos': run('ros2', 'topic', 'info', r.get('camera_topic') or '/unset', '-v', timeout=8),
        'nav2_actions': run('ros2', 'action', 'list', '-t', timeout=8),
        'tf_topics': run('ros2', 'topic', 'list', '-t', timeout=8),
        'pose_sample': run('ros2', 'topic', 'echo', r.get('pose_topic') or '/unset',
                           '--once', timeout=8),
        'battery_topic': run('ros2', 'topic', 'info', r.get('battery_topic') or '/unset', '-v', timeout=8),
        'battery_sample': run('ros2', 'topic', 'echo', r.get('battery_topic') or '/unset',
                              '--once', timeout=8),
        'disk': run('df', '-Pk', str(ROOT)),
        'memory': run('free', '-m'),
        'cpu_model': run('cat', '/proc/device-tree/model'),
        'board_serial': run('cat', '/proc/device-tree/serial-number'),
    }
    mismatch = bool(r.get('hostname') and r['hostname'] != host)
    observed_serial = (commands['board_serial'].get('output') or '').strip('\x00').strip()
    serial_mismatch = bool(r.get('serial') and observed_serial and
                           r['serial'] != observed_serial)
    uuid = commands['active_connection_uuid']
    networkd = commands['networkctl_status']
    backend = ('NetworkManager' if uuid['returncode'] == 0 and uuid['output'] else
               'systemd-networkd' if networkd['returncode'] == 0 and
               'State: routable' in networkd['output'] else 'unknown')
    management_snapshot_ok = (not mismatch and not serial_mismatch and
                              bool(r.get('hostname')) and bool(r.get('serial')) and
                              bool(observed_serial) and backend == 'NetworkManager')
    return {'schema_version': 1, 'robot_id': robot_id, 'observed_hostname': host,
            'configured_hostname': r.get('hostname'), 'hostname_mismatch': mismatch,
            'observed_serial': observed_serial, 'serial_mismatch': serial_mismatch,
            'utc_unix_s': time.time(), 'monotonic_s': time.monotonic(),
            'kernel': platform.release(), 'network_backend': backend,
            'inventory_complete': not mismatch and not serial_mismatch and
            bool(r.get('hostname')) and bool(r.get('serial')) and bool(observed_serial) and
            backend != 'unknown' and bool(commands['cpu_model']['output']),
            'management_snapshot_ok': management_snapshot_ok,
            'commands': commands,
            # Inventory alone never proves a watchdog or successful restoration.
            'ready_for_radio_trial': False}


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f'will not overwrite evidence: {path}')
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    return path


def restore_audit(before_path, after_path):
    before = json.loads(Path(before_path).read_text())
    after = json.loads(Path(after_path).read_text())
    errors = []
    if (before['robot_id'] != after['robot_id'] or
            before['observed_hostname'] != after['observed_hostname'] or
            before.get('observed_serial') != after.get('observed_serial')):
        errors.append('identity_changed')
    def uuid(obj):
        return obj['commands']['active_connection_uuid']['output']
    if not uuid(before) or uuid(before) != uuid(after):
        errors.append('management_connection_uuid_not_restored')
    if not after.get('management_snapshot_ok', after.get('ready_for_radio_trial')):
        errors.append('post_management_snapshot_not_ready')
    return {'passed': not errors, 'issues': errors, 'robot_id': before['robot_id'],
            'before': str(before_path), 'after': str(after_path),
            'watchdog_verified': False}


def restore_radio(before_path, robot_id):
    """Return one local Wi-Fi interface to its recorded management profile.

    This command is intended to be invoked by an independent on-robot watchdog.
    The first live test must have an on-site operator because SSH may disappear.
    """
    before = json.loads(Path(before_path).read_text())
    robots, _ = load_config()
    matches = [r for r in robots['robots'] if r.get('robot_id') == robot_id]
    if len(matches) != 1 or before.get('robot_id') != robot_id:
        raise ValueError('robot identity does not match baseline')
    r = matches[0]
    if socket.gethostname() != before.get('observed_hostname') or r.get('hostname') != socket.gethostname():
        raise ValueError('hostname does not match baseline and manifest')
    observed_serial = Path('/proc/device-tree/serial-number').read_text().strip('\x00').strip()
    if not observed_serial or observed_serial != r.get('serial') or \
            observed_serial != before.get('observed_serial'):
        raise ValueError('serial does not match baseline and manifest')
    iface = r.get('wfd_interface')
    if not iface:
        raise ValueError('WFD interface is not verified')
    uuid = before['commands']['active_connection_uuid'].get('output', '').strip()
    if not uuid or before['commands']['active_connection_uuid'].get('returncode') != 0:
        raise ValueError('baseline has no valid NetworkManager UUID')
    current = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', iface)
    if current['output'] != uuid:
        changed = run('nmcli', '--wait', '35', 'connection', 'up', 'uuid', uuid,
                      'ifname', iface, timeout=45)
        if changed['returncode'] != 0:
            raise RuntimeError(f'restore failed: {changed["output"]}')
    verified = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', iface)
    if verified['output'] != uuid:
        raise RuntimeError('management profile UUID did not return')
    return {'restored': True, 'robot_id': robot_id, 'interface': iface,
            'management_uuid': uuid, 'utc_unix_s': time.time()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robots-config', default=str(ROOT / 'config/robots.yaml'),
                   help='identity manifest; use config/pi_pilot.yaml for Pi-only inventory')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('validate-config')
    s = sub.add_parser('inventory')
    s.add_argument('--robot-id', required=True)
    s.add_argument('--output', required=True)
    s = sub.add_parser('audit-restore')
    s.add_argument('--before', required=True)
    s.add_argument('--after', required=True)
    s.add_argument('--output', required=True)
    s = sub.add_parser('restore-radio')
    s.add_argument('--robot-id', required=True)
    s.add_argument('--before', required=True)
    s.add_argument('--output', required=True)
    s.add_argument('--apply', action='store_true', help='required; changes Wi-Fi on this robot')
    a = p.parse_args()
    robots, arena = load_config(a.robots_config)
    if a.command == 'validate-config':
        issues = config_audit(robots, arena)
        print(json.dumps({'ready': not issues, 'issues': issues}, indent=2))
        return 0 if not issues else 2
    if a.command == 'restore-radio':
        if not a.apply:
            print('No radio changes. Pass --apply only on the matching robot with an independent watchdog.')
            return 2
        result = restore_radio(a.before, a.robot_id)
        print(save_json(a.output, result))
        return 0
    if a.command == 'inventory':
        result = inventory(a.robot_id, robots)
    else:
        result = restore_audit(a.before, a.after)
    print(save_json(a.output, result))
    return 0 if (result.get('passed') or result.get('ready_for_radio_trial') or
                 result.get('inventory_complete')) else 2


if __name__ == '__main__':
    sys.exit(main())
