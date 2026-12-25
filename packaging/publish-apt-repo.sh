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
#   pool/<codename>/*.deb
#   domain-join-expanded.asc              (public signing key)
#
# The script is additive: existing files in REPO_DIR (e.g. older pool/<codename>
# packages restored from the gh-pages branch) are kept, and the Packages index
# is regenerated from everything present in pool/<codename>. This lets clients
# upgrade in place and still pin older versions.
#
# Inputs (environment):
#   OUT_DIR        build output root; expects OUT_DIR/<codename>/*.deb
#   REPO_DIR       repository tree (default: <repo>/public)
#   DISTS          space separated codenames (default: "bookworm trixie")
#   GPG_KEY_ID     signing key id; when empty the repository is left unsigned
#   GPG_PRIVATE_KEY  optional armored private key, imported before signing
#   GPG_PASSPHRASE   optional passphrase for the signing key
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$ROOT/out}"
REPO_DIR="${REPO_DIR:-$ROOT/public}"
DISTS="${DISTS:-bookworm trixie}"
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

    pool="$REPO_DIR/pool/$dist"
    index_dir="$REPO_DIR/dists/$dist/main/binary-amd64"
    mkdir -p "$pool" "$index_dir"

    log "publishing $deb_count package(s) for $dist"
    cp "$src"/*.deb "$pool"/

    # Regenerate the index from every .deb present, including older versions
    # restored from a previous publish.
    ( cd "$REPO_DIR" && apt-ftparchive packages "pool/$dist" ) > "$index_dir/Packages"
    gzip -9c "$index_dir/Packages" > "$index_dir/Packages.gz"

    # Release metadata describing this suite. The config file is kept outside
    # the dist directory so it is not checksummed into the Release file.
    release_conf="$(mktemp)"
    cat > "$release_conf" <<EOF
APT::FTPArchive::Release {
  Origin "Univention Domain Join Expanded";
  Label "univention-domain-join-expanded";
  Suite "$dist";
  Codename "$dist";
  Architectures "amd64";
  Components "main";
  Description "Univention Domain Join Expanded packages for $dist";
};
EOF
    apt-ftparchive -c "$release_conf" release "$REPO_DIR/dists/$dist" \
        > "$REPO_DIR/dists/$dist/Release"
    rm -f "$release_conf"

    if [ -n "$GPG_KEY_ID" ]; then
        log "signing $dist Release"
        # shellcheck disable=SC2086
        gpg $GPG_OPTS --armor --detach-sign -u "$GPG_KEY_ID" \
            -o "$REPO_DIR/dists/$dist/Release.gpg" "$REPO_DIR/dists/$dist/Release"
        # shellcheck disable=SC2086
        gpg $GPG_OPTS --clearsign -u "$GPG_KEY_ID" \
            -o "$REPO_DIR/dists/$dist/InRelease" "$REPO_DIR/dists/$dist/Release"
    else
        log "no GPG_KEY_ID set; publishing $dist unsigned (clients need [trusted=yes])"
    fi
done

if [ "$built_any" = "0" ]; then
    fail "no distribution had packages to publish under $OUT_DIR"
fi

if [ -n "$GPG_KEY_ID" ]; then
    gpg --armor --export "$GPG_KEY_ID" > "$REPO_DIR/domain-join-expanded.asc"
    log "wrote public key to domain-join-expanded.asc"
fi

log "repository tree written to $REPO_DIR"
