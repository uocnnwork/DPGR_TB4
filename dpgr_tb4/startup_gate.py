"""Initial two-group barrier for the attended full experiment.

Only locally observed WFD members and GO_HELLO received over SD count as
evidence. A configured initial role or a discovered P2P peer is insufficient.
"""


def expected_groups(robots):
    groups = {r['robot_id']: {r['robot_id']} for r in robots
              if r['initial_role'] == 'GO'}
    for robot in robots:
        if robot['initial_role'] == 'CLIENT':
            groups[robot['initial_go_id']].add(robot['robot_id'])
    return groups


def go_has_full_network(self_id, state, roster, groups, now_ms):
    if state.role != 'GO' or state.go_id != self_id or self_id not in groups:
        return False
    if not groups[self_id].issubset(state.members):
        return False
    for go_id, members in groups.items():
        if go_id == self_id:
            continue
        for robot_id in members:
            owner = roster.owner(robot_id, now_ms)
            if not owner or owner[0] != go_id:
                return False
    return True


def local_wfd_ready(self_id, expected_go, state, radio, transport,
                    status_ack, now, robot_ids):
    """Require a real local WFD group and an application-level peer.

    A GO needs at least one admitted robot Client; a Client needs a fresh
    STATUS response from its configured initial GO including its own ID.
    Pi5 and the other WFD group are deliberately outside this gate.
    """
    if not radio or not radio.group_interface or not transport:
        return False
    if transport.interface != radio.group_interface or not state.group_id:
        return False
    if state.role == 'GO':
        return (state.go_id == self_id and radio.role == 'GO' and
                any(member != self_id and member in robot_ids
                    for member in state.members))
    if state.role == 'CLIENT':
        return bool(radio.role == 'CLIENT' and state.go_id == expected_go and
                    status_ack and status_ack[0] == state.group_id and
                    self_id in status_ack[1] and now - status_ack[3] <= 8)
    return False


def initial_group_ready(self_id, expected_go, state, radio, transport,
                        status_ack, now, robot_ids, groups):
    """Start on the configured local robot group, without remote GO or Pi5.

    The GO waits for all of its initial robot Clients. Each Client waits for
    its own fresh application-level STATUS from that GO. Other initial groups
    can become ready independently.
    """
    if not local_wfd_ready(self_id, expected_go, state, radio, transport,
                           status_ack, now, robot_ids):
        return False
    if state.role == 'GO':
        expected = groups.get(self_id)
        return bool(expected and expected.issubset(state.members))
    return expected_go in groups and self_id in groups[expected_go]
