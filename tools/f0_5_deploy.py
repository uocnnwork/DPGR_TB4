#!/usr/bin/env python3
"""Install only F0.5 source in each robot's DPGR_TB4 project and rebuild it."""
import argparse
import base64
import hashlib
import json
from pathlib import Path

from f0_5_watchdog import SERIALS, ip_for
from f1_4_remote import password_prompt, python_remote, sudo_remote

ROOT = Path(__file__).resolve().parents[1]
FILES = ('dpgr_tb4/agent.py', 'dpgr_tb4/ops.py',
         'dpgr_tb4/private_wfd.py', 'tools/wfd_private_restore.py',
         'tools/f1_4_restore.py', 'tools/txpower_restore.py')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('robots', nargs='+', choices=sorted(SERIALS))
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    for rid in args.robots:
        ip = ip_for(rid)
        report = {'robot_id': rid, 'files': {}}
        preflight = f'''
import pathlib,subprocess
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\\x00\\n')
if serial!={SERIALS[rid]!r}:raise RuntimeError('serial mismatch')
if (pathlib.Path.home()/'DPGR_TB4/state/private-wfd-active.json').exists():
 raise RuntimeError('active DPGR private WFD')
p=subprocess.run(['pgrep','-af','dpgr.launch.py'],capture_output=True,text=True)
if p.returncode==0:raise RuntimeError('DPGR launch active')
print('ready')
'''
        check = python_remote(ip, password, preflight)
        if check['rc']:
            raise RuntimeError(rid + ' preflight: ' + check['out'][-250:])
        for rel in FILES:
            contents = (ROOT / rel).read_bytes()
            encoded = base64.b64encode(contents).decode()
            expected = hashlib.sha256(contents).hexdigest()
            script = f'''
import base64,hashlib,pathlib
p=pathlib.Path.home()/'DPGR_TB4/src/DPGR_TB4'/{rel!r}
if not p.parent.is_dir():raise RuntimeError('project source directory missing')
p.write_bytes(base64.b64decode({encoded!r}))
actual=hashlib.sha256(p.read_bytes()).hexdigest()
if actual!={expected!r}:raise RuntimeError('source hash mismatch')
print(actual)
'''
            result = python_remote(ip, password, script, timeout=40)
            report['files'][rel] = expected
            if result['rc']:
                raise RuntimeError(rid + ' ' + rel + ': ' + result['out'][-300:])
        cleanup = sudo_remote(ip, password, ['rm', '-rf',
            '/home/ubuntu/DPGR_TB4/build/dpgr_tb4',
            '/home/ubuntu/DPGR_TB4/install/dpgr_tb4'], timeout=30)
        if cleanup['rc']:
            raise RuntimeError(rid + ' project build cleanup: ' + cleanup['out'][-250:])
        build_source = '''import pathlib,subprocess,json
b=pathlib.Path.home()/'DPGR_TB4'
cmd=('source /etc/turtlebot4/setup.bash; '
     'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0_5" ROS2CLI_DISABLE_DAEMON=1; '
     'colcon --log-base "$HOME/DPGR_TB4/logs/f0_5/colcon" build '
     '--base-paths "$HOME/DPGR_TB4/src/DPGR_TB4" --packages-select dpgr_tb4 '
     '--build-base "$HOME/DPGR_TB4/build" --install-base "$HOME/DPGR_TB4/install"')
p=subprocess.run(['bash','-lc',cmd],capture_output=True,text=True,timeout=120)
print(json.dumps({'rc':p.returncode,'tail':(p.stdout+p.stderr)[-1800:]}))
raise SystemExit(p.returncode)
'''
        built = python_remote(ip, password, build_source, timeout=135)
        report['build'] = built
        report['passed'] = built['rc'] == 0
        (args.out / ('deploy-' + rid + '.json')).write_text(
            json.dumps(report, indent=2) + '\n')
        print(json.dumps({'robot_id': rid, 'passed': report['passed']}), flush=True)
        if not report['passed']:
            raise SystemExit(2)


if __name__ == '__main__':
    main()
