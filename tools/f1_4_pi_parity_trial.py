#!/usr/bin/env python3
"""Run the Pi-proven private-supplicant WFD sequence on R1/R5 only.

All staged files and results stay inside ~/DPGR_TB4 on each robot. The
independently armed Pi-session restore timer returns the management network.
"""
import datetime as dt
import getpass
import io
import os
from pathlib import Path
import pexpect
import shlex
import tarfile
import tempfile
import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'tools/pi_wfd_verify/turtlebot4ComVerify'
KNOWN = ROOT / 'known_hosts'
HOSTS = [('10.11.57.171', 'r1-go', 'go', 'r5-client'),
         ('10.11.57.175', 'r5-client', 'client', 'r1-go')]
OPTS = ['-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'UserKnownHostsFile=' + str(KNOWN), '-o', 'ConnectTimeout=7']


def auth(argv, password, timeout=45):
    child = pexpect.spawn(argv[0], argv[1:], encoding='utf-8', timeout=timeout)
    child.setecho(False)
    chunks = []
    try:
        while True:
            index = child.expect([r'(?i)(?:sudo_password:|password:)', pexpect.EOF,
                                  pexpect.TIMEOUT])
            chunks.append(child.before)
            if index == 0:
                child.sendline(password)
            elif index == 1:
                child.close()
                return child.exitstatus or 0, ''.join(chunks)[-2000:]
            else:
                raise TimeoutError('command timed out')
    finally:
        if child.isalive():
            child.close(force=True)


def ssh(ip, command, password):
    return auth(['ssh', '-T', *OPTS, f'ubuntu@{ip}', command], password)


def config(run_id, start, node_id, role, peer, tx_power_dbm=None, short=False):
    result = {'run_id': run_id, 'node_id': node_id, 'role': role,
            'peer_id': peer, 'acceptance': 'f2_sequence', 'interface': 'wlan0',
            'p2p_device': 'p2p-dev-wlan0', 'frequency_mhz': 5200,
            'subnet': '10.77.1.0/24', 'start_at_utc': start,
            'start_delay_s': 70 if short else 85,
            'runtime_s': 75 if short else 80,
            'restore_grace_s': 15 if short else 20,
            'join_timeout_s': 55, 'port': 47770,
            'output_root': '/home/ubuntu/DPGR_TB4/runs/pi_wfd_verify',
            'strategy': {'schema_version': 2, 'attempts': 1, 'slot_s': 65.0,
                         'attempt_timeout_s': 55.0, 'discovery': 'channel_hint',
                         'credentials': 'wps_pbc', 'group_lifecycle': 'go_stays',
                         'addressing': 'static', 'coordination': 'scheduled',
                         'failure_trigger': 'client_group_remove',
                         'search_delay_ms': 500},
            'traffic': {'offered_kbps': 0},
            'measurement': {'probe_interval_s': 0.5, 'stable_probes': 3,
                            'stable_window_s': 5, 'supplicant_debug': False,
                            'capture_iw_events': False}}
    if tx_power_dbm is not None:
        result['tx_power_dbm'] = tx_power_dbm
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--client', choices=('R2', 'R5'), default='R5')
    parser.add_argument('--tx-power-dbm', type=float)
    args = parser.parse_args()
    hosts = (HOSTS if args.client == 'R5' else
             [('10.11.57.171', 'r1-go', 'go', 'r2-client'),
              ('10.11.57.172', 'r2-client', 'client', 'r1-go')])
    short = args.client == 'R2' and args.tx_power_dbm is not None
    password = os.environ.get('DPGR_SSH_PASSWORD') or getpass.getpass('SSH password: ')
    prefix = 'tb4-t32-range-' if short else 'tb4-pi-parity-'
    run_id = prefix + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')
    start = (dt.datetime.now(dt.timezone.utc) +
             dt.timedelta(seconds=70 if short else 85)).isoformat()
    with tempfile.TemporaryDirectory(prefix='dpgr-pi-parity-') as temporary:
        temp = Path(temporary)
        iw = temp / 'iw'
        rc, out = auth(['scp', *OPTS, 'ubuntu@10.11.57.171:/usr/sbin/iw', str(iw)], password)
        if rc:
            raise RuntimeError('Could not stage R1 iw: ' + out)
        archive = temp / 'trial.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for item in sorted(PACKAGE.rglob('*.py')):
                tar.add(item, arcname='turtlebot4ComVerify/' + item.name)
            tar.add(iw, arcname='bin/iw')
            for _, node, role, peer in hosts:
                payload = yaml.safe_dump(config(run_id, start, node, role, peer,
                                                args.tx_power_dbm, short)).encode()
                info = tarfile.TarInfo('config/' + node + '.yaml')
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        for ip, node, _, _ in hosts:
            path = '/home/ubuntu/DPGR_TB4/pi_wfd_verify'
            rc, out = ssh(ip, f'mkdir -p {path}', password)
            if rc:
                raise RuntimeError(node + ' mkdir: ' + out)
            rc, out = auth(['scp', *OPTS, str(archive),
                            f'ubuntu@{ip}:{path}/trial.tar.gz'], password)
            if rc:
                raise RuntimeError(node + ' scp: ' + out)
            rc, out = ssh(ip, f'tar -xzf {path}/trial.tar.gz -C {path} && '
                           f'chmod 755 {path}/bin/iw && '
                           f'{path}/bin/iw dev >/dev/null && '
                           f'PYTHONPATH={path} python3 -m turtlebot4ComVerify.cli '
                           f'validate {path}/config/{node}.yaml', password)
            print(node, 'STAGE', rc, out[-500:], flush=True)
            if rc:
                raise RuntimeError(node + ' stage failed')
        for ip, node, _, _ in hosts:
            path = '/home/ubuntu/DPGR_TB4/pi_wfd_verify'
            command = ('sudo -S -p SUDO_PASSWORD: env '
                       f'PATH={path}/bin:/usr/sbin:/usr/bin:/sbin:/bin '
                       f'PYTHONPATH={path} python3 -m turtlebot4ComVerify.cli '
                       f'launch {path}/config/{node}.yaml --allow-wifi-disconnect')
            rc, out = ssh(ip, command, password)
            print(node, 'LAUNCH', rc, out[-1000:], flush=True)
            if rc:
                raise RuntimeError(node + ' launch failed; other node restore timer still armed')
    print('RUN_ID', run_id, 'START_UTC', start, flush=True)


if __name__ == '__main__':
    main()
