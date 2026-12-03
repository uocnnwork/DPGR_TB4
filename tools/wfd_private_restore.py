#!/usr/bin/env python3
"""Independent, idempotent restore of the management Wi-Fi after private WFD.

The timer running this script is armed before wlan0 is released. All durable
state is under ~/DPGR_TB4; only transient radio ownership changes systemwide.
"""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import shutil
import subprocess
import time
from txpower_restore import restore_dbm

BASE = Path('/home/ubuntu/DPGR_TB4')


def run(*argv, timeout=25):
    try:
        p = subprocess.run(argv, text=True, capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()[-1000:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, type(exc).__name__


def restore(path):
    path = Path(path).resolve()
    if not path.is_relative_to(BASE / 'state'):
        raise ValueError('session manifest must be in DPGR_TB4/state')
    data = json.loads(path.read_text())
    if not re.fullmatch(r'[0-9a-fA-F-]{36}', data['management_uuid']):
        raise ValueError('invalid management UUID')
    if data['interface'] != 'wlan0' or data['control_dir'][:10] != '/run/dpgr-':
        raise ValueError('unexpected radio ownership manifest')
    if data.get('serial') != Path('/proc/device-tree/serial-number').read_text().strip('\x00\n'):
        raise ValueError('robot serial mismatch')
    result = {'run_id': data['run_id'], 'robot_id': data['robot_id'],
              'started_utc_ns': time.time_ns(), 'steps': {}}
    pid = data.get('supplicant_pid')
    if type(pid) is int and pid > 1:
        try:
            cmdline = Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\0', b' ')
            if b'wpa_supplicant' in cmdline and str(path.parent).encode() in cmdline:
                os.kill(pid, signal.SIGTERM)
                result['private_supplicant_signalled'] = True
        except (FileNotFoundError, ProcessLookupError):
            pass
    for attempt in range(20):
        if not pid or not Path(f'/proc/{pid}').exists():
            break
        time.sleep(.1)
    result['steps']['shared_supplicant'] = run('systemctl', 'start',
                                               'wpa_supplicant.service')
    result['steps']['wlan_managed'] = run('nmcli', 'device', 'set', 'wlan0', 'managed', 'yes')
    result['steps']['p2p_managed'] = run('nmcli', 'device', 'set',
                                        'p2p-dev-wlan0', 'managed', 'yes')
    uuid = data['management_uuid']
    current = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'wlan0')[1]
    if current != uuid:
        result['steps']['profile_up'] = run('nmcli', '--wait', '35', 'connection',
                                            'up', 'uuid', uuid, 'ifname', 'wlan0',
                                            timeout=45)
    for _ in range(3):
        uuid_after = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'wlan0')
        ip_after = run('ip', '-j', '-4', 'address', 'show', 'dev', 'wlan0')
        if uuid_after == (0, uuid) and data['management_ip'] in ip_after[1]:
            break
        time.sleep(2)
    result['steps']['uuid_after'] = uuid_after
    result['steps']['ipv4_after'] = ip_after
    try:
        result['txpower'] = restore_dbm(data['txpower_dbm'])
    except (KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        result['txpower'] = {'verified': False, 'error': type(exc).__name__}
    result['verified'] = (uuid_after == (0, uuid) and
                          data['management_ip'] in ip_after[1] and
                          result['txpower']['verified'])
    control_dir = Path(data['control_dir'])
    if result['verified'] and control_dir.is_dir():
        shutil.rmtree(control_dir)
    result['finished_utc_ns'] = time.time_ns()
    path.with_suffix('.restore.json').write_text(json.dumps(result, indent=2) + '\n')
    marker = BASE / 'state' / 'private-wfd-active.json'
    if result['verified'] and marker.exists():
        try:
            if json.loads(marker.read_text()).get('manifest') == str(path):
                marker.unlink()
        except (OSError, ValueError):
            pass
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('manifest')
    args = parser.parse_args()
    output = restore(args.manifest)
    print(json.dumps({'verified': output['verified'], 'robot_id': output['robot_id']}))
    raise SystemExit(0 if output['verified'] else 2)
