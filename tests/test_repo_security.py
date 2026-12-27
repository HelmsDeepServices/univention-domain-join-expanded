# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for packaging/repo_security.py (security classification + updateinfo)."""

import os
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'packaging'))

import repo_security  # noqa: E402


def _write(path, text):
    with open(path, 'w') as handle:
        handle.write(text)
    return str(path)


def test_read_security_releases(tmp_path):
    path = _write(tmp_path / 'sec.txt', '# c\n1.0.16 Critical\n1.0.18\n')
    assert repo_security.read_security_releases(path) == {'1.0.16': 'Critical', '1.0.18': 'Important'}


def test_read_missing_file_is_empty(tmp_path):
    assert repo_security.read_security_releases(str(tmp_path / 'nope')) == {}
    assert repo_security.read_security_releases(None) == {}


def test_is_security(tmp_path):
    path = _write(tmp_path / 'sec.txt', '1.0.16\n')
    assert repo_security.is_security('1.0.16', path) is True
    assert repo_security.is_security('1.0.17', path) is False


def test_build_updateinfo_only_security(tmp_path):
    sec = _write(tmp_path / 'sec.txt', '1.0.16 Critical\n')
    out = str(tmp_path / 'updateinfo.xml')
    packages = [
        ('pkg-cli', '1', '1.0.16', '1.el9', 'noarch', 'pkg-cli-1.0.16-1.el9.noarch.rpm'),
        ('pkg-cli', '1', '1.0.17', '1.el9', 'noarch', 'pkg-cli-1.0.17-1.el9.noarch.rpm'),
    ]
    assert repo_security.build_updateinfo(out, sec, 'el9', packages, date='2026-01-01 00:00:00') == 0
    tree = ET.parse(out).getroot()
    updates = tree.findall('update')
    assert len(updates) == 1
    assert updates[0].get('type') == 'security'
    assert updates[0].findtext('severity') == 'Critical'
    pkg = updates[0].find('pkglist/collection/package')
    assert pkg.get('version') == '1.0.16'
    assert pkg.findtext('filename') == 'pkg-cli-1.0.16-1.el9.noarch.rpm'


def test_build_updateinfo_groups_packages_per_version(tmp_path):
    sec = _write(tmp_path / 'sec.txt', '1.0.16 Critical\n')
    out = str(tmp_path / 'updateinfo.xml')
    packages = [
        ('pkg-lib', '1', '1.0.16', '1.el9', 'noarch', 'pkg-lib-1.0.16-1.el9.noarch.rpm'),
        ('pkg-cli', '1', '1.0.16', '1.el9', 'noarch', 'pkg-cli-1.0.16-1.el9.noarch.rpm'),
        ('pkg-tui', '1', '1.0.16', '1.el9', 'noarch', 'pkg-tui-1.0.16-1.el9.noarch.rpm'),
        ('pkg-gui', '1', '1.0.16', '1.el9', 'noarch', 'pkg-gui-1.0.16-1.el9.noarch.rpm'),
    ]
    assert repo_security.build_updateinfo(out, sec, 'el9', packages, date='2026-01-01 00:00:00') == 0
    updates = ET.parse(out).getroot().findall('update')
    assert len(updates) == 1
    assert updates[0].findtext('id') == 'UCS-DJ-el9-1.0.16-1.el9'
    names = sorted(p.get('name') for p in updates[0].findall('pkglist/collection/package'))
    assert names == ['pkg-cli', 'pkg-gui', 'pkg-lib', 'pkg-tui']


def test_build_updateinfo_none_returns_one(tmp_path):
    sec = _write(tmp_path / 'sec.txt', '1.0.16\n')
    out = str(tmp_path / 'updateinfo.xml')
    packages = [('pkg-cli', '1', '1.0.17', '1.el9', 'noarch', 'pkg-cli-1.0.17-1.el9.noarch.rpm')]
    assert repo_security.build_updateinfo(out, sec, 'el9', packages) == 1
    assert not os.path.exists(out)
