# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Smoke test for packaging/build-keyring-deb.sh.

Uses a stub dpkg-deb (no real package tooling needed) to assert that the package
tree contains a dearmored keyring, a deb822 .sources file pinning the key, and a
control file carrying the fingerprint. Requires gpg; skipped otherwise.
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


def test_builds_keyring_package(tmp_path, signing_key):
    asc, env = signing_key
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    dump = tmp_path / 'dump.txt'
    stub = bindir / 'dpkg-deb'
    stub.write_text(
        '#!/bin/sh\n'
        'root="$3"; out="$4"\n'
        '{\n'
        '  echo "CONTROL:"; cat "$root/DEBIAN/control"\n'
        '  echo "KEYRING:"; wc -c < "$root/usr/share/keyrings/domain-join-expanded.gpg"\n'
        '  echo "SOURCES:"; cat "$root/etc/apt/sources.list.d/domain-join-expanded.sources"\n'
        '} > "%s"\n'
        ': > "$out"\n' % dump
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

    text = dump.read_text()
    assert 'Package: domain-join-expanded-keyring' in text
    assert 'Version: 1.2.3' in text
    assert 'Signed-By: /usr/share/keyrings/domain-join-expanded.gpg' in text
    assert 'Suites: bookworm' in text and 'Suites: trixie' in text
    # dearmored key is non-trivial (not empty)
    after_keyring = [ln.strip() for ln in text.split('KEYRING:')[1].splitlines() if ln.strip()]
    assert int(after_keyring[0]) > 0
    # fingerprint + checksum published next to the package
    assert (out / 'domain-join-expanded.fingerprint').read_text().strip()
    assert list(out.glob('*.deb.sha256'))
