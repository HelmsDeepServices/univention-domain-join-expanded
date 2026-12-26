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
