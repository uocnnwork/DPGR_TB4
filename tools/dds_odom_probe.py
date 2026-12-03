#!/usr/bin/env python3
"""Isolated ROS 2 odometry pub/sub probe; never publishes robot commands."""

import argparse
import json
import math
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=('publish', 'subscribe'))
    parser.add_argument('--topic', default='/dpgr/dds_probe/odom')
    parser.add_argument('--duration', type=float, default=20.0)
    parser.add_argument('--rate-hz', type=float, default=20.0)
    args = parser.parse_args()
    if not 1 <= args.duration <= 180 or not 1 <= args.rate_hz <= 100:
        parser.error('duration or rate outside test bounds')

    rclpy.init()
    node = rclpy.create_node('dpgr_dds_odom_probe_' + args.role)
    qos = QoSProfile(depth=20, reliability=ReliabilityPolicy.BEST_EFFORT)
    started = time.monotonic()
    observed = []
    sequences = []
    sent = 0

    def receive(msg):
        observed.append(time.monotonic())
        sequences.append(int(msg.pose.pose.position.x))

    if args.role == 'publish':
        publisher = node.create_publisher(Odometry, args.topic, qos)

        def send():
            nonlocal sent
            msg = Odometry()
            msg.header.stamp = node.get_clock().now().to_msg()
            msg.header.frame_id = 'odom'
            msg.child_frame_id = 'base_link'
            msg.pose.pose.position.x = float(sent)
            publisher.publish(msg)
            sent += 1

        timer = node.create_timer(1 / args.rate_hz, send)
    else:
        subscription = node.create_subscription(Odometry, args.topic, receive, qos)

    try:
        while time.monotonic() - started < args.duration:
            rclpy.spin_once(node, timeout_sec=0.1)
    finally:
        ended = time.monotonic()
        gaps = [b - a for a, b in zip(observed, observed[1:])]
        skipped = sum(max(0, b - a - 1) for a, b in zip(sequences, sequences[1:]))
        print(json.dumps({
            'role': args.role,
            'rmw': rclpy.get_rmw_implementation_identifier(),
            'topic': args.topic,
            'duration_s': round(ended - started, 3),
            'sent': sent,
            'received': len(observed),
            'first_after_s': round(observed[0] - started, 3) if observed else None,
            'last_before_end_s': round(ended - observed[-1], 3) if observed else None,
            'max_internal_gap_s': round(max(gaps), 3) if gaps else None,
            'gaps_over_1s': sum(g > 1 for g in gaps),
            'sequence_skips': skipped,
        }), flush=True)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
