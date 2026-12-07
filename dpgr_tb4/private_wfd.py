"""Pi-verified exclusive radio ownership for the TB4 WFD agent.

This backend requires a root-started, bounded agent service. The independent
restore timer is armed before NetworkManager releases wlan0. WFD control and
data remain on the robot's single radio; no second interface is assumed.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import shutil
import subprocess
import tempfile
import time

BASE = Path('/home/ubuntu/DPGR_TB4')
RESTORE = BASE / 'src/DPGR_TB4/tools/wfd_private_restore.py'


def run(*argv, timeout=25, check=True):
    result = subprocess.run(argv, text=True, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f'{argv[0]} failed: {result.stderr.strip()[:200]}')
    return result.stdout.strip()


def _control_ready(directory, interface, deadline):
    from .radio import WpaControl
    while time.monotonic() < deadline:
        control = None
        try:
            control = WpaControl(directory, interface)
            if control.request('PING') == 'PONG':
                return
        except (OSError, TimeoutError, RuntimeError):
            pass
        finally:
            if control:
                control.close()
        time.sleep(.2)
    raise RuntimeError('private WFD control socket not ready: ' + interface)


def restore_guard_seconds(runtime):
    """Keep the radio through startup wait, the active run, and cleanup grace."""
    duration = float(runtime['run_duration_s'])
    if duration == 0 and runtime.get('live', {}).get('pilot_photo_enabled'):
        return 10800
    gate = runtime.get('startup_gate', {})
    startup_wait = float(gate.get('max_wait_s', 0)) if gate.get('enabled') else 0
    return duration + startup_wait + 60


class PrivateWfdSession:
    def __init__(self, settings, telemetry):
        self.settings = settings
        self.log = telemetry
        self.cfg = settings.runtime['radio']
        token = hashlib.sha256((settings.run_id + ':' + settings.robot_id).encode()).hexdigest()[:10]
        self.control_dir = Path('/run/dpgr-' + token)
        self.state = BASE / 'state'
        self.manifest = self.state / ('wfd-' + settings.run_id + '-' + settings.robot_id + '.json')
        self.wpa_config = self.state / ('wfd-' + settings.run_id + '-' + settings.robot_id + '.conf')
        self.saved_profile = None
        self.cross_run_profile = bool(self.cfg.get('cross_run_profile_enabled', False))
        self.profile_loaded_count = 0
        if self.cross_run_profile:
            go_id = settings.robot.get('initial_go_id') or settings.robot_id
            if not re.fullmatch(r'R[1-5]', go_id):
                raise ValueError('invalid persistent profile GO ID')
            profile_dir = self.state / 'profiles'
            self.saved_profile = profile_dir / (settings.robot_id + '-' + go_id + '.conf')
            # Supplicant may rewrite -c on shutdown even without SAVE_CONFIG.
            # Never give it the durable per-GO profile as its live config.
            self.wpa_config = profile_dir / ('.session-' + settings.run_id + '-' +
                                             settings.robot_id + '.conf')
        self.marker = self.state / 'private-wfd-active.json'
        self.process = None
        self.debug_log = None
        self.started = False
        self.configured_group = None

    def _measured_tx_power(self, interface='wlan0'):
        iw = shutil.which('iw') or str(BASE / 'pi_wfd_verify/bin/iw')
        info = run(iw, 'dev', interface, 'info', timeout=5)
        match = re.search(r'(?m)^\s*txpower\s+([0-9]+(?:\.[0-9]+)?)\s+dBm\s*$', info)
        if not match:
            raise RuntimeError('cannot read WLAN TX power on ' + interface)
        return float(match.group(1))

    def _preflight(self):
        if os.geteuid() != 0:
            raise RuntimeError('private WFD agent must run as root')
        if not RESTORE.is_file():
            raise RuntimeError('independent WFD restore script missing')
        if self.marker.exists():
            raise RuntimeError('another private WFD session is reserved')
        if not Path('/sys/class/net/wlan0').exists():
            raise RuntimeError('wlan0 absent')
        if run('systemctl', 'is-active', 'NetworkManager.service', check=False) != 'active':
            raise RuntimeError('NetworkManager inactive')
        if run('systemctl', 'is-active', 'wpa_supplicant.service', check=False) != 'active':
            raise RuntimeError('shared supplicant inactive; radio ownership unknown')
        if run('nmcli', '-g', 'GENERAL.NM-MANAGED', 'device', 'show',
               'p2p-dev-wlan0', check=False) != 'yes':
            raise RuntimeError('NetworkManager P2P device unavailable')
        uuid = run('nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', 'wlan0')
        if not re.fullmatch(r'[0-9a-fA-F-]{36}', uuid):
            raise RuntimeError('active management profile unavailable')
        management_ip = self.settings.robot['management_ip']
        if management_ip not in run('ip', '-4', '-brief', 'address', 'show', 'wlan0'):
            raise RuntimeError('management IPv4 does not match robot manifest')
        if run('ip', '-j', '-4', 'route', 'show', '10.77.1.0/24', check=False) not in ('', '[]'):
            raise RuntimeError('WFD subnet overlaps an existing route')
        iw = shutil.which('iw') or str(BASE / 'pi_wfd_verify/bin/iw')
        info = run(iw, 'dev', 'wlan0', 'info')
        match = re.search(r'(?m)^\s*txpower\s+([0-9]+(?:\.[0-9]+)?)\s+dBm\s*$', info)
        if not match:
            raise RuntimeError('cannot measure baseline WLAN TX power')
        txpower_dbm = float(match.group(1))
        serial = Path('/proc/device-tree/serial-number').read_text().strip('\x00\n')
        if serial != self.settings.robot['serial']:
            raise RuntimeError('robot serial changed before radio takeover')
        return uuid, management_ip, txpower_dbm, serial

    def start(self):
        uuid, management_ip, txpower_dbm, serial = self._preflight()
        self.state.mkdir(parents=True, exist_ok=True)
        data = {'run_id': self.settings.run_id, 'robot_id': self.settings.robot_id,
                'interface': 'wlan0', 'control_dir': str(self.control_dir),
                'wpa_config': str(self.wpa_config),
                'management_uuid': uuid, 'management_ip': management_ip,
                'txpower_dbm': txpower_dbm, 'serial': serial,
                'frequency_mhz': int(self.cfg['frequency_mhz']),
                'supplicant_pid': None, 'created_utc_ns': time.time_ns()}
        self.manifest.write_text(json.dumps(data, indent=2) + '\n')
        self.marker.write_text(json.dumps({'manifest': str(self.manifest)}) + '\n')
        # A manual-stop pilot has no scheduled experiment end. Retain a
        # separate three-hour recovery guard in case the control path fails.
        delay = restore_guard_seconds(self.settings.runtime)
        unit = 'dpgr-wfd-' + hashlib.sha256(str(self.manifest).encode()).hexdigest()[:10]
        try:
            run('systemd-run', '--quiet', '--collect', '--unit=' + unit + '-restore',
                '--on-active=' + str(delay) + 's',
                '--timer-property=AccuracySec=1s',
                '--property=TimeoutStartSec=240s', '/usr/bin/python3',
                str(RESTORE), str(self.manifest), timeout=15)
            if run('systemctl', 'is-active', unit + '-restore.timer', check=False) != 'active':
                raise RuntimeError('independent restore timer not active')
            self.log.event('WFD_PRIVATE_RESTORE_ARMED', after_s=delay, unit=unit)
            run('nmcli', 'device', 'set', 'p2p-dev-wlan0', 'managed', 'no')
            run('nmcli', 'device', 'set', 'wlan0', 'managed', 'no')
            run('systemctl', 'stop', 'wpa_supplicant.service')
            if run('systemctl', 'is-active', 'wpa_supplicant.service', check=False) == 'active':
                raise RuntimeError('shared supplicant still owns radio')
            target_power = self.cfg.get('tx_power_dbm')
            iw = shutil.which('iw') or str(BASE / 'pi_wfd_verify/bin/iw')
            if target_power is not None:
                run(iw, 'phy', 'phy0', 'set', 'txpower', 'fixed',
                    str(round(float(target_power) * 100)), timeout=5)
                observed_power = self._measured_tx_power()
                self.log.event('WFD_TX_POWER_APPLIED', requested_dbm=target_power,
                               observed_dbm=observed_power)
                if abs(observed_power - float(target_power)) > 0.11:
                    raise RuntimeError('WFD TX power readback differs from configuration')
            else:
                run(iw, 'phy', 'phy0', 'set', 'txpower', 'auto', timeout=5)
                self.log.event('WFD_TX_POWER_AUTO',
                               observed_dbm=self._measured_tx_power())
            self.control_dir.mkdir(mode=0o700, exist_ok=False)
            name = ('DPGR-' + hashlib.sha256(
                (self.settings.run_id + ':' + self.settings.robot_id).encode()).hexdigest()[:16])
            wpa_text = ('ctrl_interface=' + str(self.control_dir) + '\n'
                        'update_config=' + ('1' if self.cross_run_profile else '0') + '\n'
                        'device_name=' + name + '\n'
                        'device_type=1-0050F204-1\n'
                        'p2p_group_idle=0\n')
            listen_channel = self.cfg.get('experimental_p2p_listen_channel')
            if listen_channel is not None:
                # A bounded experiment only: P2P_FIND freq is an initial scan
                # hint, whereas this sets the peer's advertised Listen channel.
                # Keep it out of the production runtime until radio evidence
                # proves that discovery and GAS replies work in both directions.
                if int(self.cfg.get('frequency_mhz', 0)) != 5200:
                    raise ValueError('experimental Listen channel requires GO at 5200 MHz')
                if int(listen_channel) in (1, 6, 11):
                    reg_class = 81
                elif int(listen_channel) == 40:
                    reg_class = 115
                else:
                    raise ValueError('unsupported experimental Listen channel')
                wpa_text += (f'p2p_listen_reg_class={reg_class}\n'
                             f'p2p_listen_channel={int(listen_channel)}\n')
            if self.cross_run_profile:
                self.wpa_config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                self.wpa_config.parent.chmod(0o700)
                if self.saved_profile.exists():
                    if self.saved_profile.stat().st_mode & 0o077:
                        raise RuntimeError('persistent profile permissions are too broad')
                    saved = self.saved_profile.read_text()
                    # Keep only supplicant network blocks. All run-specific control
                    # settings are rebuilt from the validated current configuration.
                    networks = re.findall(r'(?ms)^network=\{\n.*?^\}\n?', saved)
                    if len(networks) > 1:
                        raise RuntimeError('ambiguous persistent group profile')
                    self.profile_loaded_count = len(networks)
                    if networks:
                        wpa_text += ''.join(networks)
                    self.log.event('WFD_PROFILE_LOADED', network_count=len(networks))
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                             dir=self.wpa_config.parent,
                                             prefix='.wfd-profile-',
                                             delete=False) as stream:
                stream.write(wpa_text)
                stream.flush()
                os.fsync(stream.fileno())
                temporary = Path(stream.name)
            temporary.chmod(0o600)
            os.replace(temporary, self.wpa_config)
            command = ['wpa_supplicant', '-i', 'wlan0', '-D', 'nl80211',
                       '-c', str(self.wpa_config)]
            if self.cfg.get('sd_debug_log', False):
                self.debug_log = self.state / ('wpa-' + self.settings.run_id + '-' +
                                               self.settings.robot_id + '.log')
                self.debug_log.touch(mode=0o600, exist_ok=False)
                command += ['-dd', '-f', str(self.debug_log)]
                self.log.event('WFD_DEBUG_LOG_READY', path=str(self.debug_log))
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            data['supplicant_pid'] = self.process.pid
            self.manifest.write_text(json.dumps(data, indent=2) + '\n')
            _control_ready(str(self.control_dir), 'wlan0', time.monotonic() + 15)
            _control_ready(str(self.control_dir), 'p2p-dev-wlan0', time.monotonic() + 10)
            self.started = True
            self.log.event('WFD_PRIVATE_SUPPLICANT_READY', pid=self.process.pid,
                           frequency_mhz=self.cfg['frequency_mhz'])
            return str(self.control_dir)
        except Exception:
            self.stop()
            raise

    def configure_group(self, role, interface):
        if not self.started or not re.fullmatch(r'p2p-[A-Za-z0-9_.-]+', interface):
            raise RuntimeError('unverified WFD group interface')
        if self.configured_group == (role, interface):
            return '10.77.1.' + str(1 if role == 'GO' else int(self.settings.robot_id[1:]) + 1)
        host = 1 if role == 'GO' else int(self.settings.robot_id[1:]) + 1
        address = f'10.77.1.{host}/24'
        _control_ready(str(self.control_dir), interface, time.monotonic() + 5)
        target_power = self.cfg.get('tx_power_dbm')
        if target_power is not None:
            observed_power = self._measured_tx_power(interface)
            self.log.event('WFD_GROUP_TX_POWER_CONFIRMED', interface=interface,
                           requested_dbm=target_power, observed_dbm=observed_power)
            if abs(observed_power - float(target_power)) > 0.11:
                raise RuntimeError('WFD group TX power differs from configuration')
        if (role == 'GO' and not
                (self.profile_loaded_count and
                 self.cfg.get('cross_run_no_pbc', False))):
            self.arm_wps(interface)
        elif role == 'GO':
            self.log.event('WFD_CROSS_RUN_PBC_DISABLED')
        run('ip', '-4', 'address', 'replace', address, 'dev', interface)
        self.log.event('WFD_IP_READY', role=role, interface=interface,
                       address=address.split('/')[0])
        self.configured_group = (role, interface)
        return address.split('/')[0]

    def arm_wps(self, interface):
        """Open a new PBC window so another client can enrol after the first."""
        if not self.started or self.configured_group not in (None, ('GO', interface)):
            raise RuntimeError('WPS requires the active private GO group')
        from .radio import WpaControl
        control = WpaControl(str(self.control_dir), interface)
        try:
            control.request('WPS_PBC')
        finally:
            control.close()
        self.log.event('WFD_WPS_PBC_ARMED', interface=interface)

    def group_removed(self):
        self.configured_group = None

    def save_profile(self):
        """Persist only a verified P2P group profile; never log credentials."""
        if not self.cross_run_profile or not self.started:
            return False
        from .radio import WpaControl
        for interface in ('p2p-dev-wlan0', 'wlan0'):
            control = None
            try:
                control = WpaControl(str(self.control_dir), interface)
                listing = control.request('LIST_NETWORKS')
                persistent = [row for row in listing.splitlines()[1:]
                              if '[P2P-PERSISTENT]' in row]
                if len(persistent) > 1:
                    # The file belongs to the initial GO. A newly joined GO
                    # must not overwrite it with two ambiguous credentials.
                    self.log.event('WFD_PROFILE_SAVE_SKIPPED_MULTIPLE',
                                   network_count=len(persistent))
                    return False
                if control.request('SAVE_CONFIG') == 'OK':
                    count = len(re.findall(r'(?m)^network=\{',
                                           self.wpa_config.read_text()))
                    if count == 1:
                        self.wpa_config.chmod(0o600)
                        with tempfile.NamedTemporaryFile(
                                mode='w', encoding='utf-8',
                                dir=self.saved_profile.parent,
                                prefix='.profile-save-', delete=False) as stream:
                            stream.write(self.wpa_config.read_text())
                            stream.flush()
                            os.fsync(stream.fileno())
                            temporary = Path(stream.name)
                        temporary.chmod(0o600)
                        os.replace(temporary, self.saved_profile)
                        self.log.event('WFD_PROFILE_SAVED', network_count=count)
                        return True
            except (OSError, RuntimeError, TimeoutError):
                pass
            finally:
                if control:
                    control.close()
        self.log.event('WFD_PROFILE_SAVE_FAILED')
        return False

    def stop(self):
        self.save_profile()
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
        if self.cross_run_profile:
            self.wpa_config.unlink(missing_ok=True)
        if self.manifest.exists():
            subprocess.run(['/usr/bin/python3', str(RESTORE), str(self.manifest)],
                           capture_output=True, text=True, timeout=90, check=False)
        self.started = False
