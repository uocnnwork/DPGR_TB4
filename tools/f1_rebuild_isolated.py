#!/usr/bin/env python3
"""Rebuild the deployed package only inside each robot's DPGR_TB4 folder."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path
import f0_remote_probe as probe

ROOT = Path(__file__).resolve().parents[1]
probe.REMOTE = r'''
import json,pathlib,subprocess
b=pathlib.Path.home()/'DPGR_TB4'
cmd=('source /etc/turtlebot4/setup.bash; '
     'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f1" ROS2CLI_DISABLE_DAEMON=1; '
     'colcon --log-base "$HOME/DPGR_TB4/logs/f1/colcon" build '
     '--base-paths "$HOME/DPGR_TB4/src/DPGR_TB4" --packages-select dpgr_tb4 '
     '--build-base "$HOME/DPGR_TB4/build" --install-base "$HOME/DPGR_TB4/install"')
p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=90)
print(json.dumps({'rc':p.returncode,'out':(p.stdout+p.stderr)[-1500:]}))
'''

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('ips', nargs='+')
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    import os
    password = os.environ.get('DPGR_SSH_PASSWORD') or getpass.getpass('SSH password: ')
    with ThreadPoolExecutor(max_workers=len(args.ips)) as pool:
        futures = {pool.submit(probe.probe, ip, 'ubuntu', password,
                               ROOT / 'known_hosts'): ip for ip in args.ips}
        for future in as_completed(futures):
            ip = futures[future]
            result = future.result()
            (args.out / (ip + '.json')).write_text(json.dumps(result, indent=2) + '\n')
            print(ip, result.get('probe', {}).get('rc'), result.get('error'), flush=True)

if __name__ == '__main__':
    main()
