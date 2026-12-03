#!/usr/bin/env python3
"""Bounded R2 Nav2 cancel test; records command and measured speed, then stops."""
import argparse
import json
import math
import time

import rclpy
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseStamped, TwistStamped
from nav_msgs.msg import Odometry
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionClient
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import LaserScan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--x', type=float, required=True)
    parser.add_argument('--y', type=float, required=True)
    parser.add_argument('--yaw', type=float, required=True)
    parser.add_argument('--speed-cap', type=float, default=0.05)
    args = parser.parse_args()
    if not all(math.isfinite(v) for v in (args.x, args.y, args.yaw)):
        parser.error('goal must be finite')
    rclpy.init()
    node = rclpy.create_node('dpgr_t32_r2_cancel_speed')
    action = ActionClient(node, NavigateToPose, '/robot2/navigate_to_pose')
    samples = {'cmd_linear': [], 'cmd_angular': [], 'odom_linear': [], 'odom_angular': []}
    latest = {'scan': 0.0, 'odom': 0.0}
    feedback = []
    handle = None
    cancel_ack = False
    status = None
    started = time.monotonic()

    def cmd_cb(msg):
        now = time.monotonic()
        samples['cmd_linear'].append((now, abs(msg.twist.linear.x)))
        samples['cmd_angular'].append((now, abs(msg.twist.angular.z)))

    def odom_cb(msg):
        now = time.monotonic()
        latest['odom'] = now
        samples['odom_linear'].append((now, abs(msg.twist.twist.linear.x)))
        samples['odom_angular'].append((now, abs(msg.twist.twist.angular.z)))

    subs = [
        node.create_subscription(TwistStamped, '/robot2/cmd_vel_smoothed', cmd_cb, 20),
        node.create_subscription(Odometry, '/robot2/odom', odom_cb, qos_profile_sensor_data),
        node.create_subscription(LaserScan, '/robot2/scan',
                                 lambda _: latest.__setitem__('scan', time.monotonic()),
                                 qos_profile_sensor_data),
    ]

    def spin_until(future, timeout):
        deadline = time.monotonic() + timeout
        while not future.done() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.1)
        return future.done()

    try:
        warmup_end = time.monotonic() + 5
        while time.monotonic() < warmup_end:
            rclpy.spin_once(node, timeout_sec=0.1)
        now = time.monotonic()
        if any(now - latest[key] > 0.8 for key in ('scan', 'odom')):
            raise RuntimeError('scan_or_odom_stale_before_goal')
        if not action.wait_for_server(timeout_sec=5):
            raise RuntimeError('nav2_action_unavailable')
        goal = NavigateToPose.Goal()
        goal.pose = PoseStamped()
        goal.pose.header.frame_id = 'map'
        goal.pose.header.stamp = node.get_clock().now().to_msg()
        goal.pose.pose.position.x = args.x
        goal.pose.pose.position.y = args.y
        goal.pose.pose.orientation.z = math.sin(args.yaw / 2)
        goal.pose.pose.orientation.w = math.cos(args.yaw / 2)
        request = action.send_goal_async(goal,
            feedback_callback=lambda msg: feedback.append(
                (round(time.monotonic() - started, 2),
                 round(msg.feedback.distance_remaining, 3))))
        if not spin_until(request, 10):
            raise RuntimeError('goal_accept_timeout')
        handle = request.result()
        if not handle.accepted:
            raise RuntimeError('goal_rejected')
        active_start = time.monotonic()
        first_motion = None
        stop_reason = 'cancel_after_motion'
        while time.monotonic() - active_start < 18:
            rclpy.spin_once(node, timeout_sec=0.1)
            now = time.monotonic()
            if any(now - latest[key] > 0.8 for key in ('scan', 'odom')):
                stop_reason = 'sensor_stale'
                break
            if first_motion is None and samples['cmd_linear'] and \
                    samples['cmd_linear'][-1][1] > 0.008:
                first_motion = now
            if first_motion is not None and now - first_motion >= 2:
                break
        else:
            stop_reason = 'motion_not_observed'
        cancel_time = time.monotonic()
        canceled = handle.cancel_goal_async()
        if spin_until(canceled, 5):
            cancel_ack = bool(canceled.result().goals_canceling)
        result = handle.get_result_async()
        if spin_until(result, 8):
            status = result.result().status
        post_end = time.monotonic() + 3
        while time.monotonic() < post_end:
            rclpy.spin_once(node, timeout_sec=0.1)
        report = {
            'goal': [args.x, args.y, args.yaw],
            'stop_reason': stop_reason,
            'cancel_ack': cancel_ack,
            'result_status': status,
            'expected_canceled_status': GoalStatus.STATUS_CANCELED,
            'peak_cmd_linear_mps': max((v for _, v in samples['cmd_linear']), default=None),
            'peak_cmd_angular_radps': max((v for _, v in samples['cmd_angular']), default=None),
            'peak_odom_linear_mps': max((v for _, v in samples['odom_linear']), default=None),
            'peak_odom_angular_radps': max((v for _, v in samples['odom_angular']), default=None),
            'post_cancel_cmd_linear_mps': max((v for t, v in samples['cmd_linear']
                                               if t >= cancel_time + 1), default=None),
            'post_cancel_odom_linear_mps': max((v for t, v in samples['odom_linear']
                                                if t >= cancel_time + 1), default=None),
            'feedback_tail': feedback[-5:],
            'duration_s': round(time.monotonic() - started, 2),
        }
        report['passed'] = (stop_reason == 'cancel_after_motion' and cancel_ack and
                            status == GoalStatus.STATUS_CANCELED and
                            report['peak_cmd_linear_mps'] is not None and
                            report['peak_cmd_linear_mps'] <= args.speed_cap + 0.01 and
                            report['post_cancel_odom_linear_mps'] is not None and
                            report['post_cancel_odom_linear_mps'] <= 0.02)
        print(json.dumps(report), flush=True)
        return 0 if report['passed'] else 2
    finally:
        if handle is not None and handle.accepted and not cancel_ack:
            future = handle.cancel_goal_async()
            spin_until(future, 5)
        subs.clear()
        action.destroy()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
