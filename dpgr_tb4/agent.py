"""One ROS 2 agent per robot. All policy inputs come from local sensors or received messages."""
import hashlib
import math
import os
import random
import json
import signal
from pathlib import Path
import subprocess
import resource
import queue
import threading
import time

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, ReliabilityPolicy
from action_msgs.msg import GoalStatus
from geometry_msgs.msg import PoseWithCovarianceStamped
from nav2_msgs.action import ComputePathToPose, NavigateToPose
from sensor_msgs.msg import BatteryState, CompressedImage, Image
from std_srvs.srv import Empty
from tf2_msgs.msg import TFMessage

from .config import Settings, canonical_hash
from .jobs import FrameStore, RawFrameStore, JobSpool, ImageJob
from .relay import CustodyStore
from .motion import Arena, PoseState
from .policy import decide_image_job, decide_client_job_at_go, choose_transfer
from .coverage import (choose_reassignment, choose_promotion, choose_merge,
                       safe_link)
from .protocol import MessageFactory, RosterCache
from .radio import RadioOwner, MAC
from .telemetry import EventLog
from .transport import DeferredTransfer, ImageTransport, Membership, GroupSnapshot
from .transactions import EarlyIdleMoveGuard
from .trial_spin import TrialSpin
from .live import LiveCameraControl, experiment_active
from .startup_gate import (expected_groups, go_has_full_network,
                           initial_group_ready, local_wfd_ready)


class Agent(Node):
    def __init__(self):
        super().__init__('dpgr_agent')
        for key in ('robot_id', 'run_id', 'robots_config', 'arena_config', 'runtime_config'):
            self.declare_parameter(key, '')
        values = {key: self.get_parameter(key).value for key in
                  ('robot_id', 'run_id', 'robots_config', 'arena_config', 'runtime_config')}
        self.settings = Settings.read(values['robot_id'], values['run_id'],
                                      values['robots_config'], values['arena_config'],
                                      values['runtime_config'])
        s = self.settings
        self.log = EventLog(s.runtime['log_root'], s.run_id, s.robot_id, s.manifest())
        self.startup_gate = s.runtime.get('startup_gate', {})
        self.experiment_started = threading.Event()
        if not self.startup_gate.get('enabled', False):
            self.experiment_started.set()
        self.initial_groups = expected_groups(s.robots) if self.startup_gate.get('enabled') else {}
        self.startup_wait_since = time.monotonic()
        self.startup_candidate_since = None
        self.startup_go_ready = None
        self.startup_observer_ready = False
        self.startup_observer_checked_at = 0.0
        self.startup_remote_observer = None
        self.frames = FrameStore()
        self.raw_frames = RawFrameStore() if s.runtime.get('live', {}).get('raw_transport') else None
        self.live = (LiveCameraControl(self, s.runtime['live'])
                     if s.runtime.get('live', {}).get('enabled') else None)
        self.jobs = JobSpool(s.runtime['spool_root'], s.run_id, s.robot_id,
                             s.runtime['job']['max_image_bytes'])
        self.custody = CustodyStore(self.jobs.folder / 'custody', s.robot_id,
                                    s.runtime['job']['max_image_bytes'])
        self.custody_sent = set()
        self.custody_inflight = set()
        self.custody_delivered = set()
        self.client_poses = {}
        self.current_go_pose = None
        self.known_go_poses = {}
        self.coverage_exit_count = 0
        self.coverage_candidate = None
        self.coverage_candidate_since = 0.0
        self.coverage_last_action = 0.0
        self.membership = Membership()
        self.factory = MessageFactory(s.run_id, s.robot_id)
        self.roster = RosterCache()
        self.stop_event = threading.Event()
        self.status_guard = None
        self.status_followup_timer = None
        self.delivery_wake = threading.Event()
        self.pending_lock = threading.RLock()
        self.pending_jobs = {}
        self.job_decisions = {}
        self.client_status = {}
        self.last_demand_hello = {}
        self.hello_lock = threading.Lock()
        self.client_p2p_macs = {}
        self.client_persistent_go_ids = {}
        self.member_misses = {}
        self.member_station_macs = {}
        self.station_left_macs = set()
        self.station_lock = threading.Lock()
        self.membership_guard = None
        self.move_guard = None
        self.network_guard = None
        self.radio_group_guard = None
        self.move_lock = threading.RLock()
        self.move_outbound = None
        self.move_client = None
        self.move_permit_blocked = None
        self.reservations = {}
        self.recent_moves = {}
        self.reverse_requests = {}
        self.role_outbound = None
        self.role_client = None
        self.role_reservations = {}
        self.coverage_followup = None
        self.rng = random.Random(int(hashlib.sha256(
            (s.run_id + ':' + s.robot_id).encode()).hexdigest()[:16], 16))
        self.transport = None
        self.radio = None
        self.pending_group = None
        self.radio_group_events = queue.SimpleQueue()
        self.last_camera_error = ''
        self.pose_state = None
        self.arena = None
        self.nav_client = None
        self.plan_client = None
        self.nomotion_client = None
        self.nomotion_pending = False
        self.last_nomotion_request = 0.0
        self.tf_edges = {}
        self.nav_goal = None
        self.nav_pending = False
        self.nav_started = 0
        self.next_waypoint_at = time.monotonic()
        self.run_finished = False
        self.stop_requested = False
        self.trial_received_at = None
        self.trial_source_deliveries = 0
        self.rejoin_trial_started_at = time.monotonic()
        self.rejoin_trial_action_done = False
        spin_config = s.runtime.get('trial', {}).get('spin_between_source_images')
        self.trial_spin = (TrialSpin(self, s.robot_id, **spin_config)
                           if spin_config else None)
        self.trial_spin_ready = threading.Event()
        self.trial_spin_ready.set()
        self.log.event('AGENT_STARTED',
                       mode=('DPGR-FULL' if s.runtime['features'].get('role_change')
                             else 'DPGR-MOVE' if s.runtime['features']['move']
                             else 'F1_INFRASTRUCTURE'),
                       initial_role=s.robot['initial_role'])

        camera_topic = s.robot.get('camera_topic')
        if camera_topic:
            qos_name = s.robot.get('camera_qos')
            qos = qos_profile_sensor_data if qos_name == 'sensor_data' else QoSProfile(
                depth=10, reliability=ReliabilityPolicy.RELIABLE)
            # Topic type is discovered in F0 and configured; no image is silently
            # interpreted as another transport type.
            if s.robot.get('camera_type') == 'sensor_msgs/msg/CompressedImage':
                self.create_subscription(CompressedImage, camera_topic,
                                         self._compressed_frame, qos)
            elif s.robot.get('camera_type') == 'sensor_msgs/msg/Image':
                self.create_subscription(Image, camera_topic, self._raw_frame, qos)
            else:
                raise ValueError('camera_type must be measured in F0')

        if s.robot.get('pose_topic') and s.arena.get('frame_id'):
            self.pose_state = PoseState(s.arena['frame_id'], s.arena['pose_max_age_s'],
                                        s.arena['pose_max_covariance_xy_m2'])
            self.create_subscription(PoseWithCovarianceStamped, s.robot['pose_topic'],
                                     self._pose, qos_profile_sensor_data)
            # Stationary members still need a fresh map pose for virtual range,
            # status advertisements and data admission. AMCL may publish only
            # on motion, so refresh their pose from the two live TF edges too.
            nav_namespace = s.robot['pose_topic'].rsplit('/', 1)[0]
            self.nomotion_client = self.create_client(
                Empty, nav_namespace + '/request_nomotion_update')
            self.create_subscription(TFMessage, nav_namespace + '/tf',
                                     self._tf, QoSProfile(
                                         depth=50, reliability=ReliabilityPolicy.RELIABLE))
            self.create_timer(1.0, self._pose_refresh_tick)
        if s.robot.get('battery_topic'):
            self.create_subscription(BatteryState, s.robot['battery_topic'],
                                     self._battery, qos_profile_sensor_data)

        if s.runtime['features']['mobility']:
            if self.pose_state is None:
                raise ValueError('pose topic/frame required for mobility')
            self.arena = Arena(s.arena)
            self.nav_client = ActionClient(self, NavigateToPose,
                                            s.robot['nav2_action'])
            nav_namespace = s.robot['nav2_action'].rsplit('/', 1)[0]
            self.plan_client = ActionClient(self, ComputePathToPose,
                                            nav_namespace + '/compute_path_to_pose')
            self.create_timer(1.0, self._mobility_tick)

        if self.startup_gate.get('enabled'):
            self.create_timer(1.0, self._startup_gate_tick)
            self.log.event('STARTUP_WAIT_GROUPS', expected={
                go: sorted(members) for go, members in self.initial_groups.items()})

        t = s.runtime['transport']
        if t['enabled']:
            self.create_timer(0.5, self._network_tick)
            self.network_guard = self.create_guard_condition(self._network_tick)
            self.create_timer(2.0, self._membership_tick)
            self.membership_guard = self.create_guard_condition(self._membership_tick)
            self.create_timer(3.0, self._status_tick)
            # Trigger the same callback from WFD events without waiting for
            # its fallback timer. The ROS executor keeps agent state serial.
            self.status_guard = self.create_guard_condition(self._status_tick)
            if s.runtime['features']['move']:
                self.create_timer(2.0, self._move_tick)
                self.move_guard = self.create_guard_condition(self._move_tick)
            if s.runtime['features'].get('role_change'):
                self.create_timer(5.0, self._coverage_tick)

        if s.runtime['radio']['enabled']:
            self.radio = RadioOwner(s, self.log, self._sd_rx, self._radio_group,
                                    can_join_go=self._coverage_candidate_allowed,
                                    on_go_discovered=self._go_discovered,
                                    on_station_left=self._station_left,
                                    on_sd_timeout=self._sd_timeout)
            self.radio.start()
            self.create_timer(0.5, self._drain_radio_groups)
            self.radio_group_guard = self.create_guard_condition(
                self._drain_radio_groups)
            if s.runtime['radio'].get('virtual_coverage'):
                self.create_timer(2.0, self._virtual_coverage_tick)
            self.create_timer(15.0, self._sd_tick)
            if s.runtime.get('trial', {}).get('rejoin_same_go_after_s') is not None:
                self.create_timer(1.0, self._rejoin_same_go_trial_tick)

        self.create_timer(s.runtime['heartbeat_period_s'], self._heartbeat)
        if s.runtime['run_duration_s'] > 0 and not self.startup_gate.get('enabled'):
            self.create_timer(float(s.runtime['run_duration_s']), self._finish_run)
        if s.runtime.get('trial', {}).get('stop_after_first_image'):
            self.create_timer(1.0, self._single_image_tick)
        if s.runtime['job']['enabled']:
            self.job_thread = threading.Thread(target=self._job_loop, daemon=True)
            self.delivery_thread = threading.Thread(target=self._delivery_loop, daemon=True)
            self.job_thread.start()
            self.delivery_thread.start()
        else:
            self.job_thread = None
            self.delivery_thread = None
        self.relay_thread = None
        if s.runtime.get('features', {}).get('relay'):
            self.relay_thread = threading.Thread(target=self._relay_delivery_loop, daemon=True)
            self.relay_thread.start()

    def _rejoin_same_go_trial_tick(self):
        """Calibrate the production RadioOwner invitation path, without jobs/motion."""
        trial = self.settings.runtime.get('trial', {})
        if self.rejoin_trial_action_done or not self.radio:
            return
        elapsed = time.monotonic() - self.rejoin_trial_started_at
        due = float(trial['rejoin_same_go_after_s'])
        target = trial.get('rejoin_client_id')
        if self.settings.robot_id == target:
            if elapsed < due or self.radio.role != 'CLIENT':
                return
            self.rejoin_trial_action_done = True
            try:
                self.radio.rejoin_current_go_for_trial()
            except (OSError, RuntimeError, TimeoutError) as exc:
                self.log.event('WFD_REJOIN_TRIAL_ERROR', reason=type(exc).__name__)
        elif self.settings.robot['initial_role'] == 'GO':
            if elapsed < due + 4 or not self.radio.group_interface:
                return
            mac = self.client_p2p_macs.get(target)
            eligible = self.settings.robot_id in self.client_persistent_go_ids.get(target, set())
            if not mac or not eligible:
                if elapsed >= due + 25:
                    self.rejoin_trial_action_done = True
                    self.log.event('WFD_REJOIN_TRIAL_INVITE_UNAVAILABLE',
                                   client=target, has_mac=bool(mac),
                                   persistent_profile=eligible)
                return
            self.rejoin_trial_action_done = True
            lease = int(time.time() * 1000) + 45_000
            self.radio.schedule_invitation(target, mac, True, lease)
            self.log.event('WFD_REJOIN_TRIAL_INVITE_ARMED', client=target,
                           peer_mac=mac)

    @staticmethod
    def _camera_ns(msg):
        stamp = msg.header.stamp
        return int(stamp.sec) * 1_000_000_000 + int(stamp.nanosec)

    def _compressed_frame(self, msg):
        raw = bytes(msg.data)
        if not raw.startswith(b'\xff\xd8'):
            self._camera_error('compressed frame is not JPEG')
            return
        self._store_frame(raw, self._camera_ns(msg))

    def _raw_frame(self, msg):
        try:
            if self.raw_frames is not None and msg.encoding.lower() == 'bgr8':
                raw = bytes(msg.data)
                if (msg.width > 0 and msg.height > 0 and
                        msg.step >= msg.width * 3 and len(raw) == msg.step * msg.height):
                    self.raw_frames.update(raw, self._camera_ns(msg),
                                           msg.width, msg.height, msg.step)
                    if not self.settings.runtime['job']['enabled']:
                        return  # RAW pilot has no image jobs; avoid unnecessary JPEG encoding.
            import cv2
            from cv_bridge import CvBridge
            image = CvBridge().imgmsg_to_cv2(msg, desired_encoding='bgr8')
            ok, encoded = cv2.imencode('.jpg', image,
                                       [cv2.IMWRITE_JPEG_QUALITY,
                                        int(self.settings.runtime['job']['jpeg_quality'])])
            if not ok:
                raise ValueError('JPEG encode failed')
            self._store_frame(encoded.tobytes(), self._camera_ns(msg))
        except (ImportError, ValueError, RuntimeError) as exc:
            self._camera_error(type(exc).__name__)

    def _camera_error(self, reason):
        if reason != self.last_camera_error:
            self.log.event('CAMERA_FRAME_REJECTED', reason=reason)
            self.last_camera_error = reason

    def _store_frame(self, jpeg, stamp_ns):
        now = time.time_ns()
        if stamp_ns <= 0 or abs(now - stamp_ns) > 5_000_000_000:
            self._camera_error('camera clock not UTC synchronized')
            return
        self.frames.update(jpeg, stamp_ns)
        self.last_camera_error = ''

    def _pose(self, msg):
        cov = msg.pose.covariance
        covariance_xy = cov[0] + cov[7]
        accepted = self.pose_state.update(msg.header.frame_id,
                                          msg.pose.pose.position.x,
                                          msg.pose.pose.position.y,
                                          covariance_xy)
        self.log.event('POSE', x=self._finite(msg.pose.pose.position.x),
                       y=self._finite(msg.pose.pose.position.y),
                       covariance_xy=self._finite(covariance_xy),
                       accepted=accepted, frame_id=msg.header.frame_id)

    def _tf(self, msg):
        now = time.monotonic()
        for item in msg.transforms:
            edge = (item.header.frame_id.lstrip('/'),
                    item.child_frame_id.lstrip('/'))
            if edge in (('map', 'odom'), ('odom', 'base_link')):
                self.tf_edges[edge] = (now, item.transform)

    def _refresh_tf_pose(self):
        first = self.tf_edges.get(('map', 'odom'))
        second = self.tf_edges.get(('odom', 'base_link'))
        now = time.monotonic()
        if first is None or second is None or any(
                now - item[0] > self.settings.arena['pose_max_age_s']
                for item in (first, second)):
            return False
        a, b = first[1], second[1]
        q = a.rotation
        yaw = math.atan2(2 * (q.w * q.z + q.x * q.y),
                         1 - 2 * (q.y * q.y + q.z * q.z))
        x = a.translation.x + math.cos(yaw) * b.translation.x - math.sin(yaw) * b.translation.y
        y = a.translation.y + math.sin(yaw) * b.translation.x + math.cos(yaw) * b.translation.y
        r = b.rotation
        base_yaw = math.atan2(2 * (r.w * r.z + r.x * r.y),
                              1 - 2 * (r.y * r.y + r.z * r.z))
        return self.pose_state.refresh_tf(x, y, yaw + base_yaw)

    def _pose_refresh_tick(self):
        self._refresh_tf_pose()
        if not self.pose_state.covariance_current(15) or not self.pose_state.trustworthy():
            self._request_nomotion_pose()

    @staticmethod
    def _finite(value):
        value = float(value)
        return value if math.isfinite(value) else None

    def _battery(self, msg):
        self.log.metric('BATTERY', percentage=self._finite(msg.percentage),
                        voltage_v=self._finite(msg.voltage),
                        current_a=self._finite(msg.current))

    def _local_positions(self):
        now = int(time.time() * 1000)
        limit = int(self.settings.runtime.get('relay', {}).get('position_max_age_s', 5) * 1000)
        result = {rid: row for rid, row in self.client_poses.items()
                  if 0 <= now - row[2] <= limit}
        if self.pose_state and self.pose_state.trustworthy():
            x, y = self.pose_state.pose
            vx, vy = self.pose_state.velocity
            result[self.settings.robot_id] = (
                round(x, 2), round(y, 2), now,
                round(self.pose_state.covariance_xy, 3),
                round(vx, 3), round(vy, 3))
        return result

    def _go_pose_for_status(self):
        if not self.settings.runtime['radio'].get('virtual_coverage'):
            return None
        return self._local_positions().get(self.settings.robot_id)

    def _coverage_candidate_allowed(self, go_id, early_old_go=False):
        cfg = self.settings.runtime['radio'].get('virtual_coverage')
        if not cfg or not self.pose_state or not self.pose_state.trustworthy():
            return not early_old_go
        pose = self.known_go_poses.get(go_id)
        if not pose:
            return not early_old_go
        x, y, stamp_ms, covariance = pose
        age_ms = int(time.time() * 1000) - stamp_ms
        if (not 0 <= age_ms <= cfg['position_max_age_s'] * 1000 or
                covariance > self.settings.arena['pose_max_covariance_xy_m2']):
            return not early_old_go
        return math.dist(self.pose_state.pose, (x, y)) <= cfg['rejoin_m']

    def _coverage_data_allowed(self, peer_id=None):
        cfg = self.settings.runtime['radio'].get('virtual_coverage')
        if not cfg:
            return True
        state = self.membership.get()
        if not self.pose_state or not self.pose_state.trustworthy():
            return False
        if state.role == 'CLIENT':
            cached = self.current_go_pose
            pose = cached[1] if cached and cached[0] == state.go_id else None
        elif state.role == 'GO':
            if peer_id is None or peer_id == self.settings.robot_id or peer_id not in {
                    row['robot_id'] for row in self.settings.robots}:
                return True
            pose = self.client_poses.get(peer_id)
        else:
            return False
        if not pose or len(pose) < 4:
            return False
        x, y, stamp_ms, covariance = pose[:4]
        age_ms = int(time.time() * 1000) - stamp_ms
        return bool(0 <= age_ms <= cfg['position_max_age_s'] * 1000 and
                    covariance <= self.settings.arena['pose_max_covariance_xy_m2'] and
                    math.dist(self.pose_state.pose, (x, y)) <= cfg['range_m'])

    def _virtual_coverage_tick(self):
        cfg = self.settings.runtime['radio']['virtual_coverage']
        state = self.membership.get()
        if state.role != 'CLIENT' or not self.radio or self.radio.role != 'CLIENT':
            self.coverage_exit_count = 0
            return
        if not self.pose_state or not self.pose_state.trustworthy():
            self.coverage_exit_count = 0
            return
        cached = self.current_go_pose
        if not cached or cached[0] != state.go_id:
            self.coverage_exit_count = 0
            return
        x, y, stamp_ms, covariance = cached[1]
        age_ms = int(time.time() * 1000) - stamp_ms
        if (age_ms < 0 or age_ms > cfg['position_max_age_s'] * 1000 or
                covariance > self.settings.arena['pose_max_covariance_xy_m2']):
            self.coverage_exit_count = 0
            return
        distance = math.dist(self.pose_state.pose, (x, y))
        self.coverage_exit_count = (self.coverage_exit_count + 1
                                    if distance > cfg['range_m'] else 0)
        self.log.event('VIRTUAL_COVERAGE_SAMPLE', go_id=state.go_id,
                       distance_m=round(distance, 3),
                       range_m=cfg['range_m'],
                       outside_samples=self.coverage_exit_count)
        if self.coverage_exit_count < cfg['exit_samples']:
            return
        self.coverage_exit_count = 0
        try:
            self.move_client = None
            self.radio.leave_out_of_range(state.go_id)
            self.log.event('VIRTUAL_COVERAGE_DETACH_REQUESTED',
                           go_id=state.go_id, distance_m=round(distance, 3))
        except (OSError, RuntimeError, TimeoutError) as exc:
            self.log.event('VIRTUAL_COVERAGE_DETACH_ERROR',
                           go_id=state.go_id, reason=type(exc).__name__)

    def _go_hello_payload(self):
        state = self.membership.get()
        payload = {'members': list(state.members)}
        if (self.startup_gate.get('enabled') and
                self.settings.robot_id == self.startup_gate.get('observer_go_id')):
            payload['observer_ready'] = self.startup_observer_ready
        if self.settings.runtime.get('features', {}).get('relay'):
            payload['positions'] = {rid: list(row)
                                    for rid, row in self._local_positions().items()
                                    if rid in state.members or rid == self.settings.robot_id}
        return payload

    def _role_progress(self):
        now = int(time.time() * 1000)
        followup = self.coverage_followup
        if followup:
            owner = self.roster.owner(followup['follower'], now)
            if owner and owner[0] == followup['new_go']:
                self.log.event('COVERAGE_PROMOTE_FOLLOWER_JOINED',
                               follower=followup['follower'],
                               new_go=followup['new_go'])
                self.coverage_followup = None
            elif now >= followup['lease']:
                self.log.event('COVERAGE_PROMOTE_FOLLOWUP_EXPIRED',
                               follower=followup['follower'],
                               new_go=followup['new_go'])
                self.coverage_followup = None
        for tx, item in list(self.role_reservations.items()):
            if now >= item['lease']:
                self.role_reservations.pop(tx, None)
        for tx, item in list(self.reservations.items()):
            if now >= item['lease']:
                self.reservations.pop(tx, None)
        client = self.role_client
        if client:
            state = self.membership.get()
            if state.role == 'GO' and client['phase'] == 'DETACHING':
                self.log.event('COVERAGE_PROMOTE_COMPLETE', transaction_id=client['tx'])
                self.coverage_last_action = time.monotonic()
                self.role_client = None
            elif now >= client['lease']:
                if self.radio and self.radio.role == 'DISCONNECTED':
                    try:
                        self.radio.recover_role('CLIENT', client['old_go'])
                    except (OSError, RuntimeError, TimeoutError) as exc:
                        self.log.event('COVERAGE_PROMOTE_RECOVERY_ERROR',
                                       reason=type(exc).__name__)
                self.log.event('COVERAGE_PROMOTE_TIMEOUT', transaction_id=client['tx'])
                self.role_client = None
        outbound = self.role_outbound
        if not outbound:
            return
        if outbound['action'] == 'PROMOTE':
            owner = self.roster.owner(outbound['client'], now)
            if (outbound['phase'] == 'COMMITTED' and owner and
                    owner[0] == outbound['client']):
                if self.transport:
                    self.transport.unfreeze(outbound['client'])
                self.log.event('COVERAGE_PROMOTE_OBSERVED',
                               transaction_id=outbound['tx'],
                               new_go=outbound['client'])
                self.coverage_followup = {
                    'follower': outbound['follower'],
                    'new_go': outbound['client'],
                    'lease': now + 180_000}
                self.role_outbound = None
                return
        elif outbound['action'] == 'MERGE':
            state = self.membership.get()
            if (state.role == 'CLIENT' and state.go_id == outbound['target'] and
                    self.transport):
                self.log.event('COVERAGE_MERGE_COMPLETE',
                               transaction_id=outbound['tx'],
                               target_go=outbound['target'])
                self.role_outbound = None
                return
            if (outbound['phase'] == 'REQUESTED' and
                    time.monotonic() - outbound['last_send'] > 8 and
                    now + 25_000 < outbound['lease']):
                outbound['last_send'] = time.monotonic()
                try:
                    self.radio.send_sd(outbound['target'], outbound['request'])
                except (OSError, RuntimeError, ValueError) as exc:
                    self.log.event('COVERAGE_MERGE_RETRY_ERROR',
                                   reason=type(exc).__name__)
        if now >= outbound['lease']:
            if (outbound['action'] == 'MERGE' and self.radio and
                    self.radio.role == 'DISCONNECTED'):
                try:
                    self.radio.recover_role('GO')
                except (OSError, RuntimeError, TimeoutError) as exc:
                    self.log.event('COVERAGE_MERGE_RECOVERY_ERROR',
                                   reason=type(exc).__name__)
            if outbound['action'] == 'PROMOTE' and self.transport:
                self.transport.unfreeze(outbound['client'])
            self.log.event('COVERAGE_ROLE_TIMEOUT',
                           action=outbound['action'], transaction_id=outbound['tx'])
            self.role_outbound = None

    def _merge_request_rx(self, message):
        state = self.membership.get()
        p = message.payload
        now = int(time.time() * 1000)
        cfg = self.settings.runtime.get('coverage_policy', {})
        coverage = self.settings.runtime['radio'].get('virtual_coverage') or {}
        local = self._local_positions().get(self.settings.robot_id)
        reason = None
        if (not self.radio or state.role != 'GO' or self.radio.role != 'GO' or
                self.move_outbound or self.role_outbound):
            reason = 'target_go_busy'
        elif (p.get('client') != message.src or
              message.src in state.members or
              len(state.members) + len(self.role_reservations) >=
              cfg.get('max_group_robots', 5)):
            reason = 'identity_or_capacity'
        elif not safe_link(p.get('client_pose'), local, now,
                           range_m=coverage.get('range_m', 6),
                           margin_m=cfg.get('margin_m', 0.5),
                           max_age_ms=int(cfg.get('max_age_s', 45) * 1000),
                           max_covariance=self.settings.arena[
                               'pose_max_covariance_xy_m2'],
                           horizon_s=cfg.get('horizon_s', 3)):
            reason = 'merge_target_unreachable'
        if reason is None:
            try:
                self.radio.prepare_client_admission()
            except (OSError, RuntimeError, TimeoutError):
                reason = 'admission_window_unavailable'
        if reason:
            self.log.event('COVERAGE_MERGE_DENY',
                           transaction_id=message.transaction_id, reason=reason)
            return self.factory.create(message.src, 'ROLE_MERGE_DENY',
                                       state.group_id or 'none', state.epoch,
                                       {'reason': reason},
                                       transaction_id=message.transaction_id)
        lease_ms = min(90_000, message.lease_until_utc_ms - now)
        if lease_ms <= 35_000:
            return self.factory.create(message.src, 'ROLE_MERGE_DENY',
                                       state.group_id, state.epoch,
                                       {'reason': 'lease_too_short'},
                                       transaction_id=message.transaction_id)
        self.role_reservations[message.transaction_id] = {
            'client': message.src, 'lease': now + lease_ms}
        self.log.event('COVERAGE_MERGE_RESERVED', client=message.src,
                       transaction_id=message.transaction_id)
        return self.factory.create(message.src, 'ROLE_MERGE_ACCEPT',
                                   state.group_id, state.epoch,
                                   {'client': message.src,
                                    'target_pose': list(local)},
                                   transaction_id=message.transaction_id,
                                   lease_ms=lease_ms)

    def _role_status_rx(self, source, jobs, acknowledgement, state):
        m = self.role_outbound
        if (not m or m['action'] != 'PROMOTE' or m['client'] != source or
                state.role != 'GO' or state.group_id != m['old_group'] or
                state.epoch != m['old_epoch']):
            return None
        current_jobs = any(
            reported for stamp, reported in self.client_status.values()
            if time.time_ns() - stamp < 5_000_000_000)
        if (m['phase'] == 'PREPARE' and
                (current_jobs or self.pending_jobs or self.move_outbound or
                 self.reverse_requests)):
            if self.transport:
                self.transport.unfreeze(source)
            self.log.event('COVERAGE_PROMOTE_HOLD',
                           transaction_id=m['tx'], reason='data_or_move_priority')
            self.role_outbound = None
            return None
        if not self.transport or not self.transport.freeze(source):
            return None
        if acknowledgement == m['tx']:
            m['phase'] = 'COMMITTED'
        if m['phase'] == 'COMMITTED':
            return {'type': 'ROLE_COMMIT', 'tx': m['tx'],
                    'old_go': self.settings.robot_id,
                    'old_group': m['old_group'], 'old_epoch': m['old_epoch'],
                    'lease': m['lease']}
        return {'type': 'ROLE_PREPARE', 'tx': m['tx'],
                'old_go': self.settings.robot_id,
                'old_group': m['old_group'], 'old_epoch': m['old_epoch'],
                'lease': m['lease']}

    def _role_client_control(self, control, state, now):
        if (not self.radio or state.role != 'CLIENT' or
                control.get('old_go') != state.go_id or
                control.get('old_group') != state.group_id or
                control.get('old_epoch') != state.epoch or
                type(control.get('lease')) is not int or
                now + 35_000 >= control['lease'] or
                self.move_client or self.pending_jobs or self.custody.active() or
                self.transport.active_for(self.settings.robot_id) or
                self.transport.bytes_unacked_for(self.settings.robot_id) or
                (self.live and self.live.eligible())):
            self.log.event('COVERAGE_PROMOTE_HOLD', reason='client_not_idle_or_stale')
            return
        tx = control.get('tx')
        if not isinstance(tx, str) or not tx:
            return
        if control['type'] == 'ROLE_PREPARE':
            if self.role_client is None:
                self.role_client = {'tx': tx, 'old_go': state.go_id,
                                    'old_group': state.group_id,
                                    'phase': 'READY', 'lease': control['lease']}
                self.log.event('COVERAGE_PROMOTE_READY', transaction_id=tx)
        elif (control['type'] == 'ROLE_COMMIT' and self.role_client and
              self.role_client['tx'] == tx and
              self.role_client['phase'] == 'READY'):
            try:
                self.radio.promote_client(state.go_id)
                self.role_client['phase'] = 'DETACHING'
                self.log.event('COVERAGE_PROMOTE_DETACH_REQUESTED',
                               transaction_id=tx)
            except (OSError, RuntimeError, TimeoutError) as exc:
                self.log.event('COVERAGE_PROMOTE_HOLD',
                               transaction_id=tx, reason=type(exc).__name__)
                self.role_client = None

    def _merge_response_rx(self, message):
        m = self.role_outbound
        if (not m or m['action'] != 'MERGE' or
                m['phase'] != 'REQUESTED' or
                m['tx'] != message.transaction_id or
                m['target'] != message.src):
            return
        if message.kind == 'ROLE_MERGE_DENY':
            self.log.event('COVERAGE_MERGE_HOLD',
                           reason=message.payload.get('reason', 'denied'))
            self.role_outbound = None
            return
        state = self.membership.get()
        now = int(time.time() * 1000)
        cfg = self.settings.runtime.get('coverage_policy', {})
        coverage = self.settings.runtime['radio'].get('virtual_coverage') or {}
        if (state.role != 'GO' or set(state.members) != {self.settings.robot_id} or
                self.radio.associated_macs or self.pending_jobs or
                self.custody.active() or self.transport.active_for(self.settings.robot_id) or
                (self.live and self.live.eligible()) or
                message.payload.get('client') != self.settings.robot_id or
                not safe_link(self._local_positions().get(self.settings.robot_id),
                              message.payload.get('target_pose'), now,
                              range_m=coverage.get('range_m', 6),
                              margin_m=cfg.get('margin_m', 0.5),
                              max_age_ms=int(cfg.get('max_age_s', 45) * 1000),
                              max_covariance=self.settings.arena[
                                  'pose_max_covariance_xy_m2'],
                              horizon_s=cfg.get('horizon_s', 3)) or
                now + 35_000 >= message.lease_until_utc_ms):
            self.log.event('COVERAGE_MERGE_HOLD', reason='pre_detach_recheck')
            self.role_outbound = None
            return
        try:
            self.radio.demote_empty_go(message.src)
            m['phase'] = 'DETACHING'
            m['lease'] = message.lease_until_utc_ms
            self.log.event('COVERAGE_MERGE_DETACH_REQUESTED',
                           transaction_id=m['tx'], target_go=m['target'])
        except (OSError, RuntimeError, TimeoutError) as exc:
            self.log.event('COVERAGE_MERGE_HOLD', reason=type(exc).__name__)
            self.role_outbound = None

    def _coverage_tick(self):
        """Propose one coverage MOVE using only fresh local and SD observations."""
        if not experiment_active(self):
            return
        self._role_progress()
        cfg = self.settings.runtime.get('coverage_policy', {})
        state = self.membership.get()
        if (not self.radio or state.role != 'GO' or self.radio.role != 'GO' or
                not self.transport or not self.settings.runtime['features']['move']):
            return
        with self.move_lock:
            if self.move_outbound or self.reverse_requests or self.role_outbound:
                self.log.event('COVERAGE_DEFER', reason='go_transaction_busy')
                return
        if self.reservations or self.role_reservations:
            return
        now = time.monotonic()
        if (not self.coverage_followup and
                now - self.coverage_last_action < cfg.get('dwell_s', 60)):
            return
        local = self._local_positions()
        now_ms = int(time.time() * 1000)
        neighbors = {}
        for go in self.radio.peers:
            positions = self.roster.positions(go, now_ms)
            members = {rid for rid, item in self.roster.by_robot.items()
                       if item[0] == go and item[3] > now_ms}
            if go in positions and members:
                neighbors[go] = (positions, members)
        busy = set()
        with self.pending_lock:
            for job in self.pending_jobs.values():
                busy.update((self.settings.robot_id, job.destination))
        for client in state.members:
            if client == self.settings.robot_id:
                continue
            stamp, jobs = self.client_status.get(client, (0, []))
            if (time.time_ns() - stamp > 5_000_000_000 or jobs or
                    self.transport.active_for(client) or
                    self.transport.bytes_unacked_for(client)):
                busy.add(client)
            for other_stamp, other_jobs in self.client_status.values():
                if time.time_ns() - other_stamp < 5_000_000_000 and any(
                        j.get('destination') == client for j in other_jobs):
                    busy.add(client)
        coverage = self.settings.runtime['radio'].get('virtual_coverage') or {}
        followup = self.coverage_followup
        if followup:
            # A promotion is useful only if its intended follower can move to
            # the new GO. Do not create another GO while this is unresolved.
            eligible = {self.settings.robot_id, followup['follower']}
            search_members = set(state.members) & eligible
            search_neighbors = {go: row for go, row in neighbors.items()
                                if go == followup['new_go']}
        else:
            search_members, search_neighbors = state.members, neighbors
        choice = choose_reassignment(
            self.settings.robot_id, search_members, local, search_neighbors, busy,
            now_ms, range_m=coverage.get('range_m', 6),
            margin_m=cfg.get('margin_m', 0.5),
            max_age_ms=int(cfg.get('max_age_s', 45) * 1000),
            max_covariance=self.settings.arena['pose_max_covariance_xy_m2'],
            horizon_s=cfg.get('horizon_s', 3),
            gain_m=cfg.get('minimum_gain_m', 0.5),
            capacity=cfg.get('max_group_robots', 5))
        if (choice.action == 'HOLD' and not followup and
                not self.pending_jobs):
            choice = choose_promotion(
                self.settings.robot_id, state.members, local, busy, now_ms,
                range_m=coverage.get('range_m', 6),
                margin_m=cfg.get('margin_m', 0.5),
                max_age_ms=5000,
                max_covariance=self.settings.arena['pose_max_covariance_xy_m2'],
                horizon_s=cfg.get('horizon_s', 3),
                gain_m=cfg.get('minimum_gain_m', 0.5))
        if (choice.action == 'HOLD' and not followup and not self.pending_jobs and
                not self.custody.active() and
                not self.transport.active_for(self.settings.robot_id) and
                not (self.live and self.live.eligible())):
            choice = choose_merge(
                self.settings.robot_id, state.members, local, neighbors,
                now_ms, range_m=coverage.get('range_m', 6),
                margin_m=cfg.get('margin_m', 0.5),
                max_age_ms=int(cfg.get('max_age_s', 45) * 1000),
                max_covariance=self.settings.arena['pose_max_covariance_xy_m2'],
                horizon_s=cfg.get('horizon_s', 3),
                capacity=cfg.get('max_group_robots', 5))
        signature = (choice.action, choice.client, choice.target_go)
        if signature != self.coverage_candidate:
            self.coverage_candidate, self.coverage_candidate_since = signature, now
            return
        if (choice.action == 'HOLD' or
                now - self.coverage_candidate_since < cfg.get('stable_s', 5)):
            return
        if choice.action == 'PROMOTE':
            if not self.transport.freeze(choice.client):
                self.transport.unfreeze(choice.client)
                return
            self.role_outbound = {
                'action': 'PROMOTE', 'phase': 'PREPARE',
                'tx': self.factory.create(choice.client, 'HOLD',
                                          state.group_id, state.epoch).transaction_id,
                'client': choice.client, 'old_group': state.group_id,
                'old_epoch': state.epoch, 'follower': choice.follower,
                'lease': now_ms + 75_000}
            self.coverage_last_action = now
            self.log.event('COVERAGE_PROMOTE_PREPARE',
                           client=choice.client,
                           transaction_id=self.role_outbound['tx'],
                           gain_m=choice.gain_m)
            return
        if choice.action == 'MERGE':
            request = self.factory.create(
                choice.target_go, 'ROLE_MERGE_REQUEST',
                state.group_id, state.epoch,
                {'client': self.settings.robot_id,
                 'client_pose': list(local[self.settings.robot_id])},
                lease_ms=120_000)
            self.role_outbound = {
                'action': 'MERGE', 'phase': 'REQUESTED',
                'tx': request.transaction_id, 'request': request,
                'target': choice.target_go, 'last_send': now,
                'lease': request.lease_until_utc_ms}
            self.coverage_last_action = now
            self.log.event('COVERAGE_MERGE_REQUEST',
                           target_go=choice.target_go,
                           transaction_id=request.transaction_id)
            try:
                self.radio.send_sd(choice.target_go, request)
            except (OSError, RuntimeError, ValueError) as exc:
                self.log.event('COVERAGE_MERGE_SD_ERROR',
                               reason=type(exc).__name__)
            return
        if choice.action != 'REASSIGN':
            return
        pose = local[choice.client]
        request = self.factory.create(
            choice.target_go, 'MOVE_REQUEST', state.group_id, state.epoch,
            {'case': 0, 'client': choice.client,
             'job_id': 'coverage-' + choice.client,
             'destination': choice.target_go,
             'old_epoch': state.epoch,
             'earliest_utc_ms': now_ms,
             'deadline_utc_ms': now_ms + 120_000,
             'client_pose': list(pose),
             'client_p2p_mac': self.client_p2p_macs.get(choice.client),
             'persistent_go_ids': sorted(self.client_persistent_go_ids.get(
                 choice.client, set()))}, lease_ms=60_000)
        m = {'tx': request.transaction_id, 'request': request,
             'client': choice.client, 'source': choice.client,
             'job_id': request.payload['job_id'], 'target': choice.target_go,
             'old_group': state.group_id, 'old_epoch': state.epoch,
             'deadline': request.payload['deadline_utc_ms'],
             'phase': 'REQUESTED', 'last_send': now, 'case': 0,
             'destination': choice.target_go}
        with self.move_lock:
            if (self.move_outbound or self.reverse_requests or self.role_outbound or
                    self.membership.get().group_id != state.group_id):
                return
            self.move_outbound = m
        self.coverage_last_action = now
        self.log.event('COVERAGE_REASSIGN_REQUEST', client=choice.client,
                       target_go=choice.target_go, gain_m=choice.gain_m,
                       transaction_id=m['tx'])
        try:
            self.radio.send_sd(choice.target_go, request)
        except (OSError, RuntimeError, ValueError) as exc:
            self.log.event('COVERAGE_REASSIGN_SD_ERROR',
                           transaction_id=m['tx'], reason=type(exc).__name__)

    def _send_custody_job(self, job_id, relay, tx, target_go, target_epoch):
        try:
            with self.pending_lock:
                job = self.pending_jobs.get(job_id)
            if not job or not self.transport:
                raise ValueError('custody job or WFD transport absent')
            self.log.event('CUSTODY_START', job_id=job_id,
                           transaction_id=tx, relay=relay,
                           sha256=job.sha256, bytes=job.size_bytes)
            self.transport.send_custody(job, relay, tx, self.membership.get().go_id,
                                        target_go, target_epoch,
                                        self.jobs.read_bytes(job))
            self.custody_sent.add((job_id, tx))
        except (OSError, ValueError, TimeoutError) as exc:
            self.log.event('CUSTODY_RETRY', job_id=job_id, transaction_id=tx,
                           relay=relay, reason=type(exc).__name__)
        finally:
            self.custody_inflight.discard((job_id, tx))

    def _custody_admission(self, header):
        with self.move_lock:
            m = self.move_outbound
            return bool(
                m and m.get('case') == 4 and m.get('phase') == 'ADMITTED' and
                header.get('transaction_id') == m['tx'] and
                header.get('job_id') == m['job_id'] and
                header.get('source') == m['source'] and
                header.get('relay') == m['client'] and
                header.get('destination') == m['destination'] and
                header.get('sha256') == m['sha256'] and
                header.get('size_bytes') == m['bytes'] and
                header.get('old_group') == m['old_group'] and
                header.get('old_epoch') == m['old_epoch'] and
                header.get('target_go') == m['target'] and
                header.get('target_epoch') == m['target_epoch'] and
                header.get('deadline_utc_ns', 0) // 1_000_000 == m['deadline'])

    def _relay_delivery_loop(self):
        while not self.stop_event.wait(2):
            if not self.transport:
                continue
            state = self.membership.get()
            for record in self.custody.active():
                if (record.job_id in self.custody_delivered or
                        state.role != 'CLIENT' or state.go_id != record.target_go or
                        state.group_id == record.old_group or
                        not state.same_group(record.destination)):
                    continue
                move = self.move_client
                if (not move or move.get('tx') != record.transaction_id or
                        move.get('phase') != 'VERIFIED'):
                    continue
                job = ImageJob(record.job_id, self.settings.robot_id,
                               record.destination, 0, record.release_utc_ns,
                               record.deadline_utc_ns,
                               record.size_bytes, record.sha256, record.image_path)
                try:
                    self.transport.send_image(job, self.custody.read(record),
                                              origin_source=record.source,
                                              custody_tx=record.transaction_id)
                    self.custody_delivered.add(record.job_id)
                    self.log.event('RELAY_DEST_ACK', job_id=record.job_id,
                                   transaction_id=record.transaction_id,
                                   destination=record.destination,
                                   sha256=record.sha256, bytes=record.size_bytes)
                    self.move_client = None
                except (OSError, ValueError, TimeoutError) as exc:
                    self.log.event('RELAY_DELIVERY_RETRY', job_id=record.job_id,
                                   reason=type(exc).__name__)

    def _image_ack_sent(self, job_id):
        # Called by the WFD receiver only after APP_ACK was written to the socket.
        # Keep the GO alive briefly so the source can read the ACK and shut down.
        if self.settings.runtime.get('trial', {}).get('stop_after_first_image'):
            self.trial_received_at = time.monotonic()
            self.log.event('SINGLE_IMAGE_RECEIVER_COMPLETE', job_id=job_id)

    def _single_image_tick(self):
        if self.trial_received_at is not None and time.monotonic() - self.trial_received_at >= 5:
            self.stop_requested = True

    def _mobility_tick(self):
        if not experiment_active(self):
            return
        if not self.pose_state.trustworthy():
            if self.nav_goal is not None:
                self.nav_goal.cancel_goal_async()
                self.nav_goal = None
            self.log.event('MOBILITY_HOLD', reason='pose_untrusted')
            return
        if not self.arena.valid(self.pose_state.pose):
            if self.nav_goal is not None:
                self.nav_goal.cancel_goal_async()
                self.nav_goal = None
            self.log.event('MOBILITY_HOLD', reason='outside_safe_arena',
                           x=self.pose_state.pose[0], y=self.pose_state.pose[1])
            return
        now = time.monotonic()
        if self.nav_goal is not None:
            if now - self.nav_started > self.settings.arena['waypoint_timeout_s']:
                self.nav_goal.cancel_goal_async()
                self.nav_goal = None
                self.next_waypoint_at = now + self.settings.arena['rest_interval_s']
                self.log.event('WAYPOINT_TIMEOUT')
            return
        if (self.nav_pending or now < self.next_waypoint_at or
                self.pose_state.yaw is None or
                not self.nav_client.server_is_ready() or
                not self.plan_client.server_is_ready()):
            return
        try:
            x, y = self.arena.sample_near(
                self.rng, self.pose_state.pose,
                self.settings.arena['waypoint_min_step_m'],
                self.settings.arena['waypoint_max_step_m'],
                heading=self.pose_state.yaw)
        except (ValueError, RuntimeError) as exc:
            self.next_waypoint_at = now + self.settings.arena['rest_interval_s']
            self.log.event('MOBILITY_HOLD', reason=type(exc).__name__)
            return
        yaw = math.atan2(y - self.pose_state.pose[1],
                         x - self.pose_state.pose[0])
        goal = NavigateToPose.Goal()
        goal.pose.header.frame_id = self.settings.arena['frame_id']
        goal.pose.header.stamp = self.get_clock().now().to_msg()
        goal.pose.pose.position.x, goal.pose.pose.position.y = x, y
        goal.pose.pose.orientation.z = math.sin(yaw / 2)
        goal.pose.pose.orientation.w = math.cos(yaw / 2)
        self.log.event('WAYPOINT_SELECTED', x=x, y=y, yaw=yaw)
        plan = ComputePathToPose.Goal()
        plan.goal = goal.pose
        plan.use_start = False
        future = self.plan_client.send_goal_async(plan)
        self.nav_pending = True
        future.add_done_callback(lambda result: self._plan_accepted(result, goal))
        self.next_waypoint_at = now + self.settings.arena['waypoint_timeout_s']

    def _request_nomotion_pose(self):
        now = time.monotonic()
        if (self.nomotion_pending or now - self.last_nomotion_request < 3 or
                not self.nomotion_client.service_is_ready()):
            return
        self.last_nomotion_request = now
        self.nomotion_pending = True
        future = self.nomotion_client.call_async(Empty.Request())
        future.add_done_callback(self._nomotion_done)
        self.log.event('POSE_REFRESH_REQUESTED')

    def _nomotion_done(self, future):
        self.nomotion_pending = False
        try:
            future.result()
            self.log.event('POSE_REFRESH_ACK')
        except Exception as exc:
            self.log.event('POSE_REFRESH_FAILED', reason=type(exc).__name__)

    def _plan_accepted(self, future, goal):
        try:
            handle = future.result()
            if not handle.accepted:
                raise RuntimeError('planner rejected waypoint')
            handle.get_result_async().add_done_callback(
                lambda result: self._plan_done(result, goal))
        except Exception as exc:
            self.nav_pending = False
            self.next_waypoint_at = time.monotonic() + self.settings.arena['rest_interval_s']
            self.log.event('WAYPOINT_PLAN_FAILED', reason=type(exc).__name__)

    def _plan_done(self, future, goal):
        try:
            result = future.result()
            if result.status != GoalStatus.STATUS_SUCCEEDED:
                raise RuntimeError('planner did not succeed')
            points = [(item.pose.position.x, item.pose.position.y)
                      for item in result.result.path.poses]
            length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
            if (not self.pose_state.trustworthy() or
                    not self.arena.valid(self.pose_state.pose) or
                    not self.arena.path_valid(points) or
                    length > 2 * self.settings.arena['waypoint_max_step_m']):
                raise ValueError('planned path outside safe local arena')
            self.log.event('WAYPOINT_PLAN_VERIFIED', points=len(points),
                           length_m=round(length, 3))
            future_goal = self.nav_client.send_goal_async(goal)
            future_goal.add_done_callback(self._goal_accepted)
        except Exception as exc:
            self.nav_pending = False
            self.next_waypoint_at = time.monotonic() + self.settings.arena['rest_interval_s']
            self.log.event('WAYPOINT_PLAN_FAILED', reason=type(exc).__name__)

    def _goal_accepted(self, future):
        self.nav_pending = False
        try:
            handle = future.result()
        except Exception as exc:
            self.log.event('NAV2_GOAL_ERROR', reason=type(exc).__name__)
            self.next_waypoint_at = time.monotonic() + self.settings.arena['rest_interval_s']
            return
        if not handle.accepted:
            self.log.event('NAV2_GOAL_REJECTED')
            # A Nav2 action server may be discoverable while its lifecycle is
            # still inactive. Retry after the normal pause rather than holding
            # for the full in-flight waypoint timeout.
            self.next_waypoint_at = time.monotonic() + self.settings.arena['rest_interval_s']
            return
        if not self.pose_state.trustworthy() or not self.arena.valid(self.pose_state.pose):
            handle.cancel_goal_async()
            self.log.event('MOBILITY_HOLD', reason='arena_or_pose_changed_during_goal_accept')
            return
        self.nav_goal = handle
        self.nav_started = time.monotonic()
        self.log.event('NAV2_GOAL_ACCEPTED')
        handle.get_result_async().add_done_callback(self._goal_done)

    def _goal_done(self, future):
        try:
            status = future.result().status
        except Exception as exc:
            status = -1
            self.log.event('NAV2_RESULT_ERROR', reason=type(exc).__name__)
        self.log.event('WAYPOINT_RESULT', status=status)
        self.nav_goal = None
        self.next_waypoint_at = time.monotonic() + self.settings.arena['rest_interval_s']

    def _job_loop(self):
        cfg = self.settings.runtime['job']
        choices = [r['robot_id'] for r in self.settings.robots
                   if r['robot_id'] != self.settings.robot_id]
        scripted = list(cfg.get('trial_destinations') or [])
        if scripted and (not all(dst in choices for dst in scripted) or
                         cfg.get('single_shot')):
            raise ValueError('invalid trial destination sequence')
        trial_destination = cfg.get('trial_destination')
        if trial_destination:
            if trial_destination not in choices:
                raise ValueError('trial_destination must be another known robot')
            choices = [trial_destination]
        scripted_released = 0
        while not self.stop_event.is_set():
            if not self.experiment_started.wait(0.2):
                continue
            if scripted and scripted_released >= len(scripted):
                return
            delay = (float(cfg.get('trial_initial_delay_s', 10))
                     if scripted and scripted_released == 0 else
                     float(cfg.get('trial_inter_job_gap_s', 5))
                     if scripted else self.rng.expovariate(1 / cfg['mean_interval_s']))
            if self.stop_event.wait(delay):
                return
            while not self.trial_spin_ready.wait(.2):
                if self.stop_event.is_set():
                    return
            if self.log.failed:
                return
            if self.live and self.live.eligible():
                # A selected camera source sends only the requested live stream;
                # mobility and GO position/status reports continue unchanged.
                continue
            # A robot releases at most one image demand at a time. An active
            # job may be waiting for membership, transfer or its deadline.
            # Skip this trigger; the next interval is drawn by the loop.
            with self.pending_lock:
                if self.pending_jobs:
                    continue
            destination = scripted[scripted_released] if scripted else self.rng.choice(choices)
            trigger = time.time_ns()
            self.log.event('JOB_DEMAND_TRIGGER', destination=destination,
                           trigger_utc_ns=trigger)
            try:
                if cfg.get('payload_mode', 'camera') == 'synthetic':
                    # Generate at demand time; no camera or pre-staged file is used.
                    capture = trigger
                    size = cfg.get('synthetic_payload_bytes', 65536)
                    seed = hashlib.sha256(
                        f'{self.settings.run_id}:{self.settings.robot_id}:{trigger}'.encode()
                    ).digest()
                    jpeg = (seed * ((size + len(seed) - 1) // len(seed)))[:size]
                else:
                    jpeg, capture = self.frames.wait_new(trigger, timeout_s=10)
                    if time.time_ns() - capture > cfg['max_frame_age_s'] * 1e9:
                        raise TimeoutError('fresh frame became stale')
                job = self.jobs.create(self.settings.robot_id, destination,
                                       jpeg, capture, cfg['deadline_s'],
                                       payload_kind=('binary' if cfg.get('payload_mode') ==
                                                     'synthetic' else 'jpeg'))
                with self.pending_lock:
                    self.pending_jobs[job.job_id] = job
                self.log.event('JOB_RELEASED', job_id=job.job_id,
                               destination=destination, bytes=job.size_bytes,
                               sha256=job.sha256, capture_utc_ns=capture,
                               deadline_utc_ns=job.deadline_utc_ns,
                               payload_kind=('binary' if cfg.get('payload_mode') ==
                                             'synthetic' else 'jpeg'))
                self._wake_status()
                self.delivery_wake.set()
                if scripted:
                    scripted_released += 1
                if cfg.get('single_shot'):
                    return
            except (OSError, ValueError, TimeoutError) as exc:
                self.log.event('JOB_REJECTED', reason=type(exc).__name__)

    def _delivery_loop(self):
        # Pending jobs survive HOLD and are retried after membership changes.
        # This loop is separate from ROS callbacks and demand generation so a
        # slow WFD socket cannot block pose, safety or creation of new jobs.
        while not self.stop_event.is_set():
            wake = getattr(self, 'delivery_wake', None)
            if wake is None:  # Older isolated trial harnesses use only stop_event.
                if self.stop_event.wait(2):
                    return
            else:
                wake.wait(2)
                wake.clear()
                if self.stop_event.is_set():
                    return
            with self.pending_lock:
                jobs = list(self.pending_jobs.values())
            for job in jobs:
                if self.stop_event.is_set():
                    return
                if time.time_ns() >= job.deadline_utc_ns:
                    with self.pending_lock:
                        self.pending_jobs.pop(job.job_id, None)
                        self.job_decisions.pop(job.job_id, None)
                    self.log.event('JOB_EXPIRED', job_id=job.job_id)
                    if self.settings.runtime.get('trial', {}).get('stop_after_first_image'):
                        self.stop_requested = True
                        return
                    continue
                if any(jid == job.job_id for jid, _ in getattr(self, 'custody_sent', ())):
                    continue
                move = self.move_client
                if (move and move.get('job_id') == job.job_id and
                        move.get('phase') != 'VERIFIED'):
                    signature = ('HOLD', 'await_target_app_verify', move['target'])
                    if self.job_decisions.get(job.job_id) != signature:
                        self.job_decisions[job.job_id] = signature
                        self.log.event('JOB_DECISION', job_id=job.job_id,
                                       action='HOLD', reason='await_target_app_verify',
                                       target_go=move['target'])
                    continue
                if not self.transport:
                    action, reason, target_go = 'HOLD', 'transport_unavailable', None
                else:
                    decision = decide_image_job(job.destination, self.membership.get(),
                                                self.roster,
                                                set(self.radio.peers) if self.radio else set())
                    action, reason, target_go = (decision.action, decision.reason,
                                                 decision.target_go)
                signature = (action, reason, target_go)
                if self.job_decisions.get(job.job_id) != signature:
                    self.job_decisions[job.job_id] = signature
                    self.log.event('JOB_DECISION', job_id=job.job_id, action=action,
                                   reason=reason, target_go=target_go)
                if action != 'KEEP':
                    continue
                try:
                    self.transport.send_image(job, self.jobs.read_bytes(job))
                    if self.move_client and self.move_client.get('job_id') == job.job_id:
                        self.log.event('MOVE_IMAGE_ACK', transaction_id=self.move_client['tx'],
                                       job_id=job.job_id, target_go=self.move_client['target'])
                        self.move_client = None
                    with self.pending_lock:
                        if self.trial_spin:
                            self.trial_spin_ready.clear()
                        self.pending_jobs.pop(job.job_id, None)
                        self.job_decisions.pop(job.job_id, None)
                    self.trial_source_deliveries += 1
                    target_count = self.settings.runtime.get('trial', {}).get(
                        'stop_after_n_source_images')
                    if target_count and self.trial_source_deliveries >= target_count:
                        self.trial_spin_ready.set()
                        self.log.event('TRIAL_SOURCE_COMPLETE',
                                       delivered=self.trial_source_deliveries)
                        self.stop_requested = True
                        return
                    if self.trial_spin:
                        try:
                            result = self.trial_spin.execute(self.stop_event)
                            self.log.event('TRIAL_SPIN_COMPLETE',
                                           after_delivery=self.trial_source_deliveries,
                                           **result)
                        except RuntimeError as exc:
                            self.log.event('TRIAL_SPIN_FAILED',
                                           after_delivery=self.trial_source_deliveries,
                                           reason=str(exc))
                            self.stop_requested = True
                            return
                        finally:
                            self.trial_spin_ready.set()
                    if self.settings.runtime.get('trial', {}).get('stop_after_first_image'):
                        self.log.event('SINGLE_IMAGE_SOURCE_COMPLETE', job_id=job.job_id)
                        self.stop_requested = True
                        return
                except DeferredTransfer:
                    self.log.event('IMAGE_DEFERRED', job_id=job.job_id,
                                   reason='member_frozen_for_move')
                except (OSError, ValueError, TimeoutError) as exc:
                    self.log.event('IMAGE_RETRY', job_id=job.job_id,
                                   reason=type(exc).__name__)

    def _sd_rx(self, message):
        if self.roster.ingest_sd(message, 'wfd_sd_rx'):
            self.log.event('ROSTER_LEARNED_FROM_SD', source=message.src,
                           group_id=message.group_id,
                           members=message.payload.get('members', []))
            self._roster_updated(message)
            if (self.startup_gate.get('enabled') and message.kind == 'GO_HELLO' and
                    message.src == self.startup_gate.get('observer_go_id') and
                    type(message.payload.get('observer_ready')) is bool):
                self.startup_remote_observer = (
                    message.payload['observer_ready'], message.lease_until_utc_ms)
        if message.kind == 'GO_HELLO' and self.membership.get().role == 'GO':
            state = self.membership.get()
            lease_ms = max(60_000, int((self.settings.runtime['radio']['sd_timeout_s']
                                        + 20) * 1000))
            return self.factory.create(message.src, 'GO_HELLO', state.group_id,
                                       state.epoch,
                                       self._go_hello_payload(),
                                       transaction_id=message.transaction_id,
                                       lease_ms=lease_ms)
        if self.settings.runtime['features'].get('role_change'):
            if message.kind == 'ROLE_MERGE_REQUEST':
                return self._merge_request_rx(message)
            if message.kind in ('ROLE_MERGE_ACCEPT', 'ROLE_MERGE_DENY'):
                self._merge_response_rx(message)
                return None
        if not self.settings.runtime['features']['move']:
            return None
        if message.kind == 'MOVE_REQUEST':
            return self._move_request_rx(message)
        if message.kind == 'INVITE_READY':
            if message.payload.get('accepted') is True:
                with self.move_lock:
                    item = self.recent_moves.get(message.transaction_id)
                    if item is None and self.move_outbound and \
                            self.move_outbound['tx'] == message.transaction_id:
                        item = self.move_outbound
                    matched = bool(item and item['target'] == message.src and
                                   item.get('invitation_ready_sent'))
                    if matched:
                        item['invitation_ready_ack'] = True
                self.log.event('WFD_INVITATION_READY_ACK' if matched else
                               'WFD_INVITATION_READY_ACK_IGNORED',
                               transaction_id=message.transaction_id)
                return None
            return self._invite_ready_rx(message)
        if message.kind in ('MOVE_ACCEPT', 'MOVE_DENY'):
            self._move_response_rx(message)
        if message.kind == 'POST_VERIFY':
            return self._post_verify_rx(message)
        return None

    def _post_verify_rx(self, message):
        if message.payload.get('ok') is True:
            with self.move_lock:
                item = self.reservations.get(message.transaction_id)
                if item and item['source_go'] == message.src:
                    item['post_confirmed'] = True
                    self.log.event('MOVE_POST_VERIFY_ACK',
                                   transaction_id=message.transaction_id)
            return None
        with self.move_lock:
            item = (self.move_outbound if self.move_outbound and
                    self.move_outbound['tx'] == message.transaction_id else
                    self.recent_moves.get(message.transaction_id))
            if not item or item['tx'] != message.transaction_id or \
                    item['target'] != message.src or \
                    item['client'] != message.payload.get('client'):
                self.log.event('MOVE_POST_VERIFY_IGNORED',
                               transaction_id=message.transaction_id)
                return None
            self.log.event('MOVE_POST_VERIFY_RX', transaction_id=item['tx'],
                           client=item['client'], target_go=message.src)
        state = self.membership.get()
        return self.factory.create(message.src, 'POST_VERIFY', state.group_id,
                                   state.epoch, {'ok': True},
                                   transaction_id=message.transaction_id,
                                   lease_ms=60_000)

    def _invite_ready_rx(self, message):
        """Target GO may invite only after the old GO observed departure."""
        state = self.membership.get()
        with self.move_lock:
            item = self.reservations.get(message.transaction_id)
            valid = bool(item and self.radio and state.role == 'GO' and
                         item['source_go'] == message.src and
                         item['client'] == message.payload.get('client') and
                         item['group_id'] == state.group_id and
                         item['epoch'] == state.epoch and
                         item['lease'] > int(time.time() * 1000))
        if not valid:
            self.log.event('WFD_INVITATION_READY_REJECTED',
                           transaction_id=message.transaction_id)
            return None
        if item.get('app_verified') or item['client'] in state.members:
            self.log.event('WFD_INVITATION_READY_ALREADY_JOINED',
                           transaction_id=message.transaction_id,
                           client=item['client'])
        else:
            self.radio.schedule_invitation(
                item['client'], item.get('client_p2p_mac'),
                item.get('invitation_eligible', False), item['lease'])
        self.log.event('WFD_INVITATION_READY_RX',
                       transaction_id=message.transaction_id,
                       client=item['client'])
        return self.factory.create(message.src, 'INVITE_READY', state.group_id,
                                   state.epoch, {'accepted': True},
                                   transaction_id=message.transaction_id,
                                   lease_ms=max(1, item['lease'] - int(time.time() * 1000)))

    def _move_request_rx(self, message):
        state = self.membership.get()
        p = message.payload
        if p.get('case') == 3:
            return self._reverse_move_offer_rx(message)
        client, job_id, destination = (p.get('client'), p.get('job_id'),
                                        p.get('destination'))
        now = int(time.time() * 1000)
        reason = None
        if state.role != 'GO' or not self.radio or self.radio.role != 'GO':
            reason = 'target_group_unavailable'
        elif not self.transport:
            reason = 'target_transport_unavailable'
        elif self.settings.runtime['radio'].get('move_admission_policy') == 'deny':
            reason = 'bounded_trial_denial'
        elif not all(isinstance(x, str) and x for x in (client, job_id, destination)):
            reason = 'invalid_request'
        elif (p.get('case') != 0 and destination not in state.members and
              destination != self.settings.robot_id):
            reason = 'destination_not_in_target_group'
        elif client in state.members or len(state.members) >= 5:
            reason = 'capacity_or_already_joined'
        elif not isinstance(p.get('old_epoch'), int) or p['old_epoch'] != message.group_epoch:
            reason = 'old_epoch_mismatch'
        elif not isinstance(p.get('deadline_utc_ms'), int) or p['deadline_utc_ms'] <= now + 45_000:
            reason = 'deadline_too_short'
        elif not isinstance(p.get('earliest_utc_ms'), int) or \
                p['earliest_utc_ms'] > p['deadline_utc_ms']:
            reason = 'invalid_earliest_time'
        elif p.get('case') == 0:
            pose = p.get('client_pose')
            local = self._local_positions().get(self.settings.robot_id)
            coverage = self.settings.runtime['radio'].get('virtual_coverage') or {}
            cfg = self.settings.runtime.get('coverage_policy', {})
            if (not self.settings.runtime['features'].get('role_change') or
                    not safe_link(pose, local, now,
                                  range_m=coverage.get('range_m', 6),
                                  margin_m=cfg.get('margin_m', 0.5),
                                  max_age_ms=int(cfg.get('max_age_s', 5) * 1000),
                                  max_covariance=self.settings.arena[
                                      'pose_max_covariance_xy_m2'],
                                  horizon_s=cfg.get('horizon_s', 3))):
                reason = 'coverage_target_unreachable_or_stale'
        elif p.get('case', 2) == 4 and (
                not self.settings.runtime.get('features', {}).get('relay') or
                not isinstance(p.get('source'), str) or
                not isinstance(p.get('sha256'), str) or len(p['sha256']) != 64 or
                type(p.get('bytes')) is not int or p['bytes'] < 1 or
                p['bytes'] > self.settings.runtime['job']['max_image_bytes']):
            reason = 'invalid_relay_admission'
        with self.move_lock:
            for tx, reservation in list(self.reservations.items()):
                if reservation['lease'] <= now:
                    self.reservations.pop(tx, None)
            if not reason and any(x['client'] == client and tx != message.transaction_id
                                  for tx, x in self.reservations.items()):
                reason = 'client_already_reserved'
            if (not reason and len(state.members) +
                    sum(1 for tx, x in self.reservations.items()
                        if tx != message.transaction_id and
                        x['client'] not in state.members) +
                    len(self.role_reservations) >=
                    self.settings.runtime.get('coverage_policy', {}).get(
                        'max_group_robots', 5)):
                reason = 'capacity_reserved'
        if not reason:
            try:
                self.radio.prepare_client_admission()
            except (OSError, RuntimeError, TimeoutError) as exc:
                reason = 'wps_' + type(exc).__name__
        if reason:
            self.log.event('MOVE_DENIED', transaction_id=message.transaction_id,
                           client=client, reason=reason)
            return self.factory.create(message.src, 'MOVE_DENY', state.group_id or 'none',
                                       state.epoch, {'reason': reason},
                                       transaction_id=message.transaction_id,
                                       lease_ms=30_000)
        lease_ms = min(150_000, p['deadline_utc_ms'] - now)
        response = self.factory.create(message.src, 'MOVE_ACCEPT', state.group_id,
                                       state.epoch,
                                       {'client': client, 'job_id': job_id,
                                        'old_epoch': message.group_epoch,
                                        'case': p.get('case', 2),
                                        **({'sha256': p['sha256'], 'source': p['source']}
                                           if p.get('case') == 4 else {}),
                                        'earliest_utc_ms': max(now, p['earliest_utc_ms']),
                                        'capacity_remaining': max(0, 4 - len(state.members))},
                                       transaction_id=message.transaction_id,
                                       lease_ms=lease_ms)
        with self.move_lock:
            self.reservations[message.transaction_id] = {
                'client': client, 'job_id': job_id, 'source_go': message.src,
                'lease': response.lease_until_utc_ms, 'group_id': state.group_id,
                'epoch': state.epoch, 'case': p.get('case', 2),
                'sha256': p.get('sha256'), 'origin_source': p.get('source'),
                'client_p2p_mac': p.get('client_p2p_mac'),
                'invitation_eligible': (
                    isinstance(p.get('persistent_go_ids'), list) and
                    self.settings.robot_id in p['persistent_go_ids'])}
        self.log.event('MOVE_RESERVED', transaction_id=message.transaction_id,
                       client=client, job_id=job_id, lease_until_utc_ms=response.lease_until_utc_ms)
        return response

    def _reverse_move_offer_rx(self, message):
        """B is old GO; A has already reserved capacity for B's Client D."""
        state, p = self.membership.get(), message.payload
        now = int(time.time() * 1000)
        client, job_id = p.get('client'), p.get('job_id')
        reason = None
        if (state.role != 'GO' or not self.radio or self.radio.role != 'GO' or
                not self.transport):
            reason = 'source_group_unavailable'
        elif (not isinstance(client, str) or client not in state.members or
              client == self.settings.robot_id or
              not isinstance(job_id, str) or
              not isinstance(p.get('source'), str) or
              p.get('destination') != p['source'] or
              p.get('target_go') != message.src or
              p.get('target_epoch') != message.group_epoch):
            reason = 'invalid_reverse_offer'
        elif (type(p.get('deadline_utc_ms')) is not int or
              p['deadline_utc_ms'] <= now + 45_000 or
              message.lease_until_utc_ms <= now + 35_000):
            reason = 'reverse_offer_expired'
        elif self.move_outbound is not None:
            reason = 'old_go_busy'
        if reason:
            self.log.event('MOVE_DENIED', transaction_id=message.transaction_id,
                           client=client, reason=reason)
            return self.factory.create(message.src, 'MOVE_DENY',
                                       state.group_id or 'none', state.epoch,
                                       {'reason': reason, 'case': 3},
                                       transaction_id=message.transaction_id)
        guard = EarlyIdleMoveGuard(message.transaction_id, client,
                                  self.settings.robot_id, message.src,
                                  state.epoch, message.group_epoch,
                                  message.lease_until_utc_ms)
        if guard.accept(transaction_id=message.transaction_id,
                        target_go=message.src, target_epoch=message.group_epoch,
                        lease_until_utc_ms=message.lease_until_utc_ms,
                        now_utc_ms=now, join_budget_ms=35_000) != 'ACCEPTED':
            reason = 'reverse_guard_rejected'
            self.log.event('MOVE_DENIED', transaction_id=message.transaction_id,
                           client=client, reason=reason)
            return self.factory.create(message.src, 'MOVE_DENY',
                                       state.group_id, state.epoch,
                                       {'reason': reason, 'case': 3},
                                       transaction_id=message.transaction_id)
        m = {'tx': message.transaction_id, 'request': message,
             'client': client, 'source': p['source'], 'job_id': job_id,
             'target': message.src, 'old_group': state.group_id,
             'old_epoch': state.epoch,
             'deadline': p['deadline_utc_ms'], 'phase': 'ADMITTED',
             'last_send': time.monotonic(), 'case': 3,
             'destination': p['source'], 'guard': guard,
             'target_group': message.group_id,
             'target_epoch': message.group_epoch,
             'lease': message.lease_until_utc_ms}
        with self.move_lock:
            self.move_outbound = m
        self.log.event('MOVE_REQUEST', transaction_id=m['tx'], case=3,
                       client=client, source=p['source'], job_id=job_id,
                       target_go=message.src)
        self.log.event('MOVE_ACCEPTED', transaction_id=m['tx'],
                       client=client, target_go=message.src,
                       lease_until_utc_ms=m['lease'])
        self._wake_move_client(client, m['tx'])
        return self.factory.create(message.src, 'MOVE_ACCEPT',
                                   state.group_id, state.epoch,
                                   {'client': client, 'job_id': job_id,
                                    'case': 3, 'old_epoch': state.epoch,
                                    'client_p2p_mac': getattr(
                                        self, 'client_p2p_macs', {}).get(client),
                                    'persistent_go_ids': sorted(
                                        getattr(self, 'client_persistent_go_ids', {}).get(
                                            client, set()))},
                                   transaction_id=message.transaction_id,
                                   lease_ms=max(1, message.lease_until_utc_ms - now))

    def _start_reverse_offer(self, source, job, target_go, destination, state):
        """A offers its own GO as target for Client D currently in B."""
        now = int(time.time() * 1000)
        if (len(state.members) >= 5 or getattr(self, 'role_outbound', None) or
                getattr(self, 'move_outbound', None) or
                any(item['job_id'] == job['job_id']
                    for item in self.reverse_requests.values())):
            return
        try:
            self.radio.prepare_client_admission()
        except (OSError, RuntimeError, TimeoutError) as exc:
            self.log.event('MOVE_HOLD', job_id=job['job_id'],
                           reason='reverse_wps_' + type(exc).__name__)
            return
        request = self.factory.create(
            target_go, 'MOVE_REQUEST', state.group_id, state.epoch,
            {'case': 3, 'client': destination, 'job_id': job['job_id'],
             'source': source, 'destination': source,
             'target_go': self.settings.robot_id, 'target_epoch': state.epoch,
             'deadline_utc_ms': job['deadline_utc_ns'] // 1_000_000},
            lease_ms=min(60_000, max(1,
                job['deadline_utc_ns'] // 1_000_000 - now)))
        self.reservations[request.transaction_id] = {
            'client': destination, 'job_id': job['job_id'],
            'source_go': target_go, 'lease': request.lease_until_utc_ms,
            'group_id': state.group_id, 'epoch': state.epoch,
            'client_p2p_mac': None, 'invitation_eligible': False}
        self.log.event('MOVE_RESERVED', transaction_id=request.transaction_id,
                       client=destination, job_id=job['job_id'],
                       lease_until_utc_ms=request.lease_until_utc_ms)
        self.reverse_requests[request.transaction_id] = {
            'job_id': job['job_id'], 'client': destination,
            'old_go': target_go, 'lease': request.lease_until_utc_ms}
        self.log.event('REVERSE_MOVE_OFFER', transaction_id=request.transaction_id,
                       client=destination, source=source,
                       job_id=job['job_id'], target_go=self.settings.robot_id)
        try:
            self.radio.send_sd(target_go, request)
        except (OSError, RuntimeError, ValueError) as exc:
            self.reverse_requests.pop(request.transaction_id, None)
            self.reservations.pop(request.transaction_id, None)
            self.log.event('MOVE_HOLD', job_id=job['job_id'],
                           reason='reverse_sd_' + type(exc).__name__)

    def _move_response_rx(self, message):
        with self.move_lock:
            m = self.move_outbound
            reverse = self.reverse_requests.get(message.transaction_id)
            if reverse and message.src == reverse['old_go']:
                if message.kind == 'MOVE_DENY':
                    self.reservations.pop(message.transaction_id, None)
                    self.log.event('MOVE_HOLD', transaction_id=message.transaction_id,
                                   reason=message.payload.get('reason', 'reverse_denied'))
                elif (message.payload.get('case') == 3 and
                      message.payload.get('client') == reverse['client'] and
                      message.payload.get('job_id') == reverse['job_id']):
                    item = self.reservations.get(message.transaction_id)
                    if item:
                        item['client_p2p_mac'] = message.payload.get('client_p2p_mac')
                        item['invitation_eligible'] = (
                            isinstance(message.payload.get('persistent_go_ids'), list)
                            and self.settings.robot_id in
                            message.payload['persistent_go_ids'])
                    self.log.event('REVERSE_MOVE_ACCEPTED',
                                   transaction_id=message.transaction_id,
                                   client=reverse['client'])
                self.reverse_requests.pop(message.transaction_id, None)
                return
            if not m or m['tx'] != message.transaction_id or m['target'] != message.src:
                self.log.event('MOVE_RESPONSE_IGNORED', reason='no_matching_request')
                return
            if message.kind == 'MOVE_DENY':
                m['phase'] = 'DENIED'
                self.log.event('MOVE_HOLD', transaction_id=m['tx'],
                               reason=message.payload.get('reason', 'denied'))
                return
            state = self.membership.get()
            if (state.role != 'GO' or state.group_id != m['old_group'] or
                    state.epoch != m['old_epoch'] or
                    message.payload.get('client') != m['client'] or
                    message.payload.get('job_id') != m['job_id'] or
                    message.payload.get('old_epoch') != m['old_epoch'] or
                    message.payload.get('case', 2) != m.get('case', 2) or
                    (m.get('case') == 4 and
                     (message.payload.get('sha256') != m['sha256'] or
                      message.payload.get('source') != m['source']))):
                self.log.event('MOVE_RESPONSE_IGNORED', reason='membership_or_job_mismatch')
                return
            guard = EarlyIdleMoveGuard(m['tx'], m['client'], self.settings.robot_id,
                                      m['target'], m['old_epoch'], message.group_epoch,
                                      message.lease_until_utc_ms)
            result = guard.accept(transaction_id=m['tx'], target_go=m['target'],
                                  target_epoch=message.group_epoch,
                                  lease_until_utc_ms=message.lease_until_utc_ms,
                                  now_utc_ms=int(time.time() * 1000), join_budget_ms=35_000)
            if result != 'ACCEPTED':
                self.log.event('MOVE_HOLD', transaction_id=m['tx'], reason=result)
                return
            m.update(phase='ADMITTED', guard=guard, target_group=message.group_id,
                     target_epoch=message.group_epoch,
                     lease=message.lease_until_utc_ms)
            self.log.event('MOVE_ACCEPTED', transaction_id=m['tx'],
                           client=m['client'], target_go=m['target'],
                           lease_until_utc_ms=m['lease'])
            self._wake_move_client(m['client'], m['tx'])
            if m.get('case') == 4 and m.get('source') == self.settings.robot_id:
                key = (m['job_id'], m['tx'])
                if key not in self.custody_inflight:
                    self.custody_inflight.add(key)
                    threading.Thread(target=self._send_custody_job,
                                     args=(m['job_id'], m['client'], m['tx'],
                                           m['target'], m['target_epoch']),
                                     daemon=True).start()
            if (self.settings.runtime['transport'].get('test_contention_after_accept')
                    and not m.get('contention_started')):
                m['contention_started'] = True
                threading.Thread(target=self._f3_2_contention_image,
                                 args=(m['client'], m['tx']), daemon=True).start()

    def _wake_move_client(self, client, transaction_id):
        """Hint the current Client over WFD; STATUS still performs every safety check."""
        with self.move_lock:
            m = self.move_outbound
            if (not m or m['tx'] != transaction_id or m['client'] != client or
                    m['phase'] != 'ADMITTED' or not self.transport):
                return
        self._send_status_wake(client, transaction_id, 'move_accepted_or_drained')

    def _send_status_wake(self, client, wake_id, reason):
        transport = self.transport
        if not transport:
            return

        def send():
            try:
                transport.send_status_wake(client, wake_id)
            except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
                self.log.event('STATUS_WAKE_FAILED', wake_id=wake_id,
                               client=client, trigger=reason,
                               reason=type(exc).__name__)

        threading.Thread(target=send, daemon=True).start()

    def _roster_updated(self, message):
        if self.membership.get().role != 'GO':
            return
        self.delivery_wake.set()
        remote = set(message.payload.get('members', [])) | {message.src}
        state = self.membership.get()
        for client, (_, jobs) in list(self.client_status.items()):
            if client not in state.members:
                continue
            if any(job.get('destination') in remote for job in jobs
                   if job.get('kind') != 'custody'):
                self._send_status_wake(client, message.transaction_id,
                                       'remote_roster_updated')

    def _go_discovered(self, peer):
        state = self.membership.get()
        if state.role != 'GO':
            return
        with self.pending_lock:
            own = list(self.pending_jobs.values())
        reported = [job for _, jobs in list(self.client_status.values())
                    for job in jobs if job.get('kind') != 'custody']
        destinations = [job.destination for job in own] + [
            job.get('destination') for job in reported]
        if any(destination and destination not in state.members and
               destination != self.settings.robot_id and
               self.roster.owner(destination, int(time.time() * 1000)) is None
               for destination in destinations):
            self._request_hello_on_demand(peer)

    def _request_hello_on_demand(self, peer=None):
        if not self.radio:
            return
        peers = [peer] if peer else list(self.radio.peers)
        now = time.monotonic()
        due = []
        with self.hello_lock:
            for target in peers:
                if now - self.last_demand_hello.get(target, float('-inf')) >= 5.0:
                    self.last_demand_hello[target] = now
                    due.append(target)
        for target in due:
            self.log.event('GO_HELLO_DEMAND_TRIGGERED', peer=target)
            threading.Thread(target=self._send_hello, args=(target,),
                             daemon=True).start()

    def _move_member_idle(self, client):
        with self.move_lock:
            m = self.move_outbound
            tx = m['tx'] if m and m['client'] == client and m['phase'] == 'ADMITTED' else None
        if tx:
            self._wake_move_client(client, tx)

    def _local_transfer_idle(self):
        if self.move_permit_blocked:
            self._wake_status()

    def _wake_status(self):
        if self.status_guard and not self.stop_event.is_set():
            self.status_guard.trigger()

    def _f3_2_contention_image(self, client, tx):
        """Bounded camera-image injection for the stationary F3.2 contention trial."""
        try:
            trial_path = self.settings.runtime['transport'].get('test_contention_jpeg_path')
            if trial_path:
                jpeg = Path(trial_path).read_bytes()
                capture = json.loads(Path(trial_path + '.json').read_text())['capture_utc_ns']
                self.log.event('TEST_CONTENTION_SOURCE', transaction_id=tx,
                               source='pre_captured_r2_camera_frame',
                               capture_utc_ns=capture)
            else:
                trigger = time.time_ns()
                jpeg, capture = self.frames.wait_new(trigger, 8)
            job = self.jobs.create(self.settings.robot_id, client, jpeg, capture, 30)
            self.log.event('JOB_RELEASED', job_id=job.job_id,
                           destination=client, bytes=job.size_bytes,
                           sha256=job.sha256, capture_utc_ns=capture,
                           deadline_utc_ns=job.deadline_utc_ns,
                           trial_injection=True)
            self.log.event('TEST_CONTENTION_JOB_RELEASED', transaction_id=tx,
                           job_id=job.job_id, destination=client,
                           bytes=job.size_bytes, sha256=job.sha256)
            self.transport.send_image(job, jpeg)
            self.log.event('TEST_CONTENTION_ACK', transaction_id=tx,
                           job_id=job.job_id, bytes=job.size_bytes)
        except (OSError, RuntimeError, ValueError, TimeoutError) as exc:
            self.log.event('TEST_CONTENTION_FAILED', transaction_id=tx,
                           reason=type(exc).__name__, detail=str(exc)[:120])

    def _move_tick(self):
        if not experiment_active(self):
            return
        now = int(time.time() * 1000)
        with self.move_lock:
            for tx, offer in list(self.reverse_requests.items()):
                if now >= offer['lease']:
                    self.reverse_requests.pop(tx, None)
                    self.reservations.pop(tx, None)
                    self.log.event('MOVE_HOLD', transaction_id=tx,
                                   reason='reverse_offer_timeout')
            m = self.move_outbound
            if m:
                state = self.membership.get()
                stale = (now >= m.get('lease', m['deadline']) or
                         now >= m['deadline'] or state.group_id != m['old_group'] or
                         m['client'] not in state.members)
                if stale or m['phase'] == 'DENIED':
                    retain_outbound = False
                    if self.transport:
                        self.transport.unfreeze(m['client'])
                    if stale and m['phase'] == 'ADMITTED':
                        self.log.event('MOVE_RECHECK_REQUIRED', transaction_id=m['tx'],
                                       reason='reservation_or_job_expired',
                                       reservation_expiry_utc_ms=m.get('lease'))
                    if m['phase'] == 'COMMITTED' and m['client'] not in state.members:
                        if (self.radio and
                                not m.get('invitation_ready_sent') and
                                now < min(m.get('lease', 0), m['deadline'])):
                            ready = self.factory.create(
                                m['target'], 'INVITE_READY', m['old_group'],
                                m['old_epoch'], {'client': m['client']},
                                transaction_id=m['tx'],
                                lease_ms=max(1, m['lease'] - now))
                            try:
                                scheduled = self.radio.send_sd(m['target'], ready)
                                if scheduled is not False:
                                    m['invitation_ready_sent'] = True
                                    m['invitation_ready_last_send'] = time.monotonic()
                                    m['invitation_ready_attempts'] = 1
                                    self.log.event('WFD_INVITATION_READY_SENT',
                                                   transaction_id=m['tx'],
                                                   client=m['client'])
                                else:
                                    self.log.event('WFD_INVITATION_READY_DEFERRED',
                                                   transaction_id=m['tx'],
                                                   client=m['client'])
                            except (OSError, RuntimeError, ValueError) as exc:
                                self.log.event('WFD_INVITATION_READY_SEND_ERROR',
                                               transaction_id=m['tx'],
                                               reason=type(exc).__name__)
                        if (m.get('invitation_ready_sent') or
                                now >= min(m.get('lease', 0), m['deadline'])):
                            self.recent_moves[m['tx']] = m
                            self.log.event('MOVE_OLD_GROUP_RELEASED', transaction_id=m['tx'],
                                           client=m['client'])
                        else:
                            # Keep the transaction for another bounded attempt.
                            # send_sd can defer while another request owns this GO.
                            retain_outbound = True
                    else:
                        self.log.event('MOVE_HOLD', transaction_id=m['tx'],
                                       reason='expired_or_member_left' if stale
                                       else 'target_denied')
                    if not retain_outbound:
                        self.move_outbound = None
                elif m['phase'] == 'REQUESTED' and time.monotonic() - m['last_send'] > 8:
                    m['last_send'] = time.monotonic()
                    if m['request'].lease_until_utc_ms <= now + 25_000:
                        m['request'] = self.factory.create(
                            m['target'], 'MOVE_REQUEST', m['old_group'], m['old_epoch'],
                            m['request'].payload, transaction_id=m['tx'], lease_ms=60_000)
                    try:
                        self.radio.send_sd(m['target'], m['request'])
                    except (OSError, RuntimeError, ValueError) as exc:
                        self.log.event('MOVE_REQUEST_RETRY_ERROR', reason=type(exc).__name__)
            c = self.move_client
            if c and c['phase'] == 'PERMITTED' and now >= c['guard'].lease_until_utc_ms:
                self.log.event('MOVE_HOLD', transaction_id=c['tx'],
                               reason='client_permit_expired')
                self.move_client = None
                c = None
            if c and c['phase'] in ('DETACHING', 'TARGET_WAIT'):
                state = self.membership.get()
                if (c['phase'] == 'DETACHING' and state.role == 'CLIENT' and
                        state.go_id == c['target'] and self.transport):
                    c['phase'] = 'TARGET_WAIT'
                elif now - c['detach_at'] > 55_000 and self.radio:
                    try:
                        if self.radio.role == 'DISCONNECTED':
                            self.radio.rollback_to(c['old_go'])
                        elif self.radio.role == 'CLIENT':
                            self.radio.begin_move(c['old_go'], recovery=True)
                        else:
                            raise RuntimeError('unexpected role during rollback')
                        c['phase'] = 'ROLLBACK'
                        self.log.event('MOVE_ROLLBACK_STARTED', transaction_id=c['tx'],
                                       reason='target_join_timeout')
                    except (OSError, RuntimeError, TimeoutError) as exc:
                        self.log.event('MOVE_ROLLBACK_ERROR', reason=type(exc).__name__)
            elif c and c['phase'] == 'ROLLBACK':
                state = self.membership.get()
                if state.role == 'CLIENT' and state.go_id == c['old_go'] and self.transport:
                    self.log.event('MOVE_ROLLBACK_COMPLETE', transaction_id=c['tx'])
                    self.move_client = None
            if self.radio and self.membership.get().role == 'GO':
                for tx, item in list(getattr(self, 'recent_moves', {}).items()):
                    if now >= item.get('lease', 0):
                        self.recent_moves.pop(tx, None)
                        continue
                    if (now >= item['deadline'] or
                            item.get('invitation_ready_ack') or
                            not item.get('invitation_ready_sent') or
                            item.get('invitation_ready_attempts', 0) >= 3 or
                            time.monotonic() - item.get('invitation_ready_last_send', 0) < 5):
                        continue
                    ready = self.factory.create(
                        item['target'], 'INVITE_READY', item['old_group'],
                        item['old_epoch'], {'client': item['client']},
                        transaction_id=tx,
                        lease_ms=max(1, item['lease'] - now))
                    try:
                        if self.radio.send_sd(item['target'], ready) is not False:
                            item['invitation_ready_last_send'] = time.monotonic()
                            item['invitation_ready_attempts'] += 1
                            self.log.event('WFD_INVITATION_READY_RETRY',
                                           transaction_id=tx,
                                           attempt=item['invitation_ready_attempts'])
                    except (OSError, RuntimeError, ValueError) as exc:
                        self.log.event('WFD_INVITATION_READY_SEND_ERROR',
                                       transaction_id=tx,
                                       reason=type(exc).__name__)
                for tx, item in list(self.reservations.items()):
                    if (item.get('app_verified') and not item.get('post_confirmed') and
                            now < item['lease'] and
                            time.monotonic() - item.get('last_post', 0) >= 15):
                        item['last_post'] = time.monotonic()
                        state = self.membership.get()
                        msg = self.factory.create(item['source_go'], 'POST_VERIFY',
                                                  state.group_id, state.epoch,
                                                  {'client': item['client'],
                                                   'job_id': item['job_id']},
                                                  transaction_id=tx, lease_ms=60_000)
                        try:
                            self.radio.send_sd(item['source_go'], msg)
                        except (OSError, RuntimeError, ValueError) as exc:
                            self.log.event('MOVE_POST_VERIFY_SEND_ERROR',
                                           transaction_id=tx, reason=type(exc).__name__)

    def _radio_group(self, role, interface, go_mac, go_ip, ssid):
        self.radio_group_events.put((role, interface, go_mac, go_ip, ssid))
        if self.radio_group_guard and not self.stop_event.is_set():
            self.radio_group_guard.trigger()

    def _drain_radio_groups(self):
        while not self.radio_group_events.empty():
            self._apply_radio_group(*self.radio_group_events.get_nowait())

    def _apply_radio_group(self, role, interface, go_mac, go_ip, ssid):
        if role == 'DISCONNECTED':
            self.current_go_pose = None
            self.coverage_exit_count = 0
            if self.live:
                self.live.stop()
            self.pending_group = None
            self.member_misses.clear()
            self.member_station_macs.clear()
            with self.station_lock:
                self.station_left_macs.clear()
            self.client_status.clear()
            self.membership.set(GroupSnapshot('DISCONNECTED', '', 0, '', '', {}))
            if self.transport:
                self.transport.stop()
                self.transport = None
            return
        cfg = self.settings.runtime['transport']
        if (cfg['bind_interface'] not in ('auto', interface)
                or not ssid or not go_mac):
            self.log.event('GROUP_NOT_READY', reason='unverified_interface_or_identity')
            return
        # A late IP/address from the old group must never make a new join
        # appear verified. Rebuild only from the new group event and interface.
        self.membership.set(GroupSnapshot('DISCONNECTED', '', 0, '', '', {}))
        self.member_misses.clear()
        self.member_station_macs.clear()
        with self.station_lock:
            self.station_left_macs.clear()
        self.client_status.clear()
        if self.transport:
            self.transport.stop()
            self.transport = None
        if self.live:
            self.live.stop()
        if not cfg['enabled']:
            if role == 'GO':
                group_id = hashlib.sha256((ssid + ':' + go_mac).encode()).hexdigest()[:20]
                self.membership.set(GroupSnapshot('GO', group_id, 1,
                                                  self.settings.robot_id, '',
                                                  {self.settings.robot_id: ''}))
                self.log.event('GROUP_OBSERVED', role='GO', group_id=group_id,
                               go_id=self.settings.robot_id, interface=interface,
                               ip_transport=False)
            return
        self.pending_group = (role, interface, go_mac, go_ip, ssid)
        if self.network_guard and not self.stop_event.is_set():
            self.network_guard.trigger()

    def _network_tick(self):
        if self.pending_group is None:
            return
        role, interface, go_mac, go_ip, ssid = self.pending_group
        cfg = self.settings.runtime['transport']
        address = self._interface_ipv4(interface)
        if not address:
            return
        if cfg['bind_address'] not in ('auto', address):
            self.log.event('GROUP_NOT_READY', reason='wfd_address_mismatch')
            return
        if role == 'CLIENT' and not go_ip:
            go_ip = self._gateway_ipv4(interface)
            if not go_ip:
                return
        if (self.transport is not None and
                (self.transport.interface != interface or
                 self.transport.bind_address != address)):
            self.transport.stop()
            self.transport = None
        if self.transport is None:
            try:
                self.transport = ImageTransport(self.settings.robot_id,
                                                self.settings.run_id,
                                                interface, address,
                                                cfg['tcp_port'],
                                                self.jobs.folder / 'received',
                                                self.membership, self.log,
                                                cfg['max_payload_bytes'],
                                                cfg['socket_timeout_s'],
                                                member_admission=self._member_admission,
                                                on_status=self._client_status_rx,
                                                on_status_wake=self._wake_status,
                                                on_member_idle=self._move_member_idle,
                                                on_local_idle=self._local_transfer_idle,
                                                test_drop_first_app_ack=cfg.get(
                                                    'test_drop_first_app_ack', False),
                                                test_image_ack_delay_s=cfg.get(
                                                    'test_image_ack_delay_s', 0),
                                                on_image_ack_sent=self._image_ack_sent,
                                                custody_store=self.custody if
                                                self.settings.runtime.get('features', {}).get(
                                                    'relay') else None,
                                                custody_admission=self._custody_admission
                                                if self.settings.runtime.get('features', {}).get(
                                                    'relay') else None,
                                                go_pose_provider=self._go_pose_for_status,
                                                payload_allowed=self._coverage_data_allowed,
                                                startup_ready_provider=self.experiment_started.is_set)
                self.transport.start()
            except (OSError, RuntimeError) as exc:
                self.transport = None
                self.log.event('TRANSPORT_WAIT', reason=type(exc).__name__)
                return
        group_id = hashlib.sha256((ssid + ':' + go_mac).encode()).hexdigest()[:20]
        if role == 'GO':
            self.membership.set(GroupSnapshot('GO', group_id, 1,
                                              self.settings.robot_id,
                                              address,
                                              {self.settings.robot_id: address}))
        else:
            go_id = self.radio.resolve_go_id(go_mac) if self.radio else None
            if not go_id or not go_ip:
                self.log.event('GROUP_NOT_READY', reason='go_identity_or_ip_unknown')
                return
            self.membership.set(GroupSnapshot('CLIENT', group_id, 0, go_id,
                                              go_ip,
                                              {self.settings.robot_id: address,
                                               go_id: go_ip}))
        self.log.event('GROUP_OBSERVED', role=role, group_id=group_id,
                       go_id=self.membership.get().go_id, interface=interface)
        self._wake_status()
        self.delivery_wake.set()
        if self.live:
            try:
                self.live.sync(address, group_id)
            except OSError as exc:
                self.log.event('LIVE_CONTROL_WAIT', reason=type(exc).__name__)
        self.pending_group = None

    @staticmethod
    def _interface_ipv4(interface):
        try:
            p = subprocess.run(['ip', '-j', '-4', 'addr', 'show', 'dev', interface],
                               text=True, capture_output=True, timeout=3, check=False)
            if p.returncode:
                return None
            for device in json.loads(p.stdout):
                for item in device.get('addr_info', []):
                    if item.get('family') == 'inet':
                        return item.get('local')
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        return None

    @staticmethod
    def _gateway_ipv4(interface):
        try:
            p = subprocess.run(['ip', '-j', '-4', 'route', 'show', 'default',
                                'dev', interface], text=True,
                               capture_output=True, timeout=3, check=False)
            if p.returncode == 0:
                for route in json.loads(p.stdout):
                    if route.get('gateway'):
                        return route['gateway']
            p = subprocess.run(['nmcli', '-g', 'IP4.GATEWAY', 'device', 'show', interface],
                               text=True, capture_output=True, timeout=3, check=False)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.strip().splitlines()[0]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None
        return None

    def _member_admission(self, robot_id, peer_ip):
        if (robot_id not in {r['robot_id'] for r in self.settings.robots} or
            robot_id == self.settings.robot_id or not self.radio or
            self.radio.role != 'GO' or not self.radio.group_interface):
            return False
        try:
            # Supplicant already emitted AP-STA-CONNECTED for this group.
            # Match that associated MAC against the kernel ARP entry for the
            # source WFD address; avoid a slow `iw station dump` in the TCP RX
            # path, which timed out on TurtleBot during active discovery.
            current_stations = set(self.radio.associated_macs)
            if not current_stations:
                return False
            for line in Path('/proc/net/arp').read_text().splitlines()[1:]:
                fields = line.split()
                if (len(fields) >= 6 and fields[0] == peer_ip and
                        fields[3].lower() in current_stations and
                        fields[5] == self.radio.group_interface and
                        int(fields[2], 16) & 2):
                    self.member_station_macs[robot_id] = fields[3].lower()
                    return True
            return False
        except (OSError, ValueError):
            return False

    def _membership_tick(self):
        state = self.membership.get()
        if state.role != 'GO':
            return
        with self.station_lock:
            station_left = set(self.station_left_macs)
            self.station_left_macs.clear()
        departed = []
        for rid, address in state.members.items():
            if rid == self.settings.robot_id:
                continue
            if self._member_admission(rid, address):
                self.member_misses.pop(rid, None)
            else:
                self.member_misses[rid] = self.member_misses.get(rid, 0) + 1
                if (self.member_misses[rid] >= 3 or
                        self.member_station_macs.get(rid) in station_left):
                    departed.append(rid)
        if departed:
            for rid in departed:
                state.members.pop(rid, None)
                self.member_misses.pop(rid, None)
                self.member_station_macs.pop(rid, None)
                self.client_status.pop(rid, None)
                self.log.event('LOCAL_MEMBER_LEFT', member_id=rid,
                               reason='association_or_wfd_neighbor_absent')
            self.membership.set(state)
            if self.move_guard:
                self.move_guard.trigger()

    def _station_left(self, mac):
        with self.station_lock:
            self.station_left_macs.add(mac)
        if self.membership_guard and not self.stop_event.is_set():
            self.membership_guard.trigger()

    def _sd_timeout(self, peer, kind, transaction_id):
        if kind not in ('MOVE_REQUEST', 'INVITE_READY'):
            return
        with self.move_lock:
            outbound = self.move_outbound
            relevant = bool(outbound and outbound['target'] == peer and
                            outbound['tx'] == transaction_id)
            if relevant and kind == 'MOVE_REQUEST' and \
                    outbound['phase'] == 'REQUESTED':
                outbound['last_send'] = 0.0
            if not relevant and kind == 'INVITE_READY':
                recent = self.recent_moves.get(transaction_id)
                relevant = bool(recent and recent['target'] == peer)
                if relevant and not recent.get('invitation_ready_ack'):
                    recent['invitation_ready_last_send'] = 0.0
        if relevant and self.move_guard and not self.stop_event.is_set():
            self.move_guard.trigger()

    def _sd_tick(self):
        state = self.membership.get()
        if not self.radio or state.role != 'GO':
            return
        initiator = self.settings.runtime['radio'].get('sd_initiator_id')
        if initiator and initiator != self.settings.robot_id:
            return
        for peer in list(self.radio.peers):
            self._send_hello(peer)

    def _send_hello(self, peer):
        state = self.membership.get()
        if not self.radio or state.role != 'GO' or peer not in self.radio.peers:
            return
        initiator = self.settings.runtime['radio'].get('sd_initiator_id')
        if initiator and initiator != self.settings.robot_id:
            return
        if (self.move_outbound and self.move_outbound['target'] == peer and
                self.move_outbound['phase'] == 'REQUESTED'):
            return
        if (self.role_outbound and self.role_outbound['action'] == 'MERGE' and
                self.role_outbound['target'] == peer and
                self.role_outbound['phase'] == 'REQUESTED'):
            return
        lease_ms = max(60_000, int((self.settings.runtime['radio']['sd_timeout_s']
                                    + 20) * 1000))
        msg = self.factory.create(peer, 'GO_HELLO', state.group_id,
                                  state.epoch, self._go_hello_payload(),
                                  lease_ms=lease_ms)
        try:
            self.radio.send_sd(peer, msg)
        except (OSError, RuntimeError, ValueError) as exc:
            self.log.event('SD_SEND_FAILED', peer=peer,
                           reason=type(exc).__name__, detail=str(exc)[:120])

    def _status_tick(self):
        if not self.transport:
            return
        state = self.membership.get()
        if (state.role == 'GO' and
                self.settings.runtime.get('features', {}).get('relay')):
            with self.pending_lock:
                own = [{'job_id': job.job_id, 'destination': job.destination,
                        'bytes': job.size_bytes, 'sha256': job.sha256,
                        'deadline_utc_ns': job.deadline_utc_ns}
                       for job in list(self.pending_jobs.values())[:8]]
            if own:
                self._client_status_rx(self.settings.robot_id, own)
        if state.role == 'CLIENT':
            with self.pending_lock:
                jobs = [{'job_id': job.job_id, 'destination': job.destination,
                         'bytes': job.size_bytes,
                         'sha256': job.sha256,
                         'deadline_utc_ns': job.deadline_utc_ns}
                        for job in list(self.pending_jobs.values())[:8]]
            if self.settings.runtime.get('features', {}).get('relay'):
                for record in self.custody.active():
                    if len(jobs) >= 8:
                        break
                    jobs.append({'kind': 'custody', 'job_id': record.job_id,
                                 'destination': record.destination,
                                 'bytes': record.size_bytes,
                                 'sha256': record.sha256,
                                 'deadline_utc_ns': record.deadline_utc_ns,
                                 'transaction_id': record.transaction_id,
                                 'source': record.source,
                                 'old_epoch': record.old_epoch,
                                 'target_epoch': record.target_epoch,
                                 'target_go': record.target_go})
            try:
                move_ack = (self.move_client['tx'] if self.move_client and
                            self.move_client['phase'] == 'PERMITTED' else
                            self.role_client['tx'] if self.role_client and
                            self.role_client['phase'] == 'READY' else None)
                pose = None
                if ((self.settings.runtime.get('features', {}).get('relay') or
                     self.settings.runtime['radio'].get('virtual_coverage')) and
                        self.pose_state and self.pose_state.trustworthy()):
                    x, y = self.pose_state.pose
                    vx, vy = self.pose_state.velocity
                    pose = [round(x, 2), round(y, 2),
                            int(time.time() * 1000),
                            round(self.pose_state.covariance_xy, 3),
                            round(vx, 3), round(vy, 3)]
                reply = self.transport.send_status(canonical_hash(jobs), jobs,
                                                   move_ack=move_ack, pose=pose,
                                                   p2p_device_mac=(
                                                       self.radio.local_p2p_address()
                                                       if self.radio else None),
                                                   persistent_go_ids=(
                                                       self.radio.persistent_go_ids
                                                       if self.radio else None))
                self._client_status_reply(reply)
            except (OSError, ValueError) as exc:
                self.log.event('STATUS_SEND_FAILED', reason=type(exc).__name__)

    def _client_status_reply(self, reply):
        if getattr(self, 'startup_gate', {}).get('enabled') and reply.get('ok'):
            state = self.membership.get()
            if state.role == 'CLIENT' and reply.get('group_id') == state.group_id:
                self.startup_go_ready = (state.group_id,
                                         frozenset(reply.get('members', [])),
                                         reply.get('startup_ready') is True,
                                         time.monotonic())
        if reply.get('ok') and self.settings.runtime.get('radio', {}).get('virtual_coverage'):
            state = self.membership.get()
            pose = reply.get('go_pose')
            if (state.role == 'CLIENT' and isinstance(pose, (list, tuple)) and
                    len(pose) >= 4 and all(type(v) in (int, float) and
                    math.isfinite(v) for v in pose[:4]) and pose[3] >= 0):
                self.current_go_pose = (state.go_id, tuple(pose[:4]))
                self.known_go_poses[state.go_id] = tuple(pose[:4])
                self._virtual_coverage_tick()
                if self.radio and self.radio.range_scan_active:
                    return
        if not self.settings.runtime['features']['move'] or not reply.get('ok'):
            return
        state = self.membership.get()
        if reply.get('group_id') != state.group_id:
            return
        c = self.move_client
        if c and state.role == 'CLIENT' and state.go_id == c['target']:
            if c['phase'] in ('DETACHING', 'TARGET_WAIT'):
                c['phase'] = 'VERIFIED'
                self.log.event('MOVE_APP_VERIFY', transaction_id=c['tx'],
                               target_go=c['target'], group_id=state.group_id)
                if hasattr(self, 'delivery_wake'):
                    self.delivery_wake.set()
                if c.get('case') == 0:
                    self.log.event('COVERAGE_REASSIGN_COMPLETE',
                                   transaction_id=c['tx'], target_go=c['target'])
                    self.move_client = None
            return
        control = reply.get('move')
        if not isinstance(control, dict) or state.role != 'CLIENT':
            return
        now = int(time.time() * 1000)
        if (self.settings.runtime['features'].get('role_change') and
                control.get('type') in ('ROLE_PREPARE', 'ROLE_COMMIT')):
            self._role_client_control(control, state, now)
            return
        if control.get('type') == 'CUSTODY_PREPARE':
            if (not self.settings.runtime.get('features', {}).get('relay') or
                    state.go_id != control.get('old_go') or
                    state.group_id != control.get('old_group') or
                    state.epoch != control.get('old_epoch') or
                    now >= control.get('lease', 0)):
                return
            job_id, tx = control.get('job_id'), control.get('tx')
            with self.pending_lock:
                job = self.pending_jobs.get(job_id)
            if (not job or job.sha256 != control.get('sha256') or
                    job.destination != control.get('destination') or
                    not state.same_group(control.get('relay'))):
                return
            key = (job_id, tx)
            if key not in self.custody_sent and key not in self.custody_inflight:
                self.custody_inflight.add(key)
                threading.Thread(target=self._send_custody_job,
                                 args=(job_id, control['relay'], tx,
                                       control['target_go'],
                                       control['target_epoch']), daemon=True).start()
            return
        if control.get('type') == 'PERMIT':
            if (c and c['tx'] != control.get('tx')) or \
                    state.go_id != control.get('old_go') or \
                    state.group_id != control.get('old_group') or \
                    state.epoch != control.get('old_epoch') or \
                    now + 35_000 >= control.get('lease', 0):
                self.log.event('MOVE_PERMIT_REJECTED', reason='stale_or_wrong_group')
                return
            target_mac = control.get('target_p2p_mac')
            if (getattr(self, 'radio', None) and isinstance(target_mac, str) and
                    MAC.fullmatch(target_mac)):
                self.radio.peers[control['target']] = target_mac.lower()
            with self.pending_lock:
                local_job = control.get('job_id') in self.pending_jobs
            record = self.custody.get(control.get('job_id'))
            relay_job = bool(
                self.settings.runtime.get('features', {}).get('relay') and
                record and record.transaction_id == control.get('tx') and
                record.relay == self.settings.robot_id and
                record.target_go == control.get('target') and
                record.old_group == state.group_id and
                record.old_epoch == state.epoch and
                record.target_epoch == control.get('target_epoch') and
                record.deadline_utc_ns > time.time_ns())
            reverse_job = bool(
                self.settings.runtime.get('features', {}).get('relay') and
                control.get('case') == 3 and
                isinstance(control.get('source'), str) and
                not self.pending_jobs and not self.custody.active())
            coverage_idle = bool(control.get('case') == 0 and
                                 not self.pending_jobs and not self.custody.active())
            if not local_job and not relay_job and not reverse_job and not coverage_idle:
                self.log.event('MOVE_PERMIT_REJECTED', reason='job_absent')
                return
            if c is None:
                guard = EarlyIdleMoveGuard(control['tx'], self.settings.robot_id,
                                          control['old_go'], control['target'],
                                          control['old_epoch'], control['target_epoch'],
                                          control['lease'])
                if guard.accept(transaction_id=control['tx'],
                                target_go=control['target'],
                                target_epoch=control['target_epoch'],
                                lease_until_utc_ms=control['lease'],
                                now_utc_ms=now, join_budget_ms=35_000) != 'ACCEPTED':
                    return
                result = guard.permit(
                    now_utc_ms=now, queue_report_utc_ms=now,
                    inbound_active=self.transport.active_for(self.settings.robot_id) > 0,
                    outbound_active=False,
                    bytes_unacked=self.transport.bytes_unacked_for(self.settings.robot_id),
                    guard_ms=250, join_budget_ms=35_000)
                if result != 'ACCEPTED':
                    self.move_permit_blocked = (control['tx'] if
                                                result == 'HOLD_ACTIVE_TRANSFER' else None)
                    return
                self.move_permit_blocked = None
                self.move_client = {'tx': control['tx'], 'job_id': control['job_id'],
                                    'target': control['target'], 'old_go': state.go_id,
                                    'phase': 'PERMITTED', 'guard': guard,
                                    'case': control.get('case', 2)}
                self.log.event('MOVE_PERMIT_RX', transaction_id=control['tx'],
                               target_go=control['target'], job_id=control['job_id'])
                # The second STATUS carries the PERMIT acknowledgement as soon
                # as the local guard interval passes, not at the next 3 s tick.
                if getattr(self, 'status_guard', None):
                    delay = max(0.0, (guard.permit_after_utc_ms -
                                      int(time.time() * 1000)) / 1000) + 0.05
                    timer = threading.Timer(delay, self._wake_status)
                    timer.daemon = True
                    self.status_followup_timer = timer
                    timer.start()
        elif control.get('type') == 'COMMIT' and c and c['phase'] == 'PERMITTED':
            if control.get('tx') != c['tx'] or not self.radio:
                return
            guard = c['guard']
            if guard.detach(now_utc_ms=now,
                            inbound_active=self.transport.active_for(self.settings.robot_id) > 0,
                            outbound_active=False,
                            bytes_unacked=self.transport.bytes_unacked_for(
                                self.settings.robot_id),
                            target_epoch=guard.target_epoch,
                            old_epoch=state.epoch) != 'ACCEPTED':
                self.log.event('MOVE_COMMIT_REJECTED', transaction_id=c['tx'])
                self.move_client = None
                return
            c['phase'] = 'DETACHING'
            c['detach_at'] = now
            self.log.event('MOVE_COMMIT_RX', transaction_id=c['tx'])
            if c.get('case') == 4:
                self.log.event('RELAY_MOVE', transaction_id=c['tx'],
                               job_id=c['job_id'], target_go=c['target'])
            try:
                self.radio.begin_move(c['target'], guard=guard)
            except (OSError, RuntimeError, TimeoutError) as exc:
                self.log.event('MOVE_DETACH_ERROR', transaction_id=c['tx'],
                               reason=type(exc).__name__)
                self.radio.recover_old_target(c['old_go'])
                c['phase'] = 'ROLLBACK'

    def _client_status_rx(self, source, jobs, move_ack=None, pose=None,
                          p2p_device_mac=None, persistent_go_ids=None):
        if not isinstance(jobs, list) or len(jobs) > 8 or any(
            not isinstance(job, dict) or
            not all(k in job for k in ('job_id', 'destination', 'bytes',
                                       'deadline_utc_ns')) for job in jobs):
            raise ValueError('invalid client STATUS jobs')
        self.client_status[source] = (time.time_ns(), jobs)
        if (isinstance(p2p_device_mac, str) and
                MAC.fullmatch(p2p_device_mac)):
            self.client_p2p_macs[source] = p2p_device_mac.lower()
        if (isinstance(persistent_go_ids, list) and
                len(persistent_go_ids) <= len(self.settings.robots) and
                all(isinstance(rid, str) for rid in persistent_go_ids)):
            self.client_persistent_go_ids[source] = set(persistent_go_ids)
        if pose is not None and (self.settings.runtime.get('features', {}).get('relay') or
                                 self.settings.runtime['radio'].get('virtual_coverage')):
            now_ms = int(time.time() * 1000)
            if (not isinstance(pose, list) or len(pose) not in (4, 6) or
                    any(type(v) not in (int, float) or not math.isfinite(v)
                        for v in pose) or pose[3] < 0 or
                    (len(pose) == 6 and math.hypot(pose[4], pose[5]) > 0.5) or
                    not 0 <= now_ms - pose[2] <=
                    int(self.settings.runtime['relay']['position_max_age_s'] * 1000)):
                raise ValueError('invalid or stale position report')
            self.client_poses[source] = tuple(pose)
        self.log.event('CLIENT_DEMAND_RX', source=source, job_count=len(jobs),
                       digest=canonical_hash(jobs))
        state = self.membership.get()
        if self.settings.runtime['features'].get('role_change'):
            if (jobs and self.move_outbound and
                    self.move_outbound.get('case') == 0 and
                    self.move_outbound['phase'] != 'COMMITTED'):
                m = self.move_outbound
                self.move_outbound = None
                if self.transport:
                    self.transport.unfreeze(m['client'])
                self.log.event('COVERAGE_REASSIGN_HOLD',
                               transaction_id=m['tx'], reason='demand_priority')
            role_control = self._role_status_rx(source, jobs, move_ack, state)
            if role_control:
                return role_control
        if self.settings.runtime['features']['move']:
            with self.move_lock:
                match = next(((tx, item) for tx, item in self.reservations.items()
                              if item['client'] == source and
                              item['lease'] > int(time.time() * 1000) and
                              item['group_id'] == state.group_id), None)
            if match:
                if not match[1].get('app_verified'):
                    match[1]['app_verified'] = True
                    if self.radio:
                        self.radio.admission_verified(source)
                    self.log.event('MOVE_TARGET_APP_VERIFY', transaction_id=match[0],
                                   client=source, group_id=state.group_id)
        for job in jobs:
            if job.get('kind') == 'custody':
                continue
            decision = decide_client_job_at_go(
                source, job['destination'], state, self.roster,
                set(self.radio.peers) if self.radio else set())
            self.log.event('GO_DEMAND_ASSESSMENT', source=source,
                           job_id=job['job_id'], destination=job['destination'],
                           action=decision.action, reason=decision.reason,
                           target_go=decision.target_go,
                           detach_permitted=False)
            if (decision.action == 'HOLD' and
                    decision.reason == 'destination_owner_unknown_or_expired'):
                self._request_hello_on_demand()
            choice = None
            if (self.settings.runtime.get('features', {}).get('relay') and
                    decision.target_go and state.role == 'GO' and
                    decision.target_go in (self.radio.peers if self.radio else {})):
                now_ms = int(time.time() * 1000)
                target = decision.target_go
                remote_members = {rid for rid, row in self.roster.by_robot.items()
                                  if row[0] == target and row[3] > now_ms}
                busy = {rid for rid, (stamp, reported) in self.client_status.items()
                        if time.time_ns() - stamp < 5_000_000_000 and
                        any(j.get('kind') != 'custody' for j in reported)}
                busy.update(rid for rid in state.members
                            if self.transport and self.transport.active_for(rid))
                cfg = self.settings.runtime['relay']
                choice = choose_transfer(
                    source, job['destination'], self.settings.robot_id, target,
                    set(state.members) | {self.settings.robot_id}, remote_members,
                    self._local_positions(), self.roster.positions(target),
                    busy, now_ms=now_ms,
                    deadline_ms=job['deadline_utc_ns'] // 1_000_000,
                    range_m=cfg['radio_range_m'], margin_m=cfg['safety_margin_m'],
                    max_age_ms=int(cfg['position_max_age_s'] * 1000),
                    min_budget_ms=int(cfg['min_time_budget_s'] * 1000),
                    trial_force_case4=cfg.get('trial_force_case4', False))
                self.log.event('GO_TRANSFER_CASE', source=source,
                               job_id=job['job_id'], case=choice.case,
                               mover=choice.mover, reason=choice.reason,
                               target_go=choice.target_go)
                if choice.case == 3:
                    if (self.settings.runtime['features']['move'] and
                            not self.move_outbound and not self.role_outbound and
                            self.radio):
                        self._start_reverse_offer(source, job, target,
                                                  job['destination'], state)
                    continue
                if choice.case == 5:
                    self.log.event('MOVE_HOLD', job_id=job['job_id'],
                                   reason=choice.reason)
                    continue
            mover = choice.mover if choice and choice.case in (2, 4) else source
            relay_case = bool(choice and choice.case == 4)
            if (self.settings.runtime['features']['move'] and
                    decision.action == 'MOVE_CANDIDATE' and
                    self.move_outbound is None and self.role_outbound is None and
                    self.radio and
                    state.role == 'GO' and mover in state.members and
                    self.radio.role == 'GO'):
                if relay_case and (not isinstance(job.get('sha256'), str) or
                                   len(job['sha256']) != 64 or
                                   job['bytes'] > self.settings.runtime['job']['max_image_bytes']):
                    self.log.event('MOVE_HOLD', job_id=job['job_id'],
                                   reason='relay_metadata_missing_or_oversize')
                    continue
                tx_request = self.factory.create(
                    decision.target_go, 'MOVE_REQUEST', state.group_id, state.epoch,
                    {'client': mover, 'job_id': job['job_id'],
                     'destination': job['destination'], 'old_epoch': state.epoch,
                     'earliest_utc_ms': int(time.time() * 1000),
                     'deadline_utc_ms': job['deadline_utc_ns'] // 1_000_000,
                     'client_p2p_mac': self.client_p2p_macs.get(mover),
                     'persistent_go_ids': sorted(
                         self.client_persistent_go_ids.get(mover, set())),
                     **({'case': 4, 'source': source,
                         'sha256': job['sha256'], 'bytes': job['bytes']}
                        if relay_case else {})},
                    lease_ms=60_000)
                m = {'tx': tx_request.transaction_id, 'request': tx_request,
                     'client': mover, 'source': source, 'job_id': job['job_id'],
                     'target': decision.target_go, 'old_group': state.group_id,
                     'old_epoch': state.epoch,
                     'deadline': job['deadline_utc_ns'] // 1_000_000,
                     'phase': 'REQUESTED', 'last_send': time.monotonic(),
                     'case': 4 if relay_case else 2,
                     'destination': job['destination'],
                     'sha256': job.get('sha256'),
                     'bytes': job.get('bytes')}
                with self.move_lock:
                    self.move_outbound = m
                self.log.event('MOVE_REQUEST', transaction_id=m['tx'],
                               client=mover, source=source,
                               case=m['case'], job_id=job['job_id'],
                               target_go=m['target'])
                try:
                    self.radio.send_sd(m['target'], tx_request)
                except (OSError, RuntimeError, ValueError) as exc:
                    self.log.event('MOVE_REQUEST_SEND_ERROR', transaction_id=m['tx'],
                                   reason=type(exc).__name__)
        with self.move_lock:
            m = self.move_outbound
            if (m and m.get('case') == 4 and m['phase'] == 'ADMITTED' and
                    source == m.get('source') and source != m['client'] and
                    any(j['job_id'] == m['job_id'] and
                        j.get('sha256') == m['sha256'] for j in jobs)):
                return {'type': 'CUSTODY_PREPARE', 'tx': m['tx'],
                        'job_id': m['job_id'], 'relay': m['client'],
                        'destination': m['destination'],
                        'sha256': m['sha256'],
                        'old_go': self.settings.robot_id,
                        'old_group': m['old_group'],
                        'old_epoch': m['old_epoch'],
                        'target_go': m['target'],
                        'target_epoch': m['target_epoch'], 'lease': m['lease']}
            if not m or m['client'] != source or m['phase'] not in ('ADMITTED',
                                                                   'PERMITTED', 'COMMITTED'):
                return None
            if m.get('case') == 4:
                custody_ok = any(
                    j.get('kind') == 'custody' and j['job_id'] == m['job_id'] and
                    j.get('transaction_id') == m['tx'] and
                    j.get('sha256') == m['sha256'] and
                    j.get('source') == m['source'] and
                    j.get('destination') == m['destination'] and
                    j.get('bytes') == m['bytes'] and
                    j.get('target_go') == m['target'] for j in jobs)
                custody_ok = custody_ok and any(
                    j.get('kind') == 'custody' and
                    j.get('transaction_id') == m['tx'] and
                    j.get('old_epoch') == m['old_epoch'] and
                    j.get('target_epoch') == m['target_epoch'] for j in jobs)
                if custody_ok and not m.get('custody_verified'):
                    m['custody_verified'] = True
                    self.log.event('CUSTODY_GO_VERIFIED', transaction_id=m['tx'],
                                   job_id=m['job_id'], relay=source,
                                   sha256=m['sha256'], bytes=m['bytes'])
                if not custody_ok:
                    return None
            elif m.get('case') == 3:
                if any(j.get('kind') != 'custody' for j in jobs):
                    self.log.event('MOVE_HOLD', transaction_id=m['tx'],
                                   reason='destination_has_own_job')
                    return None
            elif m.get('case') == 0:
                if jobs or self.custody.active():
                    self.log.event('COVERAGE_DEFER', reason='client_has_data',
                                   client=source)
                    return None
            elif not any(j['job_id'] == m['job_id'] for j in jobs):
                self.log.event('MOVE_HOLD', transaction_id=m['tx'], reason='job_gone')
                self.transport.unfreeze(source)
                self.move_outbound = None
                return None
            now = int(time.time() * 1000)
            if m['phase'] == 'ADMITTED':
                idle = self.transport.freeze(source)
                if not idle:
                    self.log.event('MOVE_WAIT_DRAIN', transaction_id=m['tx'],
                                   active=self.transport.active_for(source),
                                   active_transfer_ids=self.transport.active_transfer_ids_for(source),
                                   queue_empty=False,
                                   reservation_expiry_utc_ms=m['lease'],
                                   bytes_unacked=self.transport.bytes_unacked_for(source))
                    return None
                result = m['guard'].permit(now_utc_ms=now,
                                            queue_report_utc_ms=now,
                                            inbound_active=False, outbound_active=False,
                                            bytes_unacked=self.transport.bytes_unacked_for(source),
                                            guard_ms=250,
                                            join_budget_ms=35_000)
                if result != 'ACCEPTED':
                    self.transport.unfreeze(source)
                    self.log.event('MOVE_HOLD', transaction_id=m['tx'], reason=result)
                    self.move_outbound = None
                    return None
                m['phase'] = 'PERMITTED'
                self.log.event('MOVE_LOCAL_QUIESCENT', transaction_id=m['tx'],
                               active=self.transport.active_for(source),
                               active_transfer_ids=self.transport.active_transfer_ids_for(source),
                               queue_empty=True,
                               reservation_expiry_utc_ms=m['lease'],
                               bytes_unacked=self.transport.bytes_unacked_for(source))
            if m['phase'] == 'PERMITTED' and move_ack == m['tx']:
                result = m['guard'].detach(now_utc_ms=now,
                                           inbound_active=self.transport.active_for(source) > 0,
                                           outbound_active=False,
                                           bytes_unacked=self.transport.bytes_unacked_for(source),
                                           target_epoch=m['target_epoch'],
                                           old_epoch=state.epoch)
                if result == 'ACCEPTED':
                    m['phase'] = 'COMMITTED'
                    self.log.event('MOVE_PERMIT_ACK', transaction_id=m['tx'], client=source)
                else:
                    self.transport.unfreeze(source)
                    self.log.event('MOVE_HOLD', transaction_id=m['tx'], reason=result)
                    self.move_outbound = None
                    return None
            if m['phase'] == 'COMMITTED':
                return {'type': 'COMMIT', 'tx': m['tx']}
            return {'type': 'PERMIT', 'tx': m['tx'], 'job_id': m['job_id'],
                    'old_go': self.settings.robot_id, 'old_group': m['old_group'],
                    'old_epoch': m['old_epoch'], 'target': m['target'],
                    'target_epoch': m['target_epoch'], 'lease': m['lease'],
                    'case': m.get('case', 2), 'source': m.get('source'),
                    'target_p2p_mac': (self.radio.peers.get(m['target'])
                                       if self.radio else None)}

    def _heartbeat(self):
        health = self.log.health()
        state = self.membership.get()
        process_usage = resource.getrusage(resource.RUSAGE_SELF)
        route = None
        radio_link = None
        if self.transport:
            try:
                route = subprocess.run(['ip', '-j', '-4', 'route', 'show',
                                        'dev', self.transport.interface],
                                       text=True, capture_output=True, timeout=2,
                                       check=False).stdout[:3000]
                radio_link = subprocess.run(['iw', 'dev', self.transport.interface,
                                             'link'], text=True, capture_output=True,
                                            timeout=2, check=False).stdout[:1000]
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.log.metric('HEARTBEAT', **health, role=state.role,
                        group_id=state.group_id, roster_size=len(state.members),
                        process_max_rss_kib=process_usage.ru_maxrss,
                        process_cpu_user_s=process_usage.ru_utime,
                        process_cpu_system_s=process_usage.ru_stime,
                        loadavg_1m=os.getloadavg()[0],
                        wfd_route=route, wfd_radio_link=radio_link,
                        pose_trustworthy=(self.pose_state.trustworthy()
                                          if self.pose_state else None))
        if health['disk_free_bytes'] < 100_000_000:
            self.log.fail('disk_free_below_100MB')
            self.get_logger().error('DPGR disk low: refusing new jobs')

    def _startup_gate_tick(self):
        """Start when this robot meets the configured WFD readiness gate."""
        if self.experiment_started.is_set() or self.stop_requested:
            return
        cfg = self.startup_gate
        now = time.monotonic()
        if now - self.startup_wait_since >= cfg['max_wait_s']:
            self.log.event('STARTUP_GROUP_TIMEOUT', waited_s=round(now-self.startup_wait_since, 1))
            self.stop_requested = True
            return
        state = self.membership.get()
        if cfg.get('mode') == 'local_initial_group':
            ready = initial_group_ready(
                self.settings.robot_id, self.settings.robot.get('initial_go_id'),
                state, self.radio, self.transport, self.startup_go_ready, now,
                {row['robot_id'] for row in self.settings.robots},
                self.initial_groups)
        elif cfg.get('mode') == 'local_wfd':
            ready = local_wfd_ready(self.settings.robot_id,
                                    self.settings.robot.get('initial_go_id'),
                                    state, self.radio, self.transport,
                                    self.startup_go_ready, now,
                                    {row['robot_id'] for row in self.settings.robots})
        else:
            observer_go = cfg.get('observer_go_id')
            if (observer_go == self.settings.robot_id and
                    now - self.startup_observer_checked_at >= 3):
                self.startup_observer_checked_at = now
                self.startup_observer_ready = bool(self.live and self.live.observer_present())
            if state.role == 'GO':
                ready = go_has_full_network(self.settings.robot_id, state,
                                            self.roster, self.initial_groups,
                                            int(time.time() * 1000))
                if observer_go == self.settings.robot_id:
                    ready = ready and self.startup_observer_ready
                elif observer_go:
                    remote = self.startup_remote_observer
                    ready = bool(ready and remote and remote[0] and
                                 remote[1] > int(time.time() * 1000))
            elif state.role == 'CLIENT':
                expected_go = self.settings.robot.get('initial_go_id')
                ack = self.startup_go_ready
                ready = bool(expected_go in self.initial_groups and
                             state.go_id == expected_go and ack and
                             ack[0] == state.group_id and ack[2] and
                             now - ack[3] <= 8 and
                             self.initial_groups[expected_go].issubset(ack[1]))
            else:
                ready = False
        if not ready:
            self.startup_candidate_since = None
            return
        if self.startup_candidate_since is None:
            self.startup_candidate_since = now
            return
        if now - self.startup_candidate_since < cfg['stable_s']:
            return
        self.experiment_started.set()
        self.log.event('STARTUP_GROUPS_READY', waited_s=round(now-self.startup_wait_since, 1),
                       gate_mode=cfg.get('mode'),
                       role=state.role, group_id=state.group_id,
                       local_members=sorted(state.members))
        self.create_timer(float(self.settings.runtime['run_duration_s']), self._finish_run)

    def _finish_run(self):
        if self.run_finished:
            return
        self.run_finished = True
        self.log.event('RUN_DURATION_ELAPSED', configured_s=self.settings.runtime['run_duration_s'])
        self.stop_requested = True

    def _cancel_owned_goal(self):
        """Cancel only this agent's Nav2 goal while its ROS context is alive."""
        if self.nav_client is None:
            return True
        deadline = time.monotonic() + 3.0
        while self.nav_pending and rclpy.ok() and time.monotonic() < deadline:
            rclpy.spin_once(self, timeout_sec=0.1)
        if self.nav_pending:
            self.log.event('NAV2_CANCEL_UNCONFIRMED', reason='goal_send_pending')
            return False
        if self.nav_goal is None:
            return True
        try:
            future = self.nav_goal.cancel_goal_async()
            rclpy.spin_until_future_complete(self, future, timeout_sec=3.0)
            response = future.result() if future.done() else None
            confirmed = bool(response and response.goals_canceling)
            self.log.event('NAV2_CANCEL_ON_STOP', confirmed=confirmed)
            return confirmed
        except Exception as exc:
            self.log.event('NAV2_CANCEL_UNCONFIRMED', reason=type(exc).__name__)
            return False

    def close(self):
        self.stop_event.set()
        self.delivery_wake.set()
        if self.status_followup_timer:
            self.status_followup_timer.cancel()
        if rclpy.ok():
            self._cancel_owned_goal()
        elif self.nav_goal is not None or self.nav_pending:
            self.log.event('NAV2_CANCEL_UNCONFIRMED', reason='ros_context_stopped')
        if self.job_thread:
            self.job_thread.join(timeout=3)
        if self.delivery_thread:
            self.delivery_thread.join(timeout=3)
        if self.relay_thread:
            self.relay_thread.join(timeout=3)
        if self.radio:
            self.radio.stop()
        if self.live:
            self.live.stop()
        if self.transport:
            self.transport.stop()
        self.log.event('AGENT_STOPPED')
        self.log.close()


def main():
    rclpy.init()
    node = None
    previous_handlers = {}
    try:
        node = Agent()
        def request_stop(_signum, _frame):
            node.stop_requested = True
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, request_stop)
        while rclpy.ok() and not node.stop_requested:
            rclpy.spin_once(node, timeout_sec=0.2)
    finally:
        if node:
            node.close()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
