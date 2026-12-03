#!/usr/bin/env python3
"""Bounded two-Pi pilot of the main DPGR radio's PBC/invitation commands.

This exercises ``dpgr_tb4.radio.WpaControl`` without ROS or robot motion.  It
never edits a management network profile; an independent timer calls restore.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace

from dpgr_tb4.radio import WpaControl, device_name


FREQ = 5200
GO_IP = '10.77.1.1'
CLIENT_IP = '10.77.1.100'
MAC = re.compile(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\Z')


def call(*args, check=True, timeout=12):
    p = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f'{args[0]} failed: {(p.stderr or p.stdout)[:160]}')
    return p.stdout.strip()


def group_interfaces():
    result, current = [], None
    for line in call('iw', 'dev').splitlines():
        text = line.strip()
        if text.startswith('Interface '):
            current = text.split()[1]
        elif text in ('type P2P-GO', 'type P2P-client') and current:
            result.append(current)
    return result


def command(interface, text):
    control = WpaControl('/run/wpa_supplicant', interface)
    try:
        return control.request(text, timeout=8)
    finally:
        control.close()


def log(folder, event, **fields):
    folder.mkdir(parents=True, exist_ok=True)
    row = {'event': event, 'utc_ns': time.time_ns(),
           'monotonic_ns': time.monotonic_ns(), **fields}
    with (folder / 'events.jsonl').open('a') as stream:
        stream.write(json.dumps(row, sort_keys=True) + '\n')
    print(json.dumps(row, sort_keys=True), flush=True)


def group_after(before, timeout=35):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        found = set(group_interfaces()) - set(before)
        if len(found) == 1:
            return found.pop()
        time.sleep(.25)
    raise TimeoutError('no new P2P group interface')


def peer(name, timeout=35):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        command('p2p-dev-wlan0', f'P2P_FIND freq={FREQ} delay=500')
        cursor = 'FIRST'
        for _ in range(32):
            try:
                detail = command('p2p-dev-wlan0', 'P2P_PEER ' + cursor)
            except RuntimeError:
                break
            address = next((line.split('=', 1)[1].lower() for line in
                            detail.splitlines() if line.startswith('p2p_device_address=')), '')
            if not MAC.fullmatch(address):
                break
            if f'device_name={name}' in detail.splitlines():
                return address
            cursor = 'NEXT-' + address
        time.sleep(1)
    raise TimeoutError('GO not discovered')


def persistent_id(ssid):
    matches = []
    for line in command('p2p-dev-wlan0', 'LIST_NETWORKS').splitlines()[1:]:
        fields = line.split('\t')
        if (len(fields) >= 4 and fields[1] == ssid and
                '[P2P-PERSISTENT]' in fields[3]):
            matches.append(fields[0])
    if len(matches) != 1:
        raise RuntimeError(f'expected one persistent profile for group, got {len(matches)}')
    return matches[0]


def preflight(folder, peer_ip):
    if os.geteuid() != 0:
        raise RuntimeError('run as root with HOME set to the Pi user home')
    if group_interfaces():
        raise RuntimeError('existing WFD group; refuse takeover')
    route = json.loads(call('ip', '-j', '-4', 'route', 'get', peer_ip))[0]
    if route.get('dev') != 'eth0':
        raise RuntimeError('independent Ethernet route absent')
    call('ping', '-c', '1', '-W', '2', peer_ip)
    if command('p2p-dev-wlan0', 'PING') != 'PONG':
        raise RuntimeError('P2P control unavailable')
    if folder.exists():
        raise RuntimeError('run folder exists')
    folder.mkdir(parents=True)
    log(folder, 'PREFLIGHT_OK', ethernet_peer=peer_ip,
        source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def restore(folder):
    state = folder / 'state.json'
    if state.exists():
        data = json.loads(state.read_text())
        if data.get('private_manifest'):
            restore_script = Path.home() / 'DPGR_TB4/pi_invite_trial/src/tools/wfd_private_restore.py'
            call('/usr/bin/python3', str(restore_script), data['private_manifest'])
            state.unlink()
            log(folder, 'RESTORE_REQUESTED', backend='private')
            return
        interface = data.get('group')
        if interface and interface in group_interfaces():
            command('p2p-dev-wlan0', 'P2P_GROUP_REMOVE ' + interface)
        state.unlink()
    command('p2p-dev-wlan0', 'P2P_STOP_FIND')
    command('wlan0', 'RECONNECT')
    log(folder, 'RESTORE_REQUESTED')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=('preflight', 'go', 'go-private', 'join', 'detach',
                                      'invite', 'verify', 'restore', 'sequence'))
    p.add_argument('--run-id', required=True)
    p.add_argument('--role', choices=('GO', 'CLIENT'), required=True)
    p.add_argument('--peer-ip', default='192.168.250.1')
    args = p.parse_args()
    if not re.fullmatch(r'[a-z0-9-]{8,48}', args.run_id):
        raise ValueError('invalid run ID')
    folder = Path.home() / 'DPGR_TB4' / 'runs' / 'pi_main_invite' / args.run_id / args.role.lower()
    state = folder / 'state.json'
    if args.action == 'preflight':
        preflight(folder, args.peer_ip)
    elif args.action == 'sequence':
        command_line = ['/usr/bin/python3', str(Path(__file__).resolve())]
        try:
            for action in ('join', 'verify', 'detach'):
                call(*command_line, action, '--run-id', args.run_id, '--role', args.role,
                     timeout=85)
            time.sleep(3)
            for action in ('invite', 'verify'):
                call(*command_line, action, '--run-id', args.run_id, '--role', args.role,
                     timeout=85)
            log(folder, 'SEQUENCE_PASS')
        except Exception as exc:
            log(folder, 'SEQUENCE_FAIL', reason=str(exc)[:180])
            raise
        finally:
            restore(folder)
    elif args.action == 'restore':
        restore(folder)
    elif args.action == 'go':
        command('p2p-dev-wlan0', 'SET device_name ' + device_name(args.run_id, 'R1'))
        before = group_interfaces()
        log(folder, 'GO_CREATE_REQUESTED')
        command('p2p-dev-wlan0', f'P2P_GROUP_ADD persistent freq={FREQ}')
        interface = group_after(before)
        call('ip', '-4', 'address', 'replace', GO_IP + '/24', 'dev', interface)
        state.write_text(json.dumps({'group': interface}) + '\n')
        command(interface, 'WPS_PBC')
        log(folder, 'GO_READY', group=interface)
    elif args.action == 'go-private':
        import dpgr_tb4.private_wfd as private_wfd
        base = Path.home() / 'DPGR_TB4'
        private_wfd.BASE = base
        private_wfd.RESTORE = base / 'pi_invite_trial/src/tools/wfd_private_restore.py'
        serial = Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
        management = next(item['local'] for item in
            json.loads(call('ip', '-j', '-4', 'address', 'show', 'dev', 'wlan0'))[0]['addr_info']
            if item.get('family') == 'inet')
        settings = SimpleNamespace(run_id=args.run_id, robot_id='R1',
            robot={'serial': serial, 'management_ip': management},
            runtime={'radio': {'frequency_mhz': FREQ,
                               'cross_run_profile_enabled': False,
                               'cross_run_no_pbc': False,
                               'tx_power_dbm': None},
                     'run_duration_s': 180, 'live': {}})
        logger = SimpleNamespace(event=lambda event, **fields: log(folder, event, **fields))
        session = private_wfd.PrivateWfdSession(settings, logger)
        directory = session.start()
        before = group_interfaces()
        control = WpaControl(directory, 'p2p-dev-wlan0')
        try:
            control.request('SET device_name ' + device_name(args.run_id, 'R1'))
            log(folder, 'GO_CREATE_REQUESTED', backend='private')
            control.request(f'P2P_GROUP_ADD persistent freq={FREQ}', timeout=8)
            interface = group_after(before)
            session.configure_group('GO', interface)
            state.write_text(json.dumps({'group': interface,
                'private_manifest': str(session.manifest),
                'private_control_dir': directory}) + '\n')
            log(folder, 'GO_READY', group=interface, backend='private')
        except Exception:
            session.stop()
            raise
        finally:
            control.close()
    elif args.action == 'join':
        command('wlan0', 'DISCONNECT')
        address = peer(device_name(args.run_id, 'R1'))
        before = group_interfaces()
        log(folder, 'PBC_JOIN_REQUESTED', go=address)
        command('p2p-dev-wlan0',
                f'P2P_CONNECT {address} pbc persistent join freq={FREQ}')
        interface = group_after(before, 50)
        status = command(interface, 'STATUS')
        ssid = next((line[5:] for line in status.splitlines()
                     if line.startswith('ssid=')), None)
        if not ssid:
            raise RuntimeError('group SSID unavailable')
        call('ip', '-4', 'address', 'replace', CLIENT_IP + '/24', 'dev', interface)
        state.write_text(json.dumps({'group': interface, 'go_mac': address,
                                     'ssid': ssid}) + '\n')
        log(folder, 'PBC_GROUP_STARTED', group=interface)
    elif args.action == 'detach':
        data = json.loads(state.read_text())
        command('p2p-dev-wlan0', 'P2P_GROUP_REMOVE ' + data['group'])
        data.pop('group')
        data['network_id'] = persistent_id(data['ssid'])
        state.write_text(json.dumps(data) + '\n')
        log(folder, 'CLIENT_DETACHED')
    elif args.action == 'invite':
        data = json.loads(state.read_text())
        network_id = persistent_id(data['ssid'])
        if network_id != data['network_id']:
            raise RuntimeError('persistent profile changed before invitation')
        before = group_interfaces()
        log(folder, 'INVITE_REQUESTED', network_id=network_id)
        command('p2p-dev-wlan0', f'P2P_INVITE persistent={network_id} '
                f'peer={data["go_mac"]} freq={FREQ}')
        interface = group_after(before, 40)
        call('ip', '-4', 'address', 'replace', CLIENT_IP + '/24', 'dev', interface)
        state.write_text(json.dumps({'group': interface, 'go_mac': data['go_mac']}) + '\n')
        log(folder, 'INVITE_GROUP_STARTED', group=interface)
    elif args.action == 'verify':
        target = GO_IP if args.role == 'CLIENT' else CLIENT_IP
        data = json.loads(state.read_text())
        call('ping', '-I', data['group'], '-c', '2', '-W', '2', target)
        log(folder, 'APP_LINK_VERIFIED', peer=target)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'ERROR: {type(exc).__name__}: {exc}', file=sys.stderr)
        raise
