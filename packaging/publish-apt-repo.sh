#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Assemble (or extend) a static, signed apt repository from built .deb files.
#
# Layout written under REPO_DIR:
#
#   dists/<codename>/Release
#   dists/<codename>/InRelease            (when a signing key is available)
#   dists/<codename>/Release.gpg          (when a signing key is available)
#   dists/<codename>/main/binary-amd64/Packages(.gz)
#   dists/<codename>-security/...         (only when security releases exist)
#   pool/<codename>/*.deb
#   pool/<codename>-security/*.deb        (security packages, when configured)
#   domain-join-expanded.asc              (public signing key)
#
# apt has no per-package "security" flag; security is a property of the
# suite/archive. Packages whose version is listed in SECURITY_RELEASES are also
# published into a separate <codename>-security suite so unattended-upgrades and
# monitoring (e.g. Checkmk) can classify them.
#
# The script is additive: existing files in REPO_DIR are kept, and the Packages
# index is regenerated from everything present in the pool. This lets clients
# upgrade in place and still pin older versions.
#
# Inputs (environment):
#   OUT_DIR            build output root; expects OUT_DIR/<codename>/*.deb
#   REPO_DIR           repository tree (default: <repo>/public)
#   DISTS              space separated codenames (default: "bookworm trixie")
#   SECURITY_RELEASES  path to the security-releases file (optional)
#   GPG_KEY_ID         signing key id; when empty the repository is left unsigned
#   GPG_PRIVATE_KEY    optional armored private key, imported before signing
#   GPG_PASSPHRASE     optional passphrase for the signing key
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$ROOT/out}"
REPO_DIR="${REPO_DIR:-$ROOT/public}"
DISTS="${DISTS:-bookworm trixie}"
SECURITY_RELEASES="${SECURITY_RELEASES:-$ROOT/packaging/security-releases.txt}"
GPG_KEY_ID="${GPG_KEY_ID:-}"

log() { echo "publish-apt-repo: $*"; }
fail() { echo "publish-apt-repo: error: $*" >&2; exit 1; }

command -v apt-ftparchive >/dev/null 2>&1 || fail "apt-ftparchive not found (install apt-utils)"

# -- optional signing key import --------------------------------------------
if [ -n "${GPG_PRIVATE_KEY:-}" ]; then
    log "importing signing key"
    printf '%s' "$GPG_PRIVATE_KEY" | gpg --batch --import
fi

GPG_OPTS="--batch --yes"
if [ -n "${GPG_PASSPHRASE:-}" ]; then
    GPG_OPTS="$GPG_OPTS --pinentry-mode loopback --passphrase $GPG_PASSPHRASE"
fi

# A .deb's plain version is the Version field with any epoch and -revision
# stripped: "1:1.0.16-1" -> "1.0.16".
deb_plain_version() {
    dpkg-deb -f "$1" Version 2>/dev/null | sed 's/^[0-9]*://; s/-[^-]*$//'
}

is_security_version() {
    [ -f "$SECURITY_RELEASES" ] || return 1
    grep -qE "^[[:space:]]*$1([[:space:]]|$)" "$SECURITY_RELEASES"
}

# publish_suite <suite-name> <pool-dir> <src-dir>
publish_suite() {
    suite="$1"; pool_rel="$2"; src="$3"
    index_dir="$REPO_DIR/dists/$suite/main/binary-amd64"
    mkdir -p "$REPO_DIR/$pool_rel" "$index_dir"
    cp "$src"/*.deb "$REPO_DIR/$pool_rel"/
    ( cd "$REPO_DIR" && apt-ftparchive packages "$pool_rel" ) > "$index_dir/Packages"
    gzip -9c "$index_dir/Packages" > "$index_dir/Packages.gz"

    release_conf="$(mktemp)"
    cat > "$release_conf" <<EOF
APT::FTPArchive::Release {
  Origin "Univention Domain Join Expanded";
  Label "univention-domain-join-expanded";
  Suite "$suite";
  Codename "$suite";
  Architectures "amd64";
  Components "main";
  Description "Univention Domain Join Expanded packages for $suite";
};
EOF
    apt-ftparchive -c "$release_conf" release "$REPO_DIR/dists/$suite" \
        > "$REPO_DIR/dists/$suite/Release"
    rm -f "$release_conf"

    if [ -n "$GPG_KEY_ID" ]; then
        log "signing $suite Release"
        # shellcheck disable=SC2086
        gpg $GPG_OPTS --armor --detach-sign -u "$GPG_KEY_ID" \
            -o "$REPO_DIR/dists/$suite/Release.gpg" "$REPO_DIR/dists/$suite/Release"
        # shellcheck disable=SC2086
        gpg $GPG_OPTS --clearsign -u "$GPG_KEY_ID" \
            -o "$REPO_DIR/dists/$suite/InRelease" "$REPO_DIR/dists/$suite/Release"
    else
        log "no GPG_KEY_ID set; publishing $suite unsigned (clients need [trusted=yes])"
    fi
}

mkdir -p "$REPO_DIR"

# GitHub Pages runs Jekyll on branch deployments unless .nojekyll is present.
# Jekyll would otherwise ignore dotfiles/underscore paths and process the tree;
# for an apt repository the files must be served verbatim.
: > "$REPO_DIR/.nojekyll"

built_any=0
for dist in $DISTS; do
    src="$OUT_DIR/$dist"
    if [ ! -d "$src" ]; then
        log "skipping $dist: $src does not exist"
        continue
    fi
    deb_count=$(find "$src" -maxdepth 1 -name '*.deb' | wc -l | tr -d ' ')
    if [ "$deb_count" = "0" ]; then
        log "skipping $dist: no .deb files in $src"
        continue
    fi
    built_any=1

    log "publishing $deb_count package(s) for $dist"
    publish_suite "$dist" "pool/$dist" "$src"

    # Split security releases into their own suite. apt keys "security" off the
    # suite/origin, so this is what unattended-upgrades and Checkmk classify on.
    security_src="$(mktemp -d)"
    security_count=0
    for deb in "$src"/*.deb; do
        if is_security_version "$(deb_plain_version "$deb")"; then
            cp "$deb" "$security_src/"
            security_count=$((security_count + 1))
        fi
    done
    if [ "$security_count" -gt 0 ]; then
        log "publishing $security_count security package(s) for $dist-security"
        publish_suite "$dist-security" "pool/$dist-security" "$security_src"
    fi
    rm -rf "$security_src"
done

if [ "$built_any" = "0" ]; then
    fail "no distribution had packages to publish under $OUT_DIR"
fi

if [ -n "$GPG_KEY_ID" ]; then
    gpg --armor --export "$GPG_KEY_ID" > "$REPO_DIR/domain-join-expanded.asc"
    log "wrote public key to domain-join-expanded.asc"
fi

log "repository tree written to $REPO_DIR"
