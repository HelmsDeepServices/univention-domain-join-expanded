#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Reconstruct configuration and state for an already joined machine.

``--adopt`` inspects the local files written by a previous join (``sssd.conf``,
``krb5.conf``, ``nsswitch.conf``, ``sshd_config``, ``machine.secret`` and the
managed blocks) and synthesizes the configuration plus the cached DC state.
It never contacts the DC and never rotates ``/etc/machine.secret``.

The result is a machine that the engine treats as managed from that point on:
``--check`` and a normal re-run converge it without administrator credentials.
"""

import configparser
import logging
import os
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

from univention_domain_join import config as config_module
from univention_domain_join import state as state_module
from univention_domain_join.utils.managed import has_block

userinfo_logger = logging.getLogger('userinfo')

SSSD_CONF = '/etc/sssd/sssd.conf'
NSSWITCH = '/etc/nsswitch.conf'
SSHD_CONFIG = '/etc/ssh/sshd_config'
LDAP_CONF_CANDIDATES = ('/etc/ldap/ldap.conf', '/etc/openldap/ldap.conf')
DISPLAY_MANAGER = '/etc/X11/default-display-manager'
LDAP_KEYS = '/usr/local/bin/ldap-keys.sh'
SUDO_WRAPPER = '/usr/local/bin/sudo'
NTP_DROPIN = '/etc/systemd/timesyncd.conf.d/50-ucs-ntp.conf'
CHRONY_CONFIGS = ('/etc/chrony/chrony.conf', '/etc/chrony.conf')
NTPD_CONFIGS = ('/etc/ntp.conf', '/etc/ntpsec/ntp.conf')
RESOLVCONF_BASE = '/etc/resolvconf/resolv.conf.d/base'


class AdoptError(Exception):
    """The machine does not look like it was joined, or the state is unreadable."""


def _read_text(path: str) -> str:
    try:
        with open(path, encoding='utf-8') as handle:
            return handle.read()
    except OSError:
        return ''


def _domain_from_base(ldap_base: str) -> str:
    parts = [part[3:] for part in ldap_base.split(',') if part.lower().startswith('dc=')]
    return '.'.join(parts)


def parse_sssd_conf(path: Optional[str] = None) -> Dict[str, Any]:
    """Extract the values the engine needs from ``sssd.conf``.

    Raises :class:`AdoptError` when the file is missing or has no domain
    section, which means the machine is not (recognisably) joined.
    """
    path = path or SSSD_CONF
    if not os.path.isfile(path):
        raise AdoptError(
            '%s does not exist, so this machine does not appear to be joined.' % (path,)
        )
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read(path)
    except configparser.Error as exc:
        raise AdoptError('Could not parse %s: %s' % (path, exc))

    realm = ''
    if parser.has_section('sssd'):
        domains = parser.get('sssd', 'domains', fallback='').split(',')
        realm = domains[0].strip() if domains else ''

    for section in parser.sections():
        if not section.startswith('domain/'):
            continue
        realm = realm or section.split('/', 1)[1]
        ldap_uri = parser.get(section, 'ldap_uri', fallback='')
        ldap_server_name = urlparse(ldap_uri).hostname or '' if ldap_uri else ''
        values: Dict[str, Any] = {
            'kerberos_realm': realm,
            'ldap_server_name': ldap_server_name,
            'ldap_base': parser.get(section, 'ldap_search_base', fallback=''),
            'machine_dn': parser.get(section, 'ldap_default_bind_dn', fallback=''),
            'kpasswd': parser.get(section, 'krb5_kpasswd', fallback=''),
            'kdc': parser.get(section, 'krb5_server', fallback=''),
            'config_sudo': parser.has_option(section, 'ldap_sudo_search_base'),
            'login_filter': parser.get(section, 'ldap_access_filter', fallback=''),
        }
        if not values['machine_dn']:
            raise AdoptError(
                '%s has no ldap_default_bind_dn; the machine object cannot be reconstructed.' % (path,)
            )
        return values
    raise AdoptError('%s has no [domain/...] section; the machine does not appear to be joined.' % (path,))


def _sudoers_uses_sss(path: str = NSSWITCH) -> bool:
    for line in _read_text(path).splitlines():
        stripped = line.strip()
        if stripped.startswith('sudoers:') and 'sss' in stripped.split():
            return True
    return False


def _ssh_configured() -> bool:
    if has_block(SSHD_CONFIG, 'ssh'):
        return True
    if 'AuthorizedKeysCommand' in _read_text(SSHD_CONFIG):
        return True
    return os.path.exists(LDAP_KEYS)


def _sudo_wrapper_installed() -> bool:
    return 'sudo.ws' in _read_text(SUDO_WRAPPER)


def _ntp_configured() -> bool:
    if os.path.isfile(NTP_DROPIN):
        return True
    for path in CHRONY_CONFIGS + NTPD_CONFIGS:
        if has_block(path, 'ntp'):
            return True
        # The original script wrote a differently worded marker:
        #   # BEGIN UCS NTP managed by univention-domain-join
        # Recognise it so adopt detects an existing NTP configuration.
        if 'UCS NTP managed by univention-domain-join' in _read_text(path):
            return True
    return False


def _dns_configured() -> bool:
    return has_block(RESOLVCONF_BASE, 'dns')


def detect(config: config_module.JoinConfig) -> Tuple[config_module.JoinConfig, state_module.MachineState]:
    """Return the adopted ``(config, state)`` for this machine."""
    values = parse_sssd_conf()

    ldap_base = values['ldap_base']
    domain = config.domain or _domain_from_base(ldap_base)
    ldap_server_name = values['ldap_server_name']
    kpasswd = values['kpasswd']

    # krb5_kpasswd equals the DC hostname on a Samba DC; otherwise it is the
    # UCS master. Reconstructing this makes the rendered files match exactly.
    is_samba_dc = bool(kpasswd) and kpasswd == ldap_server_name
    ldap_master = '' if is_samba_dc else kpasswd

    dc_ip = config.dc_ip
    if not dc_ip:
        try:
            from univention_domain_join.utils.domain import get_master_ip_through_dns
            dc_ip = get_master_ip_through_dns(domain) if domain else ''
        except Exception:  # noqa: BLE001 - DNS is best effort during adopt
            dc_ip = ''
    dc_ip = dc_ip or ldap_server_name

    config.domain = domain
    config.dc_ip = dc_ip
    config.config_sudo = bool(values['config_sudo']) or _sudoers_uses_sss()
    config.login_filter = values['login_filter']
    config.config_ssh = _ssh_configured()
    config.install_sudo_wrapper = _sudo_wrapper_installed()
    config.configure_login_manager = os.path.isfile(DISPLAY_MANAGER)
    config.configure_ntp = _ntp_configured()
    config.force_ucs_dns = _dns_configured()

    machine_state = state_module.MachineState(
        joined=True,
        machine_dn=values['machine_dn'],
        is_samba_dc=is_samba_dc,
        machine_secret_fingerprint=state_module.machine_secret_fingerprint(),
        config_schema_version=config.schema_version,
        ucr_variables={
            'domainname': domain,
            'ldap_base': ldap_base,
            'ldap_server_name': ldap_server_name,
            'ldap_master': ldap_master,
            'kerberos_realm': values['kerberos_realm'],
            'dc_ip': dc_ip,
        },
    )
    machine_state.applied_config = config.to_dict()
    return config, machine_state


def adopt(
    config: config_module.JoinConfig,
    existing_state: Optional[state_module.MachineState] = None,
) -> Tuple[config_module.JoinConfig, state_module.MachineState]:
    """Detect and validate the adopted state, keeping any cached values."""
    config, machine_state = detect(config)
    if existing_state is not None:
        # Keep cached values the detection could not reconstruct.
        for key, value in existing_state.ucr_variables.items():
            machine_state.ucr_variables.setdefault(key, value)
    config.validate()
    return config, machine_state
