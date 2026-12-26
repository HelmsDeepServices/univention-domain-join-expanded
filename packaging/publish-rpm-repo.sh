#!/bin/sh
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
#
# Assemble (or extend) a static, signed dnf/yum repository from built .rpm files.
#
# Layout written under REPO_DIR:
#
#   rpm/<elver>/Packages/*.rpm
#   rpm/<elver>/repodata/repomd.xml (+ .asc when signed)
#   rpm/domain-join-expanded.asc   (public signing key)
#
# The script is additive: existing RPMs in rpm/<elver>/Packages are kept, and the
# repository metadata is regenerated from everything present, so clients upgrade
# in place and older versions remain installable.
#
# Inputs (environment):
#   OUT_DIR        build output root; expects OUT_DIR/<elver>/*.rpm (e.g. out/el9)
#                  OR OUT_DIR/rpm/*.rpm for a flat set (falls back to el9)
#   REPO_DIR       repository tree (default: <repo>/public)
#   ELVERS         space separated el versions (default: "el9 el10")
#   GPG_KEY_ID     signing key id; when empty the repo is left unsigned
#   GPG_PRIVATE_KEY  optional armored private key, imported before signing
#   GPG_PASSPHRASE   optional passphrase for the signing key
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$ROOT/out}"
REPO_DIR="${REPO_DIR:-$ROOT/public}"
ELVERS="${ELVERS:-el9 el10}"
GPG_KEY_ID="${GPG_KEY_ID:-}"

log() { echo "publish-rpm-repo: $*"; }
fail() { echo "publish-rpm-repo: error: $*" >&2; exit 1; }

command -v createrepo_c >/dev/null 2>&1 || fail "createrepo_c not found (install createrepo-c)"

if [ -n "${GPG_PRIVATE_KEY:-}" ]; then
    log "importing signing key"
    printf '%s' "$GPG_PRIVATE_KEY" | gpg --batch --import
fi

GPG_OPTS="--batch --yes"
RPM_SIGN_DEFINES=""
PASSPHRASE_FILE=""
if [ -n "${GPG_PASSPHRASE:-}" ]; then
    GPG_OPTS="$GPG_OPTS --pinentry-mode loopback --passphrase $GPG_PASSPHRASE"
    # rpmsign is non-interactive only if we hand it the passphrase. Use a private
    # temp file plus an overridden gpg sign command (works on rpm 4.14+, i.e.
    # Rocky 8/9/10 and Ubuntu's rpm).
    PASSPHRASE_FILE="$(mktemp)"
    printf '%s' "$GPG_PASSPHRASE" > "$PASSPHRASE_FILE"
    chmod 600 "$PASSPHRASE_FILE"
    RPM_SIGN_DEFINES="--define __gpg_sign_cmd %{__gpg} gpg --batch --yes --no-verbose --pinentry-mode loopback --passphrase-file $PASSPHRASE_FILE --armor --detach-sign --output %{__signature_filename} %{__plaintext_filename}"
fi
cleanup() { [ -n "$PASSPHRASE_FILE" ] && rm -f "$PASSPHRASE_FILE"; }
trap cleanup EXIT

mkdir -p "$REPO_DIR"

built_any=0
for elver in $ELVERS; do
    src="$OUT_DIR/$elver"
    if [ ! -d "$src" ]; then
        # CI downloads artifacts as artifacts/rpm-<elver>/; normalise is done by
        # the caller, so also accept a flat OUT_DIR for local use.
        src="$OUT_DIR"
    fi
    rpm_count=$(find "$src" -maxdepth 1 -name '*.rpm' 2>/dev/null | wc -l | tr -d ' ')
    if [ "$rpm_count" = "0" ]; then
        log "skipping $elver: no .rpm files in $src"
        continue
    fi
    built_any=1

    packages="$REPO_DIR/rpm/$elver/Packages"
    mkdir -p "$packages"
    log "publishing $rpm_count package(s) for $elver"

    # Sign each RPM before publishing so `gpgcheck=1` clients accept them. Signing
    # the package files is separate from signing repomd.xml (repo_gpgcheck): dnf
    # verifies both. Signing is skipped only when no key is configured.
    for rpm in "$src"/*.rpm; do
        if [ -n "$GPG_KEY_ID" ]; then
            if command -v rpmsign >/dev/null 2>&1; then
                # shellcheck disable=SC2086
                rpmsign --define "_gpg_name $GPG_KEY_ID" $RPM_SIGN_DEFINES --addsign "$rpm" >/dev/null
            else
                fail "rpmsign not found; install the 'rpm' package to sign RPMs"
            fi
        fi
        cp "$rpm" "$packages/"
    done

    createrepo_c --quiet --update "$REPO_DIR/rpm/$elver"

    if [ -n "$GPG_KEY_ID" ]; then
        log "signing $elver repomd.xml"
        # shellcheck disable=SC2086
        gpg $GPG_OPTS --armor --detach-sign -u "$GPG_KEY_ID" \
            -o "$REPO_DIR/rpm/$elver/repodata/repomd.xml.asc" \
            "$REPO_DIR/rpm/$elver/repodata/repomd.xml"
    else
        log "no GPG_KEY_ID set; publishing $elver unsigned (clients need gpgcheck=0)"
    fi
done

if [ "$built_any" = "0" ]; then
    fail "no el version had packages to publish under $OUT_DIR"
fi

if [ -n "$GPG_KEY_ID" ]; then
    gpg --armor --export "$GPG_KEY_ID" > "$REPO_DIR/rpm/domain-join-expanded.asc"
    log "wrote public key to rpm/domain-join-expanded.asc"
fi

log "repository tree written to $REPO_DIR/rpm"
