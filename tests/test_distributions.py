# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for distribution detection, UDM version reporting and support gating."""

import pytest

from univention_domain_join.utils import distributions as dist


def _fake_os_release(monkeypatch, content):
    path = '/tmp/kilo-os-release-test'
    with open(path, 'w') as handle:
        handle.write(content)
    monkeypatch.setattr(dist, 'get_os_release', lambda: dist._read_os_release(path))


@pytest.mark.parametrize('distro_id,version,codename,family', [
    ('debian', '12', 'bookworm', 'ubuntu'),
    ('debian', '13', 'trixie', 'ubuntu'),
    ('ubuntu', '22.04', 'jammy', 'ubuntu'),
    ('ubuntu', '24.04', 'noble', 'ubuntu'),
    ('ubuntu', '26.04', 'resolute', 'ubuntu'),
])
def test_detect_debian_ubuntu(monkeypatch, distro_id, version, codename, family):
    _fake_os_release(
        monkeypatch,
        'ID=%s\nVERSION_ID="%s"\nVERSION_CODENAME=%s\n' % (distro_id, version, codename),
    )
    d = dist.detect_distribution()
    assert d.id == distro_id
    assert d.family == family
    assert d.codename == codename
    assert dist.supported_distribution(d) is True


def test_debian_release_aliases(monkeypatch):
    _fake_os_release(monkeypatch, 'ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm\n')
    assert dist.get_release() == '24.04'
    _fake_os_release(monkeypatch, 'ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\n')
    assert dist.get_release() == '26.04'


@pytest.mark.parametrize('version', ['22.04', '24.04', '26.04'])
def test_ubuntu_reports_own_version(monkeypatch, version):
    _fake_os_release(monkeypatch, 'ID=ubuntu\nVERSION_ID="%s"\n' % version)
    assert dist.get_release() == version


def test_id_like_fallback(monkeypatch):
    _fake_os_release(monkeypatch, 'ID=linuxmint\nID_LIKE="ubuntu debian"\nVERSION_ID="21"\n')
    d = dist.detect_distribution()
    assert d.family == 'ubuntu'


def test_unknown_distribution_is_unsupported(monkeypatch):
    _fake_os_release(monkeypatch, 'ID=arch\nVERSION_ID="rolling"\n')
    d = dist.detect_distribution()
    assert d.family == 'unknown'
    assert dist.supported_distribution(d) is False


def test_supported_codenames():
    codenames = dist.supported_codenames()
    for expected in ('bookworm', 'trixie', 'jammy', 'noble', 'resolute'):
        assert expected in codenames
