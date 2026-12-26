# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the resolution-first DNS step (force_ucs_dns)."""

from univention_domain_join.config import JoinConfig
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcSession
from univention_domain_join.join_steps import hosts_configurator as hc
from univention_domain_join.state import MachineState
from univention_domain_join.utils.managed import ManagedFiles


def make_context(tmp_path, monkeypatch, nameservers=('10.1.10.29',)):
    monkeypatch.setattr(hc, 'HOSTS_PATH', str(tmp_path / 'hosts'))
    monkeypatch.setattr(hc, 'RESOLV_CONF', str(tmp_path / 'resolv.conf'))
    (tmp_path / 'hosts').write_text('127.0.0.1 localhost\n')
    session = DcSession(
        dc_host='10.1.10.29',
        ucr_variables={
            'domainname': 'ad.example.com',
            'ldap_base': 'dc=ad,dc=example,dc=com',
            'ldap_server_name': 'ucs.ad.example.com',
            'ldap_master': 'ucs.ad.example.com',
            'kerberos_realm': 'AD.EXAMPLE.COM',
            'nameserver1': nameservers[0],
        },
    )
    return JoinContext(
        config=JoinConfig(domain='ad.example.com', force_ucs_dns=True),
        state=MachineState(),
        session=session,
        files=ManagedFiles(),
    )


def test_adds_hosts_entry_when_unresolvable(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    monkeypatch.setattr(hc, 'name_is_resolvable', lambda name: False)
    monkeypatch.setattr(hc, 'resolv_conf_is_managed', lambda: True)  # don't touch resolv.conf
    hc.HostsConfigurator().ensure_dc_resolves(context)
    text = (tmp_path / 'hosts').read_text()
    assert '10.1.10.29 ucs.ad.example.com' in text
    assert 'BEGIN UCS domain join (dc-hosts)' in text


def test_no_entry_when_already_resolves(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    monkeypatch.setattr(hc, 'name_is_resolvable', lambda name: True)
    hc.HostsConfigurator().ensure_dc_resolves(context)
    assert 'UCS domain join' not in (tmp_path / 'hosts').read_text()


def test_idempotent_hosts_entry(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    monkeypatch.setattr(hc, 'name_is_resolvable', lambda name: False)
    monkeypatch.setattr(hc, 'resolv_conf_is_managed', lambda: True)
    cfg = hc.HostsConfigurator()
    cfg.ensure_dc_resolves(context)
    first = (tmp_path / 'hosts').read_text()
    # second run with a fresh ManagedFiles should detect no change
    context.files = ManagedFiles()
    cfg.ensure_dc_resolves(context)
    assert (tmp_path / 'hosts').read_text() == first
    assert context.files.changed is False


def test_static_resolv_conf_written_when_unmanaged(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    monkeypatch.setattr(hc, 'name_is_resolvable', lambda name: False)
    monkeypatch.setattr(hc, 'resolv_conf_is_managed', lambda: False)
    hc.HostsConfigurator().ensure_dc_resolves(context)
    resolv = (tmp_path / 'resolv.conf').read_text()
    assert 'nameserver 10.1.10.29' in resolv
    assert 'search ad.example.com' in resolv


def test_resolv_conf_not_touched_when_managed(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    (tmp_path / 'resolv.conf').write_text('original\n')
    monkeypatch.setattr(hc, 'name_is_resolvable', lambda name: False)
    monkeypatch.setattr(hc, 'resolv_conf_is_managed', lambda: True)
    hc.HostsConfigurator().ensure_dc_resolves(context)
    assert (tmp_path / 'resolv.conf').read_text() == 'original\n'


def test_revert_removes_hosts_block(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    monkeypatch.setattr(hc, 'name_is_resolvable', lambda name: False)
    monkeypatch.setattr(hc, 'resolv_conf_is_managed', lambda: True)
    cfg = hc.HostsConfigurator()
    cfg.ensure_dc_resolves(context)
    assert 'UCS domain join' in (tmp_path / 'hosts').read_text()
    cfg.revert(context)
    assert 'UCS domain join' not in (tmp_path / 'hosts').read_text()
    assert '127.0.0.1 localhost' in (tmp_path / 'hosts').read_text()


def test_does_not_crash_without_nmcli(monkeypatch):
    # resolv_conf_is_managed must not raise when nmcli/systemctl are absent.
    monkeypatch.setattr(hc, '_manager_active', lambda unit: False)
    monkeypatch.setattr(hc.os.path, 'islink', lambda p: False)
    assert hc.resolv_conf_is_managed() is False
