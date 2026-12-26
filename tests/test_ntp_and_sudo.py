# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for NTP managed-block configuration and the sudo wrapper option."""

import pytest

from univention_domain_join.config import JoinConfig
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcSession
from univention_domain_join.distributions import ubuntu as ubuntu_module
from univention_domain_join.distributions.ubuntu import DebianJoiner
from univention_domain_join.join_steps.ntp_configurator import BLOCK_KEY, ChronyConfigurator
from univention_domain_join.state import MachineState
from univention_domain_join.utils.managed import ManagedFiles


def make_context(tmp_path, monkeypatch, config=None):
    monkeypatch.setattr(ChronyConfigurator, 'candidate_configs', (str(tmp_path / 'chrony.conf'),))
    chrony = tmp_path / 'chrony.conf'
    chrony.write_text('pool 2.pool.ntp.org iburst\n')
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'example.com'})
    return JoinContext(
        config=config or JoinConfig(domain='example.com'),
        state=MachineState(),
        session=session,
        files=ManagedFiles(),
    )


def test_chrony_block_is_idempotent(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    configurator = ChronyConfigurator()
    configurator.write_config(context, '10.0.0.4')
    content = (tmp_path / 'chrony.conf').read_text()
    assert 'server 10.0.0.4 iburst prefer' in content
    assert BLOCK_KEY in content

    second = ManagedFiles()
    context.files = second
    configurator.write_config(context, '10.0.0.4')
    assert second.changed is False


def test_chrony_block_updates_server(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    configurator = ChronyConfigurator()
    configurator.write_config(context, '10.0.0.4')
    configurator.write_config(context, '10.0.0.5')
    content = (tmp_path / 'chrony.conf').read_text()
    assert '10.0.0.5' in content
    assert '10.0.0.4' not in content


def test_chrony_remove_config(tmp_path, monkeypatch):
    context = make_context(tmp_path, monkeypatch)
    configurator = ChronyConfigurator()
    configurator.write_config(context, '10.0.0.4')
    configurator.remove_config(context)
    content = (tmp_path / 'chrony.conf').read_text()
    assert 'UCS domain join' not in content
    assert 'server 10.0.0.4' not in content
    assert 'pool 2.pool.ntp.org iburst' in content


def test_ntp_failure_is_warning_when_not_required(monkeypatch):
    from univention_domain_join.join_steps import ntp_configurator

    monkeypatch.setattr(ntp_configurator, 'detect_ntp_configurator', lambda: _StubNtp())
    monkeypatch.setattr(ntp_configurator, 'ntp_server_responds', lambda host: False)
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'example.com'})
    context = JoinContext(
        config=JoinConfig(domain='example.com', ntp_required=False),
        state=MachineState(),
        session=session,
        files=ManagedFiles(),
    )
    ntp_configurator.NtpConfigurator().configure_time_sync(context)
    assert context.files.changed is False


def test_ntp_failure_raises_when_required(monkeypatch):
    from univention_domain_join.join_steps import ntp_configurator

    monkeypatch.setattr(ntp_configurator, 'detect_ntp_configurator', lambda: _StubNtp())
    monkeypatch.setattr(ntp_configurator, 'ntp_server_responds', lambda host: False)
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'example.com'})
    context = JoinContext(
        config=JoinConfig(domain='example.com', ntp_required=True),
        state=MachineState(),
        session=session,
        files=ManagedFiles(),
    )
    with pytest.raises(ntp_configurator.NtpConfigurationException):
        ntp_configurator.NtpConfigurator().configure_time_sync(context)


class _StubNtp:
    name = 'stub'

    def write_config(self, context, dc_ip):
        raise AssertionError('must not write when the server does not respond')

    def sync_now(self, dc_ip):
        raise AssertionError('must not sync when the server does not respond')

    def remove_config(self, context):
        pass

    def backup(self, backup_dir):
        pass


def test_sudo_wrapper_installed_independently_of_nsswitch(monkeypatch, tmp_path):
    wrapper = tmp_path / 'sudo'
    monkeypatch.setattr(ubuntu_module, 'SUDO_WRAPPER_PATH', str(wrapper))
    joiner = DebianJoiner()
    monkeypatch.setattr(joiner, 'sudo_rs_is_used', lambda: True)

    class NoSssd:
        def configure_nsswitch_for_sudo(self, context):
            raise AssertionError('config_sudo is false, nsswitch must not change')

        def revert_nsswitch_for_sudo(self, context):
            pass

    monkeypatch.setattr(joiner, '_sssd', lambda: NoSssd())
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'example.com'})
    context = JoinContext(
        config=JoinConfig(domain='example.com', config_sudo=False, install_sudo_wrapper=True),
        state=MachineState(),
        session=session,
        files=ManagedFiles(),
    )
    joiner._configure_sudo(context)
    assert wrapper.exists()
    assert 'sudo.ws' in wrapper.read_text()


def test_sudo_wrapper_removed_when_disabled(monkeypatch, tmp_path):
    wrapper = tmp_path / 'sudo'
    wrapper.write_text('old wrapper\n')
    monkeypatch.setattr(ubuntu_module, 'SUDO_WRAPPER_PATH', str(wrapper))
    joiner = DebianJoiner()
    session = DcSession(dc_host='10.0.0.4', ucr_variables={'domainname': 'example.com'})
    state = MachineState(applied_config={'install_sudo_wrapper': True})
    context = JoinContext(
        config=JoinConfig(domain='example.com', install_sudo_wrapper=False),
        state=state,
        session=session,
        files=ManagedFiles(),
    )
    joiner.revert_disabled_features(context)
    assert not wrapper.exists()


def test_strip_legacy_ntp_block():
    from univention_domain_join.join_steps.ntp_configurator import _strip_legacy_ntp_block
    content = (
        '#comment\n\n'
        '# BEGIN UCS NTP managed by univention-domain-join\n'
        'server ucs.example.com iburst prefer\n'
        '# END UCS NTP managed by univention-domain-join\n'
    )
    out = _strip_legacy_ntp_block(content)
    assert 'UCS NTP managed by univention-domain-join' not in out
    assert 'server ucs.example.com' not in out
    assert '#comment' in out


def test_adopt_detects_legacy_ntp_marker(tmp_path, monkeypatch):
    from univention_domain_join import adopt
    chrony = tmp_path / 'chrony.conf'
    chrony.write_text(
        '# BEGIN UCS NTP managed by univention-domain-join\n'
        'server ucs.example.com iburst prefer\n'
        '# END UCS NTP managed by univention-domain-join\n'
    )
    monkeypatch.setattr(adopt, 'NTP_DROPIN', str(tmp_path / 'no-dropin'))
    monkeypatch.setattr(adopt, 'CHRONY_CONFIGS', (str(chrony),))
    monkeypatch.setattr(adopt, 'NTPD_CONFIGS', ())
    assert adopt._ntp_configured() is True
