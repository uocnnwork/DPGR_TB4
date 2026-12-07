#!/usr/bin/env python3
"""Run one bounded F1.4 agent from a transient systemd service."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import yaml

BASE = Path('/home/ubuntu/DPGR_TB4')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('robot_id', choices=('R1', 'R2', 'R3', 'R4', 'R5'))
    p.add_argument('run_id')
    a = p.parse_args()
    src = BASE / 'src/DPGR_TB4'
    cfg = BASE / 'config' / (a.run_id + '-' + a.robot_id + '.yaml')
    runtime = yaml.safe_load(cfg.read_text())
    if runtime.get('radio', {}).get('mode') == 'private' and os.geteuid() != 0:
        raise RuntimeError('private WFD worker must be launched as root')
    robots = BASE / 'config' / (a.run_id + '-robots.yaml')
    robot = next((row for row in yaml.safe_load(robots.read_text())['robots']
                  if row['robot_id'] == a.robot_id), None)
    if robot is None:
        raise ValueError('robot missing from trial manifest')
    rmw = robot['rmw_implementation']
    domain = int(robot['ros_domain_id'])
    if rmw not in ('rmw_fastrtps_cpp', 'rmw_cyclonedds_cpp') or not 0 <= domain <= 232:
        raise ValueError('invalid per-robot DDS settings')
    console = BASE / 'logs' / a.run_id / (a.robot_id + '.worker.log')
    console.parent.mkdir(parents=True, exist_ok=True)
    # The private-WFD worker runs as root. On R1-R3, FastDDS shared-memory
    # delivery from ubuntu-owned camera/sensor nodes gave root zero frames;
    # UDPv4 received camera, scan and odom in a measured R3 read-only probe.
    fastdds_overrides = (
        'export ROS_SUPER_CLIENT=True FASTDDS_BUILTIN_TRANSPORTS=UDPv4; '
        if rmw == 'rmw_fastrtps_cpp' else '')
    setup = (
        'export HOME=/home/ubuntu; '
        'source /etc/turtlebot4/setup.bash; '
        'source "$HOME/DPGR_TB4/install/setup.bash"; '
        f'export RMW_IMPLEMENTATION={rmw} ROS_DOMAIN_ID={domain}; '
        f'{fastdds_overrides}'
        'export AMENT_PREFIX_PATH="$HOME/DPGR_TB4/install/dpgr_tb4:${AMENT_PREFIX_PATH:-}"; '
        'export PYTHONPATH="$HOME/DPGR_TB4/install/dpgr_tb4/lib/python3.12/site-packages:${PYTHONPATH:-}"; '
        'export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f1_4_ros" ROS2CLI_DISABLE_DAEMON=1; '
    )
    args = (
        f'robot_id:={a.robot_id} run_id:={a.run_id} '
        f'robots_config:={robots} '
        f'arena_config:={src}/config/arena.yaml runtime_config:={cfg}'
    )
    preflight_args = (
        f'--robot-id {a.robot_id} --run-id {a.run_id} '
        f'--robots-config {robots} '
        f'--arena-config {src}/config/arena.yaml --runtime-config {cfg}'
    )
    with console.open('x') as out:
        out.write(json.dumps({'started_utc_ns': time.time_ns(),
                              'robot_id': a.robot_id, 'run_id': a.run_id}) + '\n')
        out.flush()
        try:
            check = subprocess.run(['bash', '-lc', setup +
                                    'ros2 run dpgr_tb4 dpgr_ops preflight ' + preflight_args],
                                   stdout=out, stderr=subprocess.STDOUT, timeout=35)
            if check.returncode:
                return check.returncode
        except subprocess.TimeoutExpired:
            # On loaded FastDDS robots the preflight can print its complete
            # verdict, then stall while shutting down its ROS context. The
            # subprocess has been killed by run(); accept only the exact
            # complete PASS record for this robot and run.
            out.flush()
            report_text = console.read_text().partition('\n')[2].lstrip()
            try:
                verdict, _ = json.JSONDecoder().raw_decode(report_text)
            except json.JSONDecodeError:
                raise RuntimeError('preflight timed out without a complete verdict')
            if (verdict.get('ready') is not True or verdict.get('issues') != [] or
                    verdict.get('robot_id') != a.robot_id or
                    verdict.get('run_id') != a.run_id):
                raise RuntimeError('preflight timed out without a matching PASS')
            out.write('PREFLIGHT_SHUTDOWN_TIMEOUT_AFTER_PASS\n')
            out.flush()
        proc = subprocess.Popen(['bash', '-lc', setup +
                                 'ros2 launch dpgr_tb4 dpgr.launch.py ' + args],
                                stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True)
        pidfile = Path('/tmp') / f'dpgr-{a.run_id}-{a.robot_id}.pid'
        pidfile.write_text(str(proc.pid) + '\n')
        try:
            if runtime['run_duration_s'] == 0:
                return proc.wait()
            startup_wait = float(runtime.get('startup_gate', {}).get('max_wait_s', 0))
            return proc.wait(timeout=float(runtime['run_duration_s']) + startup_wait + 40)
        finally:
            pidfile.unlink(missing_ok=True)
            subprocess.run(['chown', '-R', 'ubuntu:ubuntu',
                            str(BASE / 'logs' / a.run_id)], check=False)
            spool = BASE / 'spool' / a.run_id / a.robot_id
            if spool.is_dir():
                subprocess.run(['chown', '-R', 'ubuntu:ubuntu', str(spool)], check=False)


if __name__ == '__main__':
    raise SystemExit(main())
