#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Publish the built packages to a static apt + dnf repository tree.
#
# The resulting tree is meant to be served as plain static files, e.g. from
# GitHub Pages or Cloudflare Pages:
#
#   dists/bookworm/...  dists/trixie/...  dists/noble/...
#   pool/...
#   rpm/el9/...
#
# Required environment:
#   GPG_KEY_ID     key used to sign Release/InRelease and repomd.xml
#   GPG_PRIVATE_KEY (optional) armored key imported before signing
#   REPO_DIR       output tree (default: ./public)
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$ROOT/out}"
REPO_DIR="${REPO_DIR:-$ROOT/public}"
GPG_KEY_ID="${GPG_KEY_ID:?GPG_KEY_ID must be set}"

if [ -n "${GPG_PRIVATE_KEY:-}" ]; then
    printf '%s' "$GPG_PRIVATE_KEY" | gpg --batch --import
fi

mkdir -p "$REPO_DIR/pool/main" "$REPO_DIR/rpm/el9"

# -- apt --------------------------------------------------------------------
for dist in bookworm trixie noble; do
    component="$REPO_DIR/dists/$dist/main/binary-amd64"
    mkdir -p "$component"
    find "$OUT_DIR" -name '*.deb' -exec cp {} "$REPO_DIR/pool/main/" \;
done

cd "$REPO_DIR"
for dist in bookworm trixie noble; do
    aptly repo add "domain-join-$dist" pool/main 2>/dev/null || \
        aptly repo create -distribution="$dist" -component=main "domain-join-$dist"
    aptly repo add "domain-join-$dist" pool/main
    aptly publish update -gpg-key="$GPG_KEY_ID" -batch "$dist" "domain-join-$dist"
done

# -- rpm --------------------------------------------------------------------
mkdir -p "$REPO_DIR/rpm/el9/Packages"
find "$OUT_DIR" -name '*.rpm' -exec cp {} "$REPO_DIR/rpm/el9/Packages/" \;
createrepo_c "$REPO_DIR/rpm/el9"
gpg --batch --yes --detach-sign --armor -u "$GPG_KEY_ID" "$REPO_DIR/rpm/el9/repomd.xml"

# Export the public key next to the repository so clients can pin it.
gpg --armor --export "$GPG_KEY_ID" > "$REPO_DIR/domain-join-expanded.asc"

echo "Repository tree written to $REPO_DIR"
