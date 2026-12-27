#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Helpers for classifying security releases and generating dnf advisories.

apt has no per-package security flag (security is a suite/origin property), so the
apt publisher uses :func:`is_security` to build a separate ``<dist>-security``
suite. dnf has real advisory metadata, so the rpm publisher uses
:func:`build_updateinfo` to write an ``updateinfo.xml`` marking those versions as
``type="security"``.

The set of security releases is a plain text file, one version per line, with an
optional severity, e.g.::

    1.0.16 Important
    1.0.18 Critical

Versions are the plain package versions (no Debian epoch, no ``-revision``),
which matches ``rpm``'s ``%{VERSION}`` and the plain version of a ``.deb``.
"""

import os
import sys
import time
from typing import Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

DEFAULT_SEVERITY = 'Important'


def read_security_releases(path: Optional[str]) -> Dict[str, str]:
    """Return ``{version: severity}`` from the security-releases file."""
    entries: Dict[str, str] = {}
    if not path or not os.path.isfile(path):
        return entries
    with open(path, encoding='utf-8') as handle:
        for raw in handle:
            line = raw.split('#', 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            version = parts[0]
            severity = parts[1] if len(parts) > 1 else DEFAULT_SEVERITY
            entries[version] = severity
    return entries


def is_security(version: str, path: Optional[str]) -> bool:
    return version in read_security_releases(path)


def build_updateinfo(
    output_path: str,
    security_path: Optional[str],
    elver: str,
    packages: List[Tuple[str, str, str, str, str, str]],
    date: Optional[str] = None,
) -> int:
    """Write an ``updateinfo.xml`` for security packages; return 1 if none.

    *packages* is a list of ``(name, epoch, version, release, arch, filename)``
    tuples. Only those whose *version* is a configured security release are
    included.
    """
    entries = read_security_releases(security_path)
    selected = [pkg for pkg in packages if pkg[2] in entries]
    if not selected:
        return 1

    # One advisory per (version, release) that lists every affected package. dnf
    # keys advisories on <id>; emitting one update per package under a shared id
    # makes libdnf collapse/drop the extras, so group the packages instead.
    grouped: Dict[Tuple[str, str], List[Tuple[str, str, str, str, str, str]]] = {}
    for pkg in selected:
        grouped.setdefault((pkg[2], pkg[3]), []).append(pkg)

    stamp = date or time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime())
    lines: List[str] = ['<?xml version="1.0" encoding="UTF-8"?>', '<updates>']
    for (version, release), pkgs in grouped.items():
        severity = entries[version]
        update_id = 'UCS-DJ-%s-%s-%s' % (elver, version, release)
        names = ', '.join(sorted({pkg[0] for pkg in pkgs}))
        lines.append('  <update from="univention-domain-join-expanded" status="final" type="security" version="1">')
        lines.append('    <id>%s</id>' % (escape(update_id),))
        lines.append('    <title>%s %s-%s security update</title>' % (escape(names), escape(version), escape(release)))
        lines.append('    <issued date="%s"/>' % (escape(stamp),))
        lines.append('    <updated date="%s"/>' % (escape(stamp),))
        lines.append('    <description>Security update for %s.</description>' % (escape(names),))
        lines.append('    <severity>%s</severity>' % (escape(severity),))
        lines.append('    <pkglist>')
        lines.append('      <collection short="%s">' % (escape(elver),))
        lines.append('        <name>%s</name>' % (escape(elver),))
        for name, epoch, pkg_version, pkg_release, arch, filename in pkgs:
            lines.append(
                '        <package name="%s" epoch="%s" version="%s" release="%s" arch="%s">'
                % (escape(name), escape(epoch), escape(pkg_version), escape(pkg_release), escape(arch))
            )
            lines.append('          <filename>%s</filename>' % (escape(filename),))
            lines.append('        </package>')
        lines.append('      </collection>')
        lines.append('    </pkglist>')
        lines.append('  </update>')
    lines.append('</updates>')

    with open(output_path, 'w', encoding='utf-8') as handle:
        handle.write('\n'.join(lines) + '\n')
    return 0


def _main(argv: List[str]) -> int:
    if not argv:
        print('usage: repo_security.py match <version> <security-file>', file=sys.stderr)
        print('       repo_security.py updateinfo <out> <security-file> <elver> <manifest>', file=sys.stderr)
        return 2
    command, rest = argv[0], argv[1:]

    if command == 'match':
        version, security_path = rest[0], rest[1]
        return 0 if is_security(version, security_path) else 1

    if command == 'updateinfo':
        output_path, security_path, elver, manifest = rest[0], rest[1], rest[2], rest[3]
        packages: List[Tuple[str, str, str, str, str, str]] = []
        if os.path.isfile(manifest):
            with open(manifest, encoding='utf-8') as handle:
                for raw in handle:
                    fields = raw.rstrip('\n').split('\t')
                    if len(fields) >= 6:
                        packages.append(tuple(fields[:6]))  # type: ignore[arg-type]
        return build_updateinfo(output_path, security_path, elver, packages)

    print('unknown command: %s' % (command,), file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))
