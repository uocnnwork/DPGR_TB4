#!/usr/bin/env python3
"""Bounded, attended low-speed random walk with LiDAR and odometry interlocks.

This is a camera/WFD pilot movement source, not a replacement for Nav2.
No velocity is published until fresh scan and odometry samples have arrived.
"""
import argparse
import json
import math
import random
import signal
import subprocess
import time
from pathlib import Path

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import LaserScan


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--robot-id', choices=('R1', 'R2', 'R3', 'R4', 'R5'), required=True)
    parser.add_argument('--go-id', choices=('R1', 'R2', 'R3', 'R4', 'R5'),
                        default='R3')
    parser.add_argument('--latch-on-stale', action='store_true',
                        help='stop for the rest of this run after a sensor gap during motion')
    parser.add_argument('--duration-s', type=float, default=210)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    rclpy.init()
    node = rclpy.create_node('dpgr_lidar_roam_' + args.robot_id.lower())
    number = args.robot_id[1:]
    sensor_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                            durability=DurabilityPolicy.VOLATILE)
    command_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                             durability=DurabilityPolicy.VOLATILE)
    publisher = node.create_publisher(Twist, f'/robot{number}/cmd_vel_unstamped', command_qos)
    latest = {'scan_at': 0.0, 'odom_at': 0.0, 'front_m': 0.0,
              'left_m': 0.0, 'right_m': 0.0, 'odom_xy': None,
              'odom_path_m': 0.0, 'odom_samples': 0}
    link = {'ok': False, 'checked_at': 0.0}
    halted = False
    moved = False
    halt_reason = None
    rng = random.Random(args.run_id + args.robot_id)

    def on_scan(msg):
        sectors = {'front': [], 'left': [], 'right': []}
        for index, value in enumerate(msg.ranges):
            if not math.isfinite(value) or value < msg.range_min or value > msg.range_max:
                continue
            angle = msg.angle_min + index * msg.angle_increment
            if abs(angle) <= math.radians(38):
                sectors['front'].append(value)
            elif math.radians(38) < angle <= math.radians(120):
                sectors['left'].append(value)
            elif -math.radians(120) <= angle < -math.radians(38):
                sectors['right'].append(value)
        latest['scan_at'] = time.monotonic()
        for name, values in sectors.items():
            latest[name + '_m'] = min(values) if values else 0.0

    def on_odom(msg):
        point = (msg.pose.pose.position.x, msg.pose.pose.position.y)
        if latest['odom_xy'] is not None:
            step = math.dist(point, latest['odom_xy'])
            if step < 0.5:
                latest['odom_path_m'] += step
        latest['odom_xy'] = point
        latest['odom_samples'] += 1
        latest['odom_at'] = time.monotonic()

    node.create_subscription(LaserScan, f'/robot{number}/scan', on_scan, sensor_qos)
    node.create_subscription(Odometry, f'/robot{number}/odom', on_odom, sensor_qos)

    def stop(*_):
        nonlocal halted
        halted = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    start = time.monotonic()
    mode, until = 'turn', start
    last_log = 0.0
    try:
        while rclpy.ok() and not halted and time.monotonic() - start < args.duration_s:
            rclpy.spin_once(node, timeout_sec=0.1)
            now = time.monotonic()
            cmd = Twist()
            if now - link['checked_at'] >= 1:
                link['checked_at'] = now
                marker = Path('/home/ubuntu/DPGR_TB4/state/private-wfd-active.json')
                try:
                    record = json.loads(marker.read_text())
                    manifest = json.loads(Path(record['manifest']).read_text())
                    addresses = json.loads(subprocess.check_output(
                        ['ip', '-j', '-4', 'addr'], timeout=2))
                    expected_ip = ('10.77.1.1' if args.robot_id == args.go_id else
                                   '10.77.1.' + str(int(number) + 1))
                    link['ok'] = (manifest.get('run_id') == args.run_id and
                                  any(dev['ifname'].startswith('p2p-') and
                                      any(item.get('local') == expected_ip
                                          for item in dev.get('addr_info', []))
                                      for dev in addresses))
                except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                    link['ok'] = False
            fresh = (now - latest['scan_at'] < 0.7 and
                     now - latest['odom_at'] < 0.7 and link['ok'] and
                     min(latest['front_m'], latest['left_m'],
                         latest['right_m']) > 0)
            if not fresh:
                mode = 'hold'
                if moved and args.latch_on_stale:
                    halted = True
                    halt_reason = 'sensor_or_wfd_stale_after_motion'
            elif latest['front_m'] < 0.70:
                mode = 'turn'
                until = now + rng.uniform(2.0, 4.0)
            elif mode == 'hold' or now >= until:
                mode = 'drive' if mode == 'turn' else 'turn'
                until = now + rng.uniform(2.0, 5.0)
            if fresh and mode == 'drive' and latest['front_m'] >= 0.90:
                cmd.linear.x = 0.04
            elif fresh and mode == 'turn' and max(
                    latest['left_m'], latest['right_m']) >= 0.35:
                cmd.angular.z = 0.20 if latest['left_m'] >= latest['right_m'] else -0.20
            publisher.publish(cmd)
            moved = moved or bool(cmd.linear.x or cmd.angular.z)
            if now - last_log >= 3:
                print(json.dumps({'run_id': args.run_id, 'robot_id': args.robot_id,
                                  'elapsed_s': round(now-start, 2), 'mode': mode,
                                  'sensors_fresh': fresh,
                                  'front_m': round(latest['front_m'], 2),
                                  'linear_mps': cmd.linear.x,
                                  'angular_rps': cmd.angular.z}), flush=True)
                last_log = now
    finally:
        print(json.dumps({'run_id': args.run_id, 'robot_id': args.robot_id,
                          'event': 'ROAM_ENDED', 'reason': halt_reason or
                          ('signal' if halted else 'duration_reached'),
                          'moved': moved,
                          'odom_path_m': round(latest['odom_path_m'], 3),
                          'odom_samples': latest['odom_samples'],
                          'elapsed_s': round(time.monotonic() - start, 2)}), flush=True)
        zero = Twist()
        for _ in range(20):
            publisher.publish(zero)
            rclpy.spin_once(node, timeout_sec=0.1)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
