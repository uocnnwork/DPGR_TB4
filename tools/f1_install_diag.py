#!/usr/bin/env python3
"""Read-only check of the isolated ROS installation on TB4."""
import getpass
import json
from pathlib import Path
import f0_remote_probe as probe

probe.REMOTE = '''import json,pathlib,subprocess
b=pathlib.Path.home()/'DPGR_TB4'
names=['install/local_setup.bash','install/setup.bash','install/share/ament_index/resource_index/packages/dpgr_tb4','install/dpgr_tb4/share/ament_index/resource_index/packages/dpgr_tb4','install/dpgr_tb4/lib/dpgr_tb4/dpgr_ops']
out={'paths':{name:(b/name).exists() for name in names}}
out['find']=subprocess.run(['find',str(b/'install'),'-maxdepth','6','-name','dpgr_tb4'],capture_output=True,text=True).stdout
out['shell']=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; source "$HOME/DPGR_TB4/install/setup.bash"; echo AMENT=$AMENT_PREFIX_PATH; echo PYTHON=$PYTHONPATH; ros2 pkg prefix dpgr_tb4'],capture_output=True,text=True).stdout
out['shell_err']=subprocess.run(['bash','-lc','source /etc/turtlebot4/setup.bash; source "$HOME/DPGR_TB4/install/setup.bash"; ros2 pkg prefix dpgr_tb4'],capture_output=True,text=True).stderr
print(json.dumps(out))'''

if __name__ == '__main__':
    password = getpass.getpass('SSH password: ')
    for ip in ('10.11.57.174', '10.11.57.175'):
        print(ip, json.dumps(probe.probe(ip, 'ubuntu', password,
                                        Path(__file__).resolve().parents[1] / 'known_hosts')))
