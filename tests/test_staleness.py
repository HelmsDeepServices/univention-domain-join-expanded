# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the cached-DC-data staleness check used by local-only runs."""

from univention_domain_join import state as state_module
from univention_domain_join.config import JoinConfig
from univention_domain_join.state import MachineState

FULL_UCR = {
    'domainname': 'example.com',
    'ldap_base': 'dc=example,dc=com',
    'ldap_server_name': 'dc1.example.com',
    'kerberos_realm': 'EXAMPLE.COM',
    'ldap_master': 'master.example.com',
}


def test_fresh_cache_has_no_reasons(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    state = MachineState(ucr_variables=dict(FULL_UCR), machine_secret_fingerprint='fp')
    assert state_module.staleness_reasons(state, JoinConfig(domain='example.com')) == []


def test_missing_cache_reports_required(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    reasons = state_module.staleness_reasons(MachineState(), JoinConfig(domain='example.com'))
    assert reasons and 'no cached UCS data' in reasons[0]


def test_rotated_secret_is_stale(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'new')
    state = MachineState(ucr_variables=dict(FULL_UCR), machine_secret_fingerprint='old')
    reasons = state_module.staleness_reasons(state, JoinConfig(domain='example.com'))
    assert any('machine secret changed' in r for r in reasons)


def test_unrecorded_secret_is_stale(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    state = MachineState(ucr_variables=dict(FULL_UCR), machine_secret_fingerprint='')
    reasons = state_module.staleness_reasons(state, JoinConfig(domain='example.com'))
    assert any('not recorded' in r for r in reasons)


def test_changed_domain_is_stale(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    state = MachineState(ucr_variables=dict(FULL_UCR), machine_secret_fingerprint='fp')
    reasons = state_module.staleness_reasons(state, JoinConfig(domain='other.example.com'))
    assert any('differs from the cached domain' in r for r in reasons)


def test_no_secret_present_is_not_flagged(monkeypatch):
    # If the secret file is absent, fingerprint is ''; that alone must not make
    # the cache stale (the caller decides whether that matters).
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: '')
    state = MachineState(ucr_variables=dict(FULL_UCR), machine_secret_fingerprint='fp')
    assert state_module.staleness_reasons(state, JoinConfig(domain='example.com')) == []


def test_has_cached_dc_data():
    assert state_module.has_cached_dc_data(MachineState(ucr_variables=dict(FULL_UCR))) is True
    assert state_module.has_cached_dc_data(MachineState(ucr_variables={'domainname': 'x'})) is False


def test_apply_config_refuses_stale_cache_without_credentials(monkeypatch):
    from univention_domain_join import runner
    from univention_domain_join.exit_codes import REQUIRES_DC

    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'new')
    state = MachineState(
        ucr_variables=dict(FULL_UCR),
        machine_secret_fingerprint='old',
        admin_dn='cn=Admin,dc=example,dc=com',
        machine_dn='cn=client,cn=computers,dc=example,dc=com',
    )

    class BoomJoiner:
        def check_if_join_is_possible_without_problems(self, context):
            raise AssertionError('joiner must not run on a stale cache')

        create_backup_of_config_files = check_if_join_is_possible_without_problems
        join_domain = check_if_join_is_possible_without_problems
        snapshot_state = check_if_join_is_possible_without_problems

    monkeypatch.setattr(runner, 'check_distribution', lambda: BoomJoiner())
    code, context = runner.apply_config(JoinConfig(domain='example.com'), state, admin_password=None)
    assert code == REQUIRES_DC
    assert any('machine secret changed' in note for note in context.notes)


def test_apply_config_proceeds_with_fresh_cache(monkeypatch):
    from univention_domain_join import runner
    from univention_domain_join.exit_codes import OK

    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    state = MachineState(
        ucr_variables=dict(FULL_UCR),
        machine_secret_fingerprint='fp',
        admin_dn='cn=Admin,dc=example,dc=com',
        machine_dn='cn=client,cn=computers,dc=example,dc=com',
    )

    ran = {}

    class RecordingJoiner:
        def check_if_join_is_possible_without_problems(self, context):
            ran['checked'] = True

        def create_backup_of_config_files(self, context):
            ran['backup'] = True

        def join_domain(self, context):
            ran['joined'] = True
            return OK

        def snapshot_state(self, context, result):
            ran['snapshot'] = True

    monkeypatch.setattr(runner, 'check_distribution', lambda: RecordingJoiner())
    monkeypatch.setattr(state_module, 'save', lambda *a, **k: None)
    import contextlib
    monkeypatch.setattr(runner, 'exclusive_lock', lambda *a, **k: contextlib.nullcontext())
    code, _context = runner.apply_config(JoinConfig(domain='example.com'), state, admin_password=None)
    assert code == OK
    assert ran.get('joined') is True


SAMBA_UCR = {
    'domainname': 'ad.example.com',
    'ldap_base': 'dc=ad,dc=example,dc=com',
    'ldap_server_name': 'dc1.ad.example.com',
    'kerberos_realm': 'AD.EXAMPLE.COM',
    # ldap_master intentionally absent: on a Samba DC it is empty.
}


def test_samba_dc_does_not_require_ldap_master(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    state = MachineState(
        ucr_variables=dict(SAMBA_UCR), machine_secret_fingerprint='fp', is_samba_dc=True
    )
    assert state_module.has_cached_dc_data(state) is True
    assert state_module.staleness_reasons(state, JoinConfig(domain='ad.example.com')) == []


def test_non_samba_dc_still_requires_ldap_master(monkeypatch):
    monkeypatch.setattr(state_module, 'machine_secret_fingerprint', lambda *a, **k: 'fp')
    state = MachineState(
        ucr_variables=dict(SAMBA_UCR), machine_secret_fingerprint='fp', is_samba_dc=False
    )
    reasons = state_module.staleness_reasons(state, JoinConfig(domain='ad.example.com'))
    assert any('ldap_master' in r for r in reasons)
