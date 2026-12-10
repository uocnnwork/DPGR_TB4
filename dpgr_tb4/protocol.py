"""Versioned control envelope, replay guard and time-limited remote knowledge."""
from dataclasses import dataclass, asdict
from collections import OrderedDict
import json
import secrets
import threading
import time


MAX_CONTROL_BYTES = 768
KINDS = {'STATUS', 'STATUS_ACK', 'GO_HELLO', 'ROSTER', 'PROPOSE', 'ADMIT',
         'SLOT', 'SLOT_ACK', 'PRECHECK', 'PRECHECK_OK', 'PERMIT', 'POST_VERIFY',
         'APP_VERIFY', 'REJECT', 'HOLD', 'MOVE_REQUEST', 'MOVE_ACCEPT',
         'MOVE_DENY', 'INVITE_READY', 'ROLE_MERGE_REQUEST',
         'ROLE_MERGE_ACCEPT', 'ROLE_MERGE_DENY'}


@dataclass(frozen=True)
class Envelope:
    version: int
    run_id: str
    src: str
    dst: str
    boot_id: str
    seq: int
    kind: str
    group_id: str
    group_epoch: int
    transaction_id: str
    lease_until_utc_ms: int
    sent_utc_ms: int
    payload: dict

    def encode(self):
        raw = json.dumps(asdict(self), separators=(',', ':'), sort_keys=True,
                         allow_nan=False).encode()
        if len(raw) > MAX_CONTROL_BYTES:
            raise ValueError('control payload too large for SD')
        return raw

    @classmethod
    def decode(cls, raw):
        if len(raw) > MAX_CONTROL_BYTES:
            raise ValueError('oversized control')
        obj = json.loads(raw)
        if not isinstance(obj, dict) or set(obj) != set(cls.__dataclass_fields__):
            raise ValueError('control schema mismatch')
        msg = cls(**obj)
        if (type(msg.version) is not int or msg.version != 1 or
            not isinstance(msg.kind, str) or msg.kind not in KINDS or
            type(msg.seq) is not int or msg.seq < 1 or
            type(msg.group_epoch) is not int or msg.group_epoch < 0 or
            type(msg.lease_until_utc_ms) is not int or
            type(msg.sent_utc_ms) is not int or
            msg.lease_until_utc_ms < msg.sent_utc_ms or
            not isinstance(msg.payload, dict) or
            not all(isinstance(getattr(msg, k), str) and getattr(msg, k)
                    for k in ('run_id', 'src', 'dst', 'boot_id', 'group_id', 'transaction_id'))):
            raise ValueError('invalid control fields')
        return msg


class ReplayGuard:
    def __init__(self, run_id, self_id, max_entries=2048):
        self.run_id, self.self_id = run_id, self_id
        self.max_entries = max_entries
        self.seen = OrderedDict()
        self.epochs = {}

    def accept(self, msg, now_utc_ms=None):
        now = int(time.time() * 1000) if now_utc_ms is None else now_utc_ms
        if msg.run_id != self.run_id or msg.dst != self.self_id:
            return 'wrong_run_or_destination'
        if msg.lease_until_utc_ms < now or msg.sent_utc_ms > now + 5000:
            return 'expired_or_future'
        epoch_key = (msg.src, msg.group_id)
        if msg.group_epoch < self.epochs.get(epoch_key, -1):
            return 'stale_epoch'
        key = (msg.src, msg.boot_id, msg.seq, msg.kind, msg.transaction_id)
        if key in self.seen:
            return 'duplicate'
        self.epochs[epoch_key] = max(msg.group_epoch, self.epochs.get(epoch_key, -1))
        self.seen[key] = None
        if len(self.seen) > self.max_entries:
            self.seen.popitem(last=False)
        return 'accepted'


class MessageFactory:
    def __init__(self, run_id, robot_id):
        self.run_id, self.robot_id = run_id, robot_id
        self.boot_id, self.seq = secrets.token_hex(8), 0
        self._lock = threading.Lock()

    def create(self, dst, kind, group_id, group_epoch, payload=None,
               transaction_id=None, lease_ms=30_000):
        with self._lock:
            self.seq += 1
            now = int(time.time() * 1000)
            return Envelope(1, self.run_id, self.robot_id, dst, self.boot_id,
                            self.seq, kind, group_id, group_epoch,
                            transaction_id or secrets.token_hex(8), now + lease_ms,
                            now, payload or {})


class RosterCache:
    """Remote GO membership is learned only from a delivered GO SD envelope."""
    def __init__(self):
        self.by_robot = {}
        self.positions_by_go = {}

    def ingest_sd(self, message, source_carrier, now_ms=None):
        if source_carrier != 'wfd_sd_rx' or message.kind not in ('GO_HELLO', 'ROSTER'):
            return False
        now = int(time.time() * 1000) if now_ms is None else now_ms
        if message.lease_until_utc_ms <= now:
            return False
        members = message.payload.get('members', [])
        if not isinstance(members, list) or len(members) > 64 or not all(
            isinstance(x, str) and x for x in members):
            return False
        for robot_id in members + [message.src]:
            self.by_robot[robot_id] = (message.src, message.group_id,
                                       message.group_epoch, message.lease_until_utc_ms)
        positions = message.payload.get('positions', {})
        if isinstance(positions, dict) and len(positions) <= 8:
            clean = {}
            for rid, row in positions.items():
                if (rid not in members + [message.src] or not isinstance(row, list) or
                        len(row) not in (4, 6) or
                        any(type(v) not in (int, float) for v in row)):
                    continue
                clean[rid] = tuple(row)
            self.positions_by_go[message.src] = (clean, message.lease_until_utc_ms)
        return True

    def owner(self, robot_id, now_ms=None):
        now = int(time.time() * 1000) if now_ms is None else now_ms
        item = self.by_robot.get(robot_id)
        return item if item and item[3] > now else None

    def positions(self, go_id, now_ms=None):
        now = int(time.time() * 1000) if now_ms is None else now_ms
        item = self.positions_by_go.get(go_id)
        return dict(item[0]) if item and item[1] > now else {}
