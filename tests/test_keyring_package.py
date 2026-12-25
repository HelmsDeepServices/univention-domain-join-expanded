# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Smoke tests for packaging/build-keyring-deb.sh.

Uses a stub dpkg-deb (no real package tooling needed) to assert the package
layout, then executes the generated postinst against fake os-release files to
prove it writes a single-suite, arch-agnostic source for the host codename and
refuses unsupported codenames. Requires gpg; skipped otherwise.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'packaging' / 'build-keyring-deb.sh'

pytestmark = pytest.mark.skipif(shutil.which('gpg') is None, reason='gpg not installed')


@pytest.fixture
def signing_key(tmp_path):
    gnupg = tmp_path / 'gnupg'
    gnupg.mkdir(mode=0o700)
    env = dict(os.environ, GNUPGHOME=str(gnupg))
    subprocess.run(
        ['gpg', '--batch', '--gen-key'],
        input=(
            '%no-protection\nKey-Type: eddsa\nKey-Curve: ed25519\n'
            'Key-Usage: sign\nName-Real: Test\nName-Email: test@example.com\n'
            'Expire-Date: 0\n%commit\n'
        ).encode(),
        env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    asc = tmp_path / 'pub.asc'
    with open(asc, 'wb') as handle:
        subprocess.run(['gpg', '--armor', '--export'], env=env, check=True, stdout=handle,
                       stderr=subprocess.DEVNULL)
    return asc, env


def _build(tmp_path, signing_key):
    """Run the builder with a stub dpkg-deb that copies the tree out."""
    asc, env = signing_key
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    built = tmp_path / 'built'
    stub = bindir / 'dpkg-deb'
    stub.write_text(
        '#!/bin/sh\n'
        'root="$3"; out="$4"\n'
        'cp -a "$root" "%s"\n'
        ': > "$out"\n' % built
    )
    stub.chmod(0o755)

    out = tmp_path / 'out'
    run_env = dict(env, PATH=str(bindir) + os.pathsep + os.environ['PATH'])
    subprocess.run(
        ['sh', str(SCRIPT)],
        env=dict(run_env,
                 PUBLIC_KEY_ASC=str(asc),
                 REPO_URL='https://example.github.io/univention-domain-join-expanded',
                 DISTS='bookworm trixie',
                 OUT_DIR=str(out),
                 VERSION='1.2.3'),
        check=True, stdout=subprocess.DEVNULL,
    )
    return built, out


def test_package_layout(tmp_path, signing_key):
    built, out = _build(tmp_path, signing_key)

    control = (built / 'DEBIAN' / 'control').read_text()
    assert 'Package: domain-join-expanded-keyring' in control
    assert 'Version: 1.2.3' in control

    # Keyring is shipped, dearmored and non-empty.
    keyring = built / 'usr/share/keyrings/domain-join-expanded.gpg'
    assert keyring.is_file() and keyring.stat().st_size > 0

    # Maintainer scripts exist; no static sources file is shipped.
    assert (built / 'DEBIAN' / 'postinst').is_file()
    assert (built / 'DEBIAN' / 'postrm').is_file()
    assert not (built / 'etc/apt/sources.list.d/domain-join-expanded.sources').exists()

    # Fingerprint + checksum published next to the package.
    assert (out / 'domain-join-expanded.fingerprint').read_text().strip()
    assert list(out.glob('*.deb.sha256'))


def _run_postinst(built, tmp_path, codename):
    sandbox = tmp_path / ('sb-' + (codename or 'none'))
    (sandbox / 'etc/apt/sources.list.d').mkdir(parents=True)
    script = (built / 'DEBIAN' / 'postinst').read_text()
    # Redirect the absolute paths into the sandbox so we can run unprivileged.
    script = script.replace(
        '/etc/apt/sources.list.d/domain-join-expanded.sources',
        str(sandbox / 'etc/apt/sources.list.d/domain-join-expanded.sources'),
    ).replace('/etc/os-release', str(sandbox / 'os-release'))
    (sandbox / 'postinst').write_text(script)
    os_release = '' if codename is None else 'VERSION_CODENAME=%s\n' % codename
    (sandbox / 'os-release').write_text(os_release)
    subprocess.run(['sh', str(sandbox / 'postinst'), 'configure'],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return sandbox / 'etc/apt/sources.list.d/domain-join-expanded.sources'


@pytest.mark.parametrize('codename', ['bookworm', 'trixie'])
def test_postinst_writes_single_suite_arch_agnostic_source(tmp_path, signing_key, codename):
    built, _out = _build(tmp_path, signing_key)
    sources = _run_postinst(built, tmp_path, codename)
    assert sources.is_file()
    text = sources.read_text()
    assert 'Suites: %s' % codename in text
    assert 'Signed-By: /usr/share/keyrings/domain-join-expanded.gpg' in text
    # Only one suite stanza, and no hardcoded architecture.
    assert text.count('Types: deb') == 1
    assert 'Architectures:' not in text


def test_postinst_refuses_unsupported_codename(tmp_path, signing_key):
    built, _out = _build(tmp_path, signing_key)
    sources = _run_postinst(built, tmp_path, 'noble')
    assert not sources.exists()
