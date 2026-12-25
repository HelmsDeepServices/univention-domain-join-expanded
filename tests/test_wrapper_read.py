# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for how the wrappers read the root-owned config file."""

import subprocess

from univention_domain_join import config as config_module
from univention_domain_join import wrapper


def _fake_run(returncode, stdout=b''):
    class Result:
        def __init__(self):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = b''
    return lambda *a, **k: Result()


def test_interactive_sudo_omits_dash_n(monkeypatch):
    captured = {}

    def fake_run(cmd, **kw):
        captured['cmd'] = cmd

        class R:
            returncode = 0
            stdout = config_module.render(config_module.JoinConfig(domain='example.com')).encode()
            stderr = b''
        return R()

    monkeypatch.setattr(wrapper.subprocess, 'run', fake_run)
    config = wrapper.read_config_with_sudo(interactive=True)
    assert config is not None and config.domain == 'example.com'
    assert '-n' not in captured['cmd']
    assert captured['cmd'][0] == 'sudo'


def test_non_interactive_sudo_uses_dash_n(monkeypatch):
    captured = {}

    def fake_run(cmd, **kw):
        captured['cmd'] = cmd

        class R:
            returncode = 0
            stdout = config_module.render(config_module.JoinConfig(domain='example.com')).encode()
            stderr = b''
        return R()

    monkeypatch.setattr(wrapper.subprocess, 'run', fake_run)
    wrapper.read_config_with_sudo(interactive=False)
    assert captured['cmd'][:2] == ['sudo', '-n']


def test_read_returns_none_on_nonzero(monkeypatch):
    monkeypatch.setattr(wrapper.subprocess, 'run', _fake_run(1))
    assert wrapper.read_config_via(['sudo', '-n']) is None


def test_read_returns_none_on_timeout(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired('sudo', 1)
    monkeypatch.setattr(wrapper.subprocess, 'run', boom)
    assert wrapper.read_config_via(['sudo']) is None


def test_tui_load_config_warns_when_unreadable(tmp_path, monkeypatch):
    from univention_domain_join import tui

    monkeypatch.setattr(wrapper, 'config_exists', lambda: True)
    monkeypatch.setattr(wrapper, 'read_config_with_sudo', lambda interactive=True: None)

    class FakeDialog:
        def __init__(self):
            self.messages = []

        def message(self, text, title=''):
            self.messages.append(title)

    dialog = FakeDialog()
    config = tui.load_config(dialog)
    assert config.domain == ''            # blank fallback
    assert 'Could not read configuration' in dialog.messages


def test_tui_load_config_blank_without_warning_when_absent(tmp_path, monkeypatch):
    from univention_domain_join import tui

    monkeypatch.setattr(wrapper, 'config_exists', lambda: False)
    monkeypatch.setattr(wrapper, 'read_config_with_sudo', lambda interactive=True: None)

    class FakeDialog:
        def __init__(self):
            self.messages = []

        def message(self, text, title=''):
            self.messages.append(title)

    dialog = FakeDialog()
    config = tui.load_config(dialog)
    assert config.domain == ''
    assert dialog.messages == []
