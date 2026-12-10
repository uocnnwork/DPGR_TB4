"""Gate 1: custody, conservative selection, and two local WFD image legs."""
import hashlib
from pathlib import Path
import tempfile
import time
import threading
import unittest
from collections import defaultdict
from unittest.mock import patch, Mock
from types import SimpleNamespace

from dpgr_tb4.jobs import ImageJob
from dpgr_tb4.policy import choose_transfer
from dpgr_tb4.relay import CustodyStore
from dpgr_tb4.transport import GroupSnapshot, ImageTransport, Membership
from dpgr_tb4.agent import Agent
from dpgr_tb4.protocol import MessageFactory
from tools.f4_2_audit import check_images


class Log:
    def __init__(self):
        self.rows = []

    def event(self, name, **fields):
        self.rows.append((name, fields))


class RelayGate1Test(unittest.TestCase):
    def row(self, x, y, now):
        return (x, y, now, 0.01)

    def test_case_order_and_missing_position_hold(self):
        now = 1_000_000
        local = {'A': self.row(0, 0, now), 'S': self.row(30, 0, now),
                 'C': self.row(10, 0, now)}
        remote = {'B': self.row(12, 0, now), 'D': self.row(40, 0, now)}
        args = dict(source='S', destination='D', old_go='A', target_go='B',
                    local_members={'A', 'S', 'C'}, remote_members={'B', 'D'},
                    local_positions=local, remote_positions=remote,
                    busy_clients={'S'}, now_ms=now, deadline_ms=now + 180_000,
                    range_m=17, margin_m=2, max_age_ms=5000,
                    min_budget_ms=45_000)
        self.assertEqual(choose_transfer(**args).case, 4)
        self.assertEqual(choose_transfer(**{**args, 'local_positions':
                                           {**local, 'S': self.row(12, 0, now)}}).case, 2)
        self.assertEqual(choose_transfer(**{**args, 'remote_positions':
                                           {**remote, 'D': self.row(2, 0, now)},
                                           'local_positions': {**local,
                                           'C': self.row(30, 0, now)}}).case, 3)
        self.assertEqual(choose_transfer(**{**args, 'remote_members': {'B'}}).case, 5)
        self.assertEqual(choose_transfer(**{**args, 'local_members':
                                           {'A', 'S', 'C', 'D'}}).case, 1)
        self.assertEqual(choose_transfer(**{**args, 'remote_positions': {}}).case, 5)
        self.assertEqual(choose_transfer(**{**args, 'deadline_ms':
                                           now + 1000}).case, 5)
        moving_away = {**local, 'S': self.row(40, 0, now),
                       'C': (4, 0, now, 0.01, -0.5, 0)}
        self.assertEqual(choose_transfer(**{**args, 'local_positions': moving_away,
                                           'remote_positions': {**remote,
                                                'B': (17, 0, now, 0.01, 0.5, 0)}}).case, 5)

    def test_custody_is_durable_idempotent_and_exclusive(self):
        with tempfile.TemporaryDirectory() as root:
            store = CustodyStore(Path(root) / 'custody', 'C', 1000)
            data = b'\xff\xd8relay\xff\xd9'
            header = {'job_id': 'j1', 'transaction_id': 't1', 'source': 'S',
                      'destination': 'D', 'relay': 'C', 'old_go': 'A',
                      'target_go': 'B', 'old_group': 'gA',
                      'old_epoch': 1, 'target_epoch': 1,
                      'release_utc_ns': time.time_ns() - 1_000_000,
                      'deadline_utc_ns': time.time_ns() + 60_000_000_000,
                      'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
            record, created = store.accept(header, data)
            self.assertTrue(created)
            self.assertEqual(store.read(record), data)
            self.assertFalse(store.accept(header, data)[1])
            self.assertEqual(CustodyStore(Path(root) / 'custody', 'C', 1000).get('j1'),
                             record)
            with self.assertRaises(ValueError):
                store.accept({**header, 'job_id': 'j2'}, data[:-1])
            with self.assertRaises(ValueError):
                store.accept({**header, 'job_id': 'j2'}, data)
            with self.assertRaises(ValueError):
                store.accept({**header, 'sha256': '0' * 64}, data)

    def test_old_go_never_permits_relay_before_custody_report(self):
        now = int(time.time() * 1000)
        member = Membership()
        member.set(GroupSnapshot('GO', 'gA', 1, 'A', '127.0.0.1',
                                 {'A': '127.0.0.1', 'S': '127.0.0.3',
                                  'C': '127.0.0.4'}))
        guard = Mock()
        guard.permit.return_value = 'ACCEPTED'
        m = {'tx': 'tx123', 'case': 4, 'phase': 'ADMITTED', 'client': 'C',
             'source': 'S', 'job_id': 'j123', 'sha256': 'a' * 64,
             'bytes': 11, 'destination': 'D', 'target': 'B',
             'old_group': 'gA', 'old_epoch': 1, 'target_epoch': 1,
             'lease': now + 90_000, 'guard': guard}
        transport = Mock()
        transport.freeze.return_value = True
        transport.active_for.return_value = 0
        transport.bytes_unacked_for.return_value = 0
        transport.active_transfer_ids_for.return_value = []
        fake = SimpleNamespace(settings=SimpleNamespace(
            robot_id='A', runtime={'features': {'move': True, 'relay': True}}),
            membership=member, client_status={}, client_poses={}, log=Mock(),
            reservations={}, move_lock=threading.RLock(), move_outbound=m,
            transport=transport, radio=None)
        self.assertIsNone(Agent._client_status_rx(fake, 'C', []))
        transport.freeze.assert_not_called()
        jobs = [{'kind': 'custody', 'job_id': 'j123', 'destination': 'D',
                 'source': 'S', 'transaction_id': 'tx123', 'sha256': 'a' * 64,
                 'target_go': 'B', 'bytes': 11,
                 'old_epoch': 1, 'target_epoch': 1,
                 'deadline_utc_ns': time.time_ns() + 60_000_000_000}]
        self.assertEqual(Agent._client_status_rx(fake, 'C', jobs)['type'], 'PERMIT')
        self.assertTrue(m['custody_verified'])
        transport.freeze.assert_called_once_with('C')

    def test_client_rejects_relay_permit_without_local_custody(self):
        member = Membership()
        member.set(GroupSnapshot('CLIENT', 'gA', 1, 'A', '127.0.0.1',
                                 {'A': '127.0.0.1', 'C': '127.0.0.4'}))
        fake = SimpleNamespace(settings=SimpleNamespace(
            robot_id='C', runtime={'features': {'move': True, 'relay': True}}),
            membership=member, move_client=None, log=Mock(),
            pending_lock=threading.RLock(), pending_jobs={},
            custody=Mock(), transport=Mock())
        fake.custody.get.return_value = None
        reply = {'ok': True, 'group_id': 'gA',
                 'move': {'type': 'PERMIT', 'tx': 'tx123', 'job_id': 'j123',
                          'old_go': 'A', 'old_group': 'gA', 'old_epoch': 1,
                          'target': 'B', 'target_epoch': 1,
                          'lease': int(time.time() * 1000) + 90_000}}
        Agent._client_status_reply(fake, reply)
        self.assertIsNone(fake.move_client)
        fake.log.event.assert_any_call('MOVE_PERMIT_REJECTED', reason='job_absent')

    def test_wrong_custody_ack_does_not_complete_handoff(self):
        job = ImageJob('j123', 'S', 'D', 0, 0,
                       time.time_ns() + 60_000_000_000, 4,
                       hashlib.sha256(b'jpeg').hexdigest(), '/tmp/unused')
        member = Membership()
        member.set(GroupSnapshot('CLIENT', 'gA', 1, 'A', '127.0.0.1',
                                 {'A': '127.0.0.1', 'S': '127.0.0.3',
                                  'C': '127.0.0.4'}))
        with patch('dpgr_tb4.transport.interface_has_address', return_value=True):
            transport = ImageTransport('S', 'run1', 'lo', '127.0.0.3', 42440,
                                       '/tmp', member, Log())
        transport._send = Mock(return_value={
            'type': 'CUSTODY_ACK', 'job_id': 'j123',
            'transaction_id': 'tx123', 'relay': 'C',
            'sha256': '0' * 64, 'bytes': 4})
        with self.assertRaisesRegex(ValueError, 'ACK mismatch'):
            transport.send_custody(job, 'C', 'tx123', 'A', 'B', 1, b'jpeg')

    def test_reverse_destination_move_uses_existing_permit_path(self):
        now = int(time.time() * 1000)
        a_state = GroupSnapshot('GO', 'gA', 1, 'A', '127.0.0.1',
                                {'A': '127.0.0.1', 'S': '127.0.0.3'})
        b_state = GroupSnapshot('GO', 'gB', 1, 'B', '127.0.0.2',
                                {'B': '127.0.0.2', 'D': '127.0.0.5'})
        a_member, b_member = Membership(), Membership()
        a_member.set(a_state)
        b_member.set(b_state)
        a_radio, b_radio = Mock(role='GO'), Mock(role='GO')
        a = SimpleNamespace(settings=SimpleNamespace(robot_id='A'),
                            membership=a_member, radio=a_radio,
                            factory=MessageFactory('run1', 'A'), log=Log(),
                            reservations={}, reverse_requests={})
        b = SimpleNamespace(settings=SimpleNamespace(robot_id='B'),
                            membership=b_member, radio=b_radio,
                            transport=Mock(), factory=MessageFactory('run1', 'B'),
                            move_outbound=None, move_lock=threading.RLock(),
                            log=Log(), _wake_move_client=Mock())
        job = {'job_id': 'j123', 'deadline_utc_ns': (now + 180_000) * 1_000_000}
        Agent._start_reverse_offer(a, 'S', job, 'B', 'D', a_state)
        request = a_radio.send_sd.call_args.args[1]
        self.assertEqual(request.payload['case'], 3)
        self.assertTrue(any(name == 'MOVE_RESERVED' for name, _ in a.log.rows))
        response = Agent._reverse_move_offer_rx(b, request)
        self.assertEqual(response.kind, 'MOVE_ACCEPT')
        self.assertEqual(b.move_outbound['client'], 'D')
        self.assertEqual(b.move_outbound['phase'], 'ADMITTED')
        self.assertEqual(b.move_outbound['case'], 3)
        self.assertEqual(b.move_outbound['target'], 'A')
        b._wake_move_client.assert_called_once_with('D', request.transaction_id)

    def test_auditor_rejects_destination_receipt_without_custody(self):
        digest = 'a' * 64
        data = {rid: {} for rid in ('S', 'C', 'D')}
        events = {rid: defaultdict(list) for rid in data}
        events['S']['JOB_RELEASED'] = [
            {'job_id': 'j1', 'destination': 'D', 'sha256': digest, 'bytes': 8}]
        events['C']['IMAGE_TX'] = [{'job_id': 'j1', 'seq': 2}]
        events['D']['IMAGE_RX_VERIFIED'] = [
            {'job_id': 'j1', 'seq': 2, 'source': 'C', 'origin_source': 'S',
             'custody_tx': 't1', 'sha256': digest, 'bytes': 8}]
        states = {'S': {}, 'C': {2: ('gB',)}, 'D': {2: ('gB',)}}
        issues = []
        counts = check_images(data, events, states, issues)
        self.assertIn('relay_image_without_custody:j1', issues)
        self.assertEqual(counts['pending_or_censored'], 1)

    def test_auditor_counts_destination_delivery_despite_source_expiry(self):
        digest = 'b' * 64
        data = {rid: {} for rid in ('S', 'D')}
        events = {rid: defaultdict(list) for rid in data}
        events['S']['JOB_RELEASED'] = [
            {'job_id': 'j2', 'destination': 'D', 'sha256': digest, 'bytes': 8}]
        events['S']['IMAGE_TX'] = [{'job_id': 'j2', 'seq': 2}]
        events['S']['JOB_EXPIRED'] = [{'job_id': 'j2', 'seq': 3}]
        events['D']['IMAGE_RX_VERIFIED'] = [
            {'job_id': 'j2', 'seq': 2, 'source': 'S', 'sha256': digest,
             'bytes': 8}]
        states = {'S': {2: ('g1',)}, 'D': {2: ('g1',)}}
        issues = []
        counts = check_images(data, events, states, issues)
        self.assertEqual(issues, [])
        self.assertEqual(counts['delivered_at_destination'], 1)
        self.assertEqual(counts.get('expired', 0), 0)
        self.assertEqual(counts['source_expired_after_delivery'], 1)

    def test_target_denial_and_join_timeout_never_mark_delivery(self):
        member = Membership()
        member.set(GroupSnapshot('GO', 'gA', 1, 'A', '127.0.0.1',
                                 {'A': '127.0.0.1', 'C': '127.0.0.4'}))
        m = {'tx': 't1', 'target': 'B', 'phase': 'REQUESTED',
             'client': 'C', 'deadline': int(time.time() * 1000) + 100_000}
        old_go = SimpleNamespace(move_lock=threading.RLock(),
                                 move_outbound=m, reverse_requests={},
                                 reservations={}, log=Log())
        denial = MessageFactory('run1', 'B').create(
            'A', 'MOVE_DENY', 'gB', 1, {'reason': 'capacity'},
            transaction_id='t1')
        Agent._move_response_rx(old_go, denial)
        self.assertEqual(m['phase'], 'DENIED')
        self.assertFalse(any(name == 'MOVE_ACCEPTED' for name, _ in old_go.log.rows))

        radio = Mock(role='DISCONNECTED')
        mover = SimpleNamespace(move_lock=threading.RLock(),
                                reverse_requests={}, reservations={},
                                move_outbound=None,
                                move_client={'tx': 't1', 'phase': 'DETACHING',
                                             'detach_at': int(time.time() * 1000) - 56_000,
                                             'target': 'B', 'old_go': 'A'},
                                radio=radio, membership=member, log=Log())
        Agent._move_tick(mover)
        radio.rollback_to.assert_called_once_with('A')
        self.assertEqual(mover.move_client['phase'], 'ROLLBACK')
        self.assertFalse(any(name == 'RELAY_DEST_ACK' for name, _ in mover.log.rows))

    def test_two_wfd_legs_with_relay_switching_group(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            ip = {'A': '127.0.0.1', 'B': '127.0.0.2', 'S': '127.0.0.3',
                  'C': '127.0.0.4', 'D': '127.0.0.5'}
            members = {rid: Membership() for rid in ip}
            for rid in ('A', 'S', 'C'):
                members[rid].set(GroupSnapshot('GO' if rid == 'A' else 'CLIENT',
                    'gA', 1, 'A', ip['A'], {x: ip[x] for x in ('A', 'S', 'C')}))
            for rid in ('B', 'D'):
                members[rid].set(GroupSnapshot('GO' if rid == 'B' else 'CLIENT',
                    'gB', 1, 'B', ip['B'], {x: ip[x] for x in ('B', 'D')}))
            logs = {rid: Log() for rid in ip}
            store = CustodyStore(base / 'carry', 'C', 1000)
            with patch('dpgr_tb4.transport.interface_has_address', return_value=True):
                services = {rid: ImageTransport(
                    rid, 'run1', 'lo', ip[rid], 42439, base / rid,
                    members[rid], logs[rid], timeout_s=3,
                    custody_store=store if rid == 'C' else None,
                    custody_admission=(lambda header: header.get(
                        'transaction_id') == 'tx123') if rid == 'A' else None)
                    for rid in ip}
                try:
                    for service in services.values():
                        service.start()
                    data = b'\xff\xd8a-frame\xff\xd9'
                    digest = hashlib.sha256(data).hexdigest()
                    job = ImageJob('j123', 'S', 'D', 0, 0,
                                   time.time_ns() + 60_000_000_000,
                                   len(data), digest, str(base / 'source.jpg'))
                    ack = services['S'].send_custody(job, 'C', 'tx123',
                                                     'A', 'B', 1, data)
                    self.assertEqual(ack['type'], 'CUSTODY_ACK')
                    self.assertEqual(store.read(store.get('j123')), data)
                    members['C'].set(GroupSnapshot('CLIENT', 'gB', 1, 'B',
                        ip['B'], {x: ip[x] for x in ('B', 'C', 'D')}))
                    members['B'].set(GroupSnapshot('GO', 'gB', 1, 'B',
                        ip['B'], {x: ip[x] for x in ('B', 'C', 'D')}))
                    carried = ImageJob('j123', 'C', 'D', 0, 0,
                                       job.deadline_utc_ns, len(data), digest,
                                       store.get('j123').image_path)
                    try:
                        final = services['C'].send_image(
                            carried, store.read(store.get('j123')),
                            origin_source='S', custody_tx='tx123')
                    except ValueError as exc:
                        self.fail(f'{exc}; logs={ {r: logs[r].rows for r in ip} }')
                    self.assertEqual(final['receiver'], 'D')
                    self.assertEqual((base / 'D' / 'j123.jpg').read_bytes(), data)
                    self.assertTrue(any(n == 'IMAGE_RX_VERIFIED' and
                                        row.get('origin_source') == 'S'
                                        for n, row in logs['D'].rows))
                finally:
                    for service in services.values():
                        service.stop()


if __name__ == '__main__':
    unittest.main()
