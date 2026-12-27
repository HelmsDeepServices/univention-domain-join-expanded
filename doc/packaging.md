# Packaging and repository

The project builds four independent Debian source packages from one repository.
Each has its own changelog; the release pipeline stamps them with a single
version so an in-place `apt upgrade` always sees a newer package.

| Package | Contents |
| --- | --- |
| `python3-univention-domain-join-expanded` | engine, config/state schema, CLI module |
| `univention-domain-join-expanded-cli` | `univention-domain-join-cli` launcher |
| `univention-domain-join-expanded-tui` | `univention-domain-join-tui` (dialog) |
| `univention-domain-join-expanded-gui` | `univention-domain-join` (Qt + pkexec) |

All four replace the official `univention-domain-join` packages: they declare
`Provides`/`Conflicts`/`Replaces` and use epoch `1` so they compare newer than
upstream `1.0-30`.

Installing any of ours removes the **whole** official set, not just the matching
piece. The official packages form a chain (`univention-domain-join` GUI →
`univention-domain-join-cli` → `python3-univention-domain-join`), so replacing
only part of it would leave a dangling dependency. To force a clean, atomic
replacement:

- our **lib** declares `Breaks: univention-domain-join-cli (<< 1:0~),
  univention-domain-join (<< 1:0~)`;
- our **cli** declares `Breaks: univention-domain-join (<< 1:0~)` (so removing the
  official CLI also removes the official GUI that depends on it);
- our **gui** `Provides`/`Conflicts`/`Replaces: univention-domain-join`.

The `<< 1:0~` version bound is deliberate: a **versioned** `Breaks` matches only
real packages (the official ones, at epoch 0), never our own GUI, which merely
`Provides: univention-domain-join` at epoch 1. So installing our CLI removes the
official GUI without breaking our own.

> Scope: the release pipeline builds and publishes **Debian 12/13, Ubuntu
> 22.04/24.04/26.04, and Rocky/RHEL 9/10** (apt + dnf). Fedora is not yet in the
> RPM matrix.

> Tested vs intended: the **CLI** and **TUI** packages are tested end to end on
> Debian 12/13 (install, join, `--check`, reboot, in-place `apt upgrade`). The
> **GUI** package and the **replacement of the official `univention-domain-join`
> package** are built and intended to work but have not been exercised yet.

## Building locally

```sh
packaging/build-deb.sh lib      # also: cli, tui, gui
```

Artifacts land in `out/`. To build for a specific suite layout (as CI does):

```sh
DIST=bookworm packaging/build-deb.sh lib   # -> out/bookworm/*.deb
```

## Release pipeline (GitHub Actions)

`.github/workflows/release.yml`:

- **lint** — flake8, isort, mypy, pytest on every push and pull request.
- **build** — builds all four packages for every distro in the build matrix
  (`bookworm`/debian:12, `trixie`/debian:13, `jammy`/ubuntu:22.04,
  `noble`/ubuntu:24.04, `resolute`/ubuntu:26.04) inside Docker,
  uploads `deb-<dist>` artifacts. The matrix is the single source of truth for
  which suites are built and published.
- **install-smoke** — installs the built library + CLI in each distro image with
  real dependency resolution and runs `--show-config` and the imports, so a
  wrong/absent dependency name or a broken entry point fails per distro before
  anything is published.
- **publish** — on a `v*` tag (or a manual run with *publish* checked): downloads
  the artifacts, derives the suite list from them, restores the existing
  `gh-pages` tree, regenerates the signed indexes additively, builds the keyring
  bootstrap package, and pushes to `gh-pages`. The publish job depends on `lint`,
  `build` and `install-smoke`, so a failing test, build or install skips
  publishing.

### apt version requirement

The keyring package's `Signed-By` uses a **dearmored keyring file** and the
deb822 `.sources` format, which need `apt >= 2.4`. Ubuntu 22.04 (jammy) ships
apt 2.4.x, so it is supported, but this is the version most likely to have rough
edges; the `install-smoke` job exercises it. If jammy ever fails on `Signed-By`,
fall back to the one-line `deb [signed-by=…]` form for that suite.

### Versioning

The version comes from the git tag: `v1.2.3` → `1:1.2.3`. Branch and pull-request
builds get `1:0.0.0+ci.<run>`, a prerelease that sorts below the next real
release, so they never shadow a tagged publish. `packaging/set-deb-version.sh`
applies the version to every package changelog (and keeps `setup.cfg` in sync);
it is idempotent, so re-running locally does not pile up entries.

Tag a release to publish:

```sh
git tag v1.0.3
git push origin v1.0.3
```

Note: a tag must point at a commit that contains the current workflow. If you
move a tag after fixing the pipeline, force-push it (`git push --force origin
v1.0.3`) so the corrected workflow runs.

## Publishing details

`packaging/publish-apt-repo.sh` builds the repository tree under `public/`
(checked out from `gh-pages` in CI):

```
dists/<codename>/Release
dists/<codename>/InRelease            (when signed)
dists/<codename>/Release.gpg          (when signed)
dists/<codename>/main/binary-amd64/Packages(.gz)
dists/<codename>-security/...         (security releases only, see below)
pool/<codename>/*.deb
pool/<codename>-security/*.deb        (security releases only)
domain-join-expanded.asc              (public signing key, armored)
bootstrap/domain-join-expanded-keyring_latest_all.deb   (stable name; keyring pkg)
bootstrap/domain-join-expanded-keyring_<ver>_all.deb    (the versioned copy)
bootstrap/domain-join-expanded-keyring_latest_all.deb.sha256
bootstrap/domain-join-expanded.fingerprint
bootstrap/index.html                  (directory listing, since Pages has none)
.nojekyll                             (stops GitHub Pages running Jekyll)
```

`bootstrap/domain-join-expanded-keyring_latest_all.deb` is a copy of the newest
keyring package under a fixed name, so you never have to guess the version.
GitHub Pages does not serve directory listings; open
`$base/bootstrap/` in a browser to see the generated `index.html` listing the
available files.

The publisher is **additive**: it copies new `.deb`s into `pool/<codename>` and
regenerates `Packages` from everything present, so older versions remain
installable and clients upgrade in place. When the `gh-pages` branch already
exists, the workflow fetches it through the already-authenticated `origin` and
checks it out as a worktree (a token-embedded clone URL clashes with
`actions/checkout`'s auth header and hangs).

### Security updates

apt has no per-package security flag, so security is expressed as a separate
suite. Versions listed in `packaging/security-releases.txt` are published into
`dists/<codename>-security` as well as the normal suite; `unattended-upgrades` and
Checkmk classify them via that suite/origin. The dnf publisher marks the same
versions as `type="security"` in an `updateinfo.xml` advisory. See
[security-updates.md](security-updates.md) for the full behaviour, the client
`deb`/`Origins-Pattern` setup, and caveats.

### Signing

The pipeline signs `Release`/`InRelease` with the key in the `GPG_KEY_ID` secret.
Configure these repository secrets:

| Secret | Purpose |
| --- | --- |
| `GPG_KEY_ID` | id of the signing key (required to sign; unsigned otherwise) |
| `GPG_PRIVATE_KEY` | armored private key, imported before signing |
| `GPG_PASSPHRASE` | passphrase for the key, if any |

The public key is exported to `domain-join-expanded.asc` next to the repository.
To rotate the key, generate a new one, update the secrets, and re-publish; clients
that pin the old key keep working until they update their keyring.

## Client setup

GitHub Pages serves the repository from the project subpath, e.g.
`https://<owner>.github.io/univention-domain-join-expanded/`.

### Recommended: the keyring bootstrap package

The pipeline publishes `domain-join-expanded-keyring` under `bootstrap/`. It
installs the repository signing key into `/usr/share/keyrings/`. A `postinst`
then writes a **single-suite** apt `.sources` file for the machine's detected
codename (only if that suite is supported), pinned to the key with `Signed-By`
and with no hardcoded architecture, so `arm64` hosts work too. After installing
it once, apt verifies every repository signature automatically and no further
key handling is needed.

```sh
base=https://<owner>.github.io/univention-domain-join-expanded
# 1. Download the keyring package and its checksum/fingerprint
curl -fsSLO "$base/bootstrap/domain-join-expanded-keyring_latest_all.deb"
curl -fsSLO "$base/bootstrap/domain-join-expanded-keyring_latest_all.deb.sha256"
curl -fsSL  "$base/bootstrap/domain-join-expanded.fingerprint" -o /tmp/kr.fpr

# 2. Verify the download and the signing key BEFORE trusting it
sha256sum -c domain-join-expanded-keyring_latest_all.deb.sha256
#    Compare this fingerprint against the one published in the project README
#    (which lives in git, independent of the Pages CDN):
cat /tmp/kr.fpr
dpkg-deb -x domain-join-expanded-keyring_latest_all.deb /tmp/kr
gpg --show-keys --with-fingerprint /tmp/kr/usr/share/keyrings/domain-join-expanded.gpg

# 3. Install it, then install the tools
sudo apt install ./domain-join-expanded-keyring_latest_all.deb
sudo apt update
sudo apt install univention-domain-join-expanded-cli
```

The fingerprint check is the one step that anchors trust: the package's own
signature cannot be verified by the key it is installing, so you compare the key
fingerprint against the value in the git README (or the GitHub release notes).
After that, `apt` does all verification for you.

### Manual alternative

If you prefer not to install the keyring package, add the key and source by hand:

```sh
base=https://<owner>.github.io/univention-domain-join-expanded
sudo install -d /usr/share/keyrings
curl -fsSL "$base/domain-join-expanded.asc" \
  | sudo tee /usr/share/keyrings/domain-join-expanded.asc >/dev/null
echo "deb [signed-by=/usr/share/keyrings/domain-join-expanded.asc] $base bookworm main" \
  | sudo tee /etc/apt/sources.list.d/domain-join-expanded.list
sudo apt update
sudo apt install univention-domain-join-expanded-cli
```

Replace `bookworm` with `trixie` on Debian 13. For an unsigned repository (no
`GPG_KEY_ID` configured) use `[trusted=yes]` instead of `signed-by=...` for local
testing only.

### Rocky / RHEL (dnf)

The pipeline also publishes a signed dnf repository under `rpm/<elver>/`
(`el9`, `el10`). Add it on a Rocky/RHEL host:

```sh
base=https://<owner>.github.io/univention-domain-join-expanded
sudo rpm --import "$base/rpm/domain-join-expanded.asc"
sudo tee /etc/yum.repos.d/domain-join-expanded.repo >/dev/null <<EOF
[domain-join-expanded]
name=Univention Domain Join Expanded
baseurl=$base/rpm/el9
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=$base/rpm/domain-join-expanded.asc
EOF
sudo dnf install univention-domain-join-expanded-cli
```

Use `rpm/el10` on Rocky/RHEL 10. The RPMs need no EPEL: the engine uses only the
Python standard library.

## Verifying a publish

```sh
sudo apt update
apt-cache policy univention-domain-join-expanded-cli      # shows the repo version
sudo apt install --reinstall univention-domain-join-expanded-cli
```

If `apt update` does not show the new version, the GitHub Pages CDN may still be
serving a cached index; `sudo rm -rf /var/lib/apt/lists/* && sudo apt update`
forces a refetch. GitHub Pages also takes about a minute to redeploy after a push.

## Not yet implemented

These are known gaps, tracked for later work; nothing here is claimed to work yet:

- **RPM/RHEL** — built, signed and published for `el9` and `el10`; validated on
  real Rocky 9 and Rocky 10 hosts (signed dnf install, adopt, apply, `--check`,
  reboot, domain `id`, LDAP `sudo`). See [test-plan-rocky.md](test-plan-rocky.md).
  Note: use `rpm/el10` on Rocky/RHEL 10 (the el9 RPMs need `python(abi) = 3.9`).
- **Fedora** — not in the RPM matrix yet.
- **GUI validation** — the Qt GUI is packaged and intended to run unprivileged
  through `pkexec`, but has not been launched/tested.
- **Official-package replacement** — the `Provides`/`Conflicts`/`Replaces`/
  `Breaks` + epoch metadata now replaces the whole official set atomically (see
  above), but this has not been exercised in a live upgrade from the official
  packages yet.
- **Repository retention/GC** — old `.deb`/`.rpm` files are never pruned; the
  pools grow unbounded and every publish regenerates the metadata over the full
  history.

Done and shipped:

- **Keyring distribution** — `packaging/build-keyring-deb.sh` builds a
  `domain-join-expanded-keyring` package (dearmored key + a `Signed-By`-pinned
  `.sources` file), published under `bootstrap/` by the pipeline.
- **Out-of-band fingerprint verification** — the pipeline publishes the key
  fingerprint (`bootstrap/domain-join-expanded.fingerprint`) and a `.sha256` of
  the keyring package; the README carries the authoritative fingerprint in git,
  so users can verify the key before trusting it (see Client setup above).

