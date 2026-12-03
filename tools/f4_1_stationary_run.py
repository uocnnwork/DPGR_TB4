#!/usr/bin/env python3
"""Five-robot, no-radio/no-motion collection rehearsal for F4.1."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import yaml

from f1_4_remote import password_prompt, python_remote


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run-id', required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--robots', nargs='+', type=int, choices=range(1, 6),
                   default=list(range(1, 6)))
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    password = password_prompt()
    project = Path(__file__).resolve().parents[1]
    runtime = yaml.safe_load((project / 'config/runtime.yaml').read_text())
    runtime['run_duration_s'] = 65
    runtime['heartbeat_period_s'] = 5
    runtime['job']['enabled'] = False
    runtime['transport']['enabled'] = False
    runtime['radio']['enabled'] = False
    runtime['features'].update(mobility=False, move=False, role_change=False)
    runtime_b64 = base64.b64encode(yaml.safe_dump(runtime, sort_keys=False).encode()).decode()
    arena_b64 = base64.b64encode((project / 'config/arena.yaml').read_bytes()).decode()
    def one(number):
        rid = f'R{number}'
        source = f'''
import base64,json,pathlib,subprocess,time
base=pathlib.Path.home()/'DPGR_TB4'
src=base/'src/DPGR_TB4'
rid={rid!r};run_id={args.run_id!r}
serial=pathlib.Path('/proc/device-tree/serial-number').read_text().strip('\\x00\\n')
expected={{'R1':'1000000034433c48','R2':'100000007cf13c87',
          'R3':'100000001e29ae6f','R4':'100000006fcd8c34',
          'R5':'100000009477a2e3'}}[rid]
if serial!=expected:raise RuntimeError('serial mismatch')
cfg=base/'config'/(run_id+'-runtime.yaml')
cfg.write_bytes(base64.b64decode({runtime_b64!r}))
arena=base/'config'/(run_id+'-arena.yaml')
arena.write_bytes(base64.b64decode({arena_b64!r}))
if (base/'logs'/run_id/rid).exists():raise RuntimeError('run ID already exists')
active=subprocess.run(['pgrep','-af','dpgr.launch.py'],capture_output=True,text=True)
if active.returncode==0:raise RuntimeError('another DPGR launch active')
command=('source /etc/turtlebot4/setup.bash; '
         'source "$HOME/DPGR_TB4/install/setup.bash"; '
         'export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${{AMENT_PREFIX_PATH:-}}"; '
         'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f4_1" ROS2CLI_DISABLE_DAEMON=1; '
         'timeout 82 ros2 launch dpgr_tb4 dpgr.launch.py '
         f'robot_id:={{rid}} run_id:={{run_id}} '
         f'robots_config:={{src}}/config/robots.yaml '
         f'arena_config:={{arena}} runtime_config:={{cfg}}')
started=time.time_ns()
result=subprocess.run(['bash','-lc',command],capture_output=True,text=True,timeout=90)
folder=base/'logs'/run_id/rid
print(json.dumps({{'robot_id':rid,'run_id':run_id,'rc':result.returncode,
                  'started_utc_ns':started,'ended_utc_ns':time.time_ns(),
                  'manifest':(folder/'manifest.json').exists(),
                  'metrics':(folder/'metrics.jsonl').exists(),
                  'console_tail':(result.stdout+result.stderr)[-800:]}}))
'''
        return rid, python_remote(f'10.11.57.{170+number}', password, source,
                                  timeout=105)
    passed = True
    with ThreadPoolExecutor(max_workers=len(args.robots)) as pool:
        futures = [pool.submit(one, i) for i in args.robots]
        for future in as_completed(futures):
            rid, result = future.result()
            (args.out / f'{rid}.json').write_text(json.dumps(result, indent=2) + '\n')
            try:
                summary = json.loads(result['out'].strip().splitlines()[-1])
                passed &= result['rc'] == 0 and summary['rc'] == 0 and summary['manifest'] and summary['metrics']
            except (ValueError, KeyError, IndexError, TypeError):
                passed = False
            print(json.dumps({'robot_id': rid, 'rc': result['rc'],
                              'tail': result['out'][-550:]}), flush=True)
    if not passed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
