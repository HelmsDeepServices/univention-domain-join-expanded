#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Build the domain-join-expanded-keyring .deb and the matching apt sources files.
#
# This package installs the repository signing key into the system keyring and
# adds an apt source that pins that key with Signed-By. Once installed, apt
# verifies every repository signature automatically, so users never handle the
# key by hand.
#
# First-install trust: the package itself is published next to the repository
# (bootstrap/) together with its sha256 and the key fingerprint. Users download
# it once, compare the fingerprint against the value published in the git README
# (independent of the Pages CDN), and install it. See doc/packaging.md.
#
# Inputs (environment):
#   PUBLIC_KEY_ASC   armored public key file (required)
#   REPO_URL         base URL of the apt repository (required), e.g.
#                    https://owner.github.io/univention-domain-join-expanded
#   DISTS            space separated suites for the sources file (default bookworm trixie)
#   OUT_DIR          output directory (default <repo>/out/keyring)
#   VERSION          package version (default 1.0.0)
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
PUBLIC_KEY_ASC="${PUBLIC_KEY_ASC:?PUBLIC_KEY_ASC must point at the armored public key}"
REPO_URL="${REPO_URL:?REPO_URL must be set, e.g. https://owner.github.io/univention-domain-join-expanded}"
DISTS="${DISTS:-bookworm trixie}"
OUT_DIR="${OUT_DIR:-$ROOT/out/keyring}"
VERSION="${VERSION:-1.0.0}"

PKG=domain-join-expanded-keyring
KEYRING_PATH=/usr/share/keyrings/domain-join-expanded.gpg
SOURCES_DIR=/etc/apt/sources.list.d

log() { echo "build-keyring: $*"; }
fail() { echo "build-keyring: error: $*" >&2; exit 1; }

command -v dpkg-deb >/dev/null 2>&1 || fail "dpkg-deb not found (run on a Debian/Ubuntu host)"
[ -f "$PUBLIC_KEY_ASC" ] || fail "public key not found: $PUBLIC_KEY_ASC"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# -- fingerprint (published for out-of-band verification) -------------------
FINGERPRINT="$(gpg --with-colons --import-options show-only --import "$PUBLIC_KEY_ASC" 2>/dev/null \
    | awk -F: '/^fpr:/{print $10; exit}')"
[ -n "$FINGERPRINT" ] || fail "could not read a fingerprint from $PUBLIC_KEY_ASC"
log "key fingerprint: $FINGERPRINT"

# -- package tree ------------------------------------------------------------
pkgroot="$WORK/$PKG"
install -d "$pkgroot/DEBIAN"
install -d "$pkgroot$(dirname "$KEYRING_PATH")"
install -d "$pkgroot$SOURCES_DIR"

# Dearmored keyring file that apt reads via Signed-By.
gpg --dearmor < "$PUBLIC_KEY_ASC" > "$pkgroot$KEYRING_PATH"
chmod 0644 "$pkgroot$KEYRING_PATH"

# One deb822 .sources stanza per suite, all pinning the same key.
{
    for dist in $DISTS; do
        cat <<EOF
Types: deb
URIs: $REPO_URL
Suites: $dist
Components: main
Architectures: amd64
Signed-By: $KEYRING_PATH

EOF
    done
} > "$pkgroot$SOURCES_DIR/domain-join-expanded.sources"
chmod 0644 "$pkgroot$SOURCES_DIR/domain-join-expanded.sources"

INSTALLED_SIZE="$(du -sk "$pkgroot" | awk '{print $1}')"
cat > "$pkgroot/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: all
Maintainer: Univention GmbH <packages@univention.de>
Section: admin
Priority: optional
Installed-Size: $INSTALLED_SIZE
Depends: apt (>= 2.4.0)
Description: apt signing key and source for Univention Domain Join Expanded
 Installs the repository signing key and adds the apt source that pins it, so
 apt verifies packages from the Univention Domain Join Expanded repository.
 .
 Signing key fingerprint: $FINGERPRINT
EOF

install -d "$OUT_DIR"
dpkg-deb --build --root-owner-group "$pkgroot" "$OUT_DIR/${PKG}_${VERSION}_all.deb" >/dev/null
log "built $OUT_DIR/${PKG}_${VERSION}_all.deb"

# Publish the fingerprint and a checksum next to the package for verification.
printf '%s\n' "$FINGERPRINT" > "$OUT_DIR/domain-join-expanded.fingerprint"
( cd "$OUT_DIR" && sha256sum "${PKG}_${VERSION}_all.deb" > "${PKG}_${VERSION}_all.deb.sha256" )
log "wrote fingerprint and sha256 next to the package"
