#!/usr/bin/env python3
"""Root-only systemd.path worker for the wired browser's pilot stop request."""
import json
from pathlib import Path
import time

from pi5_wfd_gateway import STATE, stop_pilot


ROOT = Path('/home/pi5/DPGR_TB4/state')
REQUEST = ROOT / 'pi5-stop-request.json'
RESULT = ROOT / 'pi5-stop-result.json'


def main():
    if not REQUEST.exists():
        return
    try:
        request = json.loads(REQUEST.read_text())
    finally:
        REQUEST.unlink(missing_ok=True)
    run_id = request.get('run_id')
    state = json.loads(STATE.read_text())
    if run_id != state.get('run_id') or not state.get('manual_stop'):
        raise RuntimeError('stop request is not for the active manual-stop pilot')
    try:
        stop_pilot(run_id)
        result = {'run_id': run_id, 'state': 'restored', 'utc_ns': time.time_ns()}
    except Exception as exc:
        result = {'run_id': run_id, 'state': 'failed', 'error': str(exc)[:240],
                  'utc_ns': time.time_ns()}
        RESULT.write_text(json.dumps(result) + '\n')
        raise
    RESULT.write_text(json.dumps(result) + '\n')


if __name__ == '__main__':
    main()
