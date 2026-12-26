#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Rewrite the version of every Debian source package so an in-place `apt upgrade`
# sees a newer package. The version comes from CI (a git tag or a CI run
# number); this script only applies it to the changelogs the deb build reads.
#
# Usage: packaging/set-deb-version.sh <version> [epoch]
#   <version>  Debian upstream version, e.g. 1.0.1 or 1.0.0+ci.42
#   [epoch]    optional epoch prefix, default 1
#
# A fresh changelog stanza is prepended; existing history is preserved. Running
# the script repeatedly with the same or a new version replaces the previous
# "Automated CI build." stanza instead of stacking duplicates.
set -eu

VERSION="${1:?usage: set-deb-version.sh <version> [epoch]}"
EPOCH="${2:-1}"
FULL_VERSION="${EPOCH}:${VERSION}"
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
DATE="$(date -R)"

exec python3 - "$ROOT" "$FULL_VERSION" "$VERSION" "$DATE" <<'PY'
import os
import re
import sys

root, full_version, plain_version, date = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]

names = {
    'lib': 'univention-domain-join-expanded',
    'cli': 'univention-domain-join-expanded-cli',
    'tui': 'univention-domain-join-expanded-tui',
    'gui': 'univention-domain-join-expanded-gui',
}

CI_MARKER = '  * Automated CI build.'
HEADER_RE = re.compile(r'^(\S+) \([^)]*\) ')


def split_stanzas(text):
    """Split a Debian changelog into stanzas (header line + body)."""
    lines = text.splitlines(keepends=True)
    stanzas, current = [], []
    for line in lines:
        if HEADER_RE.match(line) and current:
            stanzas.append(''.join(current))
            current = [line]
        else:
            current.append(line)
    if current:
        stanzas.append(''.join(current))
    return stanzas


for pkg, name in names.items():
    path = os.path.join(root, 'packaging', pkg, 'debian', 'changelog')
    if not os.path.isfile(path):
        sys.exit('set-deb-version: missing %s' % path)
    with open(path, encoding='utf-8') as handle:
        text = handle.read()

    # Drop previously generated CI stanzas so re-runs stay clean.
    kept = [s for s in split_stanzas(text) if CI_MARKER not in s]

    stanza = (
        '%s (%s) unstable; urgency=medium\n\n'
        '%s\n\n'
        ' -- Univention GmbH <packages@univention.de>  %s\n\n'
        % (name, full_version, CI_MARKER, date)
    )
    body = ''.join(kept).lstrip('\n')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(stanza + body)
    print('set-deb-version: set %s to %s' % (name, full_version))

# Keep setup.cfg's version in step so `pip install .`, importlib.metadata and the
# config file's generator_version report the same version the packages carry.
# setup.cfg takes a PEP 440 version without the Debian epoch.
setup_cfg = os.path.join(root, 'setup.cfg')
if os.path.isfile(setup_cfg):
    with open(setup_cfg, encoding='utf-8') as handle:
        text = handle.read()
    new_text, count = re.subn(r'(?m)^version\s*=.*$', 'version = %s' % plain_version, text, count=1)
    if count:
        with open(setup_cfg, 'w', encoding='utf-8') as handle:
            handle.write(new_text)
        print('set-deb-version: set setup.cfg version to %s' % plain_version)
    else:
        print('set-deb-version: warning: no version line in setup.cfg', file=sys.stderr)

# Stamp the RPM spec's Version as well, so `dnf upgrade` sees a newer build. The
# RPM epoch is a separate Epoch: tag, so only the Version: field is updated.
spec = os.path.join(root, 'packaging', 'rpm', 'univention-domain-join-expanded.spec')
if os.path.isfile(spec):
    with open(spec, encoding='utf-8') as handle:
        text = handle.read()
    new_text, count = re.subn(r'(?m)^Version:\s+.*$', 'Version:        %s' % plain_version, text, count=1)
    if count:
        with open(spec, 'w', encoding='utf-8') as handle:
            handle.write(new_text)
        print('set-deb-version: set RPM spec Version to %s' % plain_version)
    else:
        print('set-deb-version: warning: no Version: line in RPM spec', file=sys.stderr)
PY
