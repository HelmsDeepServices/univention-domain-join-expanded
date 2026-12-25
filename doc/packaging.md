# Packaging and repository

The project builds four independent source packages from one repository. Each
has its own version and tag, so the wrappers can release without touching the
engine:

| Package | Tag prefix | Contents |
| --- | --- | --- |
| `python3-univention-domain-join-expanded` | `lib-v` | engine, config/state schema, CLI module |
| `univention-domain-join-expanded-cli` | `cli-v` | `univention-domain-join-cli` launcher |
| `univention-domain-join-expanded-tui` | `tui-v` | `univention-domain-join-tui` (dialog) |
| `univention-domain-join-expanded-gui` | `gui-v` | `univention-domain-join` (Qt + pkexec) |

All four replace the official `univention-domain-join` packages. They declare
`Provides`/`Conflicts`/`Replaces` (deb) and `Provides`/`Obsoletes`/`Conflicts`
(RPM), and use epoch `1` so they always compare newer than upstream `1.0-30`.

## Building

```sh
packaging/build-deb.sh lib      # also: cli, tui, gui
packaging/build-rpm.sh          # all RPM subpackages
```

Artifacts land in `out/`. The CI pipeline builds the pilot matrix (Debian 12,
Debian 13, Ubuntu 24.04, Rocky Linux 9); extend the matrices in
`.gitlab-ci.yml` after the repository and upgrade path are proven.

## Publishing

`packaging/publish-repo.sh` assembles a static repository tree and signs it:

```
dists/bookworm/  dists/trixie/  dists/noble/     apt metadata
pool/main/                                       .deb files
rpm/el9/                                         repodata + signed repomd.xml
domain-join-expanded.asc                         public signing key
```

Publish the tree to GitHub Pages (or Cloudflare Pages). Required CI variables:
`GPG_KEY_ID` and, optionally, `GPG_PRIVATE_KEY`. A separate deploy token pushes
the tree to the Pages repository.

## Client setup

apt:

```sh
curl -fsSL https://<host>/domain-join-expanded.asc \
  | sudo tee /usr/share/keyrings/domain-join-expanded.asc >/dev/null
echo "deb [signed-by=/usr/share/keyrings/domain-join-expanded.asc] https://<host> noble main" \
  | sudo tee /etc/apt/sources.list.d/domain-join-expanded.list
sudo apt update
sudo apt install univention-domain-join-expanded-cli
```

dnf:

```ini
# /etc/yum.repos.d/domain-join-expanded.repo
[domain-join-expanded]
name=Univention Domain Join Expanded
baseurl=https://<host>/rpm/el9
enabled=1
repo_gpgcheck=1
gpgcheck=1
gpgkey=https://<host>/domain-join-expanded.asc
```

## Versioning

`debian/changelog` and the RPM `%changelog` of each source package are the
source of truth. Tag a release with the matching prefix, e.g. `cli-v1.2.0`.
The engine version is reported in the config file's `[meta] generator_version`
and in the state file.
