#!/usr/bin/env python3
"""Measure receive gaps in scan, odom and TF without commanding motion."""
import argparse
import json
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    parser.add_argument('--duration', type=float, default=30.0)
    args = parser.parse_args()
    if not 5 <= args.duration <= 120:
        parser.error('duration must be 5–120 seconds')

    rclpy.init()
    node = rclpy.create_node(f'dpgr_stream_gap_audit_r{args.robot}')
    received = {name: [] for name in ('scan', 'odom', 'map_odom', 'odom_base')}

    def mark(name):
        received[name].append(time.monotonic())

    def tf_callback(message):
        for transform in message.transforms:
            edge = (transform.header.frame_id.lstrip('/'),
                    transform.child_frame_id.lstrip('/'))
            if edge == ('map', 'odom'):
                mark('map_odom')
            elif edge == ('odom', 'base_link'):
                mark('odom_base')

    prefix = f'/robot{args.robot}'
    subs = [
        node.create_subscription(LaserScan, prefix + '/scan',
                                 lambda _: mark('scan'), qos_profile_sensor_data),
        node.create_subscription(Odometry, prefix + '/odom',
                                 lambda _: mark('odom'), qos_profile_sensor_data),
        node.create_subscription(TFMessage, prefix + '/tf', tf_callback,
                                 QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE)),
    ]
    started = time.monotonic()
    try:
        while time.monotonic() - started < args.duration:
            rclpy.spin_once(node, timeout_sec=0.2)
        ended = time.monotonic()
        metrics = {}
        for name, times in received.items():
            gaps = [b - a for a, b in zip(times, times[1:])]
            metrics[name] = {
                'samples': len(times),
                'first_after_s': round(times[0] - started, 3) if times else None,
                'last_before_end_s': round(ended - times[-1], 3) if times else None,
                'max_internal_gap_s': round(max(gaps), 3) if gaps else None,
                'gaps_over_1s': sum(gap > 1 for gap in gaps),
                'gaps_over_2s': sum(gap > 2 for gap in gaps),
            }
        print(json.dumps({'robot': args.robot, 'duration_s': round(ended-started, 3),
                          'streams': metrics}, ensure_ascii=False))
    finally:
        subs.clear()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
