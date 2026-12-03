#!/usr/bin/env python3
"""Attended 1 s R3 motion test with fresh LiDAR/odom gates and repeated stop."""
import json, math, signal, time
import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy

def main():
    rclpy.init()
    node=rclpy.create_node('dpgr_f0_3_r3_motion_smoke')
    q=QoSProfile(depth=10,reliability=ReliabilityPolicy.RELIABLE,durability=DurabilityPolicy.VOLATILE)
    cq=QoSProfile(depth=1,reliability=ReliabilityPolicy.BEST_EFFORT,durability=DurabilityPolicy.VOLATILE)
    pub=node.create_publisher(Twist,'/robot3/cmd_vel_unstamped',cq)
    odom=[];scans=[];halt=[False]
    def on_odom(m):
        odom.append((time.monotonic(),m.pose.pose.position.x,m.pose.pose.position.y,m.twist.twist.linear.x))
        if len(odom)>100:odom.pop(0)
    def on_scan(m):
        ranges=[r for i,r in enumerate(m.ranges) if math.isfinite(r) and r>m.range_min and r<m.range_max and abs(m.angle_min+i*m.angle_increment)<math.radians(35)]
        scans.append((time.monotonic(),min(ranges) if ranges else None))
        if len(scans)>30:scans.pop(0)
    node.create_subscription(Odometry,'/robot3/odom',on_odom,q)
    node.create_subscription(LaserScan,'/robot3/scan',on_scan,q)
    signal.signal(signal.SIGINT,lambda *_:halt.__setitem__(0,True))
    signal.signal(signal.SIGTERM,lambda *_:halt.__setitem__(0,True))
    motion=False;reason='';before=None;start=None
    try:
        deadline=time.monotonic()+15
        while time.monotonic()<deadline and (len(odom)<3 or len(scans)<3):rclpy.spin_once(node,timeout_sec=.1)
        now=time.monotonic()
        if len(odom)<3 or len(scans)<3:raise RuntimeError('no fresh odom/scan')
        if now-odom[-1][0]>.5 or now-scans[-1][0]>.5:raise RuntimeError('stale odom/scan')
        if scans[-1][1] is None or scans[-1][1]<.8:raise RuntimeError('front obstacle too close')
        before=odom[-1];start=time.monotonic();motion=True
        command=Twist();command.linear.x=.03
        while time.monotonic()-start<1.0 and not halt[0]:
            now=time.monotonic()
            if now-odom[-1][0]>.5 or now-scans[-1][0]>.5:reason='sensor stale';break
            if scans[-1][1] is None or scans[-1][1]<.7:reason='obstacle';break
            pub.publish(command);rclpy.spin_once(node,timeout_sec=.05)
        if not reason:reason='duration reached' if not halt[0] else 'signal'
    except Exception as e:reason=str(e)
    finally:
        zero=Twist();until=time.monotonic()+2
        while time.monotonic()<until:
            pub.publish(zero);rclpy.spin_once(node,timeout_sec=.05)
        print(json.dumps({'motion_started':motion,'reason':reason,'command_mps':.03 if motion else 0,
            'command_duration_s':round(time.monotonic()-start-2,3) if start else 0,
            'odom_samples':len(odom),'scan_samples':len(scans),
            'front_clearance_m':scans[-1][1] if scans else None,
            'displacement_m':math.hypot(odom[-1][1]-before[1],odom[-1][2]-before[2]) if before and odom else None,
            'peak_reported_speed_mps':max((abs(x[3]) for x in odom),default=0),
            'final_speed_mps':odom[-1][3] if odom else None}),flush=True)
        node.destroy_node();rclpy.shutdown()

if __name__=='__main__':main()
