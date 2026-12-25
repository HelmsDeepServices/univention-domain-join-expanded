# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the TUI input/review flow that does not require a real dialog."""

from univention_domain_join import tui
from univention_domain_join.config import JoinConfig


class FakeDialog:
    def __init__(self, inputbox_value=None, menu_value=None):
        self.inputbox_value = inputbox_value
        self.menu_value = menu_value
        self.inputbox_calls = []
        self.menu_calls = []

    def inputbox(self, text, default='', title='', password=False):
        self.inputbox_calls.append((text, default, password))
        return self.inputbox_value

    def menu(self, text, choices, title=''):
        self.menu_calls.append((text, choices))
        return self.menu_value

    def message(self, *args, **kwargs):
        pass

    def yesno(self, *args, **kwargs):
        return True


def test_admin_username_defaults_to_administrator():
    dialog = FakeDialog(inputbox_value='')
    config = tui.prompt_admin_username(dialog, JoinConfig())
    assert config is not None
    assert config.admin_username == 'Administrator'
    # the default offered in the box is Administrator
    assert dialog.inputbox_calls[0][1] == 'Administrator'


def test_admin_username_can_be_overridden():
    dialog = FakeDialog(inputbox_value='  ucsadmin  ')
    config = tui.prompt_admin_username(dialog, JoinConfig())
    assert config is not None
    assert config.admin_username == 'ucsadmin'


def test_admin_username_cancel_returns_none():
    dialog = FakeDialog(inputbox_value=None)
    assert tui.prompt_admin_username(dialog, JoinConfig()) is None


def test_review_offers_apply_write_cancel():
    dialog = FakeDialog(menu_value='write')
    action = tui.review(dialog, JoinConfig(domain='example.com'))
    assert action == 'write'
    tags = [tag for tag, _label in dialog.menu_calls[0][1]]
    assert tags == ['apply', 'write', 'cancel']


def test_review_cancel_returns_cancel():
    dialog = FakeDialog(menu_value='cancel')
    assert tui.review(dialog, JoinConfig(domain='example.com')) == 'cancel'


def test_review_escape_returns_none():
    dialog = FakeDialog(menu_value=None)
    assert tui.review(dialog, JoinConfig(domain='example.com')) is None
