#!/usr/bin/env python3
"""Remove only this package's project-local build/install and rebuild it."""
import getpass
from f1_4_remote import python_remote, sudo_remote

SOURCE = r'''
import pathlib,shutil,subprocess,json
b=pathlib.Path.home()/'DPGR_TB4'
for rel in ('build/dpgr_tb4','install/dpgr_tb4'):
 path=b/rel
 if path.exists():shutil.rmtree(path)
cmd=('source /etc/turtlebot4/setup.bash; '
 'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f1" ROS2CLI_DISABLE_DAEMON=1; '
 'colcon --log-base "$HOME/DPGR_TB4/logs/f1/colcon" build '
 '--base-paths "$HOME/DPGR_TB4/src/DPGR_TB4" --packages-select dpgr_tb4 '
 '--build-base "$HOME/DPGR_TB4/build" --install-base "$HOME/DPGR_TB4/install"')
p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=90)
f=b/'install/dpgr_tb4/lib/python3.12/site-packages/dpgr_tb4/radio.py'
print(json.dumps({'rc':p.returncode,'build_tail':(p.stdout+p.stderr)[-1500:],
 'installed_new_socket':f.exists() and "dir=socket_root" in f.read_text()}))
'''

if __name__ == '__main__':
 password=getpass.getpass('SSH password: ')
 for ip in ('10.11.57.171','10.11.57.175'):
  # Agent is root during radio trials and may leave root-owned __pycache__
  # inside this package install. Remove only the two project-local build paths.
  cleanup=sudo_remote(ip,password,['rm','-rf',
   '/home/ubuntu/DPGR_TB4/build/dpgr_tb4',
   '/home/ubuntu/DPGR_TB4/install/dpgr_tb4'],timeout=25)
  if cleanup['rc']:
   raise RuntimeError('project-local cleanup failed on '+ip+': '+cleanup['out'])
  result=python_remote(ip,password,SOURCE,timeout=110)
  print(ip,result['rc'],result['out'],flush=True)
  if result['rc']:
   raise RuntimeError('project-local build failed on '+ip)
