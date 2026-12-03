#!/usr/bin/env python3
"""Password SSH helper for bounded F1.4 operations; password never in argv."""
import base64
import getpass
import json
from pathlib import Path
import pexpect
import shlex

ROOT = Path(__file__).resolve().parents[1]
KNOWN = ROOT / 'known_hosts'


def remote(ip, password, command, timeout=45):
    argv = ['ssh', '-T', '-o', 'PreferredAuthentications=password',
            '-o', 'PubkeyAuthentication=no', '-o',
            'StrictHostKeyChecking=accept-new', '-o',
            'UserKnownHostsFile=' + str(KNOWN), '-o', 'ConnectTimeout=7',
            f'ubuntu@{ip}', command]
    child = pexpect.spawn(argv[0], argv[1:], encoding='utf-8', timeout=timeout)
    child.setecho(False)
    chunks = []
    prompts = 0
    try:
        while True:
            index = child.expect([r'(?i)password:', pexpect.EOF, pexpect.TIMEOUT])
            chunks.append(child.before)
            if index == 0:
                prompts += 1
                if prompts > 3:
                    raise RuntimeError('too many password prompts')
                child.sendline(password)
            elif index == 1:
                break
            else:
                raise TimeoutError('remote command timed out')
        child.close()
        # Some remote PTYs echo the typed password despite setecho(False).
        # Never return that echo to logs, callers, or the operator terminal.
        output = ''.join(chunks).replace(password, '[REDACTED]')
        return {'rc': child.exitstatus, 'out': output[-5000:]}
    finally:
        if child.isalive():
            child.close(force=True)


def python_remote(ip, password, source, timeout=45):
    encoded = base64.b64encode(source.encode()).decode()
    command = 'python3 -c ' + shlex.quote(
        f'exec(__import__("base64").b64decode("{encoded}"))')
    return remote(ip, password, command, timeout)


def sudo_remote(ip, password, argv, timeout=45):
    command = 'sudo -S -p "SUDO_PASSWORD:" ' + shlex.join(argv)
    return remote(ip, password, command, timeout)


import os

def password_prompt():
    return os.environ.get('DPGR_SSH_PASSWORD') or getpass.getpass('SSH/sudo password: ')
