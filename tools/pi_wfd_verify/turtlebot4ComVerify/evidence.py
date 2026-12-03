"""Immutable, credential-free provenance for one hardware trial."""
import hashlib
import datetime
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys

import yaml


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def snapshot(config, config_path=None):
    root = Path(__file__).resolve().parents[1]
    source = {str(path.relative_to(root)): sha256(path)
              for directory in ('turtlebot4ComVerify', 'tools')
              for path in sorted((root / directory).rglob('*.py'))}
    protocol = root / 'MEASUREMENT_PROTOCOL.md'
    supplicant_binary = shutil.which('wpa_supplicant')
    data = json.dumps(config, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    interface = config['interface']
    driver_path = Path('/sys/class/net') / interface / 'device/driver'
    driver = os.path.basename(os.path.realpath(driver_path)) if driver_path.exists() else None
    model_path = Path('/proc/device-tree/model')
    hardware_model = model_path.read_bytes().rstrip(b'\0').decode(errors='replace') if model_path.exists() else None
    driver_details = {}
    try:
        result = subprocess.run(['ethtool', '-i', interface], capture_output=True,
                                text=True, timeout=3, check=False)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                key, _, value = line.partition(':')
                if key in ('driver', 'version', 'firmware-version', 'bus-info'):
                    driver_details[key] = value.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return {
        'schema_version': 3,
        'captured_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'hostname': socket.gethostname(),
        'kernel': platform.release(),
        'platform': platform.platform(),
        'python': sys.version.split()[0],
        'pyyaml': yaml.__version__,
        'interface': interface,
        'driver': driver,
        'hardware_model': hardware_model,
        'driver_details': driver_details,
        'config_sha256': hashlib.sha256(data).hexdigest(),
        'config_file_sha256': sha256(config_path) if config_path else None,
        'source_sha256': source,
        'measurement_protocol_sha256': sha256(protocol) if protocol.exists() else None,
        'supplicant_binary_sha256': sha256(supplicant_binary) if supplicant_binary else None,
        'supplicant_binary_path': supplicant_binary,
        'study': config['study'],
        'traffic': config['traffic'],
        'measurement': config['measurement'],
        'frequency_mhz': config['frequency_mhz'],
        'credential_state_at_start': 'fresh_private_supplicant_in_memory',
        'cache_state_at_start': 'fresh_private_supplicant_no_persisted_peer_cache',
        'trial_order': config['study'].get('execution_order'),
        'random_seed': config['study'].get('random_seed'),
        'custom_patch_sha256': None,
        'clock_note': 'mono_ns is local to this host; never subtract between hosts',
    }
