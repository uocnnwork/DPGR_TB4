#!/usr/bin/env python3
"""Stop only the project-owned R5 SLAM/scan relay processes."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,signal,time
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='100000009477a2e3':raise RuntimeError('not R5')
logs=pathlib.Path.home()/'DPGR_TB4/logs/f0';out={'serial':s,'stopped':{}}
for name in ('r5_slam.pid','r5_scan_delay.pid'):
 f=logs/name
 if not f.exists():continue
 pid=int(f.read_text())
 try:os.killpg(pid,signal.SIGINT);out['stopped'][name]=pid
 except ProcessLookupError:out['stopped'][name]='already_absent'
 f.unlink()
time.sleep(2)
print(json.dumps(out))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 r=ssh_probe.probe('10.11.57.175','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
