# Security vs. normal updates (future planning)

Status: **not implemented.** This note records how apt and dnf classify updates so
we can decide later whether (and how) to expose a "security" distinction, e.g. so
monitoring such as Checkmk can report security updates separately.

Our repositories currently publish a single suite per distro and carry **no**
security metadata, so every update is "normal":

- apt: `publish-apt-repo.sh` builds one `bookworm` / `trixie` / `jammy` /
  `noble` / `resolute` suite with `Origin: Univention Domain Join Expanded`.
- dnf: `publish-rpm-repo.sh` runs `createrepo_c` only, so there is no
  `updateinfo.xml` and thus no advisories.

## apt (Debian/Ubuntu)

### There is no per-package "security" attribute

apt has **no** field on a package that marks it as a security update. The
`Version:`, `Description:`, and even a string like `1.0.16-security` in the
version are **not** interpreted as "security" by apt. The version is opaque
ordering data; apt, `unattended-upgrades`, and Checkmk will not treat a version
containing "security" specially. Do not rely on the version string.

### "Security" is a property of the archive/suite

Security updates in Debian/Ubuntu come from a **separate archive/suite**
(`bookworm-security`, `noble-security`) whose `Release` file declares the
matching `Origin:`/`Suite:`/`Label:`. That is the only thing tooling keys off:

- **`unattended-upgrades`** matches `origin:archive` in `Allowed-Origins` /
  `Origins-Pattern` (e.g. `Debian:bookworm-security`). It cannot match on version.
- **Checkmk** (`mk_apt`, the "APT Updates" check) uses the `Origin`/`Suite`/
  `Label`/`Archive` fields of the `Release` file to group "Security updates" vs.
  "Normal updates" (and can auto-detect a suite that looks like `*-security`).
  It reads those from the repository metadata, **not** from the version.

### Options if we want apt to expose security updates

1. **Separate `-security` suite (the real mechanism).** Publish security-fix
   versions into their own suite, e.g. `dists/bookworm-security`, with the
   `Release` `Suite:` set to `bookworm-security` (and a distinct
   `Origin`/`Label`). Clients add a second `deb` line for it, and add the origin
   to `unattended-upgrades` `Origins-Pattern`. Checkmk then shows them as
   security updates automatically.
   - Effort: moderate. Extend `publish-apt-repo.sh` to emit an extra suite for
     packages flagged as security; add the client `deb` line + unattended-upgrades
     snippet to the docs. Note Debian discourages third parties from using the
     `-security` name; a clearly-owned origin like `Origin: Univention Domain Join
     Expanded` + `Suite: <distro>-security` and a matching `Origins-Pattern` is the
     clean compromise.
2. **Distinct origin/label, same suite.** Keep one suite but set the `Release`
   `Label` to something Checkmk can pattern-match (e.g. `...-security`). Weaker:
   it classifies the whole suite, not individual packages, and only works if we
   publish security-only repos.
3. **Version string only.** Not recommended and ineffective: neither apt,
   `unattended-upgrades`, nor Checkmk classify by version. It would only help a
   bespoke parser, not standard tooling.

Because a domain-join tool is not an internet-facing daemon, we may decide not to
split apt suites at all and simply document that repo updates are "normal".

## dnf (RHEL family)

dnf has first-class per-update advisory metadata, `updateinfo.xml`, referenced
from `repomd.xml` (`mdtype=updateinfo`). Each `<update type="security">` carries
`severity`, CVE references, an advisory id, and the affected packages. Then
`dnf updateinfo list security`, `dnf upgrade --security`, and `dnf-automatic`
(`upgrade_type = security`) work, and Checkmk's yum/dnf check reports security
updates.

Implementation sketch (future):

1. Generate an `updateinfo.xml` per release, marking the versions we consider
   security fixes (`type="security"`, a `severity`, CVE ids when known).
2. In `publish-rpm-repo.sh`, after `createrepo_c`, run
   `modifyrepo_c --mdtype=updateinfo updateinfo.xml repodata/`.
3. Re-sign `repodata/repomd.xml` (and keep `repomd.xml.asc`).

Effort: moderate. Needs a per-release "is this a security fix" input (a small
file or a release-notes field) and the `modifyrepo_c` step in the publisher.

## Decision for now

Not implemented. If/when monitoring needs to distinguish security updates:

- **dnf**: add `updateinfo.xml` (well-supported, per-package).
- **apt**: the only real mechanism is a separate `-security` suite + origin;
  do **not** try to signal it through the version string.
