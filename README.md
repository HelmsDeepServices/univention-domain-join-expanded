<!--
SPDX-FileCopyrightText: 2017-2025 Univention GmbH
SPDX-License-Identifier: AGPL-3.0-only
-->
# Univention Domain Join Expanded

This is an assistant for joining Ubuntu, Debian, Rocky Linux, and other computers into Univention Corporate
Server (UCS) domains. It is based off the official Univention Domain Join package for Ubuntu 24.04 LTS. 
It will perform the following steps for you:

- Create an LDAP object for your Ubuntu computer on UCS
- Configure DNS
- Configure Kerberos
- Configure the login manager, if necessary
- Configure PAM
- Configure SSSD
- (Optional) Configure NTP
  - NTP configuration supports `chrony`, `ntpd`, `ntpsec`, and `systemd-timesyncd`. The script auto-detects the time synchronization service in use and configures the UCS DC as the preferred NTP server. If no supported service is found, it falls back to a one-time `ntpdate` synchronization.
- (Optional) Configures ldap_access_filter in SSSD. Restrict which users/groups can log in. 
- (Optional) Configure sync of SSH keys from the LDAP directory if the univention-ssh-key-sync Cool Solution is set up on your Domain Controller. 
  - https://help.univention.com/t/cool-solution-sync-ssh-keys-via-ldap/21315
  - https://github.com/univention/cool-solutions/tree/ucs-5.2/master/univention-ssh-key-sync
- (Optional) Configure the sudo LDAP feature to search your LDAP directory for sudo-rules created by the univention-sudo-ldap-server Cool Solution on your Domain Controller. This replicates the functionality of univention-sudo-ldap-host on non-UCS linux systems. 
  - https://help.univention.com/t/cool-solution-setup-sudo-with-ldap-on-multiserver-environments/21963
  - https://github.com/univention/cool-solutions/tree/ucs-5.2/master/univention-sudo-ldap-host
  - https://github.com/univention/cool-solutions/tree/ucs-5.2/master/univention-sudo-ldap-server
  - http://www.sudo.ws/sudo/sudoers.ldap.man.html

## Configuration-driven, idempotent design

Unlike the original script, this tool stores what you asked for in a configuration
file and converges the machine to that state. Re-running it is safe: it only changes
what differs, and turning a feature off reverts exactly the changes that feature made.

- **Intent** lives in `/etc/univention/domain-join-expanded.conf` (mode `0600`, root-owned).
- **Observed state** (UCR snapshot, DNs, machine-secret fingerprint, managed files) lives
  in `/var/lib/univention-domain-join-expanded/state.json`.
- The first run must be interactive: it creates the computer object and fetches UCR from
  the DC. After that, machines can be re-converged **without admin credentials** from the
  cached state and `/etc/machine.secret`, so a new config can be pushed and re-applied
  remotely. If a change genuinely needs the DC, the CLI applies all local steps and exits
  with code `3` so a wrapper can prompt and re-run.
- A local-only run refuses to use a cache that is provably stale — missing UCR data, a
  machine secret that changed since the last join, or a configured domain that differs
  from the cached one. In that case it exits `3` and asks for credentials or
  `--refresh-ucr` instead of writing configuration derived from stale data.
- The machine secret is **not rotated** on every run; use `--force-secret` to rotate it
  deliberately.
- The CLI never prompts. The TUI (`dialog`) and GUI (Qt + `pkexec`) collect the settings,
  write the config through the CLI, then run the CLI.

Univention Domain Join Expanded supports the following Linux distributions:

- `ubuntu2604`
  - Ubuntu 26.04 LTS („Resolute Raccoon")
  - Ubuntu 26.04 LTS LXC (Proxmox)
- `ubuntu2404`
  - Ubuntu 24.04 LTS („Noble Numbat")
  - Ubuntu 24.04 LTS LXC (Proxmox)
- `ubuntu2204`
  - Ubuntu 22.04 LTS („Jammy Jellyfish“)
  - Ubuntu 22.04 LTS LXC (Proxmox)
  - Linux Mint 21 („Vanessa“)
- `debian13`
  - Debian 13 („Trixie“))
  - Debian 13 LXC (Proxmox)
  - Proxmox VE 9
- `debian12`
  - Debian 12 („Bookworm“))
  - Debian 12 LXC (Proxmox)
- `rocky10`
  - Rocky Linux 10.0 („Red Quartz“))
  - Rocky Linux 10.0 LXC (Proxmox)
- `rocky9`
  - Rocky Linux 9.8 („Blue Onyx“))
  - Rocky Linux 9.8 LXC (Proxmox)

Univention Domain Join Expanded has been tested on UCS 5.2 domains. 

Univention Domain Join Expanded supports the Gnome and Unity desktop environments. The
configuration of the login manager of other desktop environments may not work,
but can be skipped by setting `configure_login_manager = false` (or passing
`--skip-login-manager`) to `univention-domain-join-cli`.

# Limitations:

- Support for Ubuntu 22.04 is theoretically fully implemented, but I have not done testing myself since I have no remaining machines on that OS. Support for that platform in this tool is likely to be dropped in April 2027 when standard support for that OS ends. 
- Support for Fedora 45 and Fedora Atomic/Aurora Linux is planned but not yet implemented.
- The GUI has been reworked to run unprivileged and call the CLI through `pkexec`. It is packaged and **intended** to work, but has **not** been tested (not on any desktop environment). The TUI (`univention-domain-join-tui`, using `dialog`) is the recommended interactive front end on servers.
- Installing these packages is **intended** to replace the official `univention-domain-join` packages (via `Provides`/`Conflicts`/`Replaces` and a higher epoch), but replacement-over-official has **not** been tested in a live upgrade.
- Support for Desktop Environments outside of the versions supported in the original/official Univention Domain Join application is not yet implemented. This includes newer Unity/GNOME versions in OS versions newer than Ubuntu 24.04. If using a DE that uses SDDM (such as KDE) you probably do not need to change its config, since the SSSD and PAM steps may be enough. Set `configure_login_manager = false` in these cases.
- If using `--config-sudo` on Ubuntu 26.04: the Rust-based `sudo-rs` does not support sudoers lookup via SSSD like the traditional `sudo.ws`. Domain users therefore have to use `sudo.ws`, or you enable the optional wrapper (`install_sudo_wrapper = true`, or `--install-sudo-wrapper`). The wrapper uses `sudo.ws` for domain users and keeps `sudo-rs` for local users. Once `sudo-rs` gains this feature, the wrapper can be removed by setting the option back to `false`. Please see Ubuntu bug #2130433.

# Usage

```
usage: univention-domain-join-cli [-h] [--config FILE] [--save-config FILE]
                                  [--show-config] [--adopt] [--check] [--dry-run]
                                  [--refresh-ucr] [--force-secret]
                                  [--username USERNAME] [--password PASSWORD]
                                  [--password-file FILE] [--password-fd FD]
                                  [--skip-login-manager]
                                  [--configure-login-manager] [--config-ssh]
                                  [--config-sudo] [--install-sudo-wrapper]
                                  [--login-filter LOGIN_FILTER]
                                  [--domain DOMAIN] [--dc-ip IP]
                                  [--force-ucs-dns] [--no-ntp-update]
                                  [--ntp-required] [--logfile FILE]
```

New, config-driven options:

- `--config FILE` — read the desired state from FILE (default
  `/etc/univention/domain-join-expanded.conf`). Explicit flags override the file for
  that run.
- `--save-config FILE` — validate and write the configuration without applying it.
  The wrappers use this to persist the settings.
- `--show-config` — print the effective configuration (INI) to stdout and exit. The
  TUI/GUI use this to prefill their forms from the root-owned config file without
  needing read access to it.
- `--check` — report drift and exit non-zero if the machine does not match the config.
  Never writes anything and never contacts the DC.
- `--dry-run` — show what would change without changing anything.
- `--adopt` — inspect an already joined machine (`sssd.conf`, `nsswitch.conf`,
  `sshd_config`, the managed blocks), reconstruct the config and cached state including
  the machine DN, and manage it from then on. Does not contact the DC and does not
  rotate the secret. After adoption, `--check` should report no drift.
- `--refresh-ucr` — fetch UCR variables from the DC (requires credentials). Use this
  after a hostname, DC or OU change.
- `--force-secret` — rotate `/etc/machine.secret` and update the LDAP object.

The historical flags (`--username`, `--password`, `--password-file`, `--skip-login-manager`,
`--config-ssh`, `--config-sudo`, `--login-filter`, `--domain`, `--dc-ip`, `--force-ucs-dns`,
`--no-ntp-update`, `--logfile`) are unchanged.

Exit codes: `0` success, `1` error, `2` usage error, `3` an interactive run with domain
administrator credentials is required. The CLI never prompts; wrappers read the exit
code and re-prompt for credentials when needed.

Typical flow:

```shell
# First run (interactive; create the object and cache UCR):
sudo univention-domain-join-cli --domain example.com --dc-ip 10.0.0.4 \
     --username Administrator --password-file /root/admin.pw --config-ssh \
     --save-config /etc/univention/domain-join-expanded.conf

# Later re-runs converge from the config, without credentials:
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf

# Check for drift (exit 1 if the machine differs from the config):
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf --check
```

- When using the CLI on a machine with no supported desktop environment installed, set
  `configure_login_manager = false` (or pass `--skip-login-manager`).
- When using the CLI inside a Proxmox LXC container, disable NTP (`configure_ntp = false`
  or `--no-ntp-update`) since NTP is handled on the host OS. Ensure that your Proxmox host
  is configured to use the NTP server of your Univention Corporate Server instance.
- For an unsupported desktop environment (newer Unity/GNOME, KDE, ...), set
  `configure_login_manager = false`. In many cases, such as KDE with SDDM, no further
  changes are needed for the GUI login manager to work.

# Download and Installation

## Packages (recommended)

Packages are built by GitHub Actions and published to a signed apt repository
(Debian/Ubuntu) and a signed dnf repository (RHEL family) on GitHub Pages.
Installing them replaces the official `univention-domain-join` packages (newer
epoch, `Conflicts`/`Replaces`). See [doc/packaging.md](doc/packaging.md) for the
repository layout, client setup and the signing-key secrets.

The release pipeline currently covers **Debian 12/13, Ubuntu 22.04/24.04/26.04,
and Rocky/RHEL 9/10**.

### Debian / Ubuntu (apt)

The simplest install is the keyring bootstrap package, which adds the repository
signing key and source for you:

```shell
# download keyring deb from the release, verify checksum and fingerprint (see doc/packaging.md), then:
sudo apt install ./domain-join-expanded-keyring_latest_all.deb
sudo apt update
sudo apt install univention-domain-join-expanded-cli      # CLI
sudo apt install univention-domain-join-expanded-tui      # + dialog TUI
sudo apt install univention-domain-join-expanded-gui      # + Qt GUI (pkexec)
```

After the repository is configured, updates arrive with normal `apt upgrade`.
Security releases are also published into a `<codename>-security` suite so
`unattended-upgrades` and monitoring (e.g. Checkmk) can flag them; see
[doc/security-updates.md](doc/security-updates.md) for the extra source line and
`Origins-Pattern` entry.

### Rocky Linux / RHEL / AlmaLinux / Fedora (dnf)

The dnf repository is served under `rpm/el9` (Rocky/RHEL 9) and `rpm/el10`
(Rocky/RHEL 10). Import the signing key and add the repo, then install. The
engine uses only the Python standard library, so **no EPEL/CRB is required** for
the CLI/TUI.

```shell
base=https://helmsdeepservices.github.io/univention-domain-join-expanded

# Import the signing key
sudo rpm --import "$base/rpm/domain-join-expanded.asc"

# Add the repository (use rpm/el10 on Rocky/RHEL 10)
sudo tee /etc/yum.repos.d/domain-join-expanded.repo >/dev/null <<EOF
[domain-join-expanded]
name=Univention Domain Join Expanded
baseurl=$base/rpm/el9
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=$base/rpm/domain-join-expanded.asc
EOF

sudo dnf install univention-domain-join-expanded-cli      # CLI
sudo dnf install univention-domain-join-expanded-tui      # + dialog TUI
# The GUI package needs python3-qt5 and polkit (from EPEL) and a desktop:
sudo dnf install univention-domain-join-expanded-gui      # + Qt GUI (pkexec)
```

After the repository is configured, updates arrive with normal `dnf upgrade`.
Security releases carry dnf advisory metadata, so `dnf upgrade --security` and
monitoring flag them (see [doc/security-updates.md](doc/security-updates.md)).
The GUI package (`-gui`) pulls `python3-qt5` from EPEL, so it needs EPEL enabled;
the CLI and TUI do not.

### Signing key fingerprint

Verify the repository signing key against this fingerprint before trusting it
(the full procedure is in [doc/packaging.md](doc/packaging.md)):

```
Signing key fingerprint: D7692AABDB9631FC9026419990F6C6DEF948DE95

```

This value lives in git (not only on the Pages CDN), so it is an independent
anchor for the one-time trust decision.

## From source in a virtual environment for development

Use these steps to build and install the source within a Python venv to allow execution of the tools without installing to the system.

### Clone the repository

```shell
git clone https://github.com/HelmsDeepServices/univention-domain-join-expanded.git
```

### Install Dependencies:

Run the appropriate script from the dependencies/ directory for your OS as root.

```shell
sudo univention-domain-join-expanded/dependencies/debian12.sh
```

### Create a Virtual Environment, enter it, then install the source into the Virtual Environment.

```shell
cd univention-domain-join-expanded/
rm -rf build univention_domain_join.egg-info   # drop any stale build from an older checkout
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip            # modern pip uses PEP 660 editable installs
python -m pip install -e .[dev]
```

If you previously installed from a different branch, delete and recreate `.venv`
(or `pip install -e . --force-reinstall`) so the editable install points at the
current source tree. A stale install shows up as
`ModuleNotFoundError: No module named 'univention_domain_join.cli'`.

### Run the tools

The venv installs `univention-domain-join-cli`, `univention-domain-join-tui` and
`univention-domain-join` entry points. The `scripts/` shims remain for compatibility:

```shell
sudo .venv/bin/univention-domain-join-cli --help
sudo .venv/bin/python scripts/cli.py --help
```

### Execution and Cleanup

If you see the help text, the tool should now be functional. Replace `--help` with the flags
you need. When finished, you can remove the git directory `univention-domain-join-expanded/`
and some dependencies by running the dependency script with the `-c` flag:

```shell
sudo univention-domain-join-expanded/dependencies/debian12.sh -c
```

# Notes for `--config-ssh`

This script creates a computer LDAP object for your machine with an associated password used as the LDAP bind credentials. This computer object is added as a member of the Computers group. You need to ensure members of the Computers group have access to read the ssh key attributes of your LDAP object. I had to accomplish this by modifying the default ssh-key-attributes ACL at `/etc/univention/templates/files/etc/ldap/slapd.conf.d/65ssh-key-attributes-acl` on my Domain Controller to the below:

```shell
# start 65ssh-key-attributes

@!@

base = configRegistry.get("ldap/base")
if (
    configRegistry.get("ldap/server/type") == "master"
    or configRegistry.get("ldap/server/type") == "domaincontroller_backup"
):
    access = "write"
else:
    access = "read"

print("# Nur Domain Admins duerfen SSH keys an Nutzerobjekten aendern")
print("access to attrs=sshAttributes,sshPublicKey")
print(
    f'\tby group/univentionGroup/uniqueMember="cn=Domain Admins,cn=groups,{base}" {access}'
)
print(
    f'\tby group/univentionGroup/uniqueMember="cn=Computers,cn=groups,{base}" read'
)
print("\tby * +0 break")

@!@
# end 65ssh-key-attributes
```

# Notes for `--config-sudo`

For best stability and compatability, I had to make sure the hostnames in my sudo-ldap rules on my Domain Controller were simply [hostname] and not the FQDN [hostname].[domain.com]. This could be something specific to my own environment, but in my case it was necessary.

To allow a user to have sudo access for any command and/or to any computer, simply put `ALL` for the Hosts and/or Command field within the sudo-rule in your Domain Controller. 

# Notes for `--login-filter`

The `--login-filter` option allows you to restrict which users or groups can log into the machine by configuring the `ldap_access_filter` in SSSD. This uses standard LDAP filter syntax and is evaluated against the user's LDAP entry during login.

**Examples:**

- Allow only members of a specific group:
  ```bash
  --login-filter "(memberOf=cn=allowed_group,cn=groups,dc=example,dc=com)"
  ```

- Allow only users with a specific attribute:
  ```bash
  --login-filter "(department=IT)"
  ```

- Allow members of multiple groups (using OR):
  ```bash
  --login-filter "(|(memberOf=cn=group1,cn=groups,dc=example,dc=com)(memberOf=cn=group2,cn=groups,dc=example,dc=com))"
  ```

**Important notes:**

- The filter is applied locally on each machine via SSSD configuration
- Group membership must be centrally managed in UCS LDAP via the UMC
- This is not a UCS UCR policy - it's local SSSD configuration that references UCS LDAP groups
- Without this option, all domain users who can authenticate will be able to log in
- Test your filter carefully to avoid locking yourself out

# Docs

- [doc/dev.md](doc/dev.md) — layout, testing, how to add a distribution or a feature.
- [doc/packaging.md](doc/packaging.md) — package split, build scripts, repository publishing, client repo setup.
- [doc/security-updates.md](doc/security-updates.md) — how apt and dnf classify security vs. normal updates (future planning).
- [doc/test-plan-rocky.md](doc/test-plan-rocky.md) — Rocky/RHEL validation and findings.
- [doc/test-plan-ubuntu-26.04.md](doc/test-plan-ubuntu-26.04.md) — Ubuntu 26.04 validation.

# License

Univention Domain Join Extended is built on top of Univention Domain Join released by Univention, as well as many existing open source projects
which use their own licenses. The source code of all parts written by Univention and all modifications found in Univention Domain Join Extended are licensed under the AGPLv3 . Please see the [license file](./LICENSE) for more information.

# AI-Generated Content Disclaimer 

Generative AI was heavily leveraged for the modifications and additions found in Univention Domain Join Extended. The author of this repository has conducted sufficient evaluation and auditing to ensure its suitability for use in a "home lab" environment. However, large sections of the modified source code have not been fully reviewed or audited. The author welcomes anyone who wishes to inspect the source code and open pull requests for optimizations, cleanup, and security improvements. Furthermore, due to the closed-nature of the Large Language Models used, I am unable to verify the sources the model may have used in order to generate larger sections of source code nor the licensing situation of those sources. Please keep this in mind if you are planning to use these modifications in a production environment. 

Models used: Cognition SWE-1.6 (Devin) and DeepSeek 4.1 Flash (Ollama Cloud)
