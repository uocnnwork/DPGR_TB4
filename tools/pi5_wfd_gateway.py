#!/usr/bin/env python3
"""Pi5 WFD Client and Ethernet live-view gateway for a robot GO."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

ROOT = Path('/home/pi5/DPGR_TB4')
STATE = ROOT / 'state/pi5-wfd-gateway.json'
SOURCE = ROOT / 'src/DPGR_TB4/tools/pi5_wfd_gateway.py'
CLIENT_IP = '10.77.1.100/24'
GO_IP = '10.77.1.1'
MAC = re.compile(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\Z')


def run(*argv, timeout=12, check=True):
    result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f'{argv[0]} failed: {(result.stderr or result.stdout).strip()[:240]}')
    return result.stdout.strip()


def wpa(interface, *args, check=True):
    answer = run('wpa_cli', '-i', interface, *args, check=check)
    if check and answer.startswith(('FAIL', 'UNKNOWN COMMAND')):
        raise RuntimeError(f'wpa_cli {args[0]}: {answer[:160]}')
    return answer


def groups():
    current, result = None, {}
    for line in run('iw', 'dev').splitlines():
        item = line.strip()
        if item.startswith('Interface '):
            current = item.split(maxsplit=1)[1]
        elif (item.startswith('type ') and item != 'type P2P-device' and
              current and re.fullmatch(r'p2p-wlan0-\d+', current)):
            result[current] = item.removeprefix('type ')
    return result


def wired_ready():
    route = json.loads(run('ip', '-j', '-4', 'route', 'get', '192.168.250.1'))[0]
    if route.get('dev') != 'eth0' or route.get('prefsrc') != '192.168.250.2':
        raise RuntimeError('Pi5 wired route to peer is not 192.168.250.2 on eth0')
    run('ping', '-c', '2', '-W', '1', '192.168.250.1', timeout=5)
    with urllib.request.urlopen('http://192.168.250.2:8088/status', timeout=3) as response:
        if response.status != 200:
            raise RuntimeError('Pi5 frame receiver is not healthy')


def device_name(run_id, node_id):
    return 'DPGR-' + hashlib.sha256((run_id + ':' + node_id).encode()).hexdigest()[:16]


def discover_go(name, seconds, frequency):
    deadline, next_find = time.monotonic() + seconds, 0.0
    while time.monotonic() < deadline:
        now = time.monotonic()
        if now >= next_find:
            # The GO may listen for P2P discovery on a social channel even
            # when its group operates on ``frequency``. Scan all channels;
            # reserve the frequency restriction for the actual join.
            wpa('p2p-dev-wlan0', 'p2p_find')
            next_find = now + 20
        for address in wpa('p2p-dev-wlan0', 'p2p_peers', check=False).splitlines():
            address = address.lower().strip()
            if MAC.fullmatch(address):
                record = wpa('p2p-dev-wlan0', 'p2p_peer', address, check=False)
                if f'device_name={name}' in record.splitlines():
                    return address
        time.sleep(1)
    raise RuntimeError(f'GO {name} was not discovered within {seconds}s')


def wait_for_client(seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        for interface, role in groups().items():
            status = wpa(interface, 'status', check=False)
            if role in ('P2P-client', 'managed') and 'wpa_state=COMPLETED' in status:
                return interface
        time.sleep(.5)
    raise RuntimeError('P2P Client association did not complete')


def stop():
    if not STATE.exists():
        print(json.dumps({'event': 'NO_OWNED_WFD_GROUP'}))
        return
    state = json.loads(STATE.read_text())
    unit = 'dpgr-pi5-wfd-' + hashlib.sha256(state['run_id'].encode()).hexdigest()[:10]
    if state.get('transport') == 'ethernet':
        run('systemctl', 'stop', unit + '-restore.timer', check=False)
        STATE.unlink(missing_ok=True)
        print(json.dumps({'event': 'WIRED_OBSERVER_STOPPED', 'run_id': state['run_id']}))
        return
    interface = state.get('group_interface')
    if interface is None and len(groups()) == 1:
        interface = next(iter(groups()))
    if interface and interface in groups():
        run('wpa_cli', '-i', 'p2p-dev-wlan0', 'p2p_group_remove', interface, check=False)
    run('wpa_cli', '-i', 'p2p-dev-wlan0', 'p2p_stop_find', check=False)
    run('wpa_cli', '-i', 'wlan0', 'reconnect', check=False)
    run('systemctl', 'stop', unit + '-restore.timer', check=False)
    STATE.unlink(missing_ok=True)
    print(json.dumps({'event': 'WFD_CLIENT_STOPPED', 'interface': interface}))


def stop_pilot(run_id):
    """Stop the robot group through its current GO, then release Pi5."""
    state = json.loads(STATE.read_text())
    if state.get('run_id') != run_id or not state.get('group_interface'):
        raise RuntimeError('pilot run is not the active Pi5 WFD group')
    token = (ROOT / 'state/pi5-live-token').read_text().strip()
    go_address = state.get('go_address', GO_IP)
    request = urllib.request.Request('http://' + go_address + ':42372/pilot/stop',
        data=json.dumps({'run_id': run_id}).encode(), method='POST',
        headers={'Content-Type': 'application/json', 'X-DPGR-Token': token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=20) as response:
        result = json.load(response)
    print(json.dumps({'event': 'PILOT_STOP_SENT', 'robots': result}), flush=True)
    time.sleep(8)
    stop()


def start_wired_observer(run_id, go_id):
    """Reserve Pi5's Ethernet gallery without changing its management Wi-Fi."""
    if os.geteuid() != 0:
        raise RuntimeError('start-wired-observer requires sudo')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', run_id):
        raise ValueError('run-id must be 1..48 simple characters')
    if not re.fullmatch(r'R[1-5]', go_id):
        raise ValueError('go-id must be one of R1..R5')
    if STATE.exists() or groups():
        raise RuntimeError('Pi5 observer reservation or WFD group already exists')
    wired_ready()
    state = {'run_id': run_id, 'go_id': go_id, 'role': 'OBSERVER',
             'transport': 'ethernet', 'group_interface': 'eth0',
             'go_address': '192.168.250.1', 'manual_stop': True,
             'started_utc_ns': time.time_ns()}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + '\n')
    unit = 'dpgr-pi5-wfd-' + hashlib.sha256(run_id.encode()).hexdigest()[:10]
    try:
        run('systemd-run', '--quiet', '--collect', '--unit=' + unit + '-restore',
            '--on-active=10800s', '--timer-property=AccuracySec=1s',
            '/usr/bin/python3', str(SOURCE), 'stop')
        if run('systemctl', 'is-active', unit + '-restore.timer', check=False) != 'active':
            raise RuntimeError('wired observer restore timer did not arm')
    except Exception:
        STATE.unlink(missing_ok=True)
        raise
    print(json.dumps({'event': 'WIRED_OBSERVER_READY', **state}))


def start_client(run_id, go_id, duration, discovery, frequency,
                 manual_stop=False, default_tx_power=False):
    if os.geteuid() != 0:
        raise RuntimeError('start-client requires sudo')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', run_id):
        raise ValueError('run-id must be 1..48 simple characters')
    if not re.fullmatch(r'R[1-5]', go_id):
        raise ValueError('go-id must be one of R1..R5')
    if STATE.exists() or groups():
        raise RuntimeError('a WFD group or Pi5 client reservation already exists')
    wired_ready()
    if wpa('p2p-dev-wlan0', 'ping') != 'PONG':
        raise RuntimeError('Pi5 P2P control socket is unavailable')
    name = device_name(run_id, go_id)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = {'run_id': run_id, 'go_id': go_id, 'expected_go_device_name': name,
             'role': 'CLIENT', 'group_interface': None,
             'started_utc_ns': time.time_ns(),
             'restore_after_s': 10800 if manual_stop else duration + 30,
             'manual_stop': manual_stop}
    STATE.write_text(json.dumps(state, indent=2) + '\n')
    unit = 'dpgr-pi5-wfd-' + hashlib.sha256(run_id.encode()).hexdigest()[:10]
    try:
        # A previous failed join can leave its harmless recovery timer loaded.
        run('systemctl', 'stop', unit + '-restore.timer', check=False)
        run('systemd-run', '--quiet', '--collect', '--unit=' + unit + '-restore',
            '--on-active=' + str(10800 if manual_stop else duration + 30) + 's',
            '--timer-property=AccuracySec=1s', '/usr/bin/python3', str(SOURCE), 'stop')
        if run('systemctl', 'is-active', unit + '-restore.timer', check=False) != 'active':
            raise RuntimeError('independent WFD restore timer did not arm')
        if default_tx_power:
            run('iw', 'phy', 'phy0', 'set', 'txpower', 'auto')
            power = re.search(r'(?m)^\s*txpower\s+([0-9]+(?:\.[0-9]+)?)\s+dBm\s*$',
                              run('iw', 'dev', 'wlan0', 'info'))
            if not power:
                raise RuntimeError('Pi5 automatic TX power readback unavailable')
            state['tx_power_mode'] = 'auto'
            state['tx_power_observed_dbm'] = float(power.group(1))
            STATE.write_text(json.dumps(state, indent=2) + '\n')
        wpa('wlan0', 'disconnect')
        wpa('p2p-dev-wlan0', 'set', 'device_name', device_name(run_id, 'P3'))
        address = discover_go(name, discovery, frequency)
        state['go_p2p_device_mac'] = address
        STATE.write_text(json.dumps(state, indent=2) + '\n')
        answer = wpa('p2p-dev-wlan0', 'p2p_connect', address, 'pbc',
                     'persistent', 'join', 'freq=' + str(frequency))
        if answer != 'OK':
            raise RuntimeError('GO rejected P2P_CONNECT: ' + answer[:120])
        interface = wait_for_client(45)
        run('ip', 'link', 'set', interface, 'up')
        run('ip', '-4', 'address', 'replace', CLIENT_IP, 'dev', interface)
        route = json.loads(run('ip', '-j', '-4', 'route', 'get', GO_IP))[0]
        if route.get('dev') != interface or route.get('prefsrc') != CLIENT_IP.split('/')[0]:
            raise RuntimeError('GO route does not use the Pi5 P2P Client interface')
        run('ping', '-I', interface, '-c', '2', '-W', '2', GO_IP, timeout=7)
        state['group_interface'] = interface
        STATE.write_text(json.dumps(state, indent=2) + '\n')
        print(json.dumps({'event': 'WFD_CLIENT_READY', 'interface': interface,
                          'address': CLIENT_IP, 'go_id': go_id, 'go_mac': address,
                          'go_address': GO_IP, 'restore_timer': unit + '-restore.timer'}))
    except Exception:
        for interface in groups():
            run('wpa_cli', '-i', 'p2p-dev-wlan0', 'p2p_group_remove', interface, check=False)
        run('wpa_cli', '-i', 'p2p-dev-wlan0', 'p2p_stop_find', check=False)
        run('wpa_cli', '-i', 'wlan0', 'reconnect', check=False)
        STATE.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    start = sub.add_parser('start-client')
    start.add_argument('--run-id', required=True)
    start.add_argument('--go-id', required=True)
    start.add_argument('--duration-s', type=int, default=600)
    start.add_argument('--manual-stop', action='store_true')
    start.add_argument('--discovery-s', type=int, default=65)
    start.add_argument('--frequency-mhz', type=int, default=5200)
    start.add_argument('--default-tx-power', action='store_true')
    wired = sub.add_parser('start-wired-observer')
    wired.add_argument('--run-id', required=True)
    wired.add_argument('--go-id', required=True)
    sub.add_parser('stop')
    stop_cmd = sub.add_parser('stop-pilot')
    stop_cmd.add_argument('--run-id', required=True)
    sub.add_parser('status')
    args = parser.parse_args()
    if args.action == 'start-client':
        if not (args.manual_stop and args.duration_s == 0) and not 60 <= args.duration_s <= 3600:
            parser.error('duration-s must be 60..3600')
        if not 10 <= args.discovery_s <= 180:
            parser.error('discovery-s must be 10..180')
        start_client(args.run_id, args.go_id, args.duration_s,
                     args.discovery_s, args.frequency_mhz, args.manual_stop,
                     args.default_tx_power)
    elif args.action == 'start-wired-observer':
        start_wired_observer(args.run_id, args.go_id)
    elif args.action in ('stop', 'stop-pilot'):
        if os.geteuid() != 0:
            parser.error('stop requires sudo')
        if args.action == 'stop-pilot':
            stop_pilot(args.run_id)
        else:
            stop()
    else:
        print(json.dumps({'wired': run('ip', '-4', '-brief', 'address', 'show', 'eth0'),
                          'group_interfaces': groups(),
                          'reservation': json.loads(STATE.read_text()) if STATE.exists() else None,
                          'live_service': run('systemctl', 'is-active',
                                              'dpgr-pi5-live.service', check=False)}))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        raise SystemExit(1)
