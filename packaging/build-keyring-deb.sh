#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Build the domain-join-expanded-keyring .deb.
#
# The package installs the repository signing key into the system keyring. A
# postinst then writes a single-suite apt .sources file for *this* machine's
# codename, pinned to that key via Signed-By, so apt verifies every repository
# signature automatically.
#
# Why the source is generated at install time instead of shipped statically:
#   * Shipping every suite would make apt fetch suites that do not match the
#     host (harmless but noisy, and it breaks if a suite is ever removed).
#   * A hardcoded Architectures: amd64 would leave arm64 hosts with nothing.
# The postinst therefore selects the host codename from /etc/os-release, only
# enabling a suite this build supports, and omits Architectures so apt defaults
# to the host architecture.
#
# First-install trust: the package itself cannot be verified by the key it
# installs, so users compare the key fingerprint against the value in the git
# README (independent of the Pages CDN) before trusting it. See doc/packaging.md.
#
# Inputs (environment):
#   PUBLIC_KEY_ASC   armored public key file (required)
#   REPO_URL         base URL of the apt repository (required), e.g.
#                    https://owner.github.io/univention-domain-join-expanded
#   DISTS            space separated suites this build supports (default bookworm trixie)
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

# Dearmored keyring file that apt reads via Signed-By.
gpg --dearmor < "$PUBLIC_KEY_ASC" > "$pkgroot$KEYRING_PATH"
chmod 0644 "$pkgroot$KEYRING_PATH"

# -- postinst: write a single-suite source for the host codename -------------
cat > "$pkgroot/DEBIAN/postinst" <<POSTINST
#!/bin/sh
set -e

SOURCES=/etc/apt/sources.list.d/domain-join-expanded.sources
UU_CONF=/etc/apt/apt.conf.d/52univention-domain-join-security
KEYRING=$KEYRING_PATH
REPO_URL='$REPO_URL'
SUPPORTED='$DISTS'

detect_codename() {
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        if [ -n "\${VERSION_CODENAME:-}" ]; then
            printf '%s\n' "\$VERSION_CODENAME"
            return 0
        fi
    fi
    if command -v lsb_release >/dev/null 2>&1; then
        lsb_release -sc 2>/dev/null && return 0
    fi
    printf '%s\n' ''
}

# Return success when the publisher has a <codename>-security suite, so we never
# add an apt source apt cannot fetch. With no HTTP client available we trust the
# pipeline: every supported codename that has a security release publishes one.
have_security_suite() {
    url="\$REPO_URL/dists/\$1-security/Release"
    if command -v curl >/dev/null 2>&1; then
        curl -fsI --max-time 8 "\$url" >/dev/null 2>&1
        return \$?
    fi
    if command -v wget >/dev/null 2>&1; then
        wget -q --spider --timeout=8 "\$url" >/dev/null 2>&1
        return \$?
    fi
    return 0
}

case "\$1" in
    configure)
        codename="\$(detect_codename)"
        if [ -z "\$codename" ]; then
            echo "domain-join-expanded-keyring: could not detect the distribution codename; not adding the apt source." >&2
            exit 0
        fi
        supported=0
        for s in \$SUPPORTED; do
            [ "\$s" = "\$codename" ] && supported=1
        done
        if [ "\$supported" != "1" ]; then
            echo "domain-join-expanded-keyring: '\$codename' is not a supported suite (\$SUPPORTED); not adding the apt source." >&2
            exit 0
        fi
        # Enable the security pocket too, so unattended-upgrades and monitoring
        # (e.g. Checkmk) can classify security releases as such.
        suites="\$codename"
        if have_security_suite "\$codename"; then
            suites="\$suites \$codename-security"
        fi
        cat > "\$SOURCES" <<EOF
Types: deb
URIs: \$REPO_URL
Suites: \$suites
Components: main
Signed-By: \$KEYRING
EOF
        chmod 0644 "\$SOURCES"
        # Teach unattended-upgrades to treat the security pocket as security.
        case " \$suites " in
            *" \$codename-security "*)
                printf '%s\n' "Unattended-Upgrade::Origins-Pattern { \"Univention Domain Join Expanded:\$codename-security\"; };" > "\$UU_CONF"
                chmod 0644 "\$UU_CONF"
                ;;
        esac
        ;;
    abort-upgrade|abort-remove|abort-deconfigure)
        ;;
esac
exit 0
POSTINST
chmod 0755 "$pkgroot/DEBIAN/postinst"

# -- postrm: drop the generated source on remove/purge ----------------------
cat > "$pkgroot/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
case "$1" in
    remove|purge)
        rm -f /etc/apt/sources.list.d/domain-join-expanded.sources
        rm -f /etc/apt/apt.conf.d/52univention-domain-join-security
        ;;
esac
exit 0
POSTRM
chmod 0755 "$pkgroot/DEBIAN/postrm"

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
 Installs the repository signing key and, on a supported suite, adds the apt
 source that pins it, so apt verifies packages from the Univention Domain Join
 Expanded repository.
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
