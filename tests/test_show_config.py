# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for --show-config and the wrapper config-reading helpers."""

import pytest

from univention_domain_join import cli
from univention_domain_join import config as config_module
from univention_domain_join import wrapper
from univention_domain_join.exit_codes import OK, USAGE


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, 'DEFAULT_CONFIG_PATH', str(tmp_path / 'config.ini'))
    monkeypatch.setattr(cli, 'set_up_logging', lambda path: None)
    yield


def test_from_ini_round_trip():
    config = config_module.JoinConfig(domain='example.com', config_ssh=True)
    text = config_module.render(config)
    parsed = config_module.from_ini(text)
    assert parsed == config


def test_show_config_prints_ini(capsys, isolate):
    rc = cli.main(['--show-config', '--domain', 'example.com', '--dc-ip', '10.0.0.4'])
    assert rc == OK
    out = capsys.readouterr().out
    assert '[domain]' in out
    assert 'domain = example.com' in out
    parsed = config_module.from_ini(out)
    assert parsed.domain == 'example.com'
    assert parsed.dc_ip == '10.0.0.4'


def test_show_config_does_not_require_root(capsys, isolate, monkeypatch):
    monkeypatch.setattr(cli, 'check_if_run_as_root', lambda: (_ for _ in ()).throw(AssertionError('root')))
    assert cli.main(['--show-config', '--domain', 'example.com']) == OK


def test_show_config_invalid_returns_usage(capsys, isolate):
    rc = cli.main(['--show-config'])
    assert rc == USAGE
    assert capsys.readouterr().err


def test_parse_show_config_output():
    text = config_module.render(config_module.JoinConfig(domain='example.com', config_sudo=True))
    parsed = wrapper.parse_show_config_output(text)
    assert parsed.domain == 'example.com'
    assert parsed.config_sudo is True


def test_config_exists(tmp_path, monkeypatch):
    path = tmp_path / 'config.ini'
    monkeypatch.setattr(wrapper, 'CONFIG_PATH', str(path))
    assert wrapper.config_exists() is False
    path.write_text('[domain]\ndomain = example.com\n')
    assert wrapper.config_exists() is True


def test_read_config_via_parses_cli_output(monkeypatch):
    text = config_module.render(config_module.JoinConfig(domain='example.com', config_ssh=True))

    class Result:
        returncode = 0
        stdout = text.encode()

    monkeypatch.setattr(wrapper.subprocess, 'run', lambda *a, **k: Result())
    config = wrapper.read_config_via(['sudo', '-n'])
    assert config is not None
    assert config.domain == 'example.com'
    assert config.config_ssh is True


def test_read_config_via_returns_none_on_failure(monkeypatch):
    class Result:
        returncode = 1
        stdout = b''

    monkeypatch.setattr(wrapper.subprocess, 'run', lambda *a, **k: Result())
    assert wrapper.read_config_via(['sudo', '-n']) is None
