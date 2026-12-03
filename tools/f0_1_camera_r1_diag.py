#!/usr/bin/env python3
"""Read-only diagnostics after R1 start_camera timeout."""
import argparse,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,pathlib,subprocess
s=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if s!='1000000034433c48':raise RuntimeError('not R1')
def run(c,t=12):
 try:
  p=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0" ROS2CLI_DISABLE_DAEMON=1 ROS_SUPER_CLIENT=True; '+c],capture_output=True,text=True,timeout=t)
  return {'rc':p.returncode,'out':(p.stdout+p.stderr)[-7000:]}
 except subprocess.TimeoutExpired:return {'rc':124,'out':'timeout'}
print(json.dumps({'serial':s,
 'clock':run('date -u +%FT%TZ'),
 'camera_log':run('journalctl -u turtlebot4.service --no-pager -n 500 | grep -Ei "oak|camera|rgb|depthai|error|fail" | tail -80',8),
 'node_info':run('ros2 node info /robot1/oakd',12),
 'service_type':run('ros2 service type /robot1/oakd/start_camera',10),
 'camera_info':run('ros2 topic info -v /robot1/oakd/rgb/preview/image_raw',12),
 'components':run('ros2 component list /robot1/oakd_container',12),
 'launcher':run('ps -ef --forest | grep -B 8 -A 8 "[o]akd_container" | head -45',5),
 'journal_units':run('systemctl list-units --all --type=service --no-pager | grep -Ei "turtlebot|oak|robot" | head -30',5),
 'process':run('ps -ef | grep -E "[o]akd|[d]epthai|[f]ast-discovery" | head -20',5)},ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args();a.out.parent.mkdir(parents=True,exist_ok=True)
 v=ssh_probe.probe('10.11.57.171','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.write_text(json.dumps(v,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(v.get('probe',{'error':v.get('error')}),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
