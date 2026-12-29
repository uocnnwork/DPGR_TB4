"""Admission keeps first enrolment on PBC and bounds persistent reinvitation."""
import time
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dpgr_tb4.agent import Agent
from dpgr_tb4.protocol import MessageFactory
from dpgr_tb4.radio import RadioOwner, device_name
from dpgr_tb4.private_wfd import PrivateWfdSession, restore_guard_seconds


def test_restore_guard_includes_startup_gate_wait():
    runtime = {'run_duration_s': 120,
               'startup_gate': {'enabled': True, 'max_wait_s': 300}}
    assert restore_guard_seconds(runtime) == 480
    assert restore_guard_seconds({'run_duration_s': 120}) == 180
from dpgr_tb4.transport import GroupSnapshot, Membership


class FakeControl:
    def __init__(self, status='p2p_device_address=02:11:22:33:44:55'):
        self.commands = []
        self.status = status

    def request(self, command, timeout=3):
        self.commands.append(command)
        return self.status if command == 'STATUS' else 'OK'


class InvitationRejoinTest(unittest.TestCase):
    def test_live_supplicant_config_cannot_overwrite_saved_go_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch('dpgr_tb4.private_wfd.BASE', Path(folder)):
                settings = SimpleNamespace(
                    run_id='test-run', robot_id='R3',
                    robot={'initial_go_id': 'R1'},
                    runtime={'radio': {'cross_run_profile_enabled': True}})
                session = PrivateWfdSession(settings, Mock())
                self.assertNotEqual(session.wpa_config, session.saved_profile)
                session.saved_profile.parent.mkdir(parents=True)
                session.saved_profile.write_text('original profile')
                session.wpa_config.write_text('network={\nssid="new"\n}\n')
                session.started = True

                class FakeControl:
                    def __init__(self, *_):
                        pass

                    def request(self, command):
                        if command == 'LIST_NETWORKS':
                            return ('network id / ssid / bssid / flags\n'
                                    '0\told\tany\t[P2P-PERSISTENT]\n'
                                    '1\tnew\tany\t[CURRENT][P2P-PERSISTENT]\n')
                        raise AssertionError('SAVE_CONFIG must not run with two profiles')

                    def close(self):
                        pass

                with patch('dpgr_tb4.radio.WpaControl', FakeControl):
                    self.assertFalse(session.save_profile())
                self.assertEqual(session.saved_profile.read_text(), 'original profile')

    def make_radio(self):
        settings = SimpleNamespace(
            run_id='test', robot_id='R2',
            robot={'initial_role': 'CLIENT', 'initial_go_id': 'R1'},
            robots=({'robot_id': 'R1'}, {'robot_id': 'R2'}),
            runtime={'radio': {'invitation_rejoin_enabled': True,
                               'auto_form_initial_group': True,
                               'frequency_mhz': 5200,
                               'discovery_mode': 'channel_hint'},
                     'features': {'move': True}})
        radio = RadioOwner(settings, Mock(), Mock())
        radio.command = FakeControl()
        return radio

    def test_client_listens_only_for_known_persistent_target(self):
        radio = self.make_radio()
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.initial_go_id = 'R1'
        radio.move_target = 'R1'
        radio.peers['R1'] = '02:aa:bb:cc:dd:ee'
        radio.persistent_go_ids.add('R1')
        radio._handle('P2P-GROUP-REMOVED p2p-wlan0-0 client reason=REQUESTED')
        self.assertEqual(radio.command.commands, [
            'P2P_CONNECT 02:aa:bb:cc:dd:ee pbc auth join', 'P2P_LISTEN'])
        self.assertGreater(radio.invitation_wait_until, time.monotonic())

    def test_new_target_uses_pbc_discovery(self):
        radio = self.make_radio()
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.initial_go_id = 'R3'
        radio.move_target = 'R3'
        radio._handle('P2P-GROUP-REMOVED p2p-wlan0-0 client reason=REQUESTED')
        self.assertEqual(radio.command.commands,
                         ['P2P_FIND freq=5200 delay=500'])
        self.assertEqual(radio.invitation_wait_until, 0)

    def test_cross_run_strict_rejoin_does_not_issue_pbc(self):
        radio = self.make_radio()
        radio.cfg.update(cross_run_profile_enabled=True, cross_run_no_pbc=True)
        radio.cross_run_profile_id = '3'
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.initial_go_id = radio.move_target = 'R1'
        radio.peers['R1'] = '02:aa:bb:cc:dd:ee'
        radio.persistent_go_ids.add('R1')
        radio._handle('P2P-GROUP-REMOVED p2p-wlan0-0 client reason=REQUESTED')
        self.assertEqual(radio.command.commands, [
            'P2P_INVITE persistent=3 peer=02:aa:bb:cc:dd:ee freq=5200',
            'P2P_LISTEN'])

    def test_same_go_calibration_uses_main_radio_and_preserves_target(self):
        radio = self.make_radio()
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.rejoin_current_go_for_trial()
        self.assertEqual(radio.move_target, 'R1')
        self.assertEqual(radio.command.commands,
                         ['P2P_GROUP_REMOVE p2p-wlan0-0'])

    def test_virtual_range_removes_real_group_then_scans_another_go(self):
        radio = self.make_radio()
        radio.cfg['virtual_coverage'] = {'range_m': 6, 'rejoin_m': 5.5,
                                         'position_max_age_s': 5,
                                         'exit_samples': 1}
        radio.settings.robots = ({'robot_id': 'R1'}, {'robot_id': 'R2'},
                                 {'robot_id': 'R3'})
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.leave_out_of_range('R1')
        self.assertEqual(radio.command.commands,
                         ['P2P_GROUP_REMOVE p2p-wlan0-0'])
        radio._handle('P2P-GROUP-REMOVED p2p-wlan0-0 client reason=REQUESTED')
        self.assertEqual(radio.role, 'DISCONNECTED')
        self.assertIn('P2P_FIND freq=5200 delay=500', radio.command.commands)
        for rid, mac in [('R1', '02:aa:bb:cc:dd:01'),
                         ('R3', '02:aa:bb:cc:dd:03')]:
            radio._handle(f"P2P-DEVICE-FOUND {mac} p2p_dev_addr={mac} "
                          f"name='{device_name('test', rid)}' group_capab=0x01")
        self.assertEqual(radio.initial_go_id, 'R3')
        self.assertIn('P2P_CONNECT 02:aa:bb:cc:dd:03 pbc persistent '
                      'join freq=5200', radio.command.commands)
        self.assertFalse(any('02:aa:bb:cc:dd:01 pbc' in command
                             for command in radio.command.commands))

    def test_go_rearms_pbc_after_departure_without_move_feature(self):
        radio = self.make_radio()
        radio.role = 'GO'
        radio.private = Mock()
        radio._handle('AP-STA-DISCONNECTED 02:aa:bb:cc:dd:ee')
        self.assertIsNotNone(radio.wps_rearm_due)

    def test_only_observed_station_departure_wakes_agent(self):
        radio = self.make_radio()
        radio.role = 'GO'
        radio.on_station_left = Mock()
        mac = '02:aa:bb:cc:dd:ee'
        radio._handle('AP-STA-DISCONNECTED ' + mac)
        radio.on_station_left.assert_not_called()
        radio.associated_macs.add(mac)
        radio._handle('AP-STA-DISCONNECTED ' + mac)
        radio.on_station_left.assert_called_once_with(mac)

    def test_target_invites_only_with_profile_and_valid_address(self):
        radio = self.make_radio()
        radio.role = 'GO'
        radio.group_interface = 'p2p-wlan0-0'
        lease = int(time.time() * 1000) + 30_000
        radio.schedule_invitation('R3', '02:aa:bb:cc:dd:ee', True, lease)
        self.assertFalse(radio.pending_invitations)
        radio.group_is_persistent = True
        radio.schedule_invitation('R3', 'invalid', True, lease)
        self.assertFalse(radio.pending_invitations)
        radio.schedule_invitation('R3', '02:aa:bb:cc:dd:ee', True, lease)
        self.assertEqual(radio.pending_invitations['R3']['mac'],
                         '02:aa:bb:cc:dd:ee')
        self.assertLessEqual(radio.pending_invitations['R3']['due'],
                             time.monotonic())
        self.assertGreater(radio.pending_invitations['R3']['local_deadline'],
                           time.monotonic())
        first_window = radio.pending_invitations['R3']
        radio.schedule_invitation('R3', '02:aa:bb:cc:dd:ee', True, lease)
        self.assertIs(radio.pending_invitations['R3'], first_window)
        radio.admission_verified('R3')
        self.assertFalse(radio.pending_invitations)

    def test_device_address_is_read_from_p2p_status(self):
        radio = self.make_radio()
        self.assertEqual(radio.local_p2p_address(), '02:11:22:33:44:55')
        self.assertEqual(radio.command.commands, ['STATUS'])

    def test_persistent_network_lookup_requires_cross_run_opt_in(self):
        radio = self.make_radio()
        radio.command = FakeControl()
        self.assertIsNone(radio._saved_persistent_id())
        radio.cfg['cross_run_profile_enabled'] = True
        radio.command.request = lambda command, timeout=3: (
            'network id / ssid / bssid / flags\n'
            '3\tDIRECT-test\tany\t[P2P-PERSISTENT]\n'
            if command == 'LIST_NETWORKS' else 'OK')
        self.assertEqual(radio._saved_persistent_id(), '3')

    def test_move_selects_current_profile_without_losing_original(self):
        radio = self.make_radio()
        radio.cfg['cross_run_profile_enabled'] = True
        radio.initial_profile_id = '3'
        radio.command.request = lambda command, timeout=3: (
            'network id / ssid / bssid / flags\n'
            '3\tDIRECT-old\tany\t[P2P-PERSISTENT]\n'
            '4\tDIRECT-new\tany\t[CURRENT][P2P-PERSISTENT]\n'
            if command == 'LIST_NETWORKS' else 'OK')
        self.assertEqual(radio._saved_persistent_id(), '4')
        radio.command.request = lambda command, timeout=3: (
            'network id / ssid / bssid / flags\n'
            '3\tDIRECT-old\tany\t[P2P-PERSISTENT]\n'
            '4\tDIRECT-new\tany\t[P2P-PERSISTENT]\n'
            if command == 'LIST_NETWORKS' else 'OK')
        self.assertEqual(radio._saved_persistent_id(), '3')

    def test_ambiguous_move_profiles_do_not_reject_group_event(self):
        radio = self.make_radio()
        radio.cfg['cross_run_profile_enabled'] = True
        radio.command.request = lambda command, timeout=3: (
            'network id / ssid / bssid / flags\n'
            '3\tDIRECT-old\tany\t[P2P-PERSISTENT]\n'
            '4\tDIRECT-new\tany\t[P2P-PERSISTENT]\n'
            if command == 'LIST_NETWORKS' else 'OK')
        self.assertIsNone(radio._saved_persistent_id())

    def test_invitation_waits_for_fresh_peer_discovery(self):
        radio = self.make_radio()
        radio.role = 'GO'
        radio.group_interface = 'p2p-wlan0-0'
        radio.group_is_persistent = True
        lease = int(time.time() * 1000) + 60_000
        radio.schedule_invitation('R1', '02:aa:bb:cc:dd:ee', True, lease)
        pending = radio.pending_invitations['R1']
        self.assertFalse(pending['peer_seen'])
        pending['scan_started'] = True
        radio._handle("P2P-DEVICE-FOUND 02:aa:bb:cc:dd:ee "
                      "p2p_dev_addr=02:aa:bb:cc:dd:ee name='R1' "
                      "group_capab=0x00")
        self.assertTrue(pending['peer_seen'])

    def test_cross_run_first_join_attempts_invite_before_pbc(self):
        radio = self.make_radio()
        radio.cfg['cross_run_profile_enabled'] = True
        radio.cross_run_profile_id = '3'
        radio._handle("P2P-DEVICE-FOUND 02:aa:bb:cc:dd:ee p2p_dev_addr=02:aa:bb:cc:dd:ee name='DPGR-" +
                      __import__('hashlib').sha256(b'test:R1').hexdigest()[:16] + "' group_capab=0x01")
        self.assertEqual(radio.command.commands, [
            'P2P_INVITE persistent=3 peer=02:aa:bb:cc:dd:ee freq=5200'])
        self.assertTrue(radio.cross_run_invite_attempted)

    def test_initial_join_uses_pbc_only_after_two_unverified_invitations(self):
        radio = self.make_radio()
        radio.cfg['initial_join_invitation_required'] = True
        radio.cross_run_profile_id = '3'
        radio.cross_run_invite_attempted = True
        radio.initial_invite_attempts = 2
        radio._handle("P2P-DEVICE-FOUND 02:aa:bb:cc:dd:ee p2p_dev_addr=02:aa:bb:cc:dd:ee name='DPGR-" +
                      __import__('hashlib').sha256(b'test:R1').hexdigest()[:16] + "' group_capab=0x01")
        self.assertEqual(radio.command.commands, [
            'P2P_CONNECT 02:aa:bb:cc:dd:ee pbc persistent join freq=5200'])

    def test_invitation_requires_source_departure_notice_and_live_reservation(self):
        member = Membership()
        member.set(GroupSnapshot('GO', 'group-b', 2, 'B', '10.77.1.1',
                                 {'B': '10.77.1.1'}))
        radio = Mock()
        fake = SimpleNamespace(membership=member, radio=radio,
                               move_lock=__import__('threading').RLock(),
                               reservations={'tx': {
                                   'source_go': 'A', 'client': 'R',
                                   'group_id': 'group-b', 'epoch': 2,
                                   'lease': int(time.time() * 1000) + 30_000,
                                   'client_p2p_mac': '02:aa:bb:cc:dd:ee',
                                   'invitation_eligible': True}},
                               factory=MessageFactory('run', 'B'), log=Mock())
        ready = MessageFactory('run', 'A').create(
            'B', 'INVITE_READY', 'group-a', 1, {'client': 'R'},
            transaction_id='tx')
        self.assertEqual(Agent._invite_ready_rx(fake, ready).kind,
                         'INVITE_READY')
        radio.schedule_invitation.assert_called_once_with(
            'R', '02:aa:bb:cc:dd:ee', True,
            fake.reservations['tx']['lease'])
        radio.reset_mock()
        wrong = MessageFactory('run', 'C').create(
            'B', 'INVITE_READY', 'group-c', 1, {'client': 'R'},
            transaction_id='tx')
        self.assertIsNone(Agent._invite_ready_rx(fake, wrong))
        radio.schedule_invitation.assert_not_called()
        fake.reservations['tx']['app_verified'] = True
        self.assertEqual(Agent._invite_ready_rx(fake, ready).kind,
                         'INVITE_READY')
        radio.schedule_invitation.assert_not_called()


if __name__ == '__main__':
    unittest.main()
