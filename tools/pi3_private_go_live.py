#!/usr/bin/env python3
"""Time-bounded private WFD GO on uoc-03, with independent management restore."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

BASE = Path('/home/uoc-03/DPGR_TB4')
STATE = BASE / 'state/pi3-private-go.json'
CONFIG = BASE / 'state/pi3-private-go.conf'
CONTROL = Path('/run/dpgr-pi3-go')
SOURCE = BASE / 'tools/pi3_private_go_live.py'


def run(*args, timeout=20, check=True):
    p = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f'{args[0]}: {(p.stderr or p.stdout).strip()[:220]}')
    return p.stdout.strip()


def wpa(interface, *args, check=True):
    answer = run('wpa_cli', '-p', str(CONTROL), '-i', interface, *args, check=check)
    if check and answer.startswith(('FAIL', 'UNKNOWN COMMAND')):
        raise RuntimeError(f'wpa_cli {args[0]}: {answer[:120]}')
    return answer


def group():
    current = None
    for line in run('iw', 'dev').splitlines():
        item = line.strip()
        if item.startswith('Interface '):
            current = item.split(maxsplit=1)[1]
        elif item == 'type P2P-GO' and current and re.fullmatch(r'p2p-wlan0-\d+', current):
            return current
    return None


def wait_control(interface, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if wpa(interface, 'ping', check=False) == 'PONG':
            return
        time.sleep(.3)
    raise RuntimeError(f'private control socket missing: {interface}')


def stop():
    if not STATE.exists():
        print(json.dumps({'event': 'NO_OWNED_PRIVATE_GO'}), flush=True)
        return
    state = json.loads(STATE.read_text())
    wpa_unit = state.get('wpa_unit')
    if isinstance(wpa_unit, str) and re.fullmatch(r'dpgr-pi3-wpa-[0-9a-f]{10}\.service', wpa_unit):
        run('systemctl', 'stop', wpa_unit, timeout=25, check=False)
    pid = state.get('pid')
    if type(pid) is int and pid > 1:
        try:
            cmd = Path(f'/proc/{pid}/cmdline').read_bytes()
            if b'wpa_supplicant' in cmd and str(CONFIG).encode() in cmd:
                os.kill(pid, signal.SIGTERM)
        except (FileNotFoundError, ProcessLookupError):
            pass
    time.sleep(1)
    shared = run('systemctl', 'start', 'wpa_supplicant.service', timeout=35,
                 check=False)
    run('nmcli', 'device', 'set', 'wlan0', 'managed', 'yes', check=False)
    run('nmcli', 'device', 'set', 'p2p-dev-wlan0', 'managed', 'yes', check=False)
    uuid = state.get('management_uuid')
    if uuid and re.fullmatch(r'[0-9a-f-]{36}', uuid):
        run('nmcli', '--wait', '35', 'connection', 'up', 'uuid', uuid,
            'ifname', 'wlan0', timeout=45, check=False)
    current_ip = run('ip', '-4', '-brief', 'address', 'show', 'dev', 'wlan0', check=False)
    recovered = state.get('management_ip') in current_ip
    state['restore_utc_ns'] = time.time_ns()
    state['restore_wlan'] = current_ip
    state['restore_ok'] = recovered
    STATE.with_suffix('.restore.json').write_text(json.dumps(state, indent=2) + '\n')
    if recovered:
        STATE.unlink(missing_ok=True)
    print(json.dumps({'event': 'GO_STOPPED', 'restored': recovered,
                      'wlan': current_ip}), flush=True)


def start(run_id, seconds, frequency):
    if os.geteuid() != 0:
        raise RuntimeError('start requires sudo')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', run_id):
        raise ValueError('invalid run-id')
    if STATE.exists() or group():
        raise RuntimeError('another WFD group or reservation is active')
    uuid = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'wlan0')
    management_ip = run('ip', '-4', '-brief', 'address', 'show', 'dev', 'wlan0')
    match = re.search(r'\b(\d+\.\d+\.\d+\.\d+)/\d+\b', management_ip)
    if not re.fullmatch(r'[0-9a-f-]{36}', uuid) or not match:
        raise RuntimeError('uoc-03 management Wi-Fi not ready')
    name = 'DPGR-' + hashlib.sha256((run_id + ':R2').encode()).hexdigest()[:16]
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = {'run_id': run_id, 'go_id': 'R2', 'device_name': name,
             'management_uuid': uuid, 'management_ip': match.group(1),
             'pid': None, 'created_utc_ns': time.time_ns()}
    STATE.write_text(json.dumps(state, indent=2) + '\n')
    unit = 'dpgr-pi3-private-' + hashlib.sha256(run_id.encode()).hexdigest()[:10]
    wpa_unit = 'dpgr-pi3-wpa-' + hashlib.sha256(run_id.encode()).hexdigest()[:10] + '.service'
    try:
        run('systemd-run', '--quiet', '--collect', '--unit=' + unit + '-restore',
            '--on-active=' + str(seconds + 30) + 's',
            '--timer-property=AccuracySec=1s', '--property=TimeoutStartSec=120s',
            '/usr/bin/python3', str(SOURCE), 'stop')
        if run('systemctl', 'is-active', unit + '-restore.timer', check=False) != 'active':
            raise RuntimeError('restore timer not active')
        run('nmcli', 'device', 'set', 'p2p-dev-wlan0', 'managed', 'no')
        run('nmcli', 'device', 'set', 'wlan0', 'managed', 'no')
        run('systemctl', 'stop', 'wpa_supplicant.service', timeout=25)
        CONTROL.mkdir(mode=0o700, exist_ok=True)
        CONFIG.write_text('ctrl_interface=' + str(CONTROL) + '\nupdate_config=0\n'
                          'device_name=' + name + '\ndevice_type=1-0050F204-1\n'
                          'p2p_group_idle=0\n')
        CONFIG.chmod(0o600)
        # Keep the radio process in its own systemd service. If it inherits
        # the short-lived launcher unit, systemd kills it when start() exits.
        run('systemd-run', '--quiet', '--collect', '--unit=' + wpa_unit.removesuffix('.service'),
            '/usr/sbin/wpa_supplicant', '-i', 'wlan0', '-D', 'nl80211',
            '-c', str(CONFIG), timeout=15)
        if run('systemctl', 'is-active', wpa_unit, check=False) != 'active':
            raise RuntimeError('private wpa_supplicant service did not remain active')
        state['wpa_unit'] = wpa_unit
        STATE.write_text(json.dumps(state, indent=2) + '\n')
        wait_control('wlan0', 15)
        wait_control('p2p-dev-wlan0', 10)
        answer = wpa('wlan0', 'p2p_group_add', 'freq=' + str(frequency))
        if answer != 'OK':
            raise RuntimeError('P2P_GROUP_ADD rejected: ' + answer[:120])
        deadline = time.monotonic() + 20
        interface = None
        while time.monotonic() < deadline:
            interface = group()
            if interface:
                break
            time.sleep(.3)
        if not interface:
            raise RuntimeError('private GO interface did not appear')
        wait_control(interface, 10)
        run('ip', '-4', 'address', 'replace', '10.77.1.1/24', 'dev', interface)
        wpa(interface, 'wps_pbc')
        state['interface'] = interface
        STATE.write_text(json.dumps(state, indent=2) + '\n')
        print(json.dumps({'event': 'PRIVATE_GO_READY', 'interface': interface,
                          'run_id': run_id, 'device_name': name,
                          'frequency_mhz': frequency}), flush=True)
    except Exception:
        stop()
        raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='action', required=True)
    s = sub.add_parser('start')
    s.add_argument('--run-id', required=True)
    s.add_argument('--seconds', type=int, default=900)
    s.add_argument('--frequency-mhz', type=int, default=5200)
    sub.add_parser('stop')
    sub.add_parser('status')
    a = p.parse_args()
    if a.action == 'start':
        if not 60 <= a.seconds <= 3600:
            p.error('seconds must be 60..3600')
        start(a.run_id, a.seconds, a.frequency_mhz)
    elif a.action == 'stop':
        if os.geteuid() != 0:
            p.error('stop requires sudo')
        stop()
    else:
        print(json.dumps({'group': group(),
                          'reservation': json.loads(STATE.read_text()) if STATE.exists() else None}))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        raise SystemExit(1)
