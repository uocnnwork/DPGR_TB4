#!/usr/bin/env python3
"""Join R2 as a genuine Wi-Fi Direct P2P Client with exclusive laptop radio control."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import time

IFACE = 'wlp0s20f3'
CONTROL = Path('/run/dpgr-laptop-p2p')
CONFIG = Path('/tmp/dpgr-laptop-p2p.conf')
RESTORE = Path('/tmp/dpgr-laptop-p2p-restore.sh')


def run(*args, timeout=25, check=True):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f'{args[0]} exited {p.returncode}: {p.stderr[-250:]}')
    return p.stdout.strip()


def ctl(*args, check=True):
    return run('wpa_cli', '-p', str(CONTROL), '-i', 'p2p-dev-wlp0s20', *args,
               check=check)


def peer_address(expected, timeout):
    ctl('P2P_FIND', 'freq=5200')
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # wpa_cli exits 255 when the peer list is still empty during scanning.
        for mac in ctl('P2P_PEERS', check=False).splitlines():
            if not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac):
                continue
            if f'device_name={expected}' in ctl('P2P_PEER', mac).splitlines():
                return mac
        time.sleep(2)
    raise TimeoutError(f'R2 P2P peer {expected} not discovered')


def group_interface(timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for name in run('ls', str(CONTROL)).splitlines():
            if not re.fullmatch(r'p2p-wlp0s20-\d+', name):
                continue
            status = run('wpa_cli', '-p', str(CONTROL), '-i', name, 'STATUS', check=False)
            if 'wpa_state=COMPLETED' in status:
                return name
        time.sleep(1)
    raise TimeoutError('P2P group did not remain associated')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run_dir', type=Path)
    p.add_argument('--watchdog-s', type=int, default=1800)
    a = p.parse_args()
    if os.geteuid() != 0:
        p.error('run with sudo; P2P radio requires exclusive root control')
    if not 120 <= a.watchdog_s <= 86400:
        p.error('watchdog must be 120..86400 seconds')
    info = json.loads((a.run_dir / 'laptop-p2p.json').read_text())
    uuid = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', IFACE)
    if not re.fullmatch(r'[0-9a-f-]{36}', uuid):
        p.error('laptop management Wi-Fi profile is not active')
    RESTORE.write_text(
        '#!/usr/bin/env bash\nset +e\n'
        'pkill -f "^wpa_supplicant.*dpgr-laptop-p2p.conf" || true\n'
        'systemctl start wpa_supplicant.service\n'
        f'nmcli device set {IFACE} managed yes\n'
        'nmcli device set p2p-dev-wlp0s20f3 managed yes\n'
        f'nmcli --wait 35 connection up uuid {uuid} ifname {IFACE}\n')
    RESTORE.chmod(0o700)
    CONFIG.write_text('ctrl_interface=' + str(CONTROL) + '\nupdate_config=0\n'
                      'device_name=DPGR-LAPTOP\ndevice_type=1-0050F204-1\n'
                      'p2p_group_idle=0\n')
    CONFIG.chmod(0o600)
    unit = f'dpgr-laptop-p2p-restore-{int(time.time())}'
    run('systemd-run', '--quiet', '--collect', '--unit=' + unit,
        f'--on-active={a.watchdog_s}s', '--timer-property=AccuracySec=1s',
        '/bin/bash', str(RESTORE))
    print(json.dumps({'event': 'RESTORE_WATCHDOG_ARMED', 'after_s': a.watchdog_s}), flush=True)
    try:
        run('nmcli', 'device', 'set', 'p2p-dev-wlp0s20f3', 'managed', 'no')
        run('nmcli', 'device', 'set', IFACE, 'managed', 'no')
        run('systemctl', 'stop', 'wpa_supplicant.service')
        CONTROL.mkdir(mode=0o700, exist_ok=True)
        run('wpa_supplicant', '-B', '-dd', '-f', '/tmp/dpgr-laptop-p2p.log',
            '-i', IFACE, '-D', 'nl80211', '-c', str(CONFIG))
        ready = False
        for _ in range(50):
            if (CONTROL / 'p2p-dev-wlp0s20').exists():
                ready = True
                break
            time.sleep(.2)
        if not ready:
            raise RuntimeError('private P2P control socket did not appear')
        mac = peer_address(info['go_device_name'], 65)
        print(json.dumps({'event': 'GO_DISCOVERED', 'p2p_device_address': mac}), flush=True)
        if ctl('P2P_CONNECT', mac, 'pbc', 'join', 'freq=5200') != 'OK':
            raise RuntimeError('P2P_CONNECT rejected')
        interface = group_interface(35)
        run('ip', 'link', 'set', interface, 'up')
        run('ip', 'address', 'replace', info['laptop_ip'], 'dev', interface)
        route = run('ip', '-4', 'route', 'get', '10.77.1.1')
        if '10.77.1.100' not in route or interface not in route:
            raise RuntimeError('GO route does not use WFD group: ' + route)
        status = run('curl', '--fail', '--silent', '--max-time', '5',
                     'http://10.77.1.1:8088/status', timeout=8)
        print(json.dumps({'event': 'P2P_LIVE_VIEW_READY', 'interface': interface,
                          'route': route, 'status': json.loads(status),
                          'url': info['url']}), flush=True)
    except Exception:
        run('systemctl', 'stop', unit + '.timer', check=False)
        run('/bin/bash', str(RESTORE), timeout=60, check=False)
        raise


if __name__ == '__main__':
    main()
