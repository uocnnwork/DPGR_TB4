#!/usr/bin/env python3
"""Read-only NTP diagnostics on R4."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000006fcd8c34':raise RuntimeError('not R4')
def run(c):
 try:
  p=subprocess.run(['bash','-lc',c],capture_output=True,text=True,timeout=8)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-1600:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
print(json.dumps({'date':run('date -u -Is'),'ntp':run('timedatectl show -p NTP -p NTPSynchronized'),
 'units':run('systemctl --no-pager --type=service --all | grep -Ei "timesync|chrony|ntp"'),
 'chrony':run('chronyc tracking'),'sources':run('chronyc sources -v'),
 'timesync':run('timedatectl timesync-status')}))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 v=ssh_probe.probe('10.11.57.174','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(v,indent=2)+'\n')
 print(json.dumps(v,ensure_ascii=False))
if __name__=='__main__':main()
