# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for exit-code decisions, cached-state behaviour and sssd rendering."""

from univention_domain_join import state as state_module
from univention_domain_join.config import JoinConfig
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcSession
from univention_domain_join.distributions.ubuntu import DebianJoiner
from univention_domain_join.exit_codes import OK, REQUIRES_DC
from univention_domain_join.join_steps.sssd_configurator import SssdConfigurator
from univention_domain_join.utils.managed import ManagedFiles


def make_context(config=None, credentials=False, state=None, files=None):
    config = config or JoinConfig(domain='example.com', dc_ip='10.0.0.4')
    session = DcSession(
        dc_host='10.0.0.4',
        admin_username='Administrator' if credentials else '',
        admin_password='secret' if credentials else None,
        ucr_variables={
            'domainname': 'example.com',
            'ldap_base': 'dc=example,dc=com',
            'ldap_server_name': 'dc1.example.com',
            'ldap_master': 'master.example.com',
            'kerberos_realm': 'EXAMPLE.COM',
            'nameserver1': '10.0.0.4',
        },
    )
    return JoinContext(
        config=config,
        state=state or state_module.MachineState(),
        session=session,
        files=files or ManagedFiles(),
    )


class RecordingPam:
    def __init__(self):
        self.called = 0

    def setup_pam(self, context):
        self.called += 1

    def revert_pam(self, context):
        self.called -= 1


class RecordingLoginManager:
    def __init__(self):
        self.enabled = 0
        self.reverted = 0

    def enable_login_with_foreign_usernames(self, context):
        self.enabled += 1

    def revert_login_manager(self, context):
        self.reverted += 1


class RecordingSssd:
    def __init__(self):
        self.sudo_configured = 0
        self.sudo_reverted = 0
        self.sssd_setup = 0

    def configure_nsswitch_for_sudo(self, context):
        self.sudo_configured += 1

    def revert_nsswitch_for_sudo(self, context):
        self.sudo_reverted += 1

    def setup_sssd(self, context):
        self.sssd_setup += 1


def test_missing_credentials_and_state_requires_dc(monkeypatch):
    joiner = DebianJoiner()
    pam, login, sssd = RecordingPam(), RecordingLoginManager(), RecordingSssd()
    monkeypatch.setattr(joiner, '_pam', lambda: pam)
    monkeypatch.setattr(joiner, '_login_manager', lambda: login)
    monkeypatch.setattr(joiner, '_sssd', lambda: sssd)
    monkeypatch.setattr(joiner, '_configure_dns', lambda context: None)
    monkeypatch.setattr(joiner, '_verify_dc_resolution', lambda context: None)
    monkeypatch.setattr(joiner, '_configure_kerberos', lambda context: None)

    context = make_context(credentials=False)
    assert joiner.join_domain(context) == REQUIRES_DC
    # Local-only steps still run even when the DC is required.
    assert pam.called == 1
    assert login.enabled == 1
    assert context.notes


def test_cached_machine_dn_allows_local_only_run(monkeypatch):
    joiner = DebianJoiner()
    pam, login, sssd = RecordingPam(), RecordingLoginManager(), RecordingSssd()
    monkeypatch.setattr(joiner, '_pam', lambda: pam)
    monkeypatch.setattr(joiner, '_login_manager', lambda: login)
    monkeypatch.setattr(joiner, '_sssd', lambda: sssd)
    monkeypatch.setattr(joiner, '_configure_dns', lambda context: None)
    monkeypatch.setattr(joiner, '_verify_dc_resolution', lambda context: None)
    monkeypatch.setattr(joiner, '_configure_kerberos', lambda context: None)
    monkeypatch.setattr(joiner, '_ldap', lambda: _RecordingLdap())

    machine_state = state_module.MachineState(
        admin_dn='cn=Administrator,dc=example,dc=com',
        machine_dn='cn=client,cn=computers,dc=example,dc=com',
    )
    context = make_context(credentials=False, state=machine_state)
    assert joiner.join_domain(context) == OK
    assert sssd.sssd_setup == 1


class _RecordingLdap:
    def configure_ldap(self, context):
        pass


def test_disabled_sudo_is_reverted(monkeypatch):
    joiner = DebianJoiner()
    sssd = RecordingSssd()
    monkeypatch.setattr(joiner, '_sssd', lambda: sssd)
    monkeypatch.setattr(joiner, '_configure_dns', lambda context: None)
    monkeypatch.setattr(joiner, '_verify_dc_resolution', lambda context: None)
    monkeypatch.setattr(joiner, '_configure_kerberos', lambda context: None)
    monkeypatch.setattr(joiner, '_pam', lambda: RecordingPam())
    monkeypatch.setattr(joiner, '_login_manager', lambda: RecordingLoginManager())
    monkeypatch.setattr(joiner, '_ldap', lambda: _RecordingLdap())

    machine_state = state_module.MachineState(
        admin_dn='cn=Administrator,dc=example,dc=com',
        machine_dn='cn=client,cn=computers,dc=example,dc=com',
        applied_config={'config_sudo': True, 'config_ssh': False, 'configure_ntp': False,
                        'configure_login_manager': True, 'force_ucs_dns': False},
    )
    config = JoinConfig(domain='example.com', dc_ip='10.0.0.4', config_sudo=False)
    context = make_context(config=config, credentials=False, state=machine_state)
    joiner.join_domain(context)
    assert sssd.sudo_reverted == 1


def test_sssd_conf_includes_login_filter_and_sudo():
    configurator = SssdConfigurator()
    context = make_context(
        config=JoinConfig(
            domain='example.com',
            config_sudo=True,
            login_filter='(memberOf=cn=allowed,cn=groups,dc=example,dc=com)',
        ),
    )
    context.state.machine_dn = 'cn=client,cn=computers,dc=example,dc=com'
    context.machine_secret = 'sekrit'
    rendered = configurator.render_sssd_conf(context)
    assert 'ldap_access_filter = (memberOf=cn=allowed,cn=groups,dc=example,dc=com)' in rendered
    assert 'ldap_sudo_search_base = cn=sudo-ldap,cn=univention,dc=example,dc=com' in rendered
    assert 'ldap_default_bind_dn = cn=client,cn=computers,dc=example,dc=com' in rendered
    assert 'ldap_default_authtok = sekrit' in rendered


def test_sssd_conf_omits_optional_blocks():
    configurator = SssdConfigurator()
    context = make_context(config=JoinConfig(domain='example.com'))
    context.state.machine_dn = 'cn=client,cn=computers,dc=example,dc=com'
    context.machine_secret = 'sekrit'
    rendered = configurator.render_sssd_conf(context)
    assert 'ldap_access_filter' not in rendered
    assert 'ldap_sudo_search_base' not in rendered


def test_nsswitch_sudoers_transform_is_idempotent():
    configurator = SssdConfigurator()
    once = configurator._updated_sudoers_line('passwd: files\nsudoers: files\n')
    assert once == 'passwd: files\nsudoers: files sss\n'
    twice = configurator._updated_sudoers_line(once)
    assert twice == once


def test_nsswitch_sudoers_added_when_missing():
    configurator = SssdConfigurator()
    result = configurator._updated_sudoers_line('passwd: files\n')
    assert result.endswith('sudoers: files sss\n')


def test_nsswitch_sudoers_removed_on_revert():
    configurator = SssdConfigurator()
    result = configurator._sudoers_line_without_sss('sudoers: files sss\n')
    assert 'sss' not in result


def test_state_round_trip(tmp_path):
    path = str(tmp_path / 'state.json')
    original = state_module.MachineState(
        ucr_variables={'domainname': 'example.com'},
        admin_dn='cn=Administrator,dc=example,dc=com',
        machine_dn='cn=client,cn=computers,dc=example,dc=com',
        is_samba_dc=True,
        joined=True,
    )
    state_module.save(original, path)
    loaded = state_module.load(path)
    assert loaded.ucr_variables == original.ucr_variables
    assert loaded.machine_dn == original.machine_dn
    assert loaded.is_samba_dc is True
    assert loaded.joined is True


def test_dc_data_requires_matching_secret(monkeypatch):
    machine_state = state_module.MachineState(
        ucr_variables={
            'domainname': 'example.com',
            'ldap_base': 'dc=example,dc=com',
            'ldap_server_name': 'dc1.example.com',
            'ldap_master': 'master.example.com',
            'kerberos_realm': 'EXAMPLE.COM',
        },
        machine_secret_fingerprint='stale',
    )
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fresh')
    config = JoinConfig(domain='example.com')
    assert state_module.dc_data_is_usable(machine_state, config) is False
