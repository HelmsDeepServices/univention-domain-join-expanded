# Rocky Linux 9 / 10 test plan

The RHEL-family join steps (`*_rhel.py`, `distributions/rocky.py`) are wired and
the RPM packaging/CI is in place. Walk through this on a Rocky 9 box (e.g.
`hds-linux-2`) and, if you have one, a Rocky 10 box. Report each ✅/❌ with output
+ logs.

Legend: ✅ pass, ❌ fail (paste output + `journalctl`/logs), ⚠️ note.

## Results (Rocky 9 and Rocky 10, packages 1.0.14 / 1.0.15)

Both a Rocky 9 box (`hds-linux-2`, KVM) and a Rocky 10 box (`hds-vm-rocky`, LXC)
were installed from the signed dnf repo and exercised end to end:

- ✅ Signed dnf install with `gpgcheck=1` and `repo_gpgcheck=1` (1.0.14 and 1.0.15).
- ✅ `--adopt` on a machine joined by the original script.
- ✅ `--apply` converges; `--check` reports no drift (exit 0).
- ✅ Domain identity: `id <user>` and `getent passwd <user>` resolve (uid/gid).
- ✅ LDAP sudo: `sudo -l -U <user>` shows the DC rule (`(root) ALL`) via
  `sssd-sudo` + `with-sudo`.
- ✅ Survives a reboot: SSSD active, `id`/`getent`/`sudo -l` still work, local
  user login still works.
- ✅ `/etc/pam.d/sudo` stays the stock include (no injected `pam_sss`).

### Bugs found and fixed during this testing

These only surfaced on a real RHEL-family host; the Debian/Ubuntu
`pam-auth-update` path never had them.

1. **Custom authselect profile broke local logins.** The first RHEL PAM
   implementation created `custom/ucs-join` by copying the `sssd` profile and
   hand-editing `system-auth`/`password-auth`. This corrupted the PAM stack so
   that even *local* password SSH failed (`pam_unix(sshd:auth): authentication
   failure`, then `pam_sss: User not known`). Fixed by using the stock profile
   with features: `authselect select sssd with-mkhomedir with-sudo --force`.
   (commit `5cb53b2`)
2. **`authselect list-features` needs the profile id.** Without the profile
   argument it errors ("Missing option: Profile identifier.") and prints
   nothing, so every feature looked unsupported and the join silently selected
   plain `sssd`, dropping `with-mkhomedir` and `with-sudo`. Fixed by passing the
   profile id. (commit `0afa34e`)
3. **Legacy NTP marker not recognised on adopt.** The original script wrote
   `# BEGIN UCS NTP managed by univention-domain-join`; adopt only checked the
   new `# BEGIN UCS domain join (ntp)` marker, so `configure_ntp` came out
   `false`. Fixed adopt detection and strip the legacy block when writing the
   new one. (commit `aeb4af4`)

### Notes

- **Rocky 10 must use `rpm/el10`.** The el9 packages require `python(abi) = 3.9`
  and fail to install on Rocky 10 (Python 3.12). Point the repo at `rpm/el10`.
- **NTP in containers.** On an LXC container `configure_ntp` should stay `false`
  (the time daemon cannot set the clock in a container); `systemd-detect-virt`
  reports `lxc`. This is a container limitation, not a join failure.
- **SELinux.** Verified working under Enforcing on the Rocky 9 KVM host. The
  Rocky 10 box was a container with SELinux disabled.
- **`ntpsec` on Rocky 9** provides the `ntpd` binary and `ntpd` service name;
  detection selects it correctly even though the package is `ntpsec`.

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
