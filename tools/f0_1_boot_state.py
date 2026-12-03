#!/usr/bin/env python3
"""Read-only boot/ROS readiness snapshot during an on-site reboot."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import getpass
import json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
def run(c,t=10):
 try:
  p=subprocess.run(['bash','-lc',c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-1500:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n'),
     'boot_id':run('cat /proc/sys/kernel/random/boot_id'),
     'uptime_s':run('cut -d" " -f1 /proc/uptime'),
     'date':run('date -u -Is'),
     'service':run('systemctl is-active turtlebot4.service'),
     'topics':run('source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 ros2 topic list -t',15)}
print(json.dumps(out))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('ips',nargs='+');a=p.parse_args()
 a.out.mkdir(parents=True,exist_ok=True);pwd=getpass.getpass('SSH password: ')
 with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
  jobs={pool.submit(ssh_probe.probe,ip,'ubuntu',pwd,ROOT/'known_hosts'):ip for ip in a.ips}
  for f in as_completed(jobs):
   ip=jobs[f];v=f.result();(a.out/(ip+'.json')).write_text(json.dumps(v,indent=2)+'\n')
   d=v.get('probe',{})
   print(ip,d.get('boot_id',{}).get('out','?').strip(),d.get('uptime_s',{}).get('out','?').strip(),
         len(d.get('topics',{}).get('out','').splitlines()),v.get('error',''),flush=True)
if __name__=='__main__':main()
