# Security vs. normal updates

Implemented. This documents how the pipeline classifies security releases for apt
and dnf so that `unattended-upgrades`, `dnf --security`, and monitoring such as
Checkmk can tell them apart.

## How a release is marked as security

`packaging/security-releases.txt` lists the plain package versions that fix a
security issue, one per line, with an optional severity:

```
1.0.16 Critical
1.0.18 Important
```

- The version is the plain version (no Debian epoch, no `-revision`): the git tag
  without the leading `v` (`v1.0.16` -> `1.0.16`). This matches rpm `%{VERSION}`
  and the plain version of the `.deb`.
- Severity is one of `Low`, `Moderate`, `Important`, `Critical` (default
  `Important`).
- The file is read by both publishers; keep it in sync with the release tag.

`packaging/repo_security.py` contains the shared logic (`read_security_releases`,
`is_security`, `build_updateinfo`) and a small CLI used by the rpm publisher.

## apt (Debian/Ubuntu)

apt has **no per-package security attribute**; security is a property of the
suite/origin, which is what `unattended-upgrades` and Checkmk key off. So the apt
publisher (`publish-apt-repo.sh`) now:

- always publishes the normal suite (`bookworm`, `trixie`, ...);
- additionally, for every `.deb` whose plain version is listed in
  `security-releases.txt`, publishes it into a **`<codename>-security`** suite
  (`dists/<codename>-security`, `pool/<codename>-security`) with
  `Suite: <codename>-security` in the `Release` file.

Both suites are signed like the normal one. Do **not** try to signal security
through the version string: apt, `unattended-upgrades`, and Checkmk ignore that.

### Client setup for the security suite

Clients add a second `deb` line for the security suite and tell
`unattended-upgrades` about the origin. Example (Debian 12):

```
# /etc/apt/sources.list.d/domain-join-expanded.list
deb [signed-by=/usr/share/keyrings/domain-join-expanded.asc] https://<host>/ bookworm main
deb [signed-by=/usr/share/keyrings/domain-join-expanded.asc] https://<host>/ bookworm-security main
```

```
# /etc/apt/apt.conf.d/50unattended-upgrades  (add to Origins-Pattern)
"Univention Domain Join Expanded:bookworm-security";
```

Checkmk's APT check then reports these as security updates (it groups by the
`Release` `Origin`/`Suite`).

## dnf (RHEL family)

dnf has real per-package advisory metadata. The rpm publisher
(`publish-rpm-repo.sh`) now, after `createrepo_c`, builds an `updateinfo.xml` from
the packages present whose version is listed in `security-releases.txt` (as
`type="security"` with a severity) and injects it with
`modifyrepo_c --mdtype=updateinfo` before re-signing `repomd.xml`.

Result: `dnf updateinfo list security`, `dnf upgrade --security`,
`dnf-automatic` (`upgrade_type = security`) and Checkmk's yum/dnf check all
classify these updates as security.

## Caveats

- A version listed in `security-releases.txt` is published into the apt
  `<codename>-security` suite **in addition to** the normal suite (the same
  package is in both). That is intentional: normal updates keep flowing, and
  security-aware tooling sees the security pocket.
- The `-security` suite only exists once at least one security release has been
  published for that codename; clients adding the second `deb` line before then
  will see an empty suite (harmless).
- Keep `security-releases.txt` maintained; an empty file means "everything is a
  normal update" and neither publisher creates security metadata.
