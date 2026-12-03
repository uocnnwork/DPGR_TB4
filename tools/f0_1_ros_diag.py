#!/usr/bin/env python3
"""Read-only ROS bringup diagnostics for F0.1 on selected robots."""
import argparse
from concurrent.futures import ThreadPoolExecutor,as_completed
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,pathlib,subprocess
def run(cmd,timeout=10):
 try:
  p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=timeout)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-7000:]}
 except subprocess.TimeoutExpired:return {'error':'timeout'}
out={'serial':pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')}
out['setup']=run('sed -n "1,130p" /etc/turtlebot4/setup.bash')
out['turtlebot_service']=run('systemctl is-active turtlebot4.service; systemctl status turtlebot4.service --no-pager -l | tail -45')
out['create_services']=run("systemctl --no-pager --type=service --all | rg -i 'create|zenoh|turtlebot|discovery' | head -35")
out['processes']=run("ps -eo user,pid,comm,args | rg 'oakd|create3|repub|zenoh|fast-discovery|turtlebot4' | head -50")
out['recent_errors']=run("journalctl -u turtlebot4.service --no-pager -n 130 | rg -i 'error|warn|exception|create3|oakd|discovery|connected|timeout' | tail -45",15)
out['ros_cli_env']=run('source /etc/turtlebot4/setup.bash; env | rg "^(ROS|RMW|FASTRTPS|CYCLONEDDS)" | sort')
out['nodes']=run('source /etc/turtlebot4/setup.bash; ROS2CLI_DISABLE_DAEMON=1 ros2 node list',15)
out['super_nodes']=run('source /etc/turtlebot4/setup.bash; ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1 ros2 node list',15)
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);p.add_argument('ips',nargs='+');a=p.parse_args()
 a.out.mkdir(parents=True,exist_ok=True);pwd=getpass.getpass('SSH password: ')
 with ThreadPoolExecutor(max_workers=len(a.ips)) as pool:
  fs={pool.submit(ssh_probe.probe,ip,'ubuntu',pwd,ROOT/'known_hosts'):ip for ip in a.ips}
  for f in as_completed(fs):
   ip=fs[f];v=f.result();(a.out/(ip+'.json')).write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
   print(ip,v.get('probe',{}).get('serial') or v.get('error'),flush=True)
if __name__=='__main__':main()
