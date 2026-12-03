#!/usr/bin/env python3
"""Deploy only project-local F0.3 files and run attended R3 motion smoke."""
import argparse,base64,getpass,json
from pathlib import Path
import f0_remote_probe as ssh_probe
ROOT=Path(__file__).resolve().parents[1]
REMOTE=r'''
import base64,json,pathlib,subprocess,hashlib
base=pathlib.Path.home()/'DPGR_TB4';serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
if serial!='100000001e29ae6f':raise RuntimeError('not R3')
for sub in ('tools','config','logs/f0'):(base/sub).mkdir(parents=True,exist_ok=True)
code=base64.b64decode('CODE');cfg=base64.b64decode('CONFIG')
(base/'tools/f0_3_r3_motion_smoke.py').write_bytes(code)
(base/'config/nav2_f0_3_slow.yaml').write_bytes(cfg)
cmd='source /etc/turtlebot4/setup.bash; export ROS_SUPER_CLIENT=True ROS2CLI_DISABLE_DAEMON=1 ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"; timeout 30 python3 "$HOME/DPGR_TB4/tools/f0_3_r3_motion_smoke.py"'
try:
 p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=35)
 out={'serial':serial,'rc':p.returncode,'stdout':p.stdout[-4000:],'stderr':p.stderr[-4000:],'config_sha256':hashlib.sha256(cfg).hexdigest()}
except subprocess.TimeoutExpired as e:out={'serial':serial,'error':'remote timeout','stdout':str(e.stdout)[-1000:]}
print(json.dumps(out))
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--out',type=Path,required=True);a=p.parse_args()
 remote=REMOTE.replace('CODE',base64.b64encode((ROOT/'tools/f0_3_r3_motion_smoke.py').read_bytes()).decode()).replace('CONFIG',base64.b64encode((ROOT/'config/nav2_f0_3_slow.yaml').read_bytes()).decode())
 ssh_probe.REMOTE=remote
 r=ssh_probe.probe('10.11.57.173','ubuntu',getpass.getpass('SSH password: '),ROOT/'known_hosts')
 a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(r.get('probe',{'error':r.get('error')}),ensure_ascii=False,indent=2)[:6000])
if __name__=='__main__':main()
