#!/usr/bin/env python3
"""R5-only receive-gap probe; never commands motion.

Compare the publisher's reliable/transient-local QoS with best-effort sensor
subscriptions while Nav2 is running. This file is diagnostic, not a runtime
dependency of DPGR.
"""
import json
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--duration', type=float, default=40)
    a = p.parse_args()
    if not 5 <= a.duration <= 120:
        p.error('duration must be 5-120 s')
    rclpy.init()
    node = rclpy.create_node('dpgr_r5_qos_audit')
    samples = {key: [] for key in ('odom_reliable', 'odom_best_effort',
                                  'tf_reliable', 'tf_best_effort', 'scan')}
    def mark(key):
        samples[key].append(time.monotonic())
    def tf_callback(key, msg):
        for transform in msg.transforms:
            if transform.header.frame_id.lstrip('/') == 'odom' and \
               transform.child_frame_id.lstrip('/') == 'base_link':
                mark(key)
    reliable = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE,
                          durability=DurabilityPolicy.VOLATILE)
    best_effort = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT,
                             durability=DurabilityPolicy.VOLATILE)
    subs = []
    for key, qos in [('odom_reliable', reliable), ('odom_best_effort', best_effort)]:
        subs.append(node.create_subscription(Odometry, '/robot5/odom',
                    lambda _, key=key: mark(key), qos))
    for key, qos in [('tf_reliable', reliable), ('tf_best_effort', best_effort)]:
        subs.append(node.create_subscription(TFMessage, '/robot5/tf',
                    lambda msg, key=key: tf_callback(key, msg), qos))
    subs.append(node.create_subscription(LaserScan, '/robot5/scan',
                lambda _: mark('scan'), best_effort))
    start = time.monotonic()
    try:
        while time.monotonic() - start < a.duration:
            rclpy.spin_once(node, timeout_sec=0.1)
        end = time.monotonic()
        result = {}
        for key, times in samples.items():
            gaps = [b-a for a,b in zip(times,times[1:])]
            result[key] = dict(samples=len(times),
                first_after_s=round(times[0]-start,3) if times else None,
                last_before_end_s=round(end-times[-1],3) if times else None,
                max_internal_gap_s=round(max(gaps),3) if gaps else None,
                gaps_over_2s=sum(g > 2 for g in gaps))
        print(json.dumps({'robot': 5, 'duration_s': round(end-start,3),
                          'streams': result}), flush=True)
    finally:
        subs.clear()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
