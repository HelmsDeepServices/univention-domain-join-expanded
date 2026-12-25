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

> Scope: the release pipeline currently builds and publishes **Debian only**
> (bookworm, trixie). RPM/RHEL and Ubuntu publishing will be added later.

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
- **build** — builds all four packages for `bookworm` (debian:12) and `trixie`
  (debian:13) inside Docker, uploads `deb-<dist>` artifacts.
- **publish** — on a `v*` tag (or a manual run with *publish* checked): downloads
  the artifacts, restores the existing `gh-pages` tree, regenerates the signed
  indexes additively, and pushes to `gh-pages`.

### Versioning

The version comes from the git tag: `v1.2.3` → `1:1.2.3`. Branch and pull-request
builds get `1:0.0.0+ci.<run>`, a prerelease that sorts below the next real
release, so they never shadow a tagged publish. `packaging/set-deb-version.sh`
applies the version to every package changelog; it is idempotent, so re-running
locally does not pile up entries.

Tag a release to publish:

```sh
git tag v1.0.1
git push origin v1.0.1
```

## Publishing details

`packaging/publish-apt-repo.sh` builds the repository tree under `public/`
(checked out from `gh-pages` in CI):

```
dists/<codename>/Release
dists/<codename>/InRelease            (when signed)
dists/<codename>/Release.gpg          (when signed)
dists/<codename>/main/binary-amd64/Packages(.gz)
pool/<codename>/*.deb
domain-join-expanded.asc              (public signing key)
```

The publisher is **additive**: it copies new `.deb`s into `pool/<codename>` and
regenerates `Packages` from everything present, so older versions remain
installable and clients upgrade in place.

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

apt (signed):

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

## Verifying a publish

```sh
sudo apt update
apt-cache policy univention-domain-join-expanded-cli      # shows the repo version
sudo apt install --reinstall univention-domain-join-expanded-cli
```
