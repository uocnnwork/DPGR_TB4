#!/usr/bin/env python3
"""Bounded, no-motion SLAM preflight for R5 using DPGR's sensor-only bridge."""

import json
import os
from pathlib import Path
import signal
import subprocess
import time


BASE = Path.home() / 'DPGR_TB4'
TOOLS = BASE / 'tools'


def stop(process):
    if process.poll() is not None:
        return
    os.killpg(process.pid, signal.SIGINT)
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=5)


def main():
    serial = Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
    if serial != '100000009477a2e3':
        raise RuntimeError('This probe is only for R5')
    folder = BASE / 'logs/f0' / ('r5_slam_static_' + time.strftime('%Y%m%d_%H%M%S'))
    folder.mkdir(parents=True, exist_ok=False)
    bridge_log = (folder / 'bridge.log').open('w')
    slam_log = (folder / 'slam.log').open('w')
    bridge = slam = None
    result = {'folder': str(folder), 'robot_id': 'R5', 'motion_command_sent': False}
    try:
        env = os.environ.copy()
        env['ROS_LOG_DIR'] = str(folder / 'ros')
        env['ROS2CLI_DISABLE_DAEMON'] = '1'
        env['ROS_DOMAIN_ID'] = '0'
        bridge = subprocess.Popen(
            ['python3', str(TOOLS / 'f0_2_r5_domain_bridge.py'),
             '--duration', '120', '--scan-delay-s', '1.0'],
            stdout=bridge_log, stderr=subprocess.STDOUT, env=env,
            start_new_session=True)
        time.sleep(7)
        if bridge.poll() is not None:
            raise RuntimeError('sensor bridge stopped during startup')
        env['ROS_DOMAIN_ID'] = '35'
        slam = subprocess.Popen(
            ['ros2', 'launch', 'turtlebot4_navigation', 'slam.launch.py',
             'namespace:=robot5', 'use_sim_time:=false',
             'params:=' + str(BASE / 'config/slam_r5_pilot.yaml')],
            stdout=slam_log, stderr=subprocess.STDOUT, env=env,
            start_new_session=True)
        time.sleep(18)
        if slam.poll() is not None:
            raise RuntimeError('SLAM launch stopped during startup')
        graph = subprocess.run(
            ['ros2', 'node', 'info', '/robot5/slam_toolbox'],
            env=env, text=True, capture_output=True, timeout=12)
        result['slam_graph_returncode'] = graph.returncode
        result['slam_graph'] = (graph.stdout + graph.stderr)[-4000:]
        topics = subprocess.run(
            ['ros2', 'topic', 'list', '-t'],
            env=env, text=True, capture_output=True, timeout=12)
        result['map_topics'] = [line for line in topics.stdout.splitlines()
                                if '/map' in line or '/tf' in line]
        tf = subprocess.run(
            ['timeout', '8', 'ros2', 'run', 'tf2_ros', 'tf2_echo',
             'odom', 'rplidar_link', '--ros-args',
             '-r', '/tf:=/robot5/tf',
             '-r', '/tf_static:=/robot5/tf_static'],
            env=env, text=True, capture_output=True, timeout=12)
        result['tf_echo_returncode'] = tf.returncode
        result['tf_echo_output'] = (tf.stdout + tf.stderr)[-1500:]
        pose = subprocess.run(
            ['python3', str(TOOLS / 'f0_2_pose_audit.py'),
             '--robot', '5', '--duration', '5'],
            env=env, text=True, capture_output=True, timeout=12)
        result['pose_audit_returncode'] = pose.returncode
        if pose.returncode == 0:
            result['pose_audit'] = json.loads(pose.stdout.strip().splitlines()[-1])
        audit = subprocess.run(
            ['python3', str(TOOLS / 'f0_2_stream_gap_audit.py'),
             '--robot', '5', '--duration', '30'],
            env=env, text=True, capture_output=True, timeout=45)
        result['audit_returncode'] = audit.returncode
        result['audit_stderr'] = audit.stderr[-1500:]
        if audit.returncode == 0:
            result['audit'] = json.loads(audit.stdout.strip().splitlines()[-1])
            streams = result['audit']['streams']
            result['passed'] = all(
                streams[name]['samples'] > 10 and
                streams[name]['last_before_end_s'] < 1 and
                streams[name]['gaps_over_2s'] == 0
                for name in ('scan', 'odom', 'map_odom', 'odom_base'))
        else:
            result['passed'] = False
        if result['passed']:
            prefix = folder / 'map_probe'
            saver = subprocess.run(
                ['ros2', 'run', 'nav2_map_server', 'map_saver_cli',
                 '-t', '/robot5/map', '-f', str(prefix)],
                env=env, text=True, capture_output=True, timeout=25)
            result['map_saver_returncode'] = saver.returncode
            result['map_saver_output'] = (saver.stdout + saver.stderr)[-1500:]
            result['map_files'] = {
                suffix: (prefix.with_suffix(suffix).stat().st_size
                         if prefix.with_suffix(suffix).is_file() else 0)
                for suffix in ('.yaml', '.pgm')}
            result['passed'] = (saver.returncode == 0 and
                                all(result['map_files'].values()))
    except Exception as exc:
        result['passed'] = False
        result['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        if slam is not None:
            stop(slam)
        if bridge is not None:
            stop(bridge)
        bridge_log.close()
        slam_log.close()
        (folder / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
