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
SECURITY_RELEASES="${SECURITY_RELEASES:-$ROOT/packaging/security-releases.txt}"
GPG_KEY_ID="${GPG_KEY_ID:-}"

log() { echo "publish-rpm-repo: $*"; }
fail() { echo "publish-rpm-repo: error: $*" >&2; exit 1; }

command -v createrepo_c >/dev/null 2>&1 || fail "createrepo_c not found (install createrepo-c)"

if [ -n "${GPG_PRIVATE_KEY:-}" ]; then
    log "importing signing key"
    printf '%s' "$GPG_PRIVATE_KEY" | gpg --batch --import
fi

GPG_OPTS="--batch --yes"
if [ -n "${GPG_PASSPHRASE:-}" ]; then
    GPG_OPTS="$GPG_OPTS --pinentry-mode loopback --passphrase $GPG_PASSPHRASE"
fi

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
    # The RPMs are signed during the build-rpm job (native rpmsign on Rocky); this
    # step only copies them and signs repomd.xml below.
    cp "$src"/*.rpm "$packages"/

    createrepo_c --quiet --update "$REPO_DIR/rpm/$elver"

    # Add security advisory metadata (updateinfo.xml) for versions listed in the
    # security-releases file, so `dnf upgrade --security`, `dnf updateinfo` and
    # monitoring can classify them. Built from every .rpm in the repo so older
    # security releases stay advisory-tracked.
    if command -v modifyrepo_c >/dev/null 2>&1 && [ -f "$SECURITY_RELEASES" ]; then
        manifest="$(mktemp)"
        for rpm in "$REPO_DIR/rpm/$elver"/Packages/*.rpm; do
            [ -e "$rpm" ] || continue
            # name, epoch, version, release, arch, filename (tab separated).
            query="$(rpm -qp --qf '%{NAME}\t%{EPOCHNUM}\t%{VERSION}\t%{RELEASE}\t%{ARCH}\t%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}.rpm\n' "$rpm" 2>/dev/null || true)"
            # Command substitution strips the trailing newline, so re-add it;
            # otherwise every record is concatenated onto one line and only the
            # first package is ever parsed.
            [ -n "$query" ] && printf '%s\n' "$query" >> "$manifest"
        done
        updateinfo="$(mktemp)"
        if python3 "$ROOT/packaging/repo_security.py" updateinfo "$updateinfo" "$SECURITY_RELEASES" "$elver" "$manifest"; then
            log "adding security updateinfo.xml for $elver"
            modifyrepo_c --mdtype=updateinfo "$updateinfo" "$REPO_DIR/rpm/$elver/repodata"
        fi
        rm -f "$manifest" "$updateinfo"
    fi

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
