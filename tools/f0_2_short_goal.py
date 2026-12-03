#!/usr/bin/env python3
"""Send one bounded Nav2 test goal and cancel it if the deadline expires."""
import argparse
import json
import math
import time

import rclpy
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseStamped
from nav2_msgs.action import NavigateToPose
from rclpy.action import ActionClient


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--robot', type=int, choices=range(1, 6), required=True)
    p.add_argument('--x', type=float, required=True)
    p.add_argument('--y', type=float, required=True)
    p.add_argument('--yaw', type=float, required=True)
    p.add_argument('--max-duration', type=float, default=60.0)
    a = p.parse_args()
    if not all(math.isfinite(v) for v in (a.x, a.y, a.yaw)) or not 5 <= a.max_duration <= 120:
        p.error('invalid goal or duration')
    rclpy.init()
    node = rclpy.create_node(f'dpgr_short_goal_r{a.robot}')
    client = ActionClient(node, NavigateToPose, f'/robot{a.robot}/navigate_to_pose')
    goal_handle = None
    started = time.monotonic()
    feedback = []

    def on_feedback(message):
        value = message.feedback
        feedback.append({'elapsed_s': round(time.monotonic() - started, 2),
                         'distance_remaining_m': round(value.distance_remaining, 3)})

    try:
        if not client.wait_for_server(timeout_sec=15):
            raise RuntimeError('Nav2 action server unavailable')
        goal = NavigateToPose.Goal()
        pose = PoseStamped()
        pose.header.frame_id = 'map'
        pose.header.stamp = node.get_clock().now().to_msg()
        pose.pose.position.x = a.x
        pose.pose.position.y = a.y
        pose.pose.orientation.z = math.sin(a.yaw / 2)
        pose.pose.orientation.w = math.cos(a.yaw / 2)
        goal.pose = pose
        send_future = client.send_goal_async(goal, feedback_callback=on_feedback)
        rclpy.spin_until_future_complete(node, send_future, timeout_sec=15)
        if not send_future.done():
            raise TimeoutError('goal acceptance timed out')
        goal_handle = send_future.result()
        if not goal_handle.accepted:
            raise RuntimeError('Nav2 rejected goal')
        result_future = goal_handle.get_result_async()
        deadline = time.monotonic() + a.max_duration
        while not result_future.done() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.2)
        if not result_future.done():
            cancel_future = goal_handle.cancel_goal_async()
            rclpy.spin_until_future_complete(node, cancel_future, timeout_sec=5)
            print(json.dumps({'robot': a.robot, 'outcome': 'timeout_cancel_requested',
                              'cancel_ack': cancel_future.done(), 'feedback_tail': feedback[-10:]}))
            return 2
        result = result_future.result()
        outcome = 'succeeded' if result.status == GoalStatus.STATUS_SUCCEEDED else 'failed'
        print(json.dumps({'robot': a.robot, 'outcome': outcome, 'status': result.status,
                          'duration_s': round(time.monotonic() - started, 2),
                          'feedback_tail': feedback[-10:]}))
        return 0 if outcome == 'succeeded' else 1
    except KeyboardInterrupt:
        if goal_handle is not None and goal_handle.accepted:
            cancel_future = goal_handle.cancel_goal_async()
            rclpy.spin_until_future_complete(node, cancel_future, timeout_sec=5)
        raise
    finally:
        client.destroy()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    raise SystemExit(main())
