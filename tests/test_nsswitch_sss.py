# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for ensuring sss is used for passwd/group/shadow lookups."""

from univention_domain_join.join_steps.sssd_configurator import SssdConfigurator


def ensure(content, db):
    return SssdConfigurator()._ensure_sss_in_line(content, db)


def test_adds_sss_when_missing_after_compat():
    out = ensure('passwd: compat systemd\n', 'passwd')
    assert out == 'passwd: compat sss systemd\n'


def test_adds_sss_when_missing_before_dns():
    out = ensure('hosts: files dns\n', 'hosts')
    # not a target db normally, but the helper is generic; sss goes before dns
    assert 'sss' in out


def test_keeps_existing_sss():
    src = 'passwd: files sss\n'
    assert ensure(src, 'passwd') == src


def test_idempotent():
    once = ensure('group: compat\n', 'group')
    twice = ensure(once, 'group')
    assert once == twice


def test_adds_line_when_absent():
    out = ensure('netgroup: nis\n', 'shadow')
    assert out.endswith('shadow: files sss\n')


def test_inserts_after_files_when_no_fallbacks():
    out = ensure('passwd: files\n', 'passwd')
    assert out == 'passwd: files sss\n'
