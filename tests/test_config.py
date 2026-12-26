# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the configuration schema and its round-trip behaviour."""

import os

import pytest

from univention_domain_join import config


def test_round_trip(tmp_path):
    path = str(tmp_path / 'config.ini')
    original = config.JoinConfig(
        domain='example.com',
        dc_ip='10.0.0.4',
        admin_username='Administrator',
        config_ssh=True,
        config_sudo=True,
        install_sudo_wrapper=True,
        login_filter='(memberOf=cn=allowed,cn=groups,dc=example,dc=com)',
        configure_ntp=False,
        ntp_required=True,
        force_ucs_dns=True,
    )
    config.save(original, path)
    loaded = config.load(path)
    assert loaded == original


def test_written_file_is_private(tmp_path):
    path = str(tmp_path / 'config.ini')
    config.save(config.JoinConfig(domain='example.com'), path)
    assert oct(os.stat(path).st_mode & 0o777) == '0o600'


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        config.load(str(tmp_path / 'missing.ini'))


def test_invalid_domain_rejected():
    with pytest.raises(config.ConfigError):
        config.JoinConfig(domain='not a domain', dc_ip='').validate()


def test_domain_or_dc_required():
    with pytest.raises(config.ConfigError):
        config.JoinConfig(domain='', dc_ip='').validate()


def test_unbalanced_login_filter_rejected():
    with pytest.raises(config.ConfigError):
        config.JoinConfig(domain='example.com', login_filter='(memberOf=cn=x').validate()


def test_balanced_login_filter_accepted():
    config.JoinConfig(domain='example.com', login_filter='(|(a=b)(c=d))').validate()


def test_legacy_skip_flags_are_inverted(tmp_path):
    path = tmp_path / 'legacy.ini'
    path.write_text(
        '[domain]\ndomain = example.com\n\n'
        '[features]\nskip_login_manager = true\nno_ntp_update = true\n'
    )
    loaded = config.load(str(path))
    assert loaded.configure_login_manager is False
    assert loaded.configure_ntp is False


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / 'future.ini'
    path.write_text('[meta]\nschema_version = 99\n[domain]\ndomain = example.com\n')
    with pytest.raises(config.ConfigError):
        config.load(str(path))


def test_overrides_only_apply_explicit_values():
    base = config.JoinConfig(domain='example.com', config_sudo=False, configure_ntp=True)
    result, overridden = config.apply_overrides(
        base, {'config_sudo': True, 'configure_ntp': None, 'dc_ip': None}
    )
    assert result.config_sudo is True
    assert result.configure_ntp is True
    assert overridden == {'config_sudo': True}


def test_absolute_logfile_required():
    with pytest.raises(config.ConfigError):
        config.JoinConfig(domain='example.com', logfile='relative.log').validate()


def test_admin_username_is_not_persisted(tmp_path):
    path = str(tmp_path / 'config.ini')
    config.save(config.JoinConfig(domain='example.com', admin_username='customadmin'), path)
    text = open(path).read()
    assert 'customadmin' not in text
    assert 'admin_username' not in text
    # A freshly loaded config defaults to Administrator.
    assert config.load(path).admin_username == 'Administrator'
