from types import SimpleNamespace

from dpgr_tb4.startup_gate import (expected_groups, go_has_full_network,
                                   initial_group_ready, local_wfd_ready)


ROBOTS = [
    {'robot_id': 'R1', 'initial_role': 'GO'},
    {'robot_id': 'R2', 'initial_role': 'GO'},
    {'robot_id': 'R3', 'initial_role': 'CLIENT', 'initial_go_id': 'R1'},
    {'robot_id': 'R4', 'initial_role': 'CLIENT', 'initial_go_id': 'R1'},
    {'robot_id': 'R5', 'initial_role': 'CLIENT', 'initial_go_id': 'R2'},
]


class Roster:
    def __init__(self, owners):
        self.owners = owners

    def owner(self, robot_id, now_ms):
        row = self.owners.get(robot_id)
        return row if row and row[1] > now_ms else None


def test_gate_requires_both_initial_groups_and_fresh_sd_roster():
    groups = expected_groups(ROBOTS)
    assert groups == {'R1': {'R1', 'R3', 'R4'}, 'R2': {'R2', 'R5'}}
    state = SimpleNamespace(role='GO', go_id='R1',
                            members={'R1': 'a', 'R3': 'b', 'R4': 'c'})
    remote = Roster({'R2': ('R2', 200), 'R5': ('R2', 200)})
    assert go_has_full_network('R1', state, remote, groups, 100)
    assert not go_has_full_network('R1', state, remote, groups, 201)
    assert not go_has_full_network('R1', state,
                                   Roster({'R2': ('R2', 200), 'R5': ('R1', 200)}),
                                   groups, 100)
    state.members.pop('R4')
    assert not go_has_full_network('R1', state, remote, groups, 100)


def test_local_gate_needs_real_peer_but_not_other_group_or_pi5():
    radio = SimpleNamespace(role='GO', group_interface='p2p-wlan0-0')
    transport = SimpleNamespace(interface='p2p-wlan0-0')
    go = SimpleNamespace(role='GO', go_id='R1', group_id='g1', members={'R1': 'ip'})
    robot_ids = {'R1', 'R2', 'R3', 'R4', 'R5'}
    assert not local_wfd_ready('R1', None, go, radio, transport, None, 100, robot_ids)
    go.members['Pi5'] = 'observer'
    assert not local_wfd_ready('R1', None, go, radio, transport, None, 100, robot_ids)
    go.members['R3'] = 'ip3'
    assert local_wfd_ready('R1', None, go, radio, transport, None, 100, robot_ids)
    assert not local_wfd_ready('R1', None, go, radio,
                               SimpleNamespace(interface='wlan0'), None, 100, robot_ids)
    radio.role = 'CLIENT'
    client = SimpleNamespace(role='CLIENT', go_id='R1', group_id='g1',
                             members={'R3': 'ip3'})
    ack = ('g1', frozenset({'R1', 'R3'}), False, 99)
    assert local_wfd_ready('R3', 'R1', client, radio, transport, ack, 100, robot_ids)
    assert not local_wfd_ready('R3', 'R2', client, radio, transport, ack, 100, robot_ids)
    assert not local_wfd_ready('R3', 'R1', client, radio, transport,
                               ('g1', frozenset({'R1'}), False, 99), 100, robot_ids)
    assert not local_wfd_ready('R3', 'R1', client, radio, transport, ack, 108, robot_ids)


def test_initial_group_gate_waits_only_for_its_own_configured_robots():
    groups = expected_groups(ROBOTS)
    robot_ids = {r['robot_id'] for r in ROBOTS}
    radio = SimpleNamespace(role='GO', group_interface='p2p-wlan0-0')
    transport = SimpleNamespace(interface='p2p-wlan0-0')
    go = SimpleNamespace(role='GO', go_id='R1', group_id='g1',
                         members={'R1': 'ip1', 'R3': 'ip3'})
    args = ('R1', None, go, radio, transport, None, 100, robot_ids, groups)
    assert not initial_group_ready(*args)
    go.members['R4'] = 'ip4'
    assert initial_group_ready(*args)  # R2/R5 and Pi5 are not required.
    radio.role = 'CLIENT'
    client = SimpleNamespace(role='CLIENT', go_id='R1', group_id='g1',
                             members={'R3': 'ip3'})
    ack = ('g1', frozenset({'R1', 'R3'}), False, 99)
    assert initial_group_ready('R3', 'R1', client, radio, transport,
                               ack, 100, robot_ids, groups)
