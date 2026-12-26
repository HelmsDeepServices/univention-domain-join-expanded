# Rocky Linux 9 / 10 test plan

The RHEL-family join steps (`*_rhel.py`, `distributions/rocky.py`) are wired and
the RPM packaging/CI is in place, but **no Rocky machine has run a real join yet**.
Walk through this on a Rocky 9 box (e.g. `hds-linux-2`) and, if you have one, a
Rocky 10 box. Report each ✅/❌ with output + logs.

Legend: ✅ pass, ❌ fail (paste output + `journalctl`/logs), ⚠️ note.

## 0. Prerequisites

- Rocky Linux 9 (or 10) VM/CT, snapshot you can roll back.
- Domain admin credentials; DC reachable (`getent hosts ucs.ad.helmsdeepservices.com`).

## 1. Confirm CI built and smoke-tested the RPMs

Before touching the VM, confirm GitHub Actions:
- `build rpm el9` and `build rpm el10` succeeded (produced `*.rpm` artifacts).
- `install smoke rpm el9` / `el10` succeeded (installed the RPMs in
  `rockylinux:9`/`:10` and ran `--show-config`).

If those failed, the spec/Requires need fixing first — paste the job log.

## 2. Add the dnf repository and install

```sh
base=https://helmsdeepservices.github.io/univention-domain-join-expanded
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
sudo dnf install univention-domain-join-expanded-cli univention-domain-join-expanded-tui
```

- ✅ Installs with no dependency errors (first real check of the RHEL `Requires`:
  `sssd*`, `authselect`, `oddjob-mkhomedir`, `krb5-workstation`,
  `openldap-clients`, `sshpass`, `chrony`, `wget`, `sudo`). **No EPEL required** —
  confirm `dnf` does not pull from epel.
- ⚠️ If a package name is wrong on Rocky, install fails here; record it.

## 3. First join (interactive, with credentials)

```sh
sudo univention-domain-join-cli --domain ad.helmsdeepservices.com \
     --username Administrator --password-file /root/admin.pw --refresh-ucr \
     --save-config /etc/univention/domain-join-expanded.conf
echo "exit=$?   # expect 0"
```

- ✅ Creates the computer object, writes sssd/krb5/ldap, runs `authselect` (not
  `pam-auth-update`), starts `oddjobd`. No fatal errors.
- ⚠️ Note warnings (NTP, DNS). NTP on Rocky is usually `chrony`; the tool detects
  and configures it, or falls back.

## 4. Convergence and idempotency

```sh
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf --check
echo "exit=$?   # expect 0"
```
- ✅ Second run "nothing to do"; `--check` exits 0.

## 5. Reboot and verify domain login

```sh
sudo reboot
# after reboot:
id <domainuser>
getent passwd <domainuser>
```
- ✅ Resolve with uid/gid. Proves SSSD + NSS + authselect work on Rocky across a
  reboot.
- ❌ If `id` fails but `sssctl user-checks <domainuser>` works → nsswitch/mode
  issue; `ls -l /etc/nsswitch.conf` should be `0644` with `sss` on passwd/group.

## 6. sudo (authselect / sssd-sudo)

```sh
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf \
     --config-sudo
sudo -l -U <domainuser>       # shows LDAP sudo rules (if univention-sudo-ldap used)
```
- ✅ Rules listed; `sudoers: files sss` present in `/etc/nsswitch.conf`; no double
  prompt for local users (the pam_sss fix is in this build).
- Note: Rocky uses `sudo.ws` (not sudo-rs), so the `install_sudo_wrapper` option is
  irrelevant there.

## 7. SELinux / firewalld (RHEL-specific)

Rocky ships SELinux enforcing and firewalld. The join does **not** manage these.
Verify the join still works in enforcing mode, and note anything that needs a
policy:
- ✅ `getenforce` = Enforcing and `id <domainuser>` works → fine.
- ⚠️ If SELinux denies SSSD/LDAP, capture `sudo ausearch -m avc -ts recent` — a
  separate policy step may be needed (out of scope for now, just document it).
- `sshd` restart on join with SELinux enforcing: confirm `systemctl status sshd`.

## 8. TUI

```sh
univention-domain-join-tui       # as your normal user, NOT sudo
```
- ✅ Two prompts (domain, then DC IP); saved config shows separate `domain`/`dc`.
- ✅ `dialog` must be installed (`dnf install dialog`) — the TUI package Requires it.

## 9. In-place upgrade

```sh
# after the next tag publishes a newer version:
sudo dnf upgrade --refresh
rpm -q univention-domain-join-expanded-cli      # new version
```
- ✅ Upgrade succeeds; `--check` still clean; `id <domainuser>` still works.

## 10. Record results

For each ❌: the command + output, `sudo journalctl -u sssd -n 50`,
`/var/log/sssd/sssd_<REALM>.log`, `/var/log/univention/domain-join-cli.log`,
`ls -l /etc/nsswitch.conf /etc/sssd/sssd.conf`, and `getenforce`.

## Known RHEL risks to watch

- **SELinux**: the join does not write SELinux policy; enforcing mode may need
  adjustments for SSSD/LDAP/sudo. Highest unknown.
- **`authselect` custom profile**: `pam_configurator_rhel` creates/selects a
  `custom/ucs-join` profile; confirm it selects cleanly on both Rocky 9 and 10.
- **`oddjobd`**: must be enabled for home-dir creation; confirm it started.
- **`chrony` vs `ntpsec`**: Rocky uses chrony; the NTP step detects it.
- **Package names**: `sssd-tools` (for `sssctl`), `oddjob-mkhomedir`,
  `authselect` must exist on Rocky 9/10 — the install-smoke job validates.
