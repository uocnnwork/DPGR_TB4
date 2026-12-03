#!/usr/bin/env python3
"""Attended R5 2-second motion probe with fresh sensor interlocks and stop burst."""
import json
import math
import signal
import time

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.qos import QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import LaserScan
from tf2_msgs.msg import TFMessage


def main():
    rclpy.init()
    node = rclpy.create_node('dpgr_r5_attended_motion_probe')
    command_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    publisher = node.create_publisher(Twist, '/robot5/cmd_vel_unstamped', command_qos)
    samples = {key: [] for key in ('scan', 'odom', 'odom_tf')}
    poses = []
    front = [None]
    interrupted = [False]

    def on_scan(msg):
        now = time.monotonic()
        samples['scan'].append(now)
        values = [value for index, value in enumerate(msg.ranges)
                  if math.isfinite(value) and msg.range_min < value < msg.range_max
                  and abs(msg.angle_min + index * msg.angle_increment) <= math.radians(35)]
        front[0] = min(values) if values else None

    def on_odom(msg):
        now = time.monotonic()
        samples['odom'].append(now)
        poses.append((now, msg.pose.pose.position.x, msg.pose.pose.position.y,
                      msg.twist.twist.linear.x))

    def on_tf(msg):
        if any(t.header.frame_id.lstrip('/') == 'odom' and
               t.child_frame_id.lstrip('/') == 'base_link' for t in msg.transforms):
            samples['odom_tf'].append(time.monotonic())

    node.create_subscription(LaserScan, '/robot5/scan', on_scan, qos_profile_sensor_data)
    node.create_subscription(Odometry, '/robot5/odom', on_odom, qos_profile_sensor_data)
    node.create_subscription(TFMessage, '/robot5/tf', on_tf,
                             QoSProfile(depth=20, reliability=ReliabilityPolicy.RELIABLE))
    signal.signal(signal.SIGINT, lambda *_: interrupted.__setitem__(0, True))
    signal.signal(signal.SIGTERM, lambda *_: interrupted.__setitem__(0, True))

    def stop_burst():
        until = time.monotonic() + 2.0
        while time.monotonic() < until:
            publisher.publish(Twist())
            rclpy.spin_once(node, timeout_sec=0.05)

    started = time.monotonic()
    motion_started = False
    command_duration = 0.0
    reason = 'not started'
    before = None
    try:
        # Require several consecutive fresh samples before the first command.
        ready_since = None
        while not interrupted[0] and time.monotonic() - started < 20:
            rclpy.spin_once(node, timeout_sec=0.05)
            now = time.monotonic()
            fresh = (samples['scan'] and samples['odom'] and samples['odom_tf'] and
                     now - samples['scan'][-1] < 0.5 and
                     now - samples['odom'][-1] < 0.5 and
                     now - samples['odom_tf'][-1] < 0.5 and
                     front[0] is not None and front[0] >= 0.9)
            if not fresh:
                ready_since = None
            elif ready_since is None:
                ready_since = now
            elif now - ready_since >= 2.0:
                break
        else:
            reason = 'fresh-sensor/clearance gate failed'
        if ready_since is not None and time.monotonic() - ready_since >= 2.0 \
                and not interrupted[0]:
            before = poses[-1]
            command = Twist()
            command.linear.x = 0.03
            motion_started = True
            move_start = time.monotonic()
            while not interrupted[0] and time.monotonic() - move_start < 2.0:
                now = time.monotonic()
                if (now - samples['scan'][-1] >= 0.5 or
                        now - samples['odom'][-1] >= 0.5 or
                        now - samples['odom_tf'][-1] >= 0.5):
                    reason = 'sensor stale during motion'
                    break
                if front[0] is None or front[0] < 0.8:
                    reason = 'obstacle during motion'
                    break
                publisher.publish(command)
                rclpy.spin_once(node, timeout_sec=0.05)
            command_duration = time.monotonic() - move_start
            if reason == 'not started':
                reason = 'completed' if not interrupted[0] else 'operator interrupt'
        stop_burst()
        # Continue recording after the stop, with no more nonzero commands.
        until = time.monotonic() + 20
        while not interrupted[0] and time.monotonic() < until:
            rclpy.spin_once(node, timeout_sec=0.1)
    finally:
        stop_burst()
        result = {'motion_started': motion_started, 'reason': reason,
                  'command_mps': 0.03 if motion_started else 0,
                  'command_duration_s': round(command_duration, 3),
                  'front_clearance_m': round(front[0], 3) if front[0] is not None else None,
                  'displacement_m': round(math.hypot(poses[-1][1] - before[1],
                                                       poses[-1][2] - before[2]), 4)
                  if before and poses else None,
                  'final_reported_speed_mps': poses[-1][3] if poses else None}
        for name, times in samples.items():
            gaps = [b - a for a, b in zip(times, times[1:])]
            result[name] = {'samples': len(times),
                            'max_gap_s': round(max(gaps), 3) if gaps else None,
                            'gaps_over_2s': sum(gap > 2 for gap in gaps),
                            'last_age_s': round(time.monotonic() - times[-1], 3)
                            if times else None}
        print(json.dumps(result), flush=True)
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
