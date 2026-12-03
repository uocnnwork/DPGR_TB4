#!/usr/bin/env python3
"""Audit live map-frame pose from TF while the robot is stationary."""
import argparse
import json
import math
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def yaw(quaternion):
    return math.atan2(
        2 * (quaternion.w * quaternion.z + quaternion.x * quaternion.y),
        1 - 2 * (quaternion.y * quaternion.y + quaternion.z * quaternion.z),
    )


def compose_pose(map_odom, odom_base):
    map_odom = map_odom.transform
    odom_base = odom_base.transform
    heading = yaw(map_odom.rotation)
    c, s = math.cos(heading), math.sin(heading)
    dx, dy = odom_base.translation.x, odom_base.translation.y
    return {'x_m': round(map_odom.translation.x + c * dx - s * dy, 4),
            'y_m': round(map_odom.translation.y + s * dx + c * dy, 4),
            'yaw_rad': round(math.atan2(math.sin(heading + yaw(odom_base.rotation)),
                                        math.cos(heading + yaw(odom_base.rotation))), 4)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    parser.add_argument('--duration', type=float, default=6.0)
    parser.add_argument('--max-age', type=float, default=2.0)
    args = parser.parse_args()
    if not 1 <= args.duration <= 30 or not 0 < args.max_age <= 10:
        parser.error('invalid duration/max-age')

    rclpy.init()
    node = rclpy.create_node(f'dpgr_tf_pose_audit_r{args.robot}')
    latest = {}
    prefix = f'/robot{args.robot}'

    def remember(name, msg):
        latest[name] = (time.time(), msg)

    def tf_callback(message):
        for transform in message.transforms:
            edge = (transform.header.frame_id.lstrip('/'),
                    transform.child_frame_id.lstrip('/'))
            if edge == ('map', 'odom'):
                remember('map_odom', transform)
            elif edge == ('odom', 'base_link'):
                remember('odom_base', transform)

    subscriptions = [
        node.create_subscription(LaserScan, prefix + '/scan',
                                 lambda m: remember('scan', m), qos_profile_sensor_data),
        node.create_subscription(Odometry, prefix + '/odom',
                                 lambda m: remember('odom', m), qos_profile_sensor_data),
        node.create_subscription(TFMessage, prefix + '/tf', tf_callback,
                                 QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE)),
    ]
    try:
        deadline = time.monotonic() + args.duration
        next_sample = time.monotonic()
        samples = []
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
            if time.monotonic() >= next_sample and all(
                    name in latest for name in ('map_odom', 'odom_base')):
                samples.append(compose_pose(latest['map_odom'][1], latest['odom_base'][1]))
                next_sample = time.monotonic() + 1.0
        now = time.time()
        ages = {name: round(now - received_at, 3)
                for name, (received_at, _) in latest.items()}
        issues = [name + '_missing_or_stale'
                  for name in ('scan', 'odom', 'map_odom', 'odom_base')
                  if name not in ages or ages[name] > args.max_age]
        pose = None
        if 'map_odom' in latest and 'odom_base' in latest:
            pose = compose_pose(latest['map_odom'][1], latest['odom_base'][1])
            if not all(math.isfinite(v) for v in pose.values()):
                issues.append('map_pose_nonfinite')
        drift = None
        if samples:
            start = samples[0]
            drift = round(max(math.hypot(sample['x_m'] - start['x_m'],
                                         sample['y_m'] - start['y_m'])
                              for sample in samples), 4)
        print(json.dumps({'robot': args.robot, 'map_pose_tf': pose,
                          'received_ages_s': ages,
                          'stationary_pose_drift_m': drift,
                          'pose_samples': samples,
                          'fresh_tf_pose_for_review': not issues,
                          'issues': issues}, ensure_ascii=False))
    finally:
        subscriptions.clear()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
