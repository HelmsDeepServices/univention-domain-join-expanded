# Known issues

Tracked for later; not blocking current work.

1. **DC IP change from the TUI is not written to the config file.**
   Entering a different DC IP in the TUI does not persist to
   `/etc/univention/domain-join-expanded.conf` (reproduced on Debian 13, latest
   build). The CLI flags/config handle `dc` correctly; the TUI save path does not.
   Revisit `tui.prompt_target` + the `--save-config` round trip.

2. **`config_sudo` prompts for the sudo password twice for local users.**
   On machines with `config_sudo = true`, local users are prompted for their sudo
   password twice. Reproduced on Debian 13, Ubuntu 24.04 and 26.04. Likely the
   `sudoers: files sss` lookup (or the sudo.ws wrapper) causing an extra
   prompt for local users; revisit the nsswitch/PAM ordering.

3. **Administrator username should not be stored in the config.**
   Not a bug. Prefer to not persist `admin_username`; ask for it on each run and
   default to `Administrator`. Removes it from the config schema and the TUI form.

4. **Repeated applies can leave SSSD failed (systemd start rate limit).**
   Each apply runs `service sssd restart`. Running apply several times in quick
   succession (automation, or a TUI apply followed by rapid re-runs) can trip
   systemd's start-rate-limit ("started too often"), leaving `sssd.service` in the
   `failed` state — after which `id <user>` fails until
   `systemctl reset-failed sssd && systemctl start sssd`. Suggested fix: only
   restart sssd when `sssd.conf` actually changed, and treat a non-zero restart as
   non-fatal if sssd ends up active (or `systemctl reset-failed` first).

5. **`force_ucs_dns` crashes when NetworkManager is absent.**
   On a minimal Debian/Ubuntu without `nmcli` (no NetworkManager), enabling
   `force_ucs_dns` fails with `[Errno 2] No such file or directory: 'nmcli'`.
   `DnsConfiguratorNetworkManager.works_on_this_system()` calls
   `subprocess.Popen(['nmcli', '-v'])` without catching `FileNotFoundError`, so the
   apply aborts instead of falling back to the dhclient/resolvconf path. Suggested
   fix: wrap the `nmcli` probe (and the dhclient/resolvconf probes) in
   try/except OSError and return False when the binary is missing. Reproduced on
   Debian 13 KVM with only a static `/etc/resolv.conf`.


