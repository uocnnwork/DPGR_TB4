"""State guards for coverage role changes without touching a real radio."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

from dpgr_tb4.agent import Agent
from dpgr_tb4.radio import RadioOwner, expected_response
from dpgr_tb4.transport import GroupSnapshot


def group(role='GO'):
    return GroupSnapshot(role, 'group-A', 3, 'R1', '10.77.1.1',
                         {'R1': '10.77.1.1', 'R3': '10.77.1.3',
                          'R4': '10.77.1.4'})


def transaction(now):
    return {'action': 'PROMOTE', 'phase': 'PREPARE', 'tx': 'tx-role',
            'client': 'R3', 'follower': 'R4', 'old_group': 'group-A',
            'old_epoch': 3, 'lease': now + 75_000}


def test_merge_sd_response_is_recognized_as_transaction_result():
    assert expected_response('ROLE_MERGE_REQUEST', 'ROLE_MERGE_ACCEPT')
    assert expected_response('ROLE_MERGE_REQUEST', 'ROLE_MERGE_DENY')
    assert not expected_response('ROLE_MERGE_REQUEST', 'MOVE_ACCEPT')


def test_go_does_not_commit_promotion_with_pending_data():
    now = int(time.time() * 1000)
    transport = Mock()
    agent = SimpleNamespace(role_outbound=transaction(now), transport=transport,
                            pending_jobs={'job': object()}, move_outbound=None,
                            reverse_requests={}, client_status={}, log=Mock(),
                            settings=SimpleNamespace(robot_id='R1'))
    assert Agent._role_status_rx(agent, 'R3', [], None, group()) is None
    assert agent.role_outbound is None
    transport.unfreeze.assert_called_once_with('R3')


def test_go_commits_only_after_client_ack():
    now = int(time.time() * 1000)
    agent = SimpleNamespace(role_outbound=transaction(now), transport=Mock(),
                            pending_jobs={}, move_outbound=None,
                            reverse_requests={}, client_status={}, log=Mock(),
                            settings=SimpleNamespace(robot_id='R1'))
    agent.transport.freeze.return_value = True
    prepare = Agent._role_status_rx(agent, 'R3', [], None, group())
    assert prepare['type'] == 'ROLE_PREPARE'
    commit = Agent._role_status_rx(agent, 'R3', [], 'tx-role', group())
    assert commit['type'] == 'ROLE_COMMIT'
    assert agent.role_outbound['phase'] == 'COMMITTED'


def test_other_client_demand_preempts_uncommitted_promotion():
    now = int(time.time() * 1000)
    agent = SimpleNamespace(role_outbound=transaction(now), transport=Mock(),
                            pending_jobs={}, move_outbound=None,
                            reverse_requests={},
                            client_status={'R4': (time.time_ns(), [{'job_id': 'j'}])},
                            log=Mock(), settings=SimpleNamespace(robot_id='R1'))
    assert Agent._role_status_rx(agent, 'R3', [], None, group()) is None
    assert agent.role_outbound is None
    agent.transport.unfreeze.assert_called_once_with('R3')


def test_promoted_go_retains_a_follower_migration_obligation():
    now = int(time.time() * 1000)
    roster = Mock()
    roster.owner.side_effect = lambda rid, _: (
        ('R3', 'group-R3', 1, now + 60_000)
        if rid == 'R3' else None)
    agent = SimpleNamespace(role_outbound={**transaction(now), 'phase': 'COMMITTED'},
                            coverage_followup=None, role_reservations={},
                            reservations={}, role_client=None, roster=roster,
                            transport=Mock(), log=Mock())
    Agent._role_progress(agent)
    assert agent.role_outbound is None
    assert agent.coverage_followup['follower'] == 'R4'
    assert agent.coverage_followup['new_go'] == 'R3'
    roster.owner.side_effect = lambda rid, _: (
        ('R3', 'group-R3', 1, now + 60_000)
        if rid == 'R4' else None)
    Agent._role_progress(agent)
    assert agent.coverage_followup is None


def test_client_must_be_idle_before_promotion_detach():
    now = int(time.time() * 1000)
    control = {'type': 'ROLE_COMMIT', 'tx': 'tx-role', 'old_go': 'R1',
               'old_group': 'group-A', 'old_epoch': 3, 'lease': now + 75_000}
    agent = SimpleNamespace(settings=SimpleNamespace(robot_id='R3'),
                            radio=Mock(), move_client=None,
                            pending_jobs={}, custody=Mock(), transport=Mock(),
                            live=None, role_client={'tx': 'tx-role',
                                                    'phase': 'READY'}, log=Mock())
    agent.custody.active.return_value = []
    agent.transport.active_for.return_value = 1
    agent.transport.bytes_unacked_for.return_value = 0
    Agent._role_client_control(agent, control, group('CLIENT'), now)
    agent.radio.promote_client.assert_not_called()
    agent.transport.active_for.return_value = 0
    Agent._role_client_control(agent, control, group('CLIENT'), now)
    agent.radio.promote_client.assert_called_once_with('R1')
    assert agent.role_client['phase'] == 'DETACHING'


def radio(role, go_id=None):
    settings = SimpleNamespace(run_id='test', robot_id='R3',
                               robot={'initial_role': role,
                                      'initial_go_id': go_id},
                               runtime={'radio': {'auto_form_initial_group': True,
                                                  'frequency_mhz': 5200,
                                                  'discovery_mode': 'channel_hint',
                                                  'invitation_rejoin_enabled': True}})
    owner = RadioOwner(settings, Mock(), Mock())
    owner.command = Mock()
    owner.command.request.return_value = 'OK'
    owner.role = role
    owner.group_interface = 'p2p-wlan0-0'
    return owner


def test_client_promotion_forms_a_go_only_after_old_group_removed():
    owner = radio('CLIENT', 'R1')
    owner.promote_client('R1')
    assert owner.initial_role == 'GO'
    assert owner.command.request.call_args_list[0].args[0] == (
        'P2P_GROUP_REMOVE p2p-wlan0-0')
    owner._handle('P2P-GROUP-REMOVED p2p-wlan0-0 client reason=REQUESTED')
    assert owner.command.request.call_args_list[1].args[0].startswith(
        'P2P_GROUP_ADD persistent freq=5200')


def test_empty_go_merge_discovers_target_only_after_old_group_removed():
    owner = radio('GO')
    owner.demote_empty_go('R1')
    assert owner.initial_role == 'CLIENT'
    assert owner.initial_go_id == 'R1'
    assert owner.command.request.call_args_list[0].args[0] == (
        'P2P_GROUP_REMOVE p2p-wlan0-0')
    owner._handle('P2P-GROUP-REMOVED p2p-wlan0-0 GO reason=REQUESTED')
    assert owner.command.request.call_args_list[1].args[0] == (
        'P2P_FIND freq=5200 delay=500')
