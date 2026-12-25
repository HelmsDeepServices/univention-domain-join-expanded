# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the login manager step on machines without a display manager."""

import pytest

from univention_domain_join.config import JoinConfig
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcSession
from univention_domain_join.join_steps import login_manager_configurator as lm
from univention_domain_join.state import MachineState
from univention_domain_join.utils.managed import ManagedFiles


def make_context(dry_run=True):
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'example.com'})
    return JoinContext(
        config=JoinConfig(domain='example.com'),
        state=MachineState(),
        session=session,
        files=ManagedFiles(dry_run=dry_run),
    )


@pytest.fixture
def headless(monkeypatch, tmp_path):
    monkeypatch.setattr(lm, 'DISPLAY_MANAGER_FILE', str(tmp_path / 'missing'))
    monkeypatch.setattr(lm, 'LIGHTDM_CONF', str(tmp_path / 'lightdm.conf'))


def test_headless_is_not_a_conflict(headless):
    assert lm.LoginManagerConfigurator().configuration_conflicts() is False


def test_headless_enable_login_is_a_noop(headless):
    context = make_context()
    lm.LoginManagerConfigurator().enable_login_with_foreign_usernames(context)
    assert context.files.changed is False


def test_unknown_login_manager_is_a_conflict(monkeypatch, tmp_path):
    manager = tmp_path / 'default-display-manager'
    manager.write_text('/usr/sbin/unknown-dm\n')
    monkeypatch.setattr(lm, 'DISPLAY_MANAGER_FILE', str(manager))
    assert lm.LoginManagerConfigurator().configuration_conflicts() is True


def test_supported_login_manager_is_not_a_conflict(monkeypatch, tmp_path):
    manager = tmp_path / 'default-display-manager'
    manager.write_text('/usr/sbin/gdm3\n')
    monkeypatch.setattr(lm, 'DISPLAY_MANAGER_FILE', str(manager))
    monkeypatch.setattr(
        lm.LoginManagerConfigurator, 'kde_greeter_is_installed', lambda self: False
    )
    assert lm.LoginManagerConfigurator().configuration_conflicts() is False
