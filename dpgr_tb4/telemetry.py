"""Durable, per-robot JSONL log. A failed write closes admission of new jobs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time


class EventLog:
    def __init__(self, root, run_id, robot_id, manifest, rotate_bytes=16_000_000,
                 sync_interval_s=5.0):
        self.folder = Path(root).expanduser() / run_id / robot_id
        self.folder.mkdir(parents=True, exist_ok=False)
        os.chmod(self.folder, 0o700)
        self.lock = threading.Lock()
        self.seq = 0
        self.failed = False
        self.rotate_bytes = rotate_bytes
        self.sync_interval_s = sync_interval_s
        self.last_sync = time.monotonic()
        self.failure_reason = None
        self.parts = {'events': 0, 'metrics': 0}
        self.streams = {}
        self.manifest = dict(manifest)
        self.manifest.update({'created_utc_ns': time.time_ns(),
                              'log_schema_version': 1})
        self._write_atomic(self.folder / 'manifest.json', self.manifest)
        for kind in ('events', 'metrics'):
            self.streams[kind] = (self.folder / f'{kind}.jsonl').open('a', buffering=1)

    @staticmethod
    def _write_atomic(path, obj):
        temp = path.with_suffix(path.suffix + '.tmp')
        with temp.open('x') as f:
            json.dump(obj, f, sort_keys=True, ensure_ascii=False, allow_nan=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)

    def _write(self, kind, name, fields):
        with self.lock:
            if self.failed:
                raise OSError('telemetry unavailable; new jobs must stop')
            self.seq += 1
            row = {**fields, 'schema_version': 1, 'run_id': self.manifest['run_id'],
                   'robot_id': self.manifest['robot_id'], 'seq': self.seq,
                   'utc_ns': time.time_ns(), 'monotonic_ns': time.monotonic_ns(),
                   'event': name}
            try:
                stream = self.streams[kind]
                stream.write(json.dumps(row, separators=(',', ':'), ensure_ascii=False,
                                        allow_nan=False) + '\n')
                stream.flush()
                if time.monotonic() - self.last_sync >= self.sync_interval_s:
                    for current in self.streams.values():
                        os.fsync(current.fileno())
                    self.last_sync = time.monotonic()
                if stream.tell() >= self.rotate_bytes:
                    os.fsync(stream.fileno())
                    stream.close()
                    self.parts[kind] += 1
                    self.streams[kind] = (self.folder /
                                          f'{kind}.{self.parts[kind]:04d}.jsonl').open('a', buffering=1)
                return row
            except (OSError, ValueError, TypeError) as exc:
                self.fail('write_' + type(exc).__name__)
                raise

    def fail(self, reason):
        """Fail closed and report through stderr even when the log volume is unwritable."""
        if not self.failed:
            self.failed = True
            self.failure_reason = reason
            print(f'DPGR TELEMETRY FAILURE {self.manifest["robot_id"]}: {reason}; '
                  'refusing new image jobs', file=sys.stderr, flush=True)

    def event(self, name, **fields):
        return self._write('events', name, fields)

    def metric(self, name, **fields):
        return self._write('metrics', name, fields)

    def health(self):
        usage = shutil.disk_usage(self.folder)
        return {'disk_free_bytes': usage.free, 'disk_total_bytes': usage.total,
                'log_failed': self.failed, 'log_failure_reason': self.failure_reason,
                'event_seq': self.seq}

    def close(self):
        with self.lock:
            for stream in self.streams.values():
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()


def hash_file(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()
