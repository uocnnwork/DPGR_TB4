#!/usr/bin/env python3
"""Expose Pi5's private Ethernet gallery on this computer via uoc02.

Pi5 serves port 8088 on its wired interface. The browser-facing port is
18088 on localhost; no WFD or robot state is changed by this tunnel.
"""
import argparse
import getpass
import time
from urllib.request import urlopen

import pexpect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local-port', type=int, default=18088)
    args = parser.parse_args()
    password = getpass.getpass('uoc02 SSH password: ')
    child = pexpect.spawn('ssh', [
        '-N', '-o', 'ExitOnForwardFailure=yes',
        '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'ServerAliveInterval=15',
        '-L', f'127.0.0.1:{args.local_port}:192.168.250.2:8088',
        'uoc-02@10.11.50.183',
    ], encoding='utf-8', timeout=15)
    child.setecho(False)
    try:
        index = child.expect([r'(?i)password:', pexpect.EOF, pexpect.TIMEOUT])
        if index != 0:
            raise RuntimeError('uoc02 SSH did not request a password')
        child.sendline(password)
        url = f'http://127.0.0.1:{args.local_port}/'
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if not child.isalive():
                raise RuntimeError('SSH tunnel closed before the gallery responded')
            try:
                with urlopen(url, timeout=2) as response:
                    if response.status == 200:
                        print(f'Web ready: {url}', flush=True)
                        break
            except OSError:
                pass
            time.sleep(0.4)
        else:
            raise RuntimeError('Pi5 gallery did not respond through the tunnel')
        while child.isalive():
            time.sleep(1)
    except KeyboardInterrupt:
        print('Web tunnel closed.', flush=True)
    finally:
        child.close(force=True)


if __name__ == '__main__':
    main()
