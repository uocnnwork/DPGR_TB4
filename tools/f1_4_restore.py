#!/usr/bin/env python3
"""One-shot, SSH-independent radio restore for a bounded DPGR WFD trial.

Invoked as root by a transient systemd timer. All evidence is written under
the robot's ~/DPGR_TB4 folder; no persistent system service is installed.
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
IW = shutil.which('iw') or str(BASE / 'pi_wfd_verify/bin/iw')


def command(*argv, timeout=20):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return {'rc': p.returncode, 'out': (p.stdout + p.stderr)[-1000:]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'rc': None, 'out': type(exc).__name__}


def restore(baseline_path):
    baseline_path = Path(baseline_path).resolve()
    if not baseline_path.is_relative_to(BASE / 'state'):
        raise ValueError('baseline must be inside DPGR_TB4/state')
    baseline = json.loads(baseline_path.read_text())
    serial = Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
    if serial != baseline['serial'] or not re.fullmatch(r'R[1-5]', baseline['robot_id']):
        raise ValueError('robot identity mismatch')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', baseline['run_id']):
        raise ValueError('invalid run identity')
    uuid = baseline['management_uuid']
    if not re.fullmatch(r'[0-9a-fA-F-]{36}', uuid):
        raise ValueError('invalid baseline management UUID')
    result = {'robot_id': baseline['robot_id'], 'run_id': baseline['run_id'],
              'serial': serial, 'started_utc_ns': time.time_ns(), 'commands': {}}
    pidfile = Path('/tmp') / f'dpgr-{baseline["run_id"]}-{baseline["robot_id"]}.pid'
    if pidfile.exists():
        try:
            pid = int(pidfile.read_text())
            cmdline = Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\0', b' ')
            owned = (os.getpgid(pid) == pid and b'dpgr.launch.py' in cmdline and
                     baseline['run_id'].encode() in cmdline and
                     baseline['robot_id'].encode() in cmdline)
            if owned:
                os.killpg(pid, signal.SIGTERM)
                for _ in range(30):
                    if not Path(f'/proc/{pid}').exists():
                        break
                    time.sleep(.1)
            result['agent_signal_sent'] = owned
        except (ValueError, OSError, ProcessLookupError):
            result['agent_signal_sent'] = False
    result['commands']['stop_find'] = command('wpa_cli', '-p', '/run/wpa_supplicant',
                                             '-i', 'p2p-dev-wlan0', 'p2p_stop_find')
    result['commands']['cancel'] = command('wpa_cli', '-p', '/run/wpa_supplicant',
                                          '-i', 'p2p-dev-wlan0', 'p2p_cancel')
    initial_iw = command(IW, 'dev')
    interfaces = initial_iw['out']
    before = set(baseline.get('p2p_interfaces_before', []))
    created = [name for name in re.findall(r'(?m)^\s*Interface (p2p-[\w.-]+)\s*$', interfaces)
               if name not in before]
    for name in created:
        result['commands']['remove_' + name] = command(
            'wpa_cli', '-p', '/run/wpa_supplicant', '-i', 'p2p-dev-wlan0',
            'p2p_group_remove', name)
        if name in command(IW, 'dev')['out']:
            result['commands']['delete_' + name] = command(IW, 'dev', name, 'del')
    result['commands']['p2p_managed'] = command('nmcli', 'device', 'set',
                                                'p2p-dev-wlan0', 'managed', 'yes')
    result['commands']['wlan_managed'] = command('nmcli', 'device', 'set',
                                                 'wlan0', 'managed', 'yes')
    current = command('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'wlan0')
    if current['out'].strip() != uuid:
        result['commands']['up'] = command('nmcli', '--wait', '35', 'connection',
                                          'up', 'uuid', uuid, 'ifname', 'wlan0', timeout=45)
    result['commands']['uuid_after'] = command('nmcli', '-g', 'GENERAL.CON-UUID',
                                               'device', 'show', 'wlan0')
    # NetworkManager can restore the profile UUID before DHCP assigns IPv4.
    # Observe the address for a bounded interval instead of recording a false
    # restore failure at the first empty snapshot.
    deadline = time.monotonic() + 30
    while True:
        ipv4 = command('ip', '-j', '-4', 'addr', 'show', 'dev', 'wlan0')
        if baseline['management_ip'] in ipv4['out'] or time.monotonic() >= deadline:
            break
        time.sleep(1)
    result['commands']['ipv4_after'] = ipv4
    final_iw = command(IW, 'dev')
    remaining = final_iw['out']
    result['iw_verified'] = initial_iw['rc'] == 0 and final_iw['rc'] == 0
    result['new_p2p_interfaces_remaining'] = [name for name in created if name in remaining]
    if 'txpower_dbm' in baseline:
        try:
            result['txpower'] = restore_dbm(baseline['txpower_dbm'])
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            result['txpower'] = {'verified': False, 'error': type(exc).__name__}
    else:
        # Historical trial manifests did not snapshot TX power. Keep their
        # radio-connectivity result usable, but do not call TX restoration proven.
        result['txpower'] = {'verified': False, 'error': 'baseline_missing'}
    result['passed'] = (result['iw_verified'] and
                        not result['new_p2p_interfaces_remaining'] and
                        result['commands']['uuid_after']['rc'] == 0 and
                        result['commands']['uuid_after']['out'].strip() == uuid and
                        baseline['management_ip'] in
                        result['commands']['ipv4_after']['out'] and
                        ('txpower_dbm' not in baseline or result['txpower']['verified']))
    # The worker normally gives its root-created spool back to ubuntu on exit.
    # A watchdog/forced stop can bypass that finally block. Keep artifacts
    # private (mode 700/600), but make this run readable over ubuntu SFTP.
    artifacts = [BASE / 'spool' / baseline['run_id'] / baseline['robot_id'],
                 BASE / 'logs' / baseline['run_id'] / baseline['robot_id'],
                 BASE / 'logs' / baseline['run_id'] /
                 (baseline['robot_id'] + '.worker.log')]
    existing = [path for path in artifacts if path.exists() and not path.is_symlink()]
    result['commands']['release_artifacts'] = (
        command('chown', '-R', 'ubuntu:ubuntu', *(str(path) for path in existing))
        if existing else {'rc': 0, 'out': 'no artifacts yet'})
    result['passed'] &= result['commands']['release_artifacts']['rc'] == 0
    result['finished_utc_ns'] = time.time_ns()
    output = baseline_path.with_suffix('.restore.json')
    output.write_text(json.dumps(result, indent=2) + '\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('baseline')
    args = parser.parse_args()
    report = restore(args.baseline)
    print(json.dumps({'passed': report['passed'], 'robot_id': report['robot_id']}))
    raise SystemExit(0 if report['passed'] else 2)
