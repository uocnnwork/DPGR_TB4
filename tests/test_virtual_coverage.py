"""A measured geometry crossing requests real WFD removal, not a log-only loss."""
import time
from types import SimpleNamespace
from unittest.mock import Mock

from dpgr_tb4.agent import Agent
from dpgr_tb4.transport import GroupSnapshot, Membership
from dpgr_tb4.transport import DeferredTransfer, ImageTransport
import pytest


def _agent(distance):
    membership = Membership()
    membership.set(GroupSnapshot('CLIENT', 'group-a', 1, 'R1',
                                 '10.77.1.1', {'R1': '10.77.1.1'}))
    radio = Mock(role='CLIENT')
    pose_state = Mock(pose=(distance, 0.0))
    pose_state.trustworthy.return_value = True
    return SimpleNamespace(
        settings=SimpleNamespace(
            runtime={'radio': {'virtual_coverage': {
                'range_m': 6, 'rejoin_m': 5.5,
                'position_max_age_s': 5, 'exit_samples': 1}}},
            arena={'pose_max_covariance_xy_m2': 0.5}),
        membership=membership, radio=radio, pose_state=pose_state,
        current_go_pose=('R1', (0.0, 0.0, int(time.time() * 1000), 0.1)),
        coverage_exit_count=0, move_client={'phase': 'PROPOSED'}, log=Mock())


def test_outside_range_requests_physical_client_group_removal():
    agent = _agent(6.2)
    Agent._virtual_coverage_tick(agent)
    agent.radio.leave_out_of_range.assert_called_once_with('R1')
    assert agent.move_client is None


def test_inside_range_keeps_existing_wfd_group():
    agent = _agent(5.9)
    Agent._virtual_coverage_tick(agent)
    agent.radio.leave_out_of_range.assert_not_called()


def test_stale_go_position_cannot_trigger_false_range_detach():
    agent = _agent(7.0)
    agent.current_go_pose = ('R1', (0.0, 0.0,
                                    int(time.time() * 1000) - 20_000, 0.1))
    Agent._virtual_coverage_tick(agent)
    agent.radio.leave_out_of_range.assert_not_called()


def test_payload_waits_for_position_verification_on_new_group():
    transport = ImageTransport.__new__(ImageTransport)
    transport.membership = Membership()
    transport.membership.set(GroupSnapshot('CLIENT', 'group-b', 1, 'R2',
                                           '10.77.1.1', {'R2': '10.77.1.1'}))
    transport.payload_allowed = lambda peer: False
    transport._send = Mock()
    with pytest.raises(DeferredTransfer, match='outside virtual coverage'):
        transport.send_image(SimpleNamespace(destination='R2'), b'data')
    transport._send.assert_not_called()
