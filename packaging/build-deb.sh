#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Build one of the source packages in packaging/<pkg>/ as a Debian source and
# binary package. Usage: packaging/build-deb.sh lib|cli|tui|gui
set -eu

PACKAGE="${1:?usage: build-deb.sh lib|cli|tui|gui}"
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
SOURCE_DIR="$ROOT/packaging/$PACKAGE"
# When DIST is set (e.g. bookworm, trixie) artifacts go to out/<DIST>/ so the
# repository publisher can find them per suite. Otherwise they go to out/.
OUT_ROOT="${OUT_DIR:-$ROOT/out}"
if [ -n "${DIST:-}" ]; then
    OUT_DIR="$OUT_ROOT/$DIST"
else
    OUT_DIR="$OUT_ROOT"
fi

case "$PACKAGE" in
    lib)
        NAME="univention-domain-join-expanded"
        ;;
    cli)
        NAME="univention-domain-join-expanded-cli"
        ;;
    tui)
        NAME="univention-domain-join-expanded-tui"
        ;;
    gui)
        NAME="univention-domain-join-expanded-gui"
        ;;
    *)
        echo "unknown package: $PACKAGE" >&2
        exit 2
        ;;
esac

VERSION="$(dpkg-parsechangelog -l "$SOURCE_DIR/debian/changelog" -SVersion)"
# Strip the epoch (e.g. "1:1.0.0" -> "1.0.0") for the build directory name.
UPSTREAM_VERSION="${VERSION#*:}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
BUILD="$WORK/$NAME-$UPSTREAM_VERSION"
mkdir -p "$BUILD" "$OUT_DIR"

# Assemble the source tree: shared Python sources plus the package's debian/.
if [ "$PACKAGE" = "lib" ]; then
    cp -a "$ROOT/univention_domain_join" "$BUILD/"
    cp -a "$ROOT/setup.py" "$ROOT/setup.cfg" "$ROOT/pyproject.toml" "$ROOT/MANIFEST.in" "$ROOT/README.md" "$BUILD/"
    cp -a "$ROOT/LICENSES" "$BUILD/"
else
    # Wrapper source packages only ship their launcher and desktop assets; they
    # depend on the lib package for the Python implementation.
    cp -a "$ROOT/univention-domain-join.svg" "$ROOT/univention-domain-join.desktop" \
          "$ROOT/com.univention.univention-domain-join.policy" "$BUILD/" 2>/dev/null || true
    cp -a "$ROOT/LICENSES" "$BUILD/"
fi
cp -a "$SOURCE_DIR/debian" "$BUILD/debian"

cd "$BUILD"
dpkg-buildpackage --no-sign -us -uc
cp "$WORK"/*.deb "$WORK"/*.dsc "$WORK"/*.tar.* "$WORK"/*.changes "$OUT_DIR/" 2>/dev/null || true
echo "Built $NAME $VERSION into $OUT_DIR"
