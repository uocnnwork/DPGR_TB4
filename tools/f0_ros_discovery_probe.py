#!/usr/bin/env python3
"""Read-only FastDDS discovery check on TurtleBot4, storing project evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT=Path(__file__).resolve().parents[1]
ssh_probe.REMOTE=r'''
import json,os,subprocess,time
def run(cmd,timeout=12):
 try:
  p=subprocess.run(['bash','-lc',cmd],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                   text=True,timeout=timeout,check=False)
  return {'rc':p.returncode,'out':p.stdout[-6000:]}
 except subprocess.TimeoutExpired:return {'error':'TimeoutExpired'}
out={'utc_s':time.time()}
out['discovery_listeners']=run('ss -lunp | grep 11811 || true')
out['discovery_processes']=run("ps -eo user,pid,args | grep -Ei '[d]iscovery|[f]astdds|[z]enoh' | head -30")
out['fastdds_profile']=run('cat /etc/turtlebot4/fastdds_rpi.xml')
out['launch_settings']=run('sed -n "1,100p" /usr/sbin/turtlebot4-start')
out['oakd_history']=run("journalctl -u turtlebot4.service --no-pager --since today | grep -Ei '\\[robot[123]\\.oakd\\].*(Camera ready|USB SPEED|Cannot find|ERROR|Device type)' | tail -25",20)
out['topics_without_discovery_server']=run('source /etc/turtlebot4/setup.bash; unset ROS_DISCOVERY_SERVER; ROS2CLI_DISABLE_DAEMON=1 ros2 topic list -t',18)
print(json.dumps(out,ensure_ascii=False))
'''
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--out',type=Path,required=True)
 p.add_argument('ips',nargs='+')
 a=p.parse_args();a.out.mkdir(parents=True,exist_ok=True)
 password=getpass.getpass('SSH password: ')
 with ThreadPoolExecutor(max_workers=min(4,len(a.ips))) as pool:
  jobs={pool.submit(ssh_probe.probe,ip,'ubuntu',password,ROOT/'known_hosts'):ip for ip in a.ips}
  for future in as_completed(jobs):
   ip=jobs[future];result=future.result()
   (a.out/(ip+'.json')).write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
   print(ip,'OK' if 'probe' in result else result.get('error'),flush=True)
if __name__=='__main__':main()
