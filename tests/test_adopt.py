# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for --adopt state reconstruction from an already joined machine."""

import pytest

from univention_domain_join import adopt
from univention_domain_join.config import JoinConfig
from univention_domain_join.state import MachineState

SSSD = """\
[sssd]
config_file_version = 2
services = nss, pam, sudo
domains = AD.EXAMPLE.COM

[domain/AD.EXAMPLE.COM]
auth_provider = krb5
krb5_realm = AD.EXAMPLE.COM
krb5_server = ucs.example.com
krb5_kpasswd = ucs.example.com
id_provider = ldap
ldap_uri = ldap://ucs.example.com:7389
ldap_search_base = dc=ad,dc=example,dc=com
ldap_default_bind_dn = cn=client,cn=computers,dc=ad,dc=example,dc=com
ldap_default_authtok_type = password
ldap_default_authtok = secret
ldap_sudo_search_base = cn=sudo-ldap,cn=univention,dc=ad,dc=example,dc=com
access_provider = ldap
ldap_access_filter = (memberOf=cn=admins,cn=groups,dc=ad,dc=example,dc=com)
"""


@pytest.fixture
def fake_machine(tmp_path, monkeypatch):
    paths = {
        'SSSD_CONF': tmp_path / 'sssd.conf',
        'NSSWITCH': tmp_path / 'nsswitch.conf',
        'SSHD_CONFIG': tmp_path / 'sshd_config',
        'LDAP_KEYS': tmp_path / 'ldap-keys.sh',
        'SUDO_WRAPPER': tmp_path / 'sudo',
        'NTP_DROPIN': tmp_path / 'timesyncd.conf',
        'RESOLVCONF_BASE': tmp_path / 'resolv.conf.d-base',
        'DISPLAY_MANAGER': tmp_path / 'default-display-manager',
    }
    for name, path in paths.items():
        monkeypatch.setattr(adopt, name, str(path))
    monkeypatch.setattr(adopt, 'CHRONY_CONFIGS', ())
    monkeypatch.setattr(adopt, 'NTPD_CONFIGS', ())
    paths['SSSD_CONF'].write_text(SSSD)
    return paths


def test_reconstructs_machine_dn_and_domain(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    config, state = adopt.detect(JoinConfig())
    assert config.domain == 'ad.example.com'
    assert state.machine_dn == 'cn=client,cn=computers,dc=ad,dc=example,dc=com'
    assert state.ucr_variables['ldap_base'] == 'dc=ad,dc=example,dc=com'
    assert state.ucr_variables['kerberos_realm'] == 'AD.EXAMPLE.COM'


def test_detects_sudo_and_login_filter(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    config, _ = adopt.detect(JoinConfig())
    assert config.config_sudo is True
    assert config.login_filter == '(memberOf=cn=admins,cn=groups,dc=ad,dc=example,dc=com)'


def test_samba_dc_detection(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    # kpasswd differs from ldap_server_name -> not a Samba DC, master is kpasswd.
    sssd = fake_machine['SSSD_CONF']
    sssd.write_text(SSSD.replace('krb5_kpasswd = ucs.example.com', 'krb5_kpasswd = master.example.com'))
    _, state = adopt.detect(JoinConfig())
    assert state.is_samba_dc is False
    assert state.ucr_variables['ldap_master'] == 'master.example.com'

    sssd.write_text(SSSD)
    _, state = adopt.detect(JoinConfig())
    assert state.is_samba_dc is True
    assert state.ucr_variables['ldap_master'] == ''


def test_detects_ssh_and_sudo_wrapper(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    fake_machine['SSHD_CONFIG'].write_text('AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh\n')
    fake_machine['SUDO_WRAPPER'].write_text('#!/bin/bash\nexec /usr/bin/sudo.ws "$@"\n')
    config, _ = adopt.detect(JoinConfig())
    assert config.config_ssh is True
    assert config.install_sudo_wrapper is True


def test_detects_ntp_and_dns(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    fake_machine['NTP_DROPIN'].write_text('[Time]\nNTP=10.0.0.4\n')
    fake_machine['RESOLVCONF_BASE'].write_text('# BEGIN UCS domain join (dns)\nnameserver 10.0.0.4\n# END UCS domain join (dns)\n')
    config, _ = adopt.detect(JoinConfig())
    assert config.configure_ntp is True
    assert config.force_ucs_dns is True


def test_login_manager_reflects_display_manager(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    config, _ = adopt.detect(JoinConfig())
    assert config.configure_login_manager is False
    fake_machine['DISPLAY_MANAGER'].write_text('/usr/sbin/gdm3\n')
    config, _ = adopt.detect(JoinConfig())
    assert config.configure_login_manager is True


def test_missing_sssd_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(adopt, 'SSSD_CONF', str(tmp_path / 'missing'))
    with pytest.raises(adopt.AdoptError):
        adopt.detect(JoinConfig())


def test_sssd_without_bind_dn_raises(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    fake_machine['SSSD_CONF'].write_text(
        '[sssd]\ndomains = X\n[domain/X]\nldap_search_base = dc=x,dc=com\n'
    )
    with pytest.raises(adopt.AdoptError):
        adopt.detect(JoinConfig())


def test_adopt_keeps_cached_values(fake_machine, monkeypatch):
    monkeypatch.setattr(adopt.state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fingerprint')
    existing = MachineState(ucr_variables={'nameserver1': '10.0.0.4', 'domainname': 'old'})
    config, state = adopt.adopt(JoinConfig(), existing)
    assert state.ucr_variables['nameserver1'] == '10.0.0.4'
    # detected value wins over the stale cached one
    assert state.ucr_variables['domainname'] == 'ad.example.com'
