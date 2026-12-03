#!/usr/bin/env python3
"""Read-only freshness audit of scan, odom, AMCL pose and dynamic TF."""
import argparse
import json
import math
import time

import rclpy
from geometry_msgs.msg import PoseWithCovarianceStamped
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def stamp_s(stamp):
    return stamp.sec + stamp.nanosec * 1e-9


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    p.add_argument('--duration', type=float, default=10.0)
    p.add_argument('--max-age', type=float, default=2.0)
    p.add_argument('--max-covariance-xy', type=float, default=0.5,
                   help='sum of x and y variances, m^2')
    a = p.parse_args()
    if not 1 <= a.duration <= 60 or not 0 < a.max_age <= 10:
        p.error('invalid duration or max-age')
    rclpy.init()
    node = rclpy.create_node(f'dpgr_pose_audit_r{a.robot}')
    prefix = f'/robot{a.robot}'
    seen = {}

    def remember(name, msg):
        seen[name] = {'received_wall_s': time.time(),
                      'stamp_s': stamp_s(msg.header.stamp),
                      'frame_id': msg.header.frame_id}
        if name == 'amcl_pose':
            pose = msg.pose.pose
            seen[name]['x'] = pose.position.x
            seen[name]['y'] = pose.position.y
            seen[name]['covariance_xy_m2'] = msg.pose.covariance[0] + msg.pose.covariance[7]

    def tf_callback(msg):
        for transform in msg.transforms:
            parent = transform.header.frame_id.lstrip('/')
            child = transform.child_frame_id.lstrip('/')
            if (parent, child) in (('map', 'odom'), ('odom', 'base_link')):
                seen[f'tf_{parent}_{child}'] = {
                    'received_wall_s': time.time(),
                    'stamp_s': stamp_s(transform.header.stamp),
                    'frame_id': parent, 'child_frame_id': child}

    subs = [
        node.create_subscription(LaserScan, prefix + '/scan',
                                 lambda m: remember('scan', m), qos_profile_sensor_data),
        node.create_subscription(Odometry, prefix + '/odom',
                                 lambda m: remember('odom', m), qos_profile_sensor_data),
        node.create_subscription(PoseWithCovarianceStamped, prefix + '/amcl_pose',
                                 lambda m: remember('amcl_pose', m), QoSProfile(depth=10,
                                 reliability=ReliabilityPolicy.RELIABLE)),
        node.create_subscription(TFMessage, prefix + '/tf', tf_callback,
                                 QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE)),
    ]
    deadline = time.monotonic() + a.duration
    try:
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
        now = time.time()
        required = ('scan', 'odom', 'amcl_pose', 'tf_map_odom', 'tf_odom_base_link')
        for entry in seen.values():
            entry['age_s'] = round(now - entry['stamp_s'], 3)
        issues = []
        for key in required:
            if key not in seen:
                issues.append(key + '_missing')
            elif not math.isfinite(seen[key]['age_s']) or abs(seen[key]['age_s']) > a.max_age:
                issues.append(key + '_stale')
        pose = seen.get('amcl_pose')
        if pose:
            if pose['frame_id'].lstrip('/') != 'map':
                issues.append('pose_not_in_map_frame')
            if not math.isfinite(pose['covariance_xy_m2']) or pose['covariance_xy_m2'] > a.max_covariance_xy:
                issues.append('pose_covariance_high')
        print(json.dumps({'robot': a.robot, 'ready_for_pose_review': not issues,
                          'issues': issues, 'observations': seen}, ensure_ascii=False))
    finally:
        subs.clear()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
