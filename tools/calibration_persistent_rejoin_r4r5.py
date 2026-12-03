#!/usr/bin/env python3
"""Measure first PBC join, then persistent invitation rejoin on a robot pair.

Uses the same isolated Pi-verified radio runner and autonomous restore timer as
the initial-join calibration. All robot writes remain under ~/DPGR_TB4.
"""
import datetime as dt
import argparse
import getpass
import io
from pathlib import Path
import tarfile
import tempfile

import yaml

from f1_4_pi_parity_trial import OPTS, PACKAGE, auth, ssh, config

PAIRS = {
    'R1R2': [('10.11.57.171', 'r1-go', 'go', 'r2-client'),
             ('10.11.57.172', 'r2-client', 'client', 'r1-go')],
    'R4R5': [('10.11.57.174', 'r4-go', 'go', 'r5-client'),
             ('10.11.57.175', 'r5-client', 'client', 'r4-go')],
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--frequency-mhz', type=int, choices=(2437, 5200), default=5200)
    parser.add_argument('--pair', choices=PAIRS, default='R4R5')
    args = parser.parse_args()
    hosts = PAIRS[args.pair]
    password = getpass.getpass('SSH password: ')
    run_id = 'tb4-pr-' + args.pair.lower() + '-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')
    start = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=70)).isoformat()
    with tempfile.TemporaryDirectory(prefix='dpgr-persistent-r4r5-') as temporary:
        temp = Path(temporary)
        iw = temp / 'iw'
        rc, out = auth(['scp', *OPTS,
                        f'ubuntu@{hosts[0][0]}:/usr/sbin/iw',
                        str(iw)], password)
        if rc:
            raise RuntimeError('Cannot stage iw: ' + out)
        archive = temp / 'trial.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for item in sorted(PACKAGE.rglob('*.py')):
                tar.add(item, arcname='turtlebot4ComVerify/' + item.name)
            tar.add(iw, arcname='bin/iw')
            for _, node, role, peer in hosts:
                trial = config(run_id, start, node, role, peer, tx_power_dbm=24)
                trial['frequency_mhz'] = args.frequency_mhz
                trial.update(acceptance='persistent_rejoin', start_delay_s=70,
                             runtime_s=150, restore_grace_s=20,
                             rejoin_after_s=70, persistent_invite_delay_s=2)
                trial.pop('strategy')
                payload = yaml.safe_dump(trial).encode()
                info = tarfile.TarInfo('config/' + node + '.yaml')
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        for ip, node, _, _ in hosts:
            path = '/home/ubuntu/DPGR_TB4/pi_wfd_verify'
            for argv in ((['ssh', '-T', *OPTS, f'ubuntu@{ip}', f'mkdir -p {path}']),
                         (['scp', *OPTS, str(archive), f'ubuntu@{ip}:{path}/trial.tar.gz'])):
                rc, out = auth(argv, password)
                if rc:
                    raise RuntimeError(node + ' staging failed: ' + out)
            rc, out = ssh(ip, f'tar -xzf {path}/trial.tar.gz -C {path} && '
                           f'chmod 755 {path}/bin/iw && '
                           f'ln -sfn /usr/bin/busybox {path}/bin/udhcpc && '
                           f'{path}/bin/udhcpc --help >/dev/null 2>&1 && '
                           f'PYTHONPATH={path} python3 -m turtlebot4ComVerify.cli '
                           f'validate {path}/config/{node}.yaml', password)
            print(node, 'STAGE', rc, out[-450:], flush=True)
            if rc:
                raise RuntimeError(node + ' validation failed')
        for ip, node, _, _ in hosts:
            path = '/home/ubuntu/DPGR_TB4/pi_wfd_verify'
            command = ('sudo -S -p SUDO_PASSWORD: env '
                       f'PATH={path}/bin:/usr/sbin:/usr/bin:/sbin:/bin '
                       f'PYTHONPATH={path} python3 -m turtlebot4ComVerify.cli '
                       f'launch {path}/config/{node}.yaml --allow-wifi-disconnect')
            rc, out = ssh(ip, command, password)
            print(node, 'LAUNCH', rc, out[-900:], flush=True)
            if rc:
                raise RuntimeError(node + ' launch failed; armed peer restore timer remains active')
    print('RUN_ID', run_id, 'START_UTC', start, flush=True)


if __name__ == '__main__':
    main()
