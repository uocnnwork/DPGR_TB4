#!/usr/bin/env python3
"""Exercise the agent's Nav2 goal-cancel path without commanding a robot."""
import json
import os
import threading
import time

# The probe runs in an isolated DDS domain and uses a synthetic action server.
if os.environ.get('ROS_DOMAIN_ID') != '231':
    raise RuntimeError('probe requires isolated ROS_DOMAIN_ID=231')

import rclpy
from rclpy.action import ActionClient, ActionServer, CancelResponse
from rclpy.executors import MultiThreadedExecutor
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.node import Node
from nav2_msgs.action import NavigateToPose

from dpgr_tb4.agent import Agent


def main():
    rclpy.init()
    server_node = Node('dpgr_f05_fake_nav_server')
    client_node = Node('dpgr_f05_cancel_client')
    events = []
    canceled = threading.Event()

    def execute(goal):
        deadline = time.monotonic() + 8
        while not goal.is_cancel_requested and time.monotonic() < deadline:
            time.sleep(.05)
        if goal.is_cancel_requested:
            canceled.set()
            goal.canceled()
        else:
            goal.abort()
        return NavigateToPose.Result()

    server = ActionServer(server_node, NavigateToPose, '/dpgr/f05/fake_nav',
                          execute_callback=execute,
                          cancel_callback=lambda _goal: CancelResponse.ACCEPT,
                          callback_group=ReentrantCallbackGroup())
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(server_node)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()
    try:
        client = ActionClient(client_node, NavigateToPose, '/dpgr/f05/fake_nav')
        if not client.wait_for_server(timeout_sec=5):
            raise RuntimeError('fake action server not ready')
        request = NavigateToPose.Goal()
        request.pose.header.frame_id = 'f05_fake_frame'
        request.pose.pose.orientation.w = 1.0
        future = client.send_goal_async(request)
        rclpy.spin_until_future_complete(client_node, future, timeout_sec=5)
        goal = future.result() if future.done() else None
        if goal is None or not goal.accepted:
            raise RuntimeError('fake goal not accepted')
        client_node.nav_client = client
        client_node.nav_goal = goal
        client_node.nav_pending = False
        client_node.log = type('Logger', (), {'event': lambda _self, *a, **kw:
            events.append({'name': a[0], **kw})})()
        confirmed = Agent._cancel_owned_goal(client_node)
        if not (confirmed and canceled.wait(timeout=3)):
            raise RuntimeError('goal cancel not acknowledged by fake server')
        print(json.dumps({'passed': True, 'cancel_confirmed': confirmed,
                          'server_canceled': canceled.is_set(), 'events': events}))
    finally:
        client_node.destroy_node()
        server.destroy()
        server_node.destroy_node()
        executor.shutdown()
        rclpy.shutdown()
        thread.join(timeout=2)


if __name__ == '__main__':
    main()
