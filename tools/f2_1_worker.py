#!/usr/bin/env python3
"""Run one bounded F2.1 GO agent from a transient systemd service."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time

BASE = Path('/home/ubuntu/DPGR_TB4')


def main():
    # Private WFD needs root for radio ownership, but all persistent state
    # remains in ubuntu's isolated DPGR_TB4 directory.
    os.environ['HOME'] = '/home/ubuntu'
    p = argparse.ArgumentParser()
    p.add_argument('robot_id', choices=('R1', 'R2', 'R3', 'R4', 'R5'))
    p.add_argument('run_id')
    p.add_argument('--timeout-s', type=int, default=260)
    a = p.parse_args()
    src = BASE / 'src/DPGR_TB4'
    cfg = BASE / 'config' / (a.run_id + '.yaml')
    console = BASE / 'logs' / a.run_id / (a.robot_id + '.worker.log')
    console.parent.mkdir(parents=True, exist_ok=True)
    pidfile = Path('/tmp') / f'dpgr-{a.run_id}-{a.robot_id}.pid'
    setup = (
        'source /etc/turtlebot4/setup.bash; '
        'source "$HOME/DPGR_TB4/install/setup.bash"; '
        'export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${AMENT_PREFIX_PATH:-}"; '
        'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f2_1_ros" ROS2CLI_DISABLE_DAEMON=1; '
    )
    launch_args = (
        f'robot_id:={a.robot_id} run_id:={a.run_id} '
        f'robots_config:={BASE}/config/{a.run_id}-robots.yaml '
        f'arena_config:={src}/config/arena.yaml runtime_config:={cfg}'
    )
    preflight_args = (
        f'--robot-id {a.robot_id} --run-id {a.run_id} '
        f'--robots-config {BASE}/config/{a.run_id}-robots.yaml '
        f'--arena-config {src}/config/arena.yaml --runtime-config {cfg}'
    )
    with console.open('x') as out:
        out.write(json.dumps({'started_utc_ns': time.time_ns(),
                              'robot_id': a.robot_id, 'run_id': a.run_id,
                              'runtime_config': str(cfg)}) + '\n')
        out.flush()
        check = subprocess.run(
            ['bash', '-lc', setup + 'ros2 run dpgr_tb4 dpgr_ops preflight ' + preflight_args],
            stdout=out, stderr=subprocess.STDOUT, timeout=20,
        )
        if check.returncode:
            return check.returncode
        proc = subprocess.Popen(
            ['bash', '-lc', setup + 'ros2 launch dpgr_tb4 dpgr.launch.py ' + launch_args],
            stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
        )
        pidfile.write_text(str(proc.pid) + '\n')
        try:
            return proc.wait(timeout=a.timeout_s)
        finally:
            pidfile.unlink(missing_ok=True)
            subprocess.run(['chown', '-R', 'ubuntu:ubuntu',
                            str(BASE / 'logs' / a.run_id)], check=False)


if __name__ == '__main__':
    raise SystemExit(main())
