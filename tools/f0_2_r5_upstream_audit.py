#!/usr/bin/env python3
"""Compare R5 Create 3's hidden odom/TF with republished topics."""

import argparse
import json
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--duration', type=float, default=65)
    a = p.parse_args()
    if not 5 <= a.duration <= 120:
        p.error('duration must be 5–120 s')
    rclpy.init()
    node = rclpy.create_node('dpgr_r5_upstream_audit')
    labels = ('raw_odom', 'republished_odom', 'raw_odom_tf',
              'republished_odom_tf', 'scan')
    samples = {name: [] for name in labels}
    stamp_ages = {name: [] for name in ('raw_odom', 'republished_odom')}

    def mark(label, stamp=None):
        now = time.monotonic()
        samples[label].append(now)
        if stamp is not None:
            stamp_ages[label].append(time.time() - (stamp.sec + stamp.nanosec * 1e-9))

    def on_odom(label):
        return lambda msg: mark(label, msg.header.stamp)

    def on_tf(label):
        def callback(msg):
            if any(t.header.frame_id.lstrip('/') == 'odom' and
                   t.child_frame_id.lstrip('/') == 'base_link'
                   for t in msg.transforms):
                mark(label)
        return callback

    qos = QoSProfile(depth=20, reliability=ReliabilityPolicy.BEST_EFFORT)
    subs = [
        node.create_subscription(Odometry, '/robot5/_do_not_use/odom',
                                 on_odom('raw_odom'), qos),
        node.create_subscription(Odometry, '/robot5/odom',
                                 on_odom('republished_odom'), qos),
        node.create_subscription(TFMessage, '/robot5/_do_not_use/tf',
                                 on_tf('raw_odom_tf'), qos),
        node.create_subscription(TFMessage, '/robot5/tf',
                                 on_tf('republished_odom_tf'), qos),
        node.create_subscription(LaserScan, '/robot5/scan',
                                 lambda _: mark('scan'), qos),
    ]
    start = time.monotonic()
    try:
        while time.monotonic() - start < a.duration:
            rclpy.spin_once(node, timeout_sec=0.1)
        end = time.monotonic()
        result = {}
        for label, times in samples.items():
            gaps = [b - a for a, b in zip(times, times[1:])]
            result[label] = {
                'samples': len(times),
                'first_after_s': round(times[0] - start, 3) if times else None,
                'last_before_end_s': round(end - times[-1], 3) if times else None,
                'max_internal_gap_s': round(max(gaps), 3) if gaps else None,
                'gaps_over_2s': sum(g > 2 for g in gaps),
                'max_stamp_age_s': round(max(stamp_ages[label]), 3)
                if stamp_ages.get(label) else None,
            }
        print(json.dumps({'duration_s': round(end - start, 3),
                          'streams': result}), flush=True)
    finally:
        subs.clear()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
