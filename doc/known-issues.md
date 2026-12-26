# Known issues

Tracked for later; not blocking current work.

1. **DC IP change from the TUI is not written to the config file.**
   Entering a different DC IP in the TUI does not persist to
   `/etc/univention/domain-join-expanded.conf` (reproduced on Debian 13, latest
   build). The CLI flags/config handle `dc` correctly; the TUI save path does not.
   Revisit `tui.prompt_target` + the `--save-config` round trip.

