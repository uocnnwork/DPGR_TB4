"""F2 wire and audit checks; these do not assert physical WFD success."""
import json
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))

from dpgr_tb4.protocol import MessageFactory
from dpgr_tb4.radio import (RadioOwner, device_name, encode_sd,
                           encode_hello_ack, decode_hello_ack)
from dpgr_tb4.telemetry import EventLog
from f2_audit import audit, sd_direction
from f1_2_audit import collected_hashes_match


class Log:
    def __init__(self):
        self.rows = []

    def event(self, event, **fields):
        self.rows.append({'event': event, **fields})


class Control:
    def __init__(self):
        self.commands = []

    def request(self, command, timeout=3):
        self.commands.append(command)
        return '1' if command.startswith('P2P_SERV_DISC_REQ ') else 'OK'


class Settings:
    run_id = 'f2-wire'
    runtime = {'radio': {'sd_max_payload_bytes': 768}}
    robots = ({'robot_id': 'A'}, {'robot_id': 'B'})

    def __init__(self, robot_id):
        self.robot_id = robot_id


class F2EvidenceTests(unittest.TestCase):
    def test_short_hello_ack_matches_only_live_peer_transaction(self):
        self.assertIsNone(decode_hello_ack('00'))
        log = Log()
        delivered = []
        radio = RadioOwner(Settings('A'), log, delivered.append)
        radio.role = 'GO'
        peer_mac = '02:00:00:00:00:0b'
        radio.peer_aliases['B'] = {peer_mac}
        request = MessageFactory('f2-wire', 'A').create(
            'B', 'GO_HELLO', 'group-A', 1, {'members': ['A']})
        radio.pending[7] = ('1', request, time.monotonic())
        bad = encode_hello_ack(7, '0' * 16)
        radio._handle(f'P2P-SERV-DISC-RESP {peer_mac} 0 {bad}')
        self.assertIn(7, radio.pending)
        good = encode_hello_ack(7, request.transaction_id)
        self.assertEqual(decode_hello_ack(good), (7, request.transaction_id))
        radio._handle(f'P2P-SERV-DISC-RESP {peer_mac} 0 {good}')
        self.assertNotIn(7, radio.pending)
        self.assertEqual(delivered, [])  # ACK contains no remote roster
        self.assertTrue(any(row['event'] == 'SD_RESPONSE_MATCHED' and
                            row.get('carrier') == 'sd_short_ack' for row in log.rows))

    def test_short_hello_ack_is_issued_only_for_hello(self):
        class ShortSettings(Settings):
            runtime = {'radio': {'sd_max_payload_bytes': 768,
                                 'sd_short_hello_ack': True}}
        control = Control()
        log = Log()
        factory = MessageFactory('f2-wire', 'B')
        radio = RadioOwner(ShortSettings('B'), log,
                           lambda msg: factory.create('A', 'GO_HELLO',
                                                      'group-B', 1,
                                                      {'members': ['B']},
                                                      transaction_id=msg.transaction_id))
        radio.role, radio.command = 'GO', control
        peer_mac = '02:00:00:00:00:0a'
        radio.peer_aliases['A'] = {peer_mac}
        request = MessageFactory('f2-wire', 'A').create(
            'B', 'GO_HELLO', 'group-A', 1, {'members': ['A']})
        radio._handle(f'P2P-SERV-DISC-REQ 5200 {peer_mac} 2 0 '
                      f'{encode_sd(request, 7)}')
        reply = control.commands[-1].split()[-1]
        self.assertEqual(decode_hello_ack(reply), (7, request.transaction_id))
        self.assertTrue(log.rows[-1]['short_ack'])

    def test_mirrored_sd_response_requires_matching_live_transaction(self):
        log, control, delivered = Log(), Control(), []
        radio = RadioOwner(Settings('A'), log, delivered.append)
        radio.role, radio.command = 'GO', control
        peer_mac = '02:00:00:00:00:0b'
        radio.peer_aliases['B'] = {peer_mac}
        request = MessageFactory('f2-wire', 'A').create(
            'B', 'GO_HELLO', 'group-A', 1, {'members': ['A']})
        radio.pending[7] = ('1', request, time.monotonic())
        factory = MessageFactory('f2-wire', 'B')
        wrong = factory.create('A', 'MOVE_DENY', 'group-B', 1,
                               {'_sd_mirror_of': request.transaction_id},
                               transaction_id=request.transaction_id)
        radio._handle(f'P2P-SERV-DISC-REQ 5200 {peer_mac} 2 0 '
                      f'{encode_sd(wrong, 3)}')
        self.assertIn(7, radio.pending)
        self.assertEqual(delivered, [])
        good = factory.create('A', 'GO_HELLO', 'group-B', 1,
                              {'members': ['B'],
                               '_sd_mirror_of': request.transaction_id},
                              transaction_id=request.transaction_id)
        event = (f'P2P-SERV-DISC-REQ 5200 {peer_mac} 2 0 '
                 f'{encode_sd(good, 4)}')
        radio._handle(event)
        radio._handle(event)
        self.assertNotIn(7, radio.pending)
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0].payload, {'members': ['B']})
        self.assertEqual(sum(row['event'] == 'SD_RESPONSE_MATCHED'
                             for row in log.rows), 1)
        self.assertTrue(any(row['event'] == 'SD_MIRROR_IGNORED'
                            for row in log.rows))

    def test_wrong_direct_response_does_not_consume_pending_request(self):
        radio = RadioOwner(Settings('A'), Log(), lambda _: None)
        radio.role = 'GO'
        peer_mac = '02:00:00:00:00:0b'
        radio.peer_aliases['B'] = {peer_mac}
        request = MessageFactory('f2-wire', 'A').create(
            'B', 'MOVE_REQUEST', 'group-A', 1, {'client': 'R'})
        radio.pending[7] = ('1', request, time.monotonic())
        reply = MessageFactory('f2-wire', 'B').create(
            'A', 'GO_HELLO', 'group-B', 1, {'members': ['B']},
            transaction_id=request.transaction_id)
        radio._handle(f'P2P-SERV-DISC-RESP {peer_mac} 0 '
                      f'{encode_sd(reply, 7, response=True)}')
        self.assertIn(7, radio.pending)

    def test_social_find_matches_prior_two_go_pilot(self):
        radio = RadioOwner(Settings('A'), Log(), lambda _: None)
        radio.cfg = {'discovery_mode': 'social', 'frequency_mhz': 2437}
        self.assertEqual(radio._find_command(5), 'P2P_FIND 5 type=social')
        radio.cfg['discovery_mode'] = 'channel_hint'
        self.assertEqual(radio._find_command(), 'P2P_FIND freq=2437 delay=500')

    def test_go_sd_find_can_use_p2p_device_control(self):
        log = Log()
        radio = RadioOwner(Settings('A'), log, lambda _: None)
        radio.cfg = {'discovery_mode': 'channel_hint', 'frequency_mhz': 5200,
                     'p2p_device': 'p2p-dev-wlan0',
                     'sd_find_on_p2p_device': True}
        radio.command, radio.parent_command = Control(), Control()
        radio.find()
        self.assertEqual(radio.command.commands,
                         ['P2P_FIND freq=5200 delay=500'])
        self.assertEqual(radio.parent_command.commands, [])
        self.assertEqual(log.rows[-1]['interface'], 'p2p-dev-wlan0')

    def test_f1_2_audit_rejects_modified_collected_log(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'run' / 'R2'
            folder.mkdir(parents=True)
            file = folder / 'events.jsonl'
            file.write_text('original\n')
            import hashlib
            expected = {'events.jsonl': hashlib.sha256(file.read_bytes()).hexdigest()}
            self.assertTrue(collected_hashes_match(folder.parent, 'R2', expected))
            file.write_text('modified\n')
            self.assertFalse(collected_hashes_match(folder.parent, 'R2', expected))

    def test_expired_and_duplicate_sd_response_cannot_reach_agent_callback(self):
        log = Log()
        delivered = []
        radio = RadioOwner(Settings('A'), log, delivered.append)
        radio.role = 'GO'
        peer_mac = '02:00:00:00:00:0b'
        radio.peer_aliases['B'] = {peer_mac}
        request = MessageFactory('f2-wire', 'A').create(
            'B', 'GO_HELLO', 'group-A', 1, {'members': ['A']})
        radio.pending[7] = ('1', request, time.monotonic())
        reply = MessageFactory('f2-wire', 'B').create(
            'A', 'GO_HELLO', 'group-B', 1, {'members': ['B']},
            transaction_id=request.transaction_id)
        expired = replace(reply, sent_utc_ms=1, lease_until_utc_ms=2)
        def response(message):
            radio._handle(f'P2P-SERV-DISC-RESP {peer_mac} 0 '
                          f'{encode_sd(message, 7, response=True)}')
        response(expired)
        self.assertIn(7, radio.pending)
        self.assertEqual(delivered, [])
        response(reply)
        self.assertNotIn(7, radio.pending)
        self.assertEqual(delivered, [reply])
        response(reply)
        self.assertEqual(delivered, [reply])
        self.assertTrue(any(e['event'] == 'SD_RESPONSE_REJECTED' and
                            e.get('reason') == 'duplicate' for e in log.rows))

    def test_event_emitter_identity_cannot_be_overwritten_by_member_field(self):
        with tempfile.TemporaryDirectory() as root:
            log = EventLog(root, 'trial', 'R2',
                           {'run_id': 'trial', 'robot_id': 'R2'})
            try:
                row = log.event('LOCAL_MEMBER_ADMITTED', robot_id='R5')
                self.assertEqual(row['robot_id'], 'R2')
            finally:
                log.close()

    def test_loaded_audit_allows_client_job_runtime_but_requires_go_parity(self):
        with tempfile.TemporaryDirectory() as root:
            run = 'f2-loaded-config'
            for rid, runtime_hash in (('A', 'go'), ('B', 'go'), ('R', 'client')):
                folder = Path(root) / run / rid
                folder.mkdir(parents=True)
                (folder / 'manifest.json').write_text(json.dumps({
                    'run_id': run, 'robot_id': rid, 'code_sha256': 'same',
                    'config_sha256': {'robots': 'same', 'arena': 'same',
                                      'runtime': runtime_hash}}))
                (folder / 'events.jsonl').write_text(json.dumps({
                    'run_id': run, 'robot_id': rid, 'seq': 1,
                    'event': 'GROUP_OBSERVED', 'role': 'GO' if rid != 'R' else 'CLIENT',
                    'interface': 'p2p-wlan0-0'}) + '\n')
            report = audit(root, run, 'A', 'B', 'R')
            self.assertFalse(any('config_sha256' in issue for issue in report['issues']))
            manifest = Path(root) / run / 'B' / 'manifest.json'
            changed = json.loads(manifest.read_text())
            changed['config_sha256']['runtime'] = 'different-go'
            manifest.write_text(json.dumps(changed))
            report = audit(root, run, 'A', 'B', 'R')
            self.assertIn('config_sha256.runtime: missing or differs between nodes',
                          report['issues'])

    def test_go_sd_find_uses_finite_window_without_changing_client_find(self):
        class FindSettings(Settings):
            runtime = {'radio': {'sd_max_payload_bytes': 768,
                                 'discovery_mode': 'channel_hint',
                                 'frequency_mhz': 5200,
                                 'sd_find_window_s': 5}}
        radio = RadioOwner(FindSettings('A'), Log(), lambda _message: None)
        radio.command = Control()
        radio.find()
        self.assertEqual(radio.command.commands, ['P2P_FIND 5 freq=5200 delay=500'])
        self.assertEqual(radio._find_command(), 'P2P_FIND freq=5200 delay=500')

    def test_ambiguous_request_handle_keeps_transaction_for_real_response(self):
        class UnconfirmedControl(Control):
            def request(self, command, timeout=3):
                self.commands.append(command)
                return 'OK'

        log = Log()
        radio = RadioOwner(Settings('A'), log, lambda _message: None)
        radio.role = 'GO'
        radio.command = UnconfirmedControl()
        radio.peers['B'] = '02:00:00:00:00:0b'
        message = MessageFactory('f2-wire', 'A').create('B', 'GO_HELLO',
                                                        'group-A', 1,
                                                        {'members': ['A']})
        radio.send_sd('B', message)
        self.assertEqual(len(radio.pending), 1)
        self.assertEqual(next(iter(radio.pending.values()))[1].transaction_id,
                         message.transaction_id)
        self.assertTrue(any(row['event'] == 'SD_REQUEST_HANDLE_UNCONFIRMED'
                            for row in log.rows))
        self.assertTrue(any(row['event'] == 'SD_REQUEST_SCHEDULED'
                            for row in log.rows))

    def test_sd_loss_excludes_request_censored_at_run_end(self):
        source = [{'event': 'SD_REQUEST_SCHEDULED', 'peer': 'B',
                   'kind': 'GO_HELLO', 'message_id': mid}
                  for mid in ('ok', 'timed_out', 'unfinished')]
        source += [{'event': 'SD_RX', 'peer': 'B', 'kind': 'GO_HELLO',
                    'message_id': 'ok', 'outcome': 'accepted',
                    'sd_event_type': 'response'},
                   {'event': 'SD_RESPONSE_MATCHED', 'peer': 'B',
                    'message_id': 'ok', 'rtt_ms': 1000.0},
                   {'event': 'SD_TIMEOUT', 'peer': 'B',
                    'message_id': 'timed_out'}]
        target = [{'event': 'SD_RX', 'peer': 'A', 'kind': 'GO_HELLO',
                   'message_id': 'ok', 'outcome': 'accepted',
                   'sd_event_type': 'request'},
                  {'event': 'SD_RESPONSE_SUBMITTED', 'peer': 'A',
                   'message_id': 'ok'}]
        result = sd_direction('A', 'B', source, target)
        self.assertEqual(result['response_received_and_matched'], 1)
        self.assertEqual(result['timeout'], 1)
        self.assertEqual(result['censored_at_run_end'], 1)
        self.assertEqual(result['loss_fraction'], 0.5)

    def test_sd_audit_counts_verified_mirror_as_delivery(self):
        source = [
            {'event': 'SD_REQUEST_SCHEDULED', 'peer': 'B',
             'kind': 'GO_HELLO', 'message_id': 'tx'},
            {'event': 'SD_RX', 'peer': 'B', 'kind': 'GO_HELLO',
             'message_id': 'tx', 'outcome': 'accepted',
             'sd_event_type': 'mirror'},
            {'event': 'SD_RESPONSE_MATCHED', 'peer': 'B', 'message_id': 'tx',
             'carrier': 'sd_mirror_request', 'rtt_ms': 8000.0},
        ]
        target = [
            {'event': 'SD_RX', 'peer': 'A', 'kind': 'GO_HELLO',
             'message_id': 'tx', 'outcome': 'accepted',
             'sd_event_type': 'request'},
            {'event': 'SD_RESPONSE_SUBMITTED', 'peer': 'A',
             'message_id': 'tx'},
        ]
        result = sd_direction('A', 'B', source, target)
        self.assertEqual(result['response_received_and_matched'], 1)
        self.assertEqual(result['matched_via_mirror'], 1)

    def test_initial_group_commands_do_not_claim_membership(self):
        class BootstrapSettings(Settings):
            runtime = {'radio': {'sd_max_payload_bytes': 768,
                                 'auto_form_initial_group': True,
                                 'frequency_mhz': 2412}}
            robot = {'initial_role': 'GO'}
        radio = RadioOwner(BootstrapSettings('A'), Log(), lambda _message: None)
        radio.command = Control()
        radio.bootstrap_initial_group()
        self.assertEqual(radio.command.commands, ['P2P_GROUP_ADD freq=2412'])
        self.assertEqual(radio.role, 'DISCONNECTED')
        BootstrapSettings.robot = {'initial_role': 'CLIENT', 'initial_go_id': 'A'}
        client = RadioOwner(BootstrapSettings('B'), Log(), lambda _message: None)
        client.command = Control()
        client.bootstrap_initial_group()
        self.assertEqual(client.command.commands, ['P2P_FIND'])
        go_mac = '02:00:00:00:00:0a'
        client._handle(f"P2P-DEVICE-FOUND {go_mac} p2p_dev_addr={go_mac} "
                       f"name='{device_name('f2-wire', 'A')}' group_capab=0x01")
        self.assertTrue(client.command.commands[-1].startswith('P2P_CONNECT '))
        self.assertEqual(client.role, 'DISCONNECTED')

    def test_both_directions_need_real_rx_not_request_handle(self):
        mac = {'A': '02:00:00:00:00:0a', 'B': '02:00:00:00:00:0b'}
        logs = {rid: Log() for rid in mac}
        controls = {rid: Control() for rid in mac}
        factories = {rid: MessageFactory('f2-wire', rid) for rid in mac}
        radios = {}
        for rid, peer in [('A', 'B'), ('B', 'A')]:
            def reply(message, rid=rid):
                return factories[rid].create(message.src, 'GO_HELLO', 'group-' + rid,
                                             1, {'members': [rid]},
                                             transaction_id=message.transaction_id)
            radio = RadioOwner(Settings(rid), logs[rid], reply)
            radio.role = 'GO'
            radio.command = controls[rid]
            radio._handle(f"P2P-DEVICE-FOUND {mac[peer]} "
                          f"p2p_dev_addr={mac[peer]} "
                          f"name='{device_name('f2-wire', peer)}' group_capab=0x01")
            self.assertEqual(radio.peers[peer], mac[peer])
            radios[rid] = radio
        for src, dst in [('A', 'B'), ('B', 'A')]:
            request = factories[src].create(dst, 'GO_HELLO', 'group-' + src,
                                            1, {'members': [src]})
            radios[src].send_sd(dst, request)
            wire = controls[src].commands[-1].split()[-1]
            self.assertEqual(len([e for e in logs[src].rows
                                  if e['event'] == 'SD_REQUEST_SCHEDULED']), 1)
            self.assertFalse(any(e['event'] == 'SD_RX' and
                                 e.get('message_id') == request.transaction_id
                                 for e in logs[dst].rows))
            radios[dst]._handle(f'P2P-SERV-DISC-REQ 2412 {mac[src]} 7 0 {wire}')
            response = controls[dst].commands[-1].split()[-1]
            radios[src]._handle(f'P2P-SERV-DISC-RESP {mac[dst]} 0 {response}')
            self.assertTrue(any(e['event'] == 'SD_RESPONSE_MATCHED'
                                and e['message_id'] == request.transaction_id
                                for e in logs[src].rows))
        self.assertEqual(sum(e['event'] == 'SD_RX' for e in logs['A'].rows), 2)
        self.assertEqual(sum(e['event'] == 'SD_RX' for e in logs['B'].rows), 2)

    def test_pi_sd_duplicate_callback_is_coalesced_but_reply_is_cached(self):
        from dpgr_tb4.radio import encode_sd
        log, control = Log(), Control()
        replies = []
        factory = MessageFactory('f2-wire', 'B')

        def reply(message):
            replies.append(message.transaction_id)
            return factory.create('A', 'GO_HELLO', 'group-B', 1,
                                  {'members': ['B']},
                                  transaction_id=message.transaction_id)

        radio = RadioOwner(Settings('B'), log, reply)
        radio.role, radio.command = 'GO', control
        mac = '02:00:00:00:00:0a'
        radio._handle(f"P2P-DEVICE-FOUND {mac} p2p_dev_addr={mac} "
                      f"name='{device_name('f2-wire', 'A')}' group_capab=0x01")
        request = MessageFactory('f2-wire', 'A').create(
            'B', 'GO_HELLO', 'group-A', 1, {'members': ['A']})
        event = f'P2P-SERV-DISC-REQ 2412 {mac} 7 0 {encode_sd(request, 3)}'
        radio._handle(event)
        radio._handle(event)
        self.assertEqual(replies, [request.transaction_id])
        self.assertEqual(sum(c.startswith('P2P_SERV_DISC_RESP ')
                             for c in control.commands), 1)
        self.assertTrue(any(e['event'] == 'SD_RESPONSE_SUPPRESSED'
                            for e in log.rows))

    def test_audit_rejects_handle_only_and_accepts_matched_rx(self):
        with tempfile.TemporaryDirectory() as root:
            run = 'f2-audit'
            events = {
                'A': [{'event': 'GROUP_OBSERVED', 'role': 'GO', 'interface': 'p2p-wlan0-0'},
                      {'event': 'SD_REQUEST_SCHEDULED', 'peer': 'B', 'kind': 'GO_HELLO',
                       'message_id': 'ab'},
                      {'event': 'SD_RX', 'peer': 'B', 'kind': 'GO_HELLO',
                       'message_id': 'ab', 'outcome': 'accepted',
                       'sd_event_type': 'response'},
                      {'event': 'SD_RESPONSE_MATCHED', 'peer': 'B',
                       'message_id': 'ab', 'rtt_ms': 1200.0}],
                'B': [{'event': 'GROUP_OBSERVED', 'role': 'GO', 'interface': 'p2p-wlan0-1'},
                      {'event': 'SD_RX', 'peer': 'A', 'kind': 'GO_HELLO',
                       'message_id': 'ab', 'outcome': 'accepted',
                       'sd_event_type': 'request'},
                      {'event': 'SD_RESPONSE_SUBMITTED', 'peer': 'A',
                       'message_id': 'ab'},
                      {'event': 'SD_REQUEST_SCHEDULED', 'peer': 'A', 'kind': 'GO_HELLO',
                       'message_id': 'ba'},
                      {'event': 'SD_RESPONSE_MATCHED', 'peer': 'A',
                       'message_id': 'ba', 'rtt_ms': 1500.0}]}
            for rid, rows in events.items():
                folder = Path(root) / run / rid
                folder.mkdir(parents=True)
                (folder / 'manifest.json').write_text(json.dumps({'run_id': run,
                    'robot_id': rid, 'code_sha256': 'same-code',
                    'config_sha256': {'robots': 'same-robots',
                                      'arena': 'same-arena',
                                      'runtime': 'same-runtime'}}))
                (folder / 'events.jsonl').write_text(''.join(json.dumps({
                    'run_id': run, 'robot_id': rid, 'seq': i + 1, **row}) + '\n'
                    for i, row in enumerate(rows)))
            report = audit(root, run, 'A', 'B')
            self.assertFalse(report['f2_1_evidence_complete'])
            self.assertEqual(report['sd_directions'][0]['response_received_and_matched'], 1)
            self.assertEqual(report['sd_directions'][1]['response_received_and_matched'], 0)
            folder = Path(root) / run / 'A' / 'events.jsonl'
            with folder.open('a') as f:
                f.write(json.dumps({'run_id': run, 'robot_id': 'A', 'seq': 5,
                                    'event': 'SD_RX', 'peer': 'B', 'kind': 'GO_HELLO',
                                    'message_id': 'ba', 'outcome': 'accepted',
                                    'sd_event_type': 'request'}) + '\n')
            folder = Path(root) / run / 'B' / 'events.jsonl'
            with folder.open('a') as f:
                f.write(json.dumps({'run_id': run, 'robot_id': 'B', 'seq': 6,
                                    'event': 'SD_RX', 'peer': 'A', 'kind': 'GO_HELLO',
                                    'message_id': 'ba', 'outcome': 'accepted',
                                    'sd_event_type': 'response'}) + '\n')
            folder = Path(root) / run / 'A' / 'events.jsonl'
            with folder.open('a') as f:
                f.write(json.dumps({'run_id': run, 'robot_id': 'A', 'seq': 6,
                                    'event': 'SD_RESPONSE_SUBMITTED', 'peer': 'B',
                                    'message_id': 'ba'}) + '\n')
            self.assertTrue(audit(root, run, 'A', 'B')['f2_1_evidence_complete'])


if __name__ == '__main__':
    unittest.main()
