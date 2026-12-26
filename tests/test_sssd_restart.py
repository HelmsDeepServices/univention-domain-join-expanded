# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""sssd is restarted only when its config changed (avoids systemd rate limit)."""

from univention_domain_join.config import JoinConfig
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcSession
from univention_domain_join.join_steps import sssd_configurator as mod
from univention_domain_join.state import MachineState
from univention_domain_join.utils.managed import ManagedFiles


def make_context(files):
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'x.com'})
    return JoinContext(config=JoinConfig(domain='x.com'), state=MachineState(), session=session, files=files)


def test_no_restart_when_sssd_conf_unchanged(monkeypatch):
    calls = []
    monkeypatch.setattr(mod.subprocess, 'check_output', lambda *a, **k: calls.append(a) or b'')
    context = make_context(ManagedFiles())  # sssd.conf not in changed_paths
    mod.SssdConfigurator().restart_sssd(context)
    assert calls == []


def test_restart_when_sssd_conf_changed(monkeypatch):
    calls = []
    monkeypatch.setattr(mod.subprocess, 'check_output', lambda *a, **k: calls.append(a) or b'')
    files = ManagedFiles()
    files._changed.append(mod.SSSD_CONF)
    context = make_context(files)
    mod.SssdConfigurator().restart_sssd(context)
    assert calls and calls[0][0] == ['service', 'sssd', 'restart']


def test_restart_failure_recovered_if_active(monkeypatch):
    import subprocess

    def boom(*a, **k):
        raise subprocess.CalledProcessError(1, 'service')
    monkeypatch.setattr(mod.subprocess, 'check_output', boom)
    monkeypatch.setattr(mod.SssdConfigurator, '_sssd_is_active', staticmethod(lambda: True))
    files = ManagedFiles()
    files._changed.append(mod.SSSD_CONF)
    context = make_context(files)
    # Must not raise: sssd is active despite the non-zero restart.
    mod.SssdConfigurator().restart_sssd(context)
