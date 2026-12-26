# Ubuntu 26.04 (resolute) test plan

Ubuntu 26.04 LTS ("Resolute Raccoon") is now in the build and install-smoke
matrices. Before we call 26.04 "supported", walk through the steps below on a
real 26.04 machine. The CI `install-smoke` job already proves the packages
install with real dependency resolution; this plan covers the actual join and the
26.04-specific behaviours (notably `sudo-rs`).

Legend: ✅ pass, ❌ fail (paste output + `journalctl`/logs), ⚠️ note.

## 0. Prerequisites

- A fresh Ubuntu 26.04 VM/CT (or snapshot you can roll back).
- Domain admin credentials.
- The DC reachable (`nslookup ucs.ad.helmsdeepservices.com` from the box).

## 1. Confirm the CI build published 26.04

Before touching the VM, confirm the pipeline produced a `resolute` suite:

```sh
curl -fsSL https://helmsdeepservices.github.io/univention-domain-join-expanded/dists/resolute/main/binary-amd64/Packages \
  | grep -E '^(Package|Version):'
```

- ✅ Four packages (`python3-…`, `-cli`, `-tui`, `-gui`) listed.
- ❌ Missing → the `build`/`install-smoke` job for `resolute` failed; check Actions
  and fix the per-distro dependency names before continuing.

Also confirm the install-smoke job for resolute passed in GitHub Actions (it
installs lib+cli in `ubuntu:26.04` and runs `--show-config`).

## 2. Install from the repository

```sh
base=https://helmsdeepservices.github.io/univention-domain-join-expanded
sudo install -d /usr/share/keyrings
curl -fsSL "$base/domain-join-expanded.asc" | sudo tee /usr/share/keyrings/domain-join-expanded.asc >/dev/null
echo "deb [signed-by=/usr/share/keyrings/domain-join-expanded.asc] $base resolute main" \
  | sudo tee /etc/apt/sources.list.d/domain-join-expanded.list
sudo apt update
sudo apt install univention-domain-join-expanded-cli univention-domain-join-expanded-tui
```

- ✅ Installs with no dependency errors (this is the first real check of the 26.04
  dependency names: `sssd`, `libsss-sudo`, `ntpsec-ntpdate`, `heimdal-clients`,
  `ldap-utils`, `sshpass`, `wget`).
- ⚠️ If `libsss-sudo` or another package is missing/renamed on 26.04, the install
  fails here — record the exact error; the fix is a control-file dependency tweak.

Alternative: the keyring bootstrap package:
```sh
curl -fsSLO "$base/bootstrap/domain-join-expanded-keyring_latest_all.deb"
sudo apt install ./domain-join-expanded-keyring_latest_all.deb
sudo apt update
```
- ✅ postinst writes a `resolute` `.sources` (it detects `VERSION_CODENAME`).

## 3. First join (interactive, with credentials)

```sh
sudo univention-domain-join-cli --domain ad.helmsdeepservices.com \
     --username Administrator --password-file /root/admin.pw --refresh-ucr \
     --save-config /etc/univention/domain-join-expanded.conf
echo "exit=$?   # expect 0"
```

- ✅ Creates the computer object, writes ldap/sssd/krb5, no fatal errors.
- ⚠️ Note any warnings (NTP, DNS).

## 4. Convergence and idempotency

```sh
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf --check
echo "exit=$?   # expect 0"
```
- ✅ Second run: "nothing to do"; `--check` exits 0.

## 5. Reboot and verify domain login

```sh
sudo reboot
# after reboot:
id <domainuser>
getent passwd <domainuser>
```
- ✅ Both resolve (uid/gid). This proves SSSD + NSS + the mode fix all work on
  26.04 across a reboot.
- ❌ If `id` fails but `sssctl user-checks <domainuser>` works → nsswitch/mode
  issue; check `ls -l /etc/nsswitch.conf` is `0644` and `grep sss /etc/nsswitch.conf`.

## 6. sudo — the 26.04-specific behaviour (`sudo-rs`)

26.04 ships the Rust `sudo-rs`, which does not do sudoers-via-SSSD the way
`sudo.ws` does. Two things to verify:

**6a. Double-prompt regression (local user):**
```sh
# As a LOCAL user in the sudo group:
sudo -k; sudo true
```
- ✅ Prompted **once** (the fix removed the duplicate `pam_sss` stack from
  `/etc/pam.d/sudo`). ❌ twice → the PAM fix didn't take; check `/etc/pam.d/sudo`
  has no injected `pam_sss` lines.

**6b. Domain-user sudo with LDAP sudo rules (if you use univention-sudo-ldap):**
- With `config_sudo = true` and `install_sudo_wrapper = true`, install then:
```sh
sudo univention-domain-join-cli --config /etc/univention/domain-join-expanded.conf \
     --config-sudo --install-sudo-wrapper
sudo -l -U <domainuser>          # shows LDAP sudo rules
```
- ✅ `sudo -l -U <domainuser>` lists expected rules; the wrapper routes domain
  users to `sudo.ws`. ❌ rules missing → check `sudoers: files sss` in
  `/etc/nsswitch.conf` and the `ldap_sudo_search_base` in `sssd.conf`.
- Confirm the wrapper exists and points domain users at `sudo.ws`:
  `cat /usr/local/bin/sudo` (should exec `/usr/bin/sudo.ws` for uid>1000).

## 7. TUI

```sh
univention-domain-join-tui       # run as your normal user, NOT sudo
```
- ✅ Two prompts: "UCS domain name" then "IP/hostname of the DC if different".
  Enter the domain, then a *different* IP on the second prompt.
- ✅ After saving, `sudo cat /etc/univention/domain-join-expanded.conf` shows
  separate `domain = …` and `dc = …` lines matching what you typed.
- ✅ Blank second prompt → `dc` line empty (engine resolves from domain).
- ✅ "write only" menu option writes the config without applying.

## 8. In-place upgrade

```sh
# after the next tag publishes a newer version:
sudo apt update && sudo apt upgrade
apt-cache policy univention-domain-join-expanded-cli   # candidate = new version
```
- ✅ Upgrade succeeds; re-run `--check` still clean; `id <domainuser>` still works.

## 9. Record results

For each ❌, capture:
- the command and full output,
- `sudo journalctl -u sssd -n 50` and `/var/log/sssd/sssd_<REALM>.log`,
- `/var/log/univention/domain-join-cli.log`,
- `ls -l /etc/nsswitch.conf /etc/pam.d/sudo /etc/sssd/sssd.conf` (modes).

## Known 26.04 risks to watch

- **`libsss-sudo` availability**: if 26.04 renamed/dropped it, `config_sudo`
  (SSSD sudo) fails to install; the wrapper/`sudo.ws` path may still work. This is
  the single most likely packaging break and the install-smoke job will catch it.
- **`ntpsec-ntpdate` / `heimdal-clients`**: alternative names covered by
  `| ntpdate` / `| krb5-user`, but confirm.
- **`sudo-rs`**: only matters when `config_sudo = true`; the wrapper handles it.
