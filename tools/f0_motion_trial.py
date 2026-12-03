#!/usr/bin/env python3
"""Deploy and run the attended F0 motion smoke only on the identified R4."""
import argparse
import base64
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT/'tools/f0_motion_smoke.py').read_bytes()
EXPECTED_SERIAL = '100000006fcd8c34'
ssh_probe.REMOTE = r'''
import base64,json,pathlib,subprocess
base=pathlib.Path.home()/'DPGR_TB4'
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial != SERIAL: raise RuntimeError('unexpected robot serial: '+serial)
target=base/'tools/f0_motion_smoke.py'
target.parent.mkdir(parents=True,exist_ok=True)
target.write_bytes(base64.b64decode(SOURCE))
cmd='source /etc/turtlebot4/setup.bash >/dev/null 2>&1; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; python3 "$HOME/DPGR_TB4/tools/f0_motion_smoke.py"'
try:
 p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=35)
 print(json.dumps({'serial':serial,'rc':p.returncode,'stdout':p.stdout,'stderr':p.stderr[-3000:]}))
except subprocess.TimeoutExpired as e:
 print(json.dumps({'serial':serial,'error':'timeout','stdout':str(e.stdout)[-1000:]}))
'''.replace('SERIAL',repr(EXPECTED_SERIAL)).replace('SOURCE',repr(base64.b64encode(SOURCE).decode()))

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--out',type=Path,required=True)
    a=p.parse_args()
    password=getpass.getpass('SSH password: ')
    result=ssh_probe.probe('10.11.57.174','ubuntu',password,ROOT/'known_hosts')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
