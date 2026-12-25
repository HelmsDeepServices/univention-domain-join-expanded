# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for CLI exit codes, --save-config, --check and --adopt."""

import os

import pytest

from univention_domain_join import cli
from univention_domain_join import config as config_module
from univention_domain_join import state as state_module
from univention_domain_join.exit_codes import OK, USAGE


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    """Redirect config/state/log paths so tests never touch the real system."""
    monkeypatch.setattr(config_module, 'DEFAULT_CONFIG_PATH', str(tmp_path / 'config.ini'))
    monkeypatch.setattr(state_module, 'DEFAULT_STATE_PATH', str(tmp_path / 'state.json'))
    log = str(tmp_path / 'log')
    monkeypatch.setattr(cli, 'set_up_logging', lambda path: None)
    yield log


def test_save_config_creates_file(tmp_path, isolate):
    target = str(tmp_path / 'saved.ini')
    rc = cli.main(['--save-config', target, '--domain', 'example.com', '--dc-ip', '10.0.0.4', '--logfile', isolate])
    assert rc == OK
    loaded = config_module.load(target)
    assert loaded.domain == 'example.com'
    assert loaded.dc_ip == '10.0.0.4'


def test_save_config_rejects_invalid(tmp_path, isolate):
    target = str(tmp_path / 'saved.ini')
    rc = cli.main(['--save-config', target, '--logfile', isolate])
    assert rc == USAGE
    assert not os.path.exists(target)


def test_check_and_dry_run_are_mutually_exclusive(isolate):
    rc = cli.main(['--check', '--dry-run', '--logfile', isolate])
    assert rc == USAGE


def test_help_exits_zero():
    with pytest.raises(SystemExit) as excinfo:
        cli.main(['--help'])
    assert excinfo.value.code == 0


def test_save_config_flag_compat(tmp_path, isolate):
    target = str(tmp_path / 'saved.ini')
    rc = cli.main([
        '--save-config', target,
        '--domain', 'example.com',
        '--skip-login-manager',
        '--no-ntp-update',
        '--config-sudo',
        '--login-filter', '(memberOf=cn=g,cn=groups,dc=example,dc=com)',
        '--logfile', isolate,
    ])
    assert rc == OK
    loaded = config_module.load(target)
    assert loaded.configure_login_manager is False
    assert loaded.configure_ntp is False
    assert loaded.config_sudo is True
    assert loaded.login_filter == '(memberOf=cn=g,cn=groups,dc=example,dc=com)'


def test_adopt_writes_config_and_state(tmp_path, isolate, monkeypatch):
    from univention_domain_join import adopt

    monkeypatch.setattr(cli, 'check_if_run_as_root', lambda: None)
    sssd = tmp_path / 'sssd.conf'
    sssd.write_text(
        '[sssd]\ndomains = EXAMPLE.COM\n'
        '[domain/EXAMPLE.COM]\n'
        'krb5_realm = EXAMPLE.COM\n'
        'krb5_server = dc1.example.com\n'
        'krb5_kpasswd = dc1.example.com\n'
        'ldap_uri = ldap://dc1.example.com:7389\n'
        'ldap_search_base = dc=example,dc=com\n'
        'ldap_default_bind_dn = cn=client,cn=computers,dc=example,dc=com\n'
    )
    monkeypatch.setattr(adopt, 'SSSD_CONF', str(sssd))
    config_path = str(tmp_path / 'config.ini')
    rc = cli.main([
        '--adopt',
        '--save-config', config_path,
        '--logfile', isolate,
    ])
    assert rc == OK
    assert os.path.exists(config_path)
    loaded = config_module.load(config_path)
    assert loaded.domain == 'example.com'
    saved_state = state_module.load(str(tmp_path / 'state.json'))
    assert saved_state.joined is True
    assert saved_state.machine_dn == 'cn=client,cn=computers,dc=example,dc=com'


def test_adopt_without_sssd_fails_cleanly(tmp_path, isolate, monkeypatch):
    from univention_domain_join import adopt

    monkeypatch.setattr(cli, 'check_if_run_as_root', lambda: None)
    monkeypatch.setattr(adopt, 'SSSD_CONF', str(tmp_path / 'missing-sssd.conf'))
    rc = cli.main(['--adopt', '--logfile', isolate])
    assert rc != OK
    assert not os.path.exists(str(tmp_path / 'state.json'))
