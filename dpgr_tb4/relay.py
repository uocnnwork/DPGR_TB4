"""Durable custody for one Client carrying a JPEG between WFD groups.

Custody is not application delivery. The final destination receipt is the
only event that can complete the original demand in merged run logs.
"""
from dataclasses import dataclass, asdict
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time


_ID = re.compile(r'[A-Za-z0-9_-]{1,64}\Z')


@dataclass(frozen=True)
class Custody:
    job_id: str
    transaction_id: str
    source: str
    destination: str
    relay: str
    old_go: str
    target_go: str
    old_group: str
    old_epoch: int
    target_epoch: int
    release_utc_ns: int
    deadline_utc_ns: int
    size_bytes: int
    sha256: str
    image_path: str


class CustodyStore:
    def __init__(self, folder, robot_id, max_bytes):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)
        self.robot_id, self.max_bytes = robot_id, int(max_bytes)
        self.lock = threading.RLock()
        self.records = {}
        for path in self.folder.glob('*.json'):
            row = json.loads(path.read_text())
            record = Custody(**row)
            if hashlib.sha256(Path(record.image_path).read_bytes()).hexdigest() != record.sha256:
                raise ValueError('persisted custody hash mismatch')
            self.records[record.job_id] = record

    def accept(self, header, data, *, now_ns=None):
        now = time.time_ns() if now_ns is None else now_ns
        required = ('job_id', 'transaction_id', 'source', 'destination', 'relay',
                    'old_go', 'target_go', 'old_group')
        if any(not isinstance(header.get(k), str) or not _ID.fullmatch(header[k])
               for k in required):
            raise ValueError('invalid custody identity')
        if header['relay'] != self.robot_id:
            raise ValueError('wrong custody relay')
        size, deadline, digest = (header.get('size_bytes'),
                                  header.get('deadline_utc_ns'), header.get('sha256'))
        release = header.get('release_utc_ns')
        old_epoch, target_epoch = header.get('old_epoch'), header.get('target_epoch')
        if (type(size) is not int or size < 1 or size > self.max_bytes or
                type(old_epoch) is not int or old_epoch < 0 or
                type(target_epoch) is not int or target_epoch < 0 or
                type(release) is not int or release < 0 or release >= deadline or
                len(data) != size or type(deadline) is not int or deadline <= now or
                not isinstance(digest, str) or len(digest) != 64 or
                hashlib.sha256(data).hexdigest() != digest or
                not data.startswith(b'\xff\xd8')):
            raise ValueError('invalid, expired or corrupt custody payload')
        path = self.folder / (header['job_id'] + '.jpg')
        record = Custody(*(header[k] for k in required), old_epoch,
                         target_epoch, release, deadline, size, digest, str(path))
        with self.lock:
            active = [r for r in self.records.values() if r.deadline_utc_ns > now]
            old = self.records.get(record.job_id)
            if old:
                if old != record or path.read_bytes() != data:
                    raise ValueError('duplicate custody changed')
                return old, False
            if active:
                raise ValueError('relay already holds active custody')
            with path.open('xb') as out:
                os.chmod(path, 0o600)
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            meta = path.with_suffix('.json')
            with meta.open('x') as out:
                json.dump(asdict(record), out, sort_keys=True)
                out.write('\n')
                out.flush()
                os.fsync(out.fileno())
            self.records[record.job_id] = record
            return record, True

    def get(self, job_id):
        with self.lock:
            return self.records.get(job_id)

    def active(self, now_ns=None):
        now = time.time_ns() if now_ns is None else now_ns
        with self.lock:
            return [r for r in self.records.values() if r.deadline_utc_ns > now]

    @staticmethod
    def read(record):
        data = Path(record.image_path).read_bytes()
        if len(data) != record.size_bytes or hashlib.sha256(data).hexdigest() != record.sha256:
            raise OSError('custody image changed')
        return data
