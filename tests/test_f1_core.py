"""F1 software contract tests; no claim of TurtleBot hardware validation."""
import json
import subprocess
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dpgr_tb4.jobs import FrameStore, JobSpool
from dpgr_tb4.config import canonical_hash
from dpgr_tb4.protocol import Envelope, MessageFactory, ReplayGuard, RosterCache
from dpgr_tb4.radio import encode_sd, decode_sd, device_name
from dpgr_tb4.radio import RadioOwner
from dpgr_tb4.policy import decide_image_job, decide_client_job_at_go
from dpgr_tb4.transactions import EarlyIdleMoveGuard, MoveTransaction
from dpgr_tb4.telemetry import EventLog
from dpgr_tb4.transport import GroupSnapshot, ImageTransport, Membership, interface_has_address
from dpgr_tb4.ops import audit
from dpgr_tb4.telemetry import hash_file


class FakeLog:
    def __init__(self):
        self.events = []

    def event(self, name, **fields):
        self.events.append((name, fields))


class F1CoreTests(unittest.TestCase):
    def test_weak_client_link_requires_repeated_samples_before_removal(self):
        class Settings:
            run_id = 'range-test'
            robot_id = 'R1'
            runtime = {'radio': {'link_min_rssi_dbm': -69,
                                 'link_rssi_period_s': 2,
                                 'link_retry_cooldown_s': 45}}

        class Command:
            calls = []

            def request(self, command):
                self.calls.append(command)
                return 'OK'

        radio = RadioOwner(Settings(), FakeLog(), lambda _: None)
        radio.role = 'CLIENT'
        radio.group_interface = 'p2p-wlan0-0'
        radio.group_started_mono = 1
        radio.command = Command()
        samples = [-70, -70, -68, -70, -70]
        with patch('dpgr_tb4.radio.subprocess.run', side_effect=[
                subprocess.CompletedProcess([], 0, f'signal: {s} dBm\n', '')
                for s in samples]):
            for at in (10, 12, 14, 16):
                radio._check_client_link_rssi(at)
            self.assertEqual(radio.command.calls, [])
            radio._check_client_link_rssi(18)
        self.assertEqual(radio.command.calls,
                         ['P2P_GROUP_REMOVE p2p-wlan0-0'])
        self.assertEqual(radio.link_retry_after, 63)

    def test_interface_address_check_uses_live_kernel_interface(self):
        self.assertTrue(interface_has_address('lo', '127.0.0.1'))
        self.assertFalse(interface_has_address('lo', '10.77.1.1'))
        self.assertFalse(interface_has_address('missing-wfd', '10.77.1.1'))

    def test_sd_command_timeout_keeps_transaction_for_late_response(self):
        class Settings:
            run_id = 'run-1'
            robot_id = 'R1'
            runtime = {'radio': {'sd_max_payload_bytes': 768,
                                 'control_directory': '/unused',
                                 'p2p_device': 'p2p-dev-wlan0'}}
            robots = ()

        class TimedOutCommand:
            def __init__(self):
                self.calls = 0
                self.closed = False

            def request(self, _command):
                self.calls += 1
                raise TimeoutError('control reply timed out')

            def close(self):
                self.closed = True

        log = FakeLog()
        radio = RadioOwner(Settings(), log, lambda _message: None)
        radio.role = 'GO'
        radio.control_directory = '/unused'
        radio.peers['R5'] = '02:00:00:00:00:05'
        command = TimedOutCommand()
        radio.command = command
        message = MessageFactory('run-1', 'R1').create(
            'R5', 'GO_HELLO', 'group-A', 1, {'members': ['R1']})
        with patch('dpgr_tb4.radio.WpaControl', return_value=TimedOutCommand()):
            radio.send_sd('R5', message)
        self.assertTrue(command.closed)
        self.assertEqual(len(radio.pending), 1)
        self.assertIsNone(next(iter(radio.pending.values()))[0])
        radio.send_sd('R5', message)
        self.assertEqual(len(radio.pending), 1)
        self.assertIn('SD_DEFERRED', [name for name, _ in log.events])

    def test_move_request_preempts_only_periodic_hello(self):
        class Settings:
            run_id = 'run-1'
            robot_id = 'R1'
            runtime = {'radio': {'sd_max_payload_bytes': 768}}
            robots = ()

        class Command:
            def __init__(self):
                self.calls = []

            def request(self, command):
                self.calls.append(command)
                return 'a1' if command.startswith('P2P_SERV_DISC_REQ ') else 'OK'

        log = FakeLog()
        radio = RadioOwner(Settings(), log, lambda _: None)
        radio.role = 'GO'
        radio.peers['R2'] = '02:00:00:00:00:02'
        radio.command = Command()
        factory = MessageFactory('run-1', 'R1')
        hello = factory.create('R2', 'GO_HELLO', 'group-a', 1,
                               {'members': ['R1']})
        move = factory.create('R2', 'MOVE_REQUEST', 'group-a', 1,
                              {'client': 'R3', 'job_id': 'j1',
                               'destination': 'R2', 'old_epoch': 1,
                               'deadline_utc_ms': int(time.time() * 1000) + 120_000})
        self.assertTrue(radio.send_sd('R2', hello))
        self.assertTrue(radio.send_sd('R2', move))
        self.assertEqual([item[1].kind for item in radio.pending.values()],
                         ['MOVE_REQUEST'])
        self.assertTrue(any(command.startswith('P2P_SERV_DISC_CANCEL_REQ ')
                            for command in radio.command.calls))
        self.assertFalse(radio.send_sd('R2', hello))
        self.assertEqual([item[1].kind for item in radio.pending.values()],
                         ['MOVE_REQUEST'])

    def test_audit_requires_five_verified_logs_and_reports_damage(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'run-1'
            robots = tuple({'robot_id': f'R{i}'} for i in range(1, 6))
            for robot in robots:
                rid = robot['robot_id']
                log = EventLog(folder, 'run-1', rid,
                               {'run_id': 'run-1', 'robot_id': rid})
                log.event('AGENT_STARTED')
                log.close()
            hashes = {robot['robot_id']: {
                'verified': True,
                'sha256': {str(f.relative_to(root / robot['robot_id'])): hash_file(f)
                           for f in (root / robot['robot_id']).rglob('*') if f.is_file()}}
                for robot in robots}
            (root / 'collection-audit.json').write_text(json.dumps({
                'run_id': 'run-1', 'complete': True, 'robots': hashes}))
            settings = type('Settings', (), {'run_id': 'run-1', 'robots': robots})()
            self.assertTrue(audit(settings, folder)['complete'])
            with (root / 'R3' / 'events.jsonl').open('a') as f:
                f.write('bad-json\n')
            report = audit(settings, folder)
            self.assertFalse(report['complete'])
            self.assertIn('event_invalid_json', report['robots']['R3']['issues'])
            self.assertIn('collected_file_hash_mismatch', report['robots']['R3']['issues'])

    def test_policy_and_transaction_fail_closed(self):
        factory = MessageFactory('run-1', 'R5')
        now = int(time.time() * 1000)
        roster = RosterCache()
        msg = factory.create('R2', 'GO_HELLO', 'group-B', 1,
                             {'members': ['R3']}, lease_ms=20000)
        roster.ingest_sd(msg, 'wfd_sd_rx', now)
        current = GroupSnapshot('CLIENT', 'group-A', 1, 'R2',
                                '127.0.0.2', {'R1': '127.0.0.1'})
        self.assertEqual(decide_image_job('R3', current, roster, set(), now).action,
                         'HOLD')
        self.assertEqual(decide_image_job('R3', current, roster, {'R5'}, now).action,
                         'MOVE_CANDIDATE')
        go = GroupSnapshot('GO', 'group-A', 1, 'R1', '127.0.0.1',
                           {'R1': '127.0.0.1', 'R4': '127.0.0.4'})
        self.assertEqual(decide_client_job_at_go('R4', 'R3', go, roster,
                                                  {'R2'}, now).action,
                         'HOLD')
        self.assertEqual(decide_client_job_at_go('R4', 'R3', go, roster,
                                                  {'R5'}, now).action,
                         'MOVE_CANDIDATE')
        tx = MoveTransaction('t1', 'R4', 'R2', 'R1', 1, 2, now + 50000)
        arguments = dict(transaction_id='t1', source_go='R1', old_epoch=1,
                         target_epoch=2, lease_until_utc_ms=now + 50000,
                         now_utc_ms=now)
        self.assertEqual(tx.apply('DETACH', **arguments), 'REJECT_OUT_OF_ORDER')
        self.assertEqual(tx.apply('ADMIT', **arguments), 'ACCEPTED')
        self.assertEqual(tx.apply('SLOT_ACK', slot_utc_ms=now + 10000,
                                  **arguments), 'ACCEPTED')
        self.assertEqual(tx.apply('PRECHECK_OK', **arguments), 'ACCEPTED')
        self.assertEqual(tx.apply('PERMIT', **arguments), 'ACCEPTED')
        self.assertEqual(tx.apply('DETACH', **arguments), 'REJECT_EARLY_DETACH')
        arguments['now_utc_ms'] = now + 10000
        self.assertEqual(tx.apply('DETACH', **arguments), 'ACCEPTED')
        self.assertEqual(tx.fail('join_timeout')['state'], 'RECOVERY_REQUIRED')

    def test_early_idle_guard_rechecks_incoming_transfer_before_detach(self):
        now = 1_000_000
        tx = EarlyIdleMoveGuard('t1', 'R4', 'R2', 'R1', 1, 2,
                                now + 120_000)
        self.assertEqual(tx.accept(transaction_id='t1', target_go='R1',
                                   target_epoch=2, lease_until_utc_ms=now + 120_000,
                                   now_utc_ms=now, join_budget_ms=90_000), 'ACCEPTED')
        self.assertEqual(tx.permit(now_utc_ms=now, queue_report_utc_ms=now,
                                   inbound_active=False, outbound_active=False,
                                   bytes_unacked=0, join_budget_ms=90_000), 'ACCEPTED')
        self.assertEqual(tx.detach(now_utc_ms=now + 5000,
                                   inbound_active=True, outbound_active=False,
                                   bytes_unacked=0, target_epoch=2, old_epoch=1),
                         'HOLD_RECHECK_FAILED')
        self.assertFalse(tx.detached)
        self.assertEqual(tx.state, 'HOLD_OLD_GROUP')

    def test_early_idle_guard_requires_fresh_report_and_image_ack(self):
        now = 1_000_000
        tx = EarlyIdleMoveGuard('t2', 'R4', 'R2', 'R1', 1, 2,
                                now + 120_000)
        self.assertEqual(tx.accept(transaction_id='t2', target_go='R1',
                                   target_epoch=2, lease_until_utc_ms=now + 120_000,
                                   now_utc_ms=now, join_budget_ms=90_000), 'ACCEPTED')
        self.assertEqual(tx.permit(now_utc_ms=now, queue_report_utc_ms=now - 4000,
                                   inbound_active=False, outbound_active=False,
                                   bytes_unacked=0, join_budget_ms=90_000),
                         'HOLD_STALE_QUEUE')
        self.assertEqual(tx.permit(now_utc_ms=now, queue_report_utc_ms=now,
                                   inbound_active=False, outbound_active=False,
                                   bytes_unacked=0, join_budget_ms=90_000), 'ACCEPTED')
        self.assertEqual(tx.detach(now_utc_ms=now + 5000, inbound_active=False,
                                   outbound_active=False, bytes_unacked=0,
                                   target_epoch=2, old_epoch=1), 'ACCEPTED')
        self.assertEqual(tx.verify(target_go='R1', target_epoch=2,
                                   association_verified=True, app_verified=True,
                                   image_ack=False, hash_match=True),
                         'REJECT_UNVERIFIED')
        self.assertEqual(tx.verify(target_go='R1', target_epoch=2,
                                   association_verified=True, app_verified=True,
                                   image_ack=True, hash_match=True), 'ACCEPTED')

    def test_radio_group_event_does_not_log_passphrase(self):
        class Settings:
            run_id = 'run-1'
            robot_id = 'R1'
            runtime = {'radio': {'sd_max_payload_bytes': 768,
                                 'control_directory': '/nonexistent'}}
            robots = ()
        events = []
        radio = RadioOwner(Settings(), FakeLog(), lambda _message: None,
                           lambda *args: events.append(args))
        radio._handle('P2P-GROUP-STARTED p2p-wlan0-0 GO ssid="DIRECT-x" '
                      'passphrase="private-secret" go_dev_addr=02:00:00:00:00:01')
        self.assertEqual(events[0][0], 'GO')
        self.assertNotIn('private-secret', repr(radio.log.events))

    def test_go_group_monitor_tracks_station_events(self):
        class Settings:
            run_id = 'run-1'
            robot_id = 'R1'
            runtime = {'radio': {'sd_max_payload_bytes': 768,
                                 'control_directory': '/fake'}}
            robots = ()
        class Control:
            def __init__(self, *_args, **_kwargs):
                self.closed = False
            def close(self):
                self.closed = True
        radio = RadioOwner(Settings(), FakeLog(), lambda _message: None)
        with patch('dpgr_tb4.radio.WpaControl', Control):
            radio._handle('P2P-GROUP-STARTED p2p-wlan0-0 GO ssid="DIRECT-x" '
                          'go_dev_addr=02:00:00:00:00:01')
            self.assertIsNotNone(radio.group_events)
            radio._handle('AP-STA-CONNECTED 02:00:00:00:00:03')
            self.assertIn('02:00:00:00:00:03', radio.associated_macs)
            radio.private = object()
            radio._handle('AP-STA-CONNECTED 02:00:00:00:00:04')
            self.assertIsNotNone(radio.wps_rearm_due)
            first_due = radio.wps_rearm_due
            radio._handle('AP-STA-CONNECTED 02:00:00:00:00:04')
            self.assertEqual(radio.wps_rearm_due, first_due)
            radio.private = None
            radio._handle('P2P-GROUP-REMOVED p2p-wlan0-0 GO reason=REQUESTED')
            self.assertIsNone(radio.group_events)
            self.assertFalse(radio.associated_macs)
            self.assertIsNone(radio.wps_rearm_due)

    def test_go_identity_is_rechecked_after_peer_cache_loss(self):
        class Settings:
            run_id = 'run-1'
            robot_id = 'R1'
            runtime = {'radio': {'sd_max_payload_bytes': 768}}
            robots = ({'robot_id': 'R1'}, {'robot_id': 'R2'})
        radio = RadioOwner(Settings(), FakeLog(), lambda _message: None)
        mac = '02:00:00:00:00:02'
        radio.command = type('Control', (), {'request': lambda _self, command:
            'device_name=' + device_name('run-1', 'R2') if command ==
            'P2P_PEER ' + mac else 'FAIL'})()
        self.assertEqual(radio.resolve_go_id(mac), 'R2')
        radio.command = type('Control', (), {'request': lambda _self, command:
            'device_name=unknown'})()
        self.assertIsNone(radio.resolve_go_id(mac))
        radio.command = type('Control', (), {'request': lambda _self, command:
            (_ for _ in ()).throw(RuntimeError('FAIL'))})()
        self.assertIsNone(radio.resolve_go_id(mac))

    def test_wire_replay_epoch_and_roster_carrier(self):
        factory = MessageFactory('run-1', 'R1')
        now = int(time.time() * 1000)
        msg = factory.create('R2', 'GO_HELLO', 'group-A', 2,
                             {'members': ['R1', 'R3']}, lease_ms=20000)
        parsed = Envelope.decode(msg.encode())
        invalid = json.loads(msg.encode())
        invalid['lease_until_utc_ms'] = 'tomorrow'
        with self.assertRaises(ValueError):
            Envelope.decode(json.dumps(invalid).encode())
        guard = ReplayGuard('run-1', 'R2')
        self.assertEqual(guard.accept(parsed, now), 'accepted')
        self.assertEqual(guard.accept(parsed, now), 'duplicate')
        self.assertEqual(ReplayGuard('other-run', 'R2').accept(parsed, now),
                         'wrong_run_or_destination')
        self.assertEqual(ReplayGuard('run-1', 'R3').accept(parsed, now),
                         'wrong_run_or_destination')
        expired = MessageFactory('run-1', 'R1').create(
            'R2', 'GO_HELLO', 'group-A', 2, {'members': ['R1']}, lease_ms=1)
        self.assertEqual(ReplayGuard('run-1', 'R2').accept(expired, now + 10_000),
                         'expired_or_future')
        old = factory.create('R2', 'ROSTER', 'group-A', 1,
                             {'members': ['R1']})
        self.assertEqual(guard.accept(old, now), 'stale_epoch')
        cache = RosterCache()
        self.assertFalse(cache.ingest_sd(parsed, 'scheduled_request', now))
        self.assertTrue(cache.ingest_sd(parsed, 'wfd_sd_rx', now))
        self.assertEqual(cache.owner('R3', now)[0], 'R1')
        self.assertIsNone(cache.owner('R3', parsed.lease_until_utc_ms + 1))
        wire = encode_sd(parsed, 7)
        self.assertEqual(decode_sd(wire)[0][1], parsed)
        self.assertEqual(decode_sd(encode_sd(parsed, 7, response=True), response=True)[0][1], parsed)
        compact = encode_sd(parsed, 8, compact=True)
        self.assertLess(len(compact), len(wire))
        self.assertEqual(decode_sd(compact)[0], (8, parsed))
        self.assertEqual(decode_sd(encode_sd(parsed, 8, response=True, compact=True),
                                   response=True)[0], (8, parsed))

    def test_frame_is_after_trigger_and_spool_is_immutable(self):
        frames = FrameStore()
        trigger = time.time_ns()
        frames.update(b'\xff\xd8old\xff\xd9', trigger - 1)
        with self.assertRaises(TimeoutError):
            frames.wait_new(trigger, .01)
        frames.update(b'\xff\xd8new\xff\xd9', trigger + 1)
        data, capture = frames.wait_new(trigger, .01)
        with tempfile.TemporaryDirectory() as folder:
            spool = JobSpool(folder, 'run-1', 'R1', 1000)
            job = spool.create('R1', 'R2', data, capture, 60)
            frames.update(b'\xff\xd8later\xff\xd9', trigger + 2)
            self.assertEqual(spool.read_bytes(job), data)
            Path(job.image_path).write_bytes(b'changed')
            with self.assertRaises(IOError):
                spool.read_bytes(job)

    def test_log_manifest_sequence_and_failure_gate(self):
        with tempfile.TemporaryDirectory() as folder:
            log = EventLog(folder, 'run-1', 'R1',
                           {'run_id': 'run-1', 'robot_id': 'R1'}, rotate_bytes=200)
            a = log.event('FIRST')
            b = log.metric('HEARTBEAT', disk_free_bytes=123)
            self.assertLess(a['seq'], b['seq'])
            self.assertTrue((log.folder / 'manifest.json').is_file())
            log.close()
            with self.assertRaises(FileExistsError):
                EventLog(folder, 'run-1', 'R1', {'run_id': 'run-1', 'robot_id': 'R1'})

    def test_log_write_failure_closes_job_admission(self):
        class BrokenStream:
            def write(self, _):
                raise OSError('simulated disk failure')

        with tempfile.TemporaryDirectory() as folder:
            log = EventLog(folder, 'run-1', 'R1',
                           {'run_id': 'run-1', 'robot_id': 'R1'})
            original = log.streams['events']
            log.streams['events'] = BrokenStream()
            with self.assertRaises(OSError):
                log.event('JOB_RELEASED', job_id='test')
            self.assertTrue(log.failed)
            self.assertEqual(log.failure_reason, 'write_OSError')
            with self.assertRaises(OSError):
                log.event('JOB_DEMAND_TRIGGER')
            log.streams['events'] = original
            log.close()

    def test_log_periodic_sync_and_rotation(self):
        with tempfile.TemporaryDirectory() as folder:
            log = EventLog(folder, 'run-1', 'R1',
                           {'run_id': 'run-1', 'robot_id': 'R1'},
                           rotate_bytes=200, sync_interval_s=0)
            log.event('FIRST', payload='a' * 250)
            log.event('SECOND')
            log.close()
            names = {p.name for p in (Path(folder) / 'run-1' / 'R1').iterdir()}
            self.assertIn('events.0001.jsonl', names)
            self.assertIn('SECOND', (Path(folder) / 'run-1' / 'R1' /
                                     'events.0001.jsonl').read_text())

    def test_client_to_client_relay_and_inter_group_rejection(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = {rid: FakeLog() for rid in ('R1', 'R2', 'R3')}
            members = {}
            addresses = {'R1': '127.0.0.1', 'R2': '127.0.0.2', 'R3': '127.0.0.3'}
            port = 42389
            with patch('dpgr_tb4.transport.interface_has_address', return_value=True):
                for rid in addresses:
                    members[rid] = Membership()
                    role = 'GO' if rid == 'R1' else 'CLIENT'
                    members[rid].set(GroupSnapshot(role, 'g1', 1, 'R1',
                                                   addresses['R1'], dict(addresses)))
                services = {rid: ImageTransport(rid, 'run-1', 'lo', addresses[rid],
                                                port, Path(folder) / rid, members[rid],
                                                logs[rid], timeout_s=2)
                            for rid in addresses}
            try:
                with patch('dpgr_tb4.transport.interface_has_address', return_value=True):
                    for service in services.values():
                        service.start()
                    status_jobs = [{'job_id': 'j1', 'destination': 'R3', 'bytes': 11,
                                    'deadline_utc_ns': time.time_ns() + 10_000_000_000}]
                    bad_status = services['R2'].send_status('digest-1', status_jobs)
                    self.assertFalse(bad_status['ok'])
                    self.assertFalse(any(name == 'STATUS_RX' for name, _ in logs['R1'].events))
                    status = services['R2'].send_status(canonical_hash(status_jobs),
                                                        status_jobs)
                    self.assertTrue(status['ok'])
                    self.assertTrue(any(name == 'STATUS_RX' for name, _ in logs['R1'].events))
                    spool = JobSpool(folder, 'run-1', 'sender', 1000)
                    job = spool.create('R2', 'R3', b'\xff\xd8hello\xff\xd9',
                                       time.time_ns(), 60)
                    reply = services['R2'].send_image(job, spool.read_bytes(job))
                    self.assertEqual(reply['receiver'], 'R3')
                    self.assertTrue(any(name == 'IMAGE_RELAY' for name, _ in logs['R1'].events))
                    self.assertTrue(services['R1'].freeze('R3'))
                    with self.assertRaisesRegex(ValueError, 'deferred'):
                        services['R2'].send_image(job, spool.read_bytes(job))
                    self.assertTrue(any(name == 'IMAGE_DEFERRED' for name, _ in logs['R1'].events))
                    services['R1'].unfreeze('R3')
                    duplicate = services['R2'].send_image(job, spool.read_bytes(job))
                    self.assertEqual(duplicate['sha256'], reply['sha256'])
                    self.assertEqual(len(list((Path(folder) / 'R3').glob('*.jpg'))), 1)
                    binary_job = spool.create('R2', 'R3', b'network-test-data',
                                              time.time_ns(), 60,
                                              payload_kind='binary')
                    binary_reply = services['R2'].send_image(
                        binary_job, spool.read_bytes(binary_job))
                    self.assertEqual(binary_reply['receiver'], 'R3')
                    self.assertEqual((Path(folder) / 'R3' /
                                      (binary_job.job_id + '.bin')).read_bytes(),
                                     b'network-test-data')
                    services['R3'].test_drop_first_app_ack = True
                    retry_job = spool.create('R2', 'R3', b'\xff\xd8retry\xff\xd9',
                                             time.time_ns(), 60)
                    with self.assertRaises(ValueError):
                        services['R2'].send_image(retry_job, spool.read_bytes(retry_job))
                    self.assertTrue((Path(folder) / 'R3' / (retry_job.job_id + '.jpg')).exists())
                    retried = services['R2'].send_image(retry_job, spool.read_bytes(retry_job))
                    self.assertEqual(retried['receiver'], 'R3')
                    self.assertEqual(len(list((Path(folder) / 'R3').glob('*.jpg'))), 2)
                    bad = {'type': 'IMAGE', 'run_id': 'run-1', 'source': 'R2',
                           'destination': 'R3', 'group_id': 'g1',
                           'job_id': 'corrupt1', 'size_bytes': 4,
                           'sha256': '0' * 64}
                    rejected = services['R2']._send(addresses['R1'], bad, b'bad!')
                    self.assertFalse(rejected['ok'])
                    self.assertFalse((Path(folder) / 'R3' / 'corrupt1.jpg').exists())
                    members['R2'].set(GroupSnapshot('CLIENT', 'other', 2, 'R1',
                                                    addresses['R1'], {'R2': addresses['R2']}))
                    with self.assertRaises(ValueError):
                        services['R2'].send_image(job, spool.read_bytes(job))
            finally:
                for service in services.values():
                    service.stop()


if __name__ == '__main__':
    unittest.main()
