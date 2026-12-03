#!/usr/bin/env python3
"""Read-only ROS/camera recheck on reachable TB4s after camera reconnection."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import getpass
import json
from pathlib import Path

import f0_remote_probe as ssh_probe

ROOT = Path(__file__).resolve().parents[1]
ssh_probe.REMOTE = r'''
import json, os, pathlib, platform, subprocess, time
base=pathlib.Path.home()/'DPGR_TB4'
def run(command, timeout=15):
    prefix='source /etc/turtlebot4/setup.bash >/dev/null 2>&1 || source /opt/ros/jazzy/setup.bash >/dev/null 2>&1; '
    env={**os.environ,'ROS_LOG_DIR':str(base/'logs/f0'),'ROS2CLI_DISABLE_DAEMON':'1'}
    try:
        p=subprocess.run(['bash','-lc',prefix+command],env=env,text=True,
                         stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                         timeout=timeout,check=False)
        return {'rc':p.returncode,'out':p.stdout[-10000:]}
    except subprocess.TimeoutExpired:
        return {'error':'TimeoutExpired','timeout_s':timeout}
    except OSError as e:
        return {'error':type(e).__name__,'detail':str(e)}
out={'utc_s':time.time(),'hostname':platform.node(),
     'serial':pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n'),
     'ros':{}}
out['ros']['env']=run('printenv ROS_DISTRO RMW_IMPLEMENTATION ROS_DOMAIN_ID')
out['ros']['topics']=run('ros2 topic list -t',25)
out['ros']['actions']=run('ros2 action list -t',20)
out['ros']['nodes']=run('ros2 node list',20)
out['ros']['services']=run('ros2 service list -t',20)
out['ros']['processes']=run("ps -eo pid,args | grep -E '[o]akd|[c]reate3|[r]obot_state|[c]amera|[r]os2 launch' | head -35")
out['ros']['units']=run("systemctl --no-pager --plain --type=service --state=running | grep -Ei 'turtlebot|oak|create|ros' | head -30")
out['ros']['usb']=run('lsusb')
out['ros']['video_devices']=run('ls -l /dev/video* /dev/bus/usb/*/* 2>/dev/null | head -45')
out['ros']['bringup_log']=run("journalctl -u turtlebot4.service --no-pager --since '-20 min' -n 300 | grep -Ei 'oak|camera|depthai|usb|error|exception|fail' | tail -75",20)
out['ros']['process_env']=run("python3 - <<'PY'\nimport os\nkeys=('ROS_DOMAIN_ID','RMW_IMPLEMENTATION','ROS_LOCALHOST_ONLY','ROS_AUTOMATIC_DISCOVERY_RANGE','CYCLONEDDS_URI','FASTRTPS_DEFAULT_PROFILES_FILE','FASTDDS_DEFAULT_PROFILES_FILE')\nfor p in os.listdir('/proc'):\n if not p.isdigit(): continue\n try:\n  cmd=open('/proc/'+p+'/cmdline','rb').read().replace(b'\\0',b' ').decode(errors='replace')\n  if not any(s in cmd for s in ('turtlebot4.launch.py','oakd_container','create3_republisher')): continue\n  env=dict(v.split('=',1) for v in open('/proc/'+p+'/environ','rb').read().decode(errors='replace').split('\\0') if '=' in v)\n  print(p,cmd[:130],{k:env.get(k) for k in keys})\n except (OSError,PermissionError): pass\nPY",12)
out['ros']['service_env']=run("systemctl show turtlebot4.service -p Environment -p EnvironmentFiles -p ExecStart --no-pager",12)
out['ros']['startup_settings']=run("grep -En 'ROS_|RMW_|CYCLON|FAST|DOMAIN|source|launch' /usr/sbin/turtlebot4-start /etc/turtlebot4/setup.bash 2>/dev/null | head -90",12)
out['ros']['discovery_env']=run('printenv ROS_DISCOVERY_SERVER ROS_SUPER_CLIENT FASTRTPS_DEFAULT_PROFILES_FILE')
out['ros']['super_topics']=run('ROS_SUPER_CLIENT=True ros2 topic list -t',20)
out['ros']['cyclone_domain0_topics']=run('RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=0 ros2 topic list -t',20)
out['ros']['cyclone_domain32_topics']=run('RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=32 ros2 topic list -t',20)
ip=run("hostname -I")['out']
rid=next(('robot'+str(i-170) for i in range(171,176) if '10.11.57.'+str(i) in ip),None)
out['ros']['robot_namespace']=rid
if rid:
    expected='/'+rid+'/oakd/rgb/preview/image_raw'
    out['ros']['camera_direct_info']=run('ros2 topic info -v '+expected,20)
    out['ros']['camera_direct_frame']=run('ros2 topic echo --once --field header '+expected,18)
    out['ros']['camera_explicit_frame']=run('ros2 topic echo '+expected+' sensor_msgs/msg/Image --once --field header',15)
    out['ros']['oakd_node_info']=run('ros2 node info /'+rid+'/oakd',20)
topics=out['ros']['topics'].get('out','')
camera=next((line.split(' ',1)[0] for line in topics.splitlines()
             if '/oakd/' in line and 'image_raw' in line and 'sensor_msgs/msg/Image' in line),None)
out['ros']['camera_topic']=camera
if camera:
    out['ros']['camera_info']=run('ros2 topic info -v '+camera,20)
    out['ros']['camera_frame']=run('ros2 topic echo --once --field header '+camera,18)
print(json.dumps(out,ensure_ascii=False))
'''


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out',type=Path,required=True)
    ap.add_argument('ips',nargs='+')
    args=ap.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    password=getpass.getpass('SSH password: ')
    known=ROOT/'known_hosts'
    with ThreadPoolExecutor(max_workers=min(4,len(args.ips))) as pool:
        futures={pool.submit(ssh_probe.probe,ip,'ubuntu',password,known):ip for ip in args.ips}
        for future in as_completed(futures):
            ip=futures[future]
            result=future.result()
            (args.out/(ip+'.json')).write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
            if 'probe' in result:
                ros=result['probe']['ros']
                print(ip,'camera',ros['camera_topic'],
                      'frame',ros.get('camera_frame',{}).get('rc',ros.get('camera_frame',{}).get('error')),
                      'topics',len(ros['topics'].get('out','').splitlines()),flush=True)
            else:
                print(ip,'ERROR',result.get('error'),flush=True)


if __name__=='__main__':
    main()
