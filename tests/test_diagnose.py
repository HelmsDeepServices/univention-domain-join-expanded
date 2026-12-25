# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the read-only diagnose command and the TUI DC-IP fix."""

from univention_domain_join import diagnose
from univention_domain_join.config import JoinConfig
from univention_domain_join.state import MachineState


def test_diagnose_reports_missing_secret(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: None)
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {})
    result = diagnose.diagnose(JoinConfig(domain='example.com'), MachineState())
    assert result.ok is False
    assert any('machine.secret' in name and not ok for name, ok, _ in result.checks)


def test_diagnose_flags_authtok_mismatch(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: 'REAL')
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {
        'ldap_default_bind_dn': 'cn=host,cn=computers,dc=x,dc=com',
        'ldap_default_authtok': 'STALE',
        'ldap_search_base': 'dc=x,dc=com',
        'ldap_uri': 'ldap://dc.x.com:7389',
    })
    result = diagnose.diagnose(JoinConfig(domain='x.com'), MachineState())
    names = {name: ok for name, ok, _ in result.checks}
    assert names.get('sssd.conf authtok matches machine.secret') is False


def test_diagnose_ok_when_bind_succeeds(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: 'S')
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {
        'ldap_default_bind_dn': 'cn=host,cn=computers,dc=x,dc=com',
        'ldap_default_authtok': 'S',
        'ldap_search_base': 'dc=x,dc=com',
        'ldap_uri': 'ldap://dc.x.com:7389',
    })
    monkeypatch.setattr(diagnose, '_ldapsearch', lambda *a, **k: (0, 'dn: cn=host'))
    import socket
    monkeypatch.setattr(socket, 'getaddrinfo', lambda *a, **k: [(2, 1, 6, '', ('10.0.0.1', 7389))])
    result = diagnose.diagnose(JoinConfig(domain='x.com'), MachineState())
    assert result.ok is True


def test_diagnose_bind_failure(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: 'S')
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {
        'ldap_default_bind_dn': 'cn=host,cn=computers,dc=x,dc=com',
        'ldap_default_authtok': 'S',
        'ldap_search_base': 'dc=x,dc=com',
        'ldap_uri': 'ldap://dc.x.com:7389',
    })
    monkeypatch.setattr(diagnose, '_ldapsearch', lambda *a, **k: (49, 'ldap_bind: Invalid credentials'))
    result = diagnose.diagnose(JoinConfig(domain='x.com'), MachineState())
    assert result.ok is False
    assert any('Invalid credentials' in detail for _n, ok, detail in result.checks if not ok)


def test_diagnose_user_filter_match(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: 'S')
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {
        'ldap_default_bind_dn': 'cn=host,cn=computers,dc=x,dc=com',
        'ldap_default_authtok': 'S',
        'ldap_search_base': 'dc=x,dc=com',
        'ldap_uri': 'ldap://dc.x.com:7389',
        'ldap_access_filter': '(memberOf=cn=g,dc=x,dc=com)',
    })
    monkeypatch.setattr(
        diagnose, '_ldapsearch',
        lambda *a, **k: (0, 'dn: uid=bob\nuid: bob\nuidNumber: 1001\ngidNumber: 1001'),
    )
    result = diagnose.diagnose(JoinConfig(domain='x.com'), MachineState(), user='bob')
    names = {name: ok for name, ok, _ in result.checks}
    assert names.get("SSSD can resolve user 'bob' (objectClass=posixAccount)") is True
    assert names.get("user 'bob' has uidNumber/gidNumber (required for id)") is True
    assert names.get("user 'bob' matches login filter") is True


def test_diagnose_flags_missing_posix_attributes(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: 'S')
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {
        'ldap_default_bind_dn': 'cn=host,cn=computers,dc=x,dc=com',
        'ldap_default_authtok': 'S',
        'ldap_search_base': 'dc=x,dc=com',
        'ldap_uri': 'ldap://dc.x.com:7389',
    })
    monkeypatch.setattr(diagnose, '_ldapsearch', lambda *a, **k: (0, 'dn: uid=bob\nuid: bob'))
    result = diagnose.diagnose(JoinConfig(domain='x.com'), MachineState(), user='bob')
    names = {name: ok for name, ok, _ in result.checks}
    assert names.get("user 'bob' has uidNumber/gidNumber (required for id)") is False


def test_sssd_status_offline(monkeypatch):
    class R:
        def __init__(self, rc, out=b''):
            self.returncode = rc
            self.stdout = out

    def fake_run(cmd, **k):
        if cmd[:2] == ['systemctl', 'is-active']:
            return R(0, b'active')
        return R(0, b'Online status: Offline')
    monkeypatch.setattr(diagnose.subprocess, 'run', fake_run)
    ok, detail = diagnose.sssd_status()
    assert ok is False


def test_tui_prompt_target_keeps_domain_when_ip_changes():
    from univention_domain_join import tui

    class D:
        def __init__(self, value):
            self.value = value

        def inputbox(self, *a, **k):
            return self.value

    config = JoinConfig(domain='ad.example.com', dc_ip='10.0.0.1')
    out = tui.prompt_target(D('10.0.0.2'), config)
    assert out.domain == 'ad.example.com'
    assert out.dc_ip == '10.0.0.2'


def test_tui_prompt_target_domain_change_clears_ip():
    from univention_domain_join import tui

    class D:
        def __init__(self, value):
            self.value = value

        def inputbox(self, *a, **k):
            return self.value

    config = JoinConfig(domain='old.example.com', dc_ip='10.0.0.1')
    out = tui.prompt_target(D('new.example.com'), config)
    assert out.domain == 'new.example.com'
    assert out.dc_ip == ''


def test_diagnose_flags_unresolvable_dc_hostname(monkeypatch):
    monkeypatch.setattr(diagnose.state_module, 'read_machine_secret', lambda *a, **k: 'S')
    monkeypatch.setattr(diagnose, '_sssd_conf_values', lambda *a, **k: {
        'ldap_default_bind_dn': 'cn=host,cn=computers,dc=x,dc=com',
        'ldap_default_authtok': 'S',
        'ldap_search_base': 'dc=x,dc=com',
        'ldap_uri': 'ldap://dc.x.com:7389',
    })
    import socket

    def boom(*a, **k):
        raise socket.gaierror('Could not contact DNS servers')
    monkeypatch.setattr(socket, 'getaddrinfo', boom)
    monkeypatch.setattr(diagnose, '_ldapsearch', lambda *a, **k: (0, 'dn: cn=host'))
    result = diagnose.diagnose(JoinConfig(domain='x.com'), MachineState())
    names = {name: ok for name, ok, _ in result.checks}
    assert names.get('DC hostname resolves via local DNS (dc.x.com)') is False
