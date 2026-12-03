"""F2.3 safety gates without touching a physical radio."""
import threading
import time
import unittest
from unittest.mock import Mock
from pathlib import Path
import sys
import hashlib
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dpgr_tb4.radio import RadioOwner
from dpgr_tb4.transactions import EarlyIdleMoveGuard
from dpgr_tb4.transport import ImageTransport, GroupSnapshot, Membership
from dpgr_tb4.agent import Agent
from dpgr_tb4.protocol import MessageFactory, ReplayGuard


class MoveSafetyTest(unittest.TestCase):
    def test_late_sd_accept_is_rejected_before_agent_callback(self):
        message = MessageFactory('run', 'R1').create(
            'R2', 'MOVE_ACCEPT', 'target', 1,
            {'client': 'R5', 'job_id': 'j1', 'old_epoch': 1},
            transaction_id='tx1', lease_ms=1000)
        self.assertEqual(ReplayGuard('run', 'R2').accept(
            message, now_utc_ms=message.lease_until_utc_ms + 1),
            'expired_or_future')

    def test_image_waits_for_target_app_verify(self):
        class TwoTickStop:
            calls = 0

            def wait(self, _seconds):
                self.calls += 1
                return self.calls > 1

            def is_set(self):
                return False

        fake = SimpleNamespace(stop_event=TwoTickStop(),
                               pending_lock=threading.RLock(),
                               pending_jobs={'j1': SimpleNamespace(
                                   job_id='j1', deadline_utc_ns=time.time_ns() + 30_000_000_000)},
                               move_client={'job_id': 'j1', 'phase': 'DETACHING',
                                            'target': 'R1'},
                               job_decisions={}, log=Mock(), transport=Mock())
        Agent._delivery_loop(fake)
        fake.transport.send_image.assert_not_called()
        self.assertEqual(fake.job_decisions['j1'][1], 'await_target_app_verify')

    def test_only_current_target_status_verifies_application(self):
        membership = Membership()
        membership.set(GroupSnapshot('CLIENT', 'new', 1, 'R1', '10.77.1.1',
                                     {'R1': '10.77.1.1', 'R5': '10.77.1.6'}))
        fake = SimpleNamespace(settings=SimpleNamespace(runtime={'features': {'move': True}}),
                               membership=membership,
                               move_client={'tx': 't1', 'target': 'R1',
                                            'phase': 'DETACHING'}, log=Mock())
        Agent._client_status_reply(fake, {'ok': True, 'group_id': 'old'})
        self.assertEqual(fake.move_client['phase'], 'DETACHING')
        Agent._client_status_reply(fake, {'ok': True, 'group_id': 'new'})
        self.assertEqual(fake.move_client['phase'], 'VERIFIED')

    def test_real_session_ledger_must_drain_before_freeze(self):
        transport = ImageTransport.__new__(ImageTransport)
        transport._traffic_lock = threading.RLock()
        transport._active_images = {}
        transport._unacked_bytes = {}
        transport._frozen = set()
        with transport._traffic_lock:
            transport._track_image({'R5', 'R2'}, 13_312, 1, 'job123')
        self.assertEqual(transport.bytes_unacked_for('R5'), 13_312)
        self.assertEqual(transport.active_transfer_ids_for('R5'), ['job123'])
        self.assertFalse(transport.freeze('R5'))
        with transport._traffic_lock:
            transport._track_image({'R5', 'R2'}, -13_312, -1, 'job123')
        self.assertEqual(transport.bytes_unacked_for('R5'), 0)
        self.assertEqual(transport.active_transfer_ids_for('R5'), [])
        self.assertTrue(transport.freeze('R5'))

    def test_frozen_member_rejects_new_go_image(self):
        transport = ImageTransport.__new__(ImageTransport)
        transport._traffic_lock = threading.RLock()
        transport._active_images = {}
        transport._unacked_bytes = {}
        transport._frozen = {'R5'}
        transport.membership = Membership()
        transport.membership.set(GroupSnapshot('GO', 'group-a', 1, 'R2',
                                               '10.77.1.1',
                                               {'R2': '10.77.1.1', 'R5': '10.77.1.6'}))
        transport.robot_id = 'R2'
        transport.run_id = 'run'
        transport.telemetry = Mock()
        transport._send = Mock()
        data = b'jpeg'
        job = SimpleNamespace(source='R2', destination='R5', job_id='j1',
                              size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        with self.assertRaisesRegex(ValueError, 'frozen'):
            transport.send_image(job, data)
        transport._send.assert_not_called()

    def guard(self):
        now = int(time.time() * 1000)
        guard = EarlyIdleMoveGuard('tx1', 'R5', 'R2', 'R1', 1, 1, now + 90_000)
        self.assertEqual(guard.accept(transaction_id='tx1', target_go='R1',
                                      target_epoch=1, lease_until_utc_ms=now + 90_000,
                                      now_utc_ms=now, join_budget_ms=35_000), 'ACCEPTED')
        return guard, now

    def test_active_transfer_and_stale_epoch_hold(self):
        guard, now = self.guard()
        self.assertEqual(guard.permit(now_utc_ms=now, queue_report_utc_ms=now,
                                      inbound_active=True, outbound_active=False,
                                      bytes_unacked=0), 'HOLD_ACTIVE_TRANSFER')
        self.assertEqual(guard.permit(now_utc_ms=now, queue_report_utc_ms=now,
                                      inbound_active=False, outbound_active=False,
                                      bytes_unacked=13_312), 'HOLD_ACTIVE_TRANSFER')
        self.assertEqual(guard.permit(now_utc_ms=now, queue_report_utc_ms=now,
                                      inbound_active=False, outbound_active=False,
                                      bytes_unacked=0, guard_ms=250,
                                      join_budget_ms=35_000), 'ACCEPTED')
        self.assertEqual(guard.detach(now_utc_ms=now + 500, inbound_active=False,
                                      outbound_active=False, bytes_unacked=0,
                                      target_epoch=1, old_epoch=2), 'HOLD_RECHECK_FAILED')

    def test_radio_rejects_detach_without_validated_permit(self):
        radio = RadioOwner.__new__(RadioOwner)
        radio.robot_id = 'R5'
        radio.initial_go_id = 'R2'
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.command_lock = threading.RLock()
        radio.parent_command = Mock()
        radio.command = Mock()
        radio.log = Mock()
        radio.cfg = {'frequency_mhz': 5200, 'discovery_mode': 'channel_hint'}
        with self.assertRaisesRegex(RuntimeError, 'permit'):
            radio.begin_move('R1')
        radio.parent_command.request.assert_not_called()
        guard, now = self.guard()
        with self.assertRaisesRegex(RuntimeError, 'permit'):
            radio.begin_move('R1', guard=guard)
        self.assertEqual(guard.permit(now_utc_ms=now, queue_report_utc_ms=now,
                                      inbound_active=False, outbound_active=False,
                                      bytes_unacked=0, guard_ms=250,
                                      join_budget_ms=35_000), 'ACCEPTED')
        self.assertEqual(guard.detach(now_utc_ms=now + 500, inbound_active=False,
                                      outbound_active=False, bytes_unacked=0,
                                      target_epoch=1, old_epoch=1), 'ACCEPTED')
        radio.begin_move('R1', guard=guard)
        radio.parent_command.request.assert_called_once_with(
            'P2P_GROUP_REMOVE p2p-wlan0-0')
        self.assertEqual(radio.initial_go_id, 'R1')


if __name__ == '__main__':
    unittest.main()
