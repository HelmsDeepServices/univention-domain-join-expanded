#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import re
import shutil
import socket
import subprocess
import time
from typing import Callable, List, Optional, Tuple

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')
debug_logger = logging.getLogger('debugging')

BLOCK_KEY = 'ntp'

# The original univention-domain-join script wrote its NTP server as a block with
# this marker. Strip it when writing our own block so migrating a machine joined
# by the old script does not leave two NTP server lines behind.
LEGACY_MARKER = 'UCS NTP managed by univention-domain-join'
_LEGACY_BLOCK_RE = re.compile(
    r'^#+ *BEGIN UCS NTP managed by univention-domain-join\b.*?^#+ *END UCS NTP managed by univention-domain-join\b[^\n]*\n?',
    re.DOTALL | re.MULTILINE,
)


def _strip_legacy_ntp_block(content: str) -> str:
    return _LEGACY_BLOCK_RE.sub('', content)


class NtpConfigurationException(Exception):
    pass


def _command_exists(name: str) -> bool:
    return shutil.which(name) is not None


def _run(command: List[str], check: bool = True, timeout: Optional[int] = None) -> subprocess.CompletedProcess:
    debug_logger.debug('Running %r', command)
    try:
        process = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise NtpConfigurationException('The command %r could not be found.' % (command[0],))
    except subprocess.TimeoutExpired:
        raise NtpConfigurationException('The command %r timed out.' % (' '.join(command),))
    output = process.stdout.decode('utf-8', 'replace') if process.stdout else ''
    debug_logger.debug('%r returned %d: %s', command, process.returncode, output)
    if check and process.returncode != 0:
        raise NtpConfigurationException(
            'The command %r failed: %s' % (' '.join(command), output.strip())
        )
    return process


def _service_is_active(service: str) -> bool:
    if not _command_exists('systemctl'):
        return False
    try:
        process = subprocess.run(
            ['systemctl', 'is-active', '--quiet', service],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, OSError):
        return False
    return process.returncode == 0


def _unit_exists(service: str) -> bool:
    if not _command_exists('systemctl'):
        return False
    try:
        process = subprocess.run(
            ['systemctl', 'cat', '%s.service' % (service,)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (FileNotFoundError, OSError):
        return False
    return process.returncode == 0


def _find_unit(services: Tuple[str, ...]) -> Optional[str]:
    for service in services:
        if _unit_exists(service):
            return service
    return None


def _restart_service(services: Tuple[str, ...]) -> str:
    service = _find_unit(services)
    if service is not None:
        _run(['systemctl', 'restart', service])
        return service
    if _command_exists('service'):
        for name in services:
            process = _run(['service', name, 'restart'], check=False)
            if process.returncode == 0:
                return name
    raise NtpConfigurationException(
        'None of the time synchronization services %s could be restarted.' % (', '.join(services),)
    )


def _wait_for(predicate: Callable[[], bool], timeout: int, interval: float = 1.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def ntp_server_responds(host: str, timeout: float = 3.0, port: int = 123) -> bool:
    # Send a minimal NTP client request (48 bytes, first byte 0x1B) and wait
    # for a reply, to verify the server is reachable on UDP/123.
    request = b'\x1b' + b'\x00' * 47
    try:
        addresses = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_DGRAM)
    except (socket.gaierror, UnicodeError):
        return False
    for family, socktype, proto, _canonname, sockaddr in addresses:
        try:
            with socket.socket(family, socktype, proto) as sock:
                sock.settimeout(timeout)
                sock.sendto(request, sockaddr)
                data, _ = sock.recvfrom(48)
                if len(data) >= 48:
                    return True
        except (socket.timeout, OSError):
            continue
    return False


def _target_addresses(host: str) -> List[str]:
    # The daemon status commands print IP addresses (`-n`), so compare against
    # the resolved addresses of the configured server. This makes verification
    # work whether the user passed an IP address or a hostname.
    addresses: List[str] = [host]
    try:
        for info in socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_DGRAM):
            address = str(info[4][0])
            if address not in addresses:
                addresses.append(address)
    except (socket.gaierror, UnicodeError):
        pass
    return addresses


_STATUS_CHARS = '^=#*+-x~?.o '


def _line_matches_target(line: str, targets: List[str]) -> bool:
    for token in line.split():
        if token in targets or token.lstrip(_STATUS_CHARS) in targets:
            return True
    return False


def _synchronize_time_with_ntpdate(dc_ip: str) -> None:
    if not _command_exists('ntpdate'):
        userinfo_logger.warning(
            'ntpdate is not installed, skipping the one-time time synchronization with the DC.'
        )
        return
    process = _run(['ntpdate', '-b', '-u', '-t', '5', dc_ip], check=False)
    if process.returncode != 0:
        output = process.stdout.decode('utf-8', 'replace').strip() if process.stdout else ''
        userinfo_logger.warning(
            'The one-time time synchronization with %s via ntpdate failed: %s' % (dc_ip, output)
        )


class BaseNtpConfigurator(object):
    name = ''
    services: Tuple[str, ...] = ()
    binaries: Tuple[str, ...] = ()

    def config_path(self) -> Optional[str]:
        raise NotImplementedError()

    def has_config_file(self) -> bool:
        path = self.config_path()
        if not path:
            return False
        return os.path.isfile(path)

    def files_to_backup(self) -> List[str]:
        path = self.config_path()
        if path and os.path.isfile(path):
            return [path]
        return []

    def is_installed(self) -> bool:
        return any(_command_exists(binary) for binary in self.binaries) or self.has_config_file()

    def is_active(self) -> bool:
        return any(_service_is_active(service) for service in self.services)

    def backup(self, backup_dir: str) -> None:
        from shutil import copyfile
        for path in self.files_to_backup():
            if os.path.isfile(path):
                destination = os.path.join(backup_dir, path.lstrip('/'))
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                copyfile(path, destination)

    def write_config(self, context: JoinContext, dc_ip: str) -> None:
        raise NotImplementedError()

    def remove_config(self, context: JoinContext) -> None:
        raise NotImplementedError()

    def sync_now(self, dc_ip: str) -> None:
        raise NotImplementedError()


class ChronyConfigurator(BaseNtpConfigurator):
    name = 'chrony'
    services = ('chrony', 'chronyd')
    binaries = ('chronyd', 'chronyc')
    candidate_configs = ('/etc/chrony/chrony.conf', '/etc/chrony.conf')

    def _existing_config(self) -> Optional[str]:
        for path in self.candidate_configs:
            if os.path.isfile(path):
                return path
        return None

    def config_path(self) -> str:
        existing = self._existing_config()
        if existing:
            return existing
        if os.path.isdir('/etc/chrony'):
            return '/etc/chrony/chrony.conf'
        return '/etc/chrony.conf'

    def _find_dropin(self) -> Optional[str]:
        config = self._existing_config()
        if not config:
            return None
        with open(config) as config_file:
            for line in config_file:
                stripped = line.strip()
                if not stripped or stripped.startswith('#'):
                    continue
                match = re.match(r'^(sourcedir|confdir)\s+(\S+)', stripped)
                if match:
                    directory = match.group(2)
                    if not directory.startswith('/etc/'):
                        continue
                    extension = '.sources' if match.group(1) == 'sourcedir' else '.conf'
                    return os.path.join(directory, '90-ucs-ntp%s' % (extension,))
        return None

    def files_to_backup(self) -> List[str]:
        files = [path for path in self.candidate_configs if os.path.isfile(path)]
        dropin = self._find_dropin()
        if dropin and os.path.isfile(dropin):
            files.append(dropin)
        return files

    def write_config(self, context: JoinContext, dc_ip: str) -> None:
        server_line = 'server %s iburst prefer' % (dc_ip,)
        dropin = self._find_dropin()
        if dropin:
            with context.files.feature('ntp'):
                context.files.rewrite(
                    self.config_path(),
                    _strip_legacy_ntp_block,
                    description='Remove legacy NTP block from %s' % (self.config_path(),),
                )
                context.files.write_file(
                    dropin,
                    '# BEGIN UCS NTP managed by univention-domain-join-expanded (%s)\n%s\n'
                    '# END UCS NTP managed by univention-domain-join-expanded (%s)\n'
                    % (BLOCK_KEY, server_line, BLOCK_KEY),
                    backup=dropin,
                )
            return
        path = self.config_path()
        with context.files.feature('ntp'):
            context.files.rewrite(
                path,
                _strip_legacy_ntp_block,
                description='Remove legacy NTP block from %s' % (path,),
            )
            context.files.write_block(path, BLOCK_KEY, [server_line])

    def remove_config(self, context: JoinContext) -> None:
        dropin = self._find_dropin()
        with context.files.feature('ntp'):
            if dropin:
                context.files.remove_file(dropin, description='Remove chrony drop-in %s' % (dropin,))
            context.files.remove_block(self.config_path(), BLOCK_KEY)

    def _selected_target(self, dc_ip: str) -> bool:
        # `chronyc -n sources` prints one line per source; the currently
        # selected source is marked with a leading '^*'.
        targets = _target_addresses(dc_ip)
        process = _run(['chronyc', '-n', 'sources'], check=False)
        if process.returncode != 0 or not process.stdout:
            return False
        for line in process.stdout.decode('utf-8', 'replace').splitlines():
            if line.startswith('^*') and _line_matches_target(line, targets):
                return True
        return False

    def sync_now(self, dc_ip: str) -> None:
        _restart_service(self.services)
        _run(['chronyc', 'makestep'], check=False)
        _wait_for(lambda: self._selected_target(dc_ip), timeout=30)
        if not self._selected_target(dc_ip):
            raise NtpConfigurationException(
                'chrony was configured to use %s, but it is not the selected time source. '
                'Please make sure the DC is reachable on UDP port 123 or use --no-ntp-update.' % (dc_ip,)
            )


class NtpdConfigurator(BaseNtpConfigurator):
    name = 'ntpd'
    binaries = ('ntpd',)
    services: Tuple[str, ...] = ('ntp', 'ntpd')

    def __init__(self) -> None:
        if os.path.isfile('/etc/ntpsec/ntp.conf'):
            self.name = 'ntpsec'
            self._config = '/etc/ntpsec/ntp.conf'
            self.services = ('ntpsec',)
        else:
            self._config = '/etc/ntp.conf'
            self.services = ('ntp', 'ntpd', 'ntpsec')

    def config_path(self) -> str:
        return self._config

    def write_config(self, context: JoinContext, dc_ip: str) -> None:
        path = self.config_path()
        with context.files.feature('ntp'):
            context.files.rewrite(
                path,
                _strip_legacy_ntp_block,
                description='Remove legacy NTP block from %s' % (path,),
            )
            context.files.write_block(path, BLOCK_KEY, ['server %s iburst prefer' % (dc_ip,)])

    def remove_config(self, context: JoinContext) -> None:
        with context.files.feature('ntp'):
            context.files.remove_block(self.config_path(), BLOCK_KEY)

    def _selected_target(self, dc_ip: str) -> bool:
        # `ntpq -n -p` prints peers; the tally code is the first character:
        # '*' = system peer, '+' = candidate selected for combining. Both mean
        # ntpd accepted the source as valid. With the 'prefer' option it will
        # become the system peer once the clock discipline loop promotes it.
        targets = _target_addresses(dc_ip)
        process = _run(['ntpq', '-n', '-p'], check=False)
        if process.returncode != 0 or not process.stdout:
            return False
        for line in process.stdout.decode('utf-8', 'replace').splitlines():
            if line[:1] in ('*', '+') and _line_matches_target(line, targets):
                return True
        return False

    def sync_now(self, dc_ip: str) -> None:
        service = _find_unit(self.services)
        if service is not None:
            _run(['systemctl', 'stop', service], check=False)
        # `ntpd -gq` steps the clock once and exits; this is the critical part
        # for Kerberos, and it is independent of how quickly the daemon settles.
        _run(['ntpd', '-gq', '-c', self.config_path()], timeout=60)
        if service is not None:
            _run(['systemctl', 'start', service])
        else:
            _restart_service(self.services)
        # ntpd converges much more slowly than chrony/timesyncd, so wait longer.
        _wait_for(lambda: self._selected_target(dc_ip), timeout=90)
        if not self._selected_target(dc_ip):
            userinfo_logger.debug('ntpq output:\n%s', _run(['ntpq', '-n', '-p'], check=False).stdout.decode('utf-8', 'replace'))
            raise NtpConfigurationException(
                '%s was configured to use %s, but it is not a selectable time source. '
                'Please make sure the DC is reachable on UDP port 123 or use --no-ntp-update.' % (self.name, dc_ip)
            )


class TimesyncdConfigurator(BaseNtpConfigurator):
    name = 'systemd-timesyncd'
    services = ('systemd-timesyncd',)
    binaries = ('systemd-timesyncd',)
    main_config = '/etc/systemd/timesyncd.conf'
    dropin = '/etc/systemd/timesyncd.conf.d/50-ucs-ntp.conf'

    def config_path(self) -> str:
        return self.main_config

    def files_to_backup(self) -> List[str]:
        files = []
        if os.path.isfile(self.main_config):
            files.append(self.main_config)
        if os.path.isfile(self.dropin):
            files.append(self.dropin)
        return files

    def is_installed(self) -> bool:
        if os.path.isfile(self.main_config):
            return True
        if os.path.isfile('/lib/systemd/system/systemd-timesyncd.service'):
            return True
        if os.path.isfile('/usr/lib/systemd/system/systemd-timesyncd.service'):
            return True
        return _command_exists('timedatectl') and _unit_exists('systemd-timesyncd')

    def _existing_servers(self) -> Tuple[List[str], List[str]]:
        ntp_servers: List[str] = []
        fallback_servers: List[str] = []
        if os.path.isfile(self.main_config):
            with open(self.main_config) as config_file:
                for line in config_file:
                    stripped = line.strip()
                    if not stripped or stripped.startswith('#') or '=' not in stripped:
                        continue
                    key, value = stripped.split('=', 1)
                    if key.strip() == 'NTP':
                        ntp_servers = value.split()
                    elif key.strip() == 'FallbackNTP':
                        fallback_servers = value.split()
        return ntp_servers, fallback_servers

    def write_config(self, context: JoinContext, dc_ip: str) -> None:
        ntp_servers, fallback_servers = self._existing_servers()
        servers = [dc_ip] + [server for server in ntp_servers if server != dc_ip]
        lines = ['[Time]', 'NTP=%s' % (' '.join(servers),)]
        if fallback_servers:
            lines.append('FallbackNTP=%s' % (' '.join(fallback_servers),))
        with context.files.feature('ntp'):
            context.files.write_file(self.dropin, '\n'.join(lines) + '\n', backup=self.dropin)

    def remove_config(self, context: JoinContext) -> None:
        with context.files.feature('ntp'):
            context.files.remove_file(self.dropin, description='Remove systemd-timesyncd drop-in %s' % (self.dropin,))

    def _selected_target(self, dc_ip: str) -> bool:
        if not _command_exists('timedatectl'):
            return False
        targets = _target_addresses(dc_ip)
        process = _run(['timedatectl', 'show-timesync', '--property=ServerAddress'], check=False)
        if process.returncode != 0 or not process.stdout:
            return False
        output = process.stdout.decode('utf-8', 'replace')
        for line in output.splitlines():
            if line.startswith('ServerAddress=') and line.split('=', 1)[1].strip() in targets:
                return True
        return False

    def sync_now(self, dc_ip: str) -> None:
        _restart_service(self.services)
        _wait_for(lambda: self._selected_target(dc_ip), timeout=40)
        if not self._selected_target(dc_ip):
            raise NtpConfigurationException(
                'systemd-timesyncd was configured to use %s, but it is not the selected time source. '
                'Please make sure the DC is reachable on UDP port 123 or use --no-ntp-update.' % (dc_ip,)
            )


_DETECTED_CONFIGURATOR: Optional[BaseNtpConfigurator] = None
_DETECTION_DONE = False


def detect_ntp_configurator() -> Optional[BaseNtpConfigurator]:
    global _DETECTED_CONFIGURATOR, _DETECTION_DONE
    if _DETECTION_DONE:
        return _DETECTED_CONFIGURATOR
    candidates: List[BaseNtpConfigurator] = [
        ChronyConfigurator(),
        NtpdConfigurator(),
        TimesyncdConfigurator(),
    ]
    active = [candidate for candidate in candidates if candidate.is_active()]
    if len(active) > 1:
        userinfo_logger.warning(
            'Multiple time synchronization services are active (%s). Using %s.'
            % (', '.join(candidate.name for candidate in active), active[0].name)
        )
    if active:
        _DETECTED_CONFIGURATOR = active[0]
    else:
        installed = [candidate for candidate in candidates if candidate.is_installed()]
        _DETECTED_CONFIGURATOR = installed[0] if installed else None
    _DETECTION_DONE = True
    if _DETECTED_CONFIGURATOR is not None:
        userinfo_logger.info(
            'Detected time synchronization service: %s' % (_DETECTED_CONFIGURATOR.name,)
        )
    else:
        userinfo_logger.warning(
            'No supported time synchronization service (chrony, ntpd, ntpsec or systemd-timesyncd) '
            'was detected.'
        )
    return _DETECTED_CONFIGURATOR


class NtpConfigurator(object):
    def __init__(self) -> None:
        self._configurator: Optional[BaseNtpConfigurator] = None
        self._detected = False

    def _get(self) -> Optional[BaseNtpConfigurator]:
        if not self._detected:
            self._configurator = detect_ntp_configurator()
            self._detected = True
        return self._configurator

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        configurator = self._get()
        if configurator is not None and not context.read_only:
            configurator.backup(context.ensure_backup_dir())

    @execute_as_root
    def configure_time_sync(self, context: JoinContext) -> None:
        if not context.configure_ntp:
            self.revert_time_sync(context)
            return
        dc_ip = context.dc_host
        configurator = self._get()
        if configurator is None:
            userinfo_logger.warning(
                'Falling back to a one-time time synchronization with the DC via ntpdate.'
            )
            if not context.read_only:
                _synchronize_time_with_ntpdate(dc_ip)
            return
        if context.read_only:
            configurator.write_config(context, dc_ip)
            return
        if not ntp_server_responds(dc_ip):
            message = (
                'The NTP server %s does not respond on UDP port 123, so time synchronization '
                'cannot be configured. Please make sure the DC is reachable on UDP port 123 or '
                'use --no-ntp-update.' % (dc_ip,)
            )
            if context.ntp_required:
                raise NtpConfigurationException(message)
            userinfo_logger.warning(message + ' Continuing because ntp_required is false.')
            return
        userinfo_logger.info(
            'Configuring %s to use the UCS DC (%s) as the preferred NTP server.' % (configurator.name, dc_ip)
        )
        configurator.write_config(context, dc_ip)
        configurator.sync_now(dc_ip)
        userinfo_logger.info(
            'Time synchronization with the DC (%s) via %s is configured.' % (dc_ip, configurator.name)
        )

    @execute_as_root
    def revert_time_sync(self, context: JoinContext) -> None:
        configurator = self._get()
        if configurator is None:
            return
        before = context.files.changed
        configurator.remove_config(context)
        if context.files.changed and not before:
            userinfo_logger.info('Removed UCS NTP configuration from %s', configurator.name)
