#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Build the RPM subpackages from packaging/rpm/univention-domain-join-expanded.spec.
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
SPEC="$ROOT/packaging/rpm/univention-domain-join-expanded.spec"
OUT_ROOT="${OUT_DIR:-$ROOT/out}"
# When DIST is set (e.g. el9, el10) artifacts go to out/<DIST>/ so the repository
# publisher can find them per el version. Otherwise they go to out/rpm/.
if [ -n "${DIST:-}" ]; then
    OUT_DIR="$OUT_ROOT/$DIST"
else
    OUT_DIR="$OUT_ROOT/rpm"
fi

VERSION="$(awk '/^Version:/ {print $2; exit}' "$SPEC")"
NAME="univention-domain-join-expanded"

TOPDIR="${RPM_TOPDIR:-$HOME/rpmbuild}"
mkdir -p "$TOPDIR"/{SOURCES,SPECS,BUILD,BUILDROOT,RPMS,SRPMS}

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/$NAME-$VERSION"
mkdir -p "$STAGE"
cp -a "$ROOT/univention_domain_join" "$STAGE/"
cp -a "$ROOT/setup.py" "$ROOT/setup.cfg" "$ROOT/pyproject.toml" "$ROOT/MANIFEST.in" "$ROOT/README.md" "$STAGE/"
cp -a "$ROOT/univention-domain-join.svg" "$ROOT/univention-domain-join.desktop" \
      "$ROOT/com.univention.univention-domain-join.policy" "$STAGE/"
cp -a "$ROOT/LICENSES" "$STAGE/"

tar -C "$WORK" -czf "$TOPDIR/SOURCES/$NAME-$VERSION.tar.gz" "$NAME-$VERSION"
cp "$SPEC" "$TOPDIR/SPECS/"

rpmbuild -ba "$TOPDIR/SPECS/$(basename "$SPEC")"
mkdir -p "$OUT_DIR"
find "$TOPDIR/RPMS" -name '*.rpm' -exec cp {} "$OUT_DIR/" \;
echo "Built RPMs into $OUT_DIR"
