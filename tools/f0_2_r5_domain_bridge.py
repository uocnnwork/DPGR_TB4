#!/usr/bin/env python3
"""R5 diagnostic: relay sensor topics from system domain 0 to DPGR domain 35.

No command topics are bridged. This probe cannot move the robot.
"""
import argparse
from collections import deque
import json
import threading
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--duration', type=float, default=90,
                        help='bridge lifetime in seconds (5-3600)')
    parser.add_argument('--scan-delay-s', type=float, default=0.0,
                        help='delay scan delivery while preserving its timestamp')
    args = parser.parse_args()
    if not 5 <= args.duration <= 3600:
        parser.error('duration must be 5-3600 s')
    if not 0 <= args.scan_delay_s <= 2:
        parser.error('scan delay must be 0-2 s')
    contexts = [Context(), Context()]
    rclpy.init(context=contexts[0], domain_id=0)
    rclpy.init(context=contexts[1], domain_id=35)
    src = rclpy.create_node('dpgr_r5_bridge_source', context=contexts[0])
    dst = rclpy.create_node('dpgr_r5_bridge_target', context=contexts[1])
    reliable = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE,
                          durability=DurabilityPolicy.VOLATILE)
    scan_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT,
                          durability=DurabilityPolicy.VOLATILE)
    static_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                            durability=DurabilityPolicy.TRANSIENT_LOCAL)
    # R5's system create3_repub may stop emitting /robot5/odom and the
    # odom->base_link edge of /robot5/tf even while Create 3's raw streams
    # remain healthy. Keep this workaround inside DPGR's isolated domain.
    specs = [
        ('raw_odom', '/robot5/_do_not_use/odom', '/robot5/odom', Odometry, scan_qos),
        ('raw_tf', '/robot5/_do_not_use/tf', '/robot5/tf', TFMessage, reliable),
        ('other_tf', '/robot5/tf', '/robot5/tf', TFMessage, reliable),
        ('static_tf', '/robot5/tf_static', '/robot5/tf_static', TFMessage, static_qos),
        ('scan', '/robot5/scan', '/robot5/scan', LaserScan, scan_qos),
    ]
    counts = {key: 0 for key, *_ in specs}
    pending_scans = deque()
    pubs = {key: dst.create_publisher(typ, target, static_qos if key == 'static_tf' else reliable if key in ('raw_odom', 'raw_tf', 'other_tf') else scan_qos)
            for key, _, target, typ, _ in specs}
    static_transforms = {}
    def flush_scans():
        now = time.monotonic()
        while pending_scans and now - pending_scans[0][0] >= args.scan_delay_s:
            _, message = pending_scans.popleft()
            pubs['scan'].publish(message)
            counts['scan'] += 1

    def callback(name):
        def relay(message):
            if name == 'scan' and args.scan_delay_s:
                pending_scans.append((time.monotonic(), message))
                return
            if name == 'static_tf':
                # Several ROS publishers contribute different fixed frames.
                # A single transient-local output publisher must retain all of
                # them together; otherwise late AMCL/Nav2 subscribers only see
                # the last publisher's sample.
                for transform in message.transforms:
                    static_transforms[transform.child_frame_id] = transform
                pubs[name].publish(TFMessage(
                    transforms=list(static_transforms.values())))
            elif name == 'other_tf':
                # Preserve robot_state_publisher joint frames, but prefer the
                # raw Create 3 edge to avoid duplicate odom->base_link TF.
                transforms = [t for t in message.transforms if not (
                    t.header.frame_id.lstrip('/') == 'odom' and
                    t.child_frame_id.lstrip('/') == 'base_link')]
                if transforms:
                    pubs[name].publish(TFMessage(transforms=transforms))
            else:
                pubs[name].publish(message)
            counts[name] += 1
        return relay
    subs = [src.create_subscription(typ, source, callback(key), qos)
            for key, source, _, typ, qos in specs]
    scan_timer = src.create_timer(0.05, flush_scans) if args.scan_delay_s else None
    executors = [SingleThreadedExecutor(context=ctx) for ctx in contexts]
    executors[0].add_node(src)
    executors[1].add_node(dst)
    threads = [threading.Thread(target=executor.spin, daemon=True)
               for executor in executors]
    for thread in threads:
        thread.start()
    try:
        time.sleep(args.duration)
    except KeyboardInterrupt:
        pass
    finally:
        print(json.dumps({'duration_s': args.duration, 'relayed': counts,
                          'static_frames': sorted(static_transforms)}), flush=True)
        for executor in executors:
            executor.shutdown(timeout_sec=2)
        for thread in threads:
            thread.join(timeout=2)
        subs.clear()
        if scan_timer is not None:
            src.destroy_timer(scan_timer)
        src.destroy_node()
        dst.destroy_node()
        for context in contexts:
            if context.ok():
                context.shutdown()


if __name__ == '__main__':
    main()
