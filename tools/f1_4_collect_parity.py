#!/usr/bin/env python3
"""Collect only sanitized Pi-parity session evidence from R1/R5."""
import getpass
import os
from pathlib import Path
import pexpect
import sys

ROOT = Path(__file__).resolve().parents[1]
KNOWN = ROOT / 'known_hosts'
OPTS = ['-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'UserKnownHostsFile=' + str(KNOWN), '-o', 'ConnectTimeout=7']
RUNS = [('tb4-pi-parity-20261119-110613',
         [('10.11.57.171', 'r1-go'), ('10.11.57.175', 'r5-client')]),
        ('tb4-pi-parity-20261119-111205',
         [('10.11.57.171', 'r1-client'), ('10.11.57.175', 'r5-go')])]


def scp(remote, local, password):
    child = pexpect.spawn('scp', [*OPTS, remote, str(local)],
                          encoding='utf-8', timeout=30)
    try:
        choice = child.expect([r'(?i)password:', pexpect.EOF, pexpect.TIMEOUT])
        if choice == 0:
            child.sendline(password)
            child.expect(pexpect.EOF)
        elif choice == 2:
            raise TimeoutError(remote)
        child.close()
        return child.exitstatus == 0
    finally:
        if child.isalive():
            child.close(force=True)


def main():
    password = os.environ.get('DPGR_SSH_PASSWORD') or getpass.getpass('SSH password: ')
    base = ROOT / 'evidence/f1_4_pi_parity_20261119'
    for run, nodes in RUNS:
        for ip, node in nodes:
            out = base / run / node
            out.mkdir(parents=True, exist_ok=True)
            source = f'/home/ubuntu/DPGR_TB4/runs/pi_wfd_verify/{run}/{node}'
            for name in ('session.log', 'summary.json', 'restore.json',
                         'evidence.json', 'phase_trace.json'):
                success = scp(f'ubuntu@{ip}:{source}/{name}', out / name, password)
                print(run, node, name, 'ok' if success else 'missing', flush=True)


if __name__ == '__main__':
    sys.exit(main())
