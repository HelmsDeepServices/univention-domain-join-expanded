# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""The RHEL PAM step must use the stock authselect sssd profile, never a
hand-edited custom profile (which can break local password logins)."""

from univention_domain_join.config import JoinConfig
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcSession
from univention_domain_join.join_steps import pam_configurator_rhel as pam
from univention_domain_join.state import MachineState
from univention_domain_join.utils.managed import ManagedFiles


def make_context(dry_run=False):
    return JoinContext(
        config=JoinConfig(domain='example.com'),
        state=MachineState(),
        session=DcSession(dc_host='10.0.0.4'),
        files=ManagedFiles(dry_run=dry_run),
    )


def test_selects_stock_sssd_profile_with_features(monkeypatch):
    calls = []
    monkeypatch.setattr(pam, '_feature_supported', lambda feature: True)
    monkeypatch.setattr(pam, '_run', lambda command, check=True: calls.append(command))
    pam.PamConfigurator().setup_pam(make_context())
    assert calls == [['authselect', 'select', 'sssd', 'with-mkhomedir', 'with-sudo', '--force']]


def test_never_selects_custom_profile(monkeypatch):
    calls = []
    monkeypatch.setattr(pam, '_feature_supported', lambda feature: True)
    monkeypatch.setattr(pam, '_run', lambda command, check=True: calls.append(command))
    pam.PamConfigurator().setup_pam(make_context())
    assert not any('custom/ucs-join' in ' '.join(call) for call in calls)


def test_skips_unsupported_features(monkeypatch):
    calls = []
    monkeypatch.setattr(pam, '_feature_supported', lambda feature: feature == 'with-mkhomedir')
    monkeypatch.setattr(pam, '_run', lambda command, check=True: calls.append(command))
    pam.PamConfigurator().setup_pam(make_context())
    assert calls == [['authselect', 'select', 'sssd', 'with-mkhomedir', '--force']]


def test_dry_run_does_not_change(monkeypatch):
    calls = []
    monkeypatch.setattr(pam, '_feature_supported', lambda feature: True)
    monkeypatch.setattr(pam, '_run', lambda command, check=True: calls.append(command))
    pam.PamConfigurator().setup_pam(make_context(dry_run=True))
    assert calls == []


def test_feature_supported_passes_profile_argument(monkeypatch):
    seen = {}

    class Result:
        returncode = 0
        stdout = b'with-mkhomedir\nwith-sudo\nwith-faillock\n'

    def fake_run(command, check=True):
        seen['cmd'] = command
        return Result()

    monkeypatch.setattr(pam, '_run', fake_run)
    assert pam._feature_supported('with-mkhomedir') is True
    # The profile id must be passed, otherwise authselect prints nothing.
    assert seen['cmd'] == ['authselect', 'list-features', 'sssd']


def test_feature_supported_false_for_unknown(monkeypatch):
    class Result:
        returncode = 0
        stdout = b'with-mkhomedir\n'

    monkeypatch.setattr(pam, '_run', lambda command, check=True: Result())
    assert pam._feature_supported('with-sudo') is False
