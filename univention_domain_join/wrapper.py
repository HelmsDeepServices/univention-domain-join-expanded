#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Helpers shared by the TUI and GUI wrappers.

The configuration file is root-owned and mode 0600, so an unprivileged wrapper
cannot read it directly. Instead the wrappers ask the CLI to print the
effective configuration (``--show-config``) through the same privileged path
they use to write it (``sudo`` for the TUI, ``pkexec`` for the GUI).
"""

import os
import subprocess
from typing import List, Optional, Sequence

from univention_domain_join import config as config_module
from univention_domain_join.config import JoinConfig

CONFIG_PATH = config_module.DEFAULT_CONFIG_PATH


def config_exists() -> bool:
    """Whether a config file is present (its mode/ownership is still readable)."""
    return os.path.exists(CONFIG_PATH)


def find_cli() -> str:
    for candidate in ('/usr/bin/univention-domain-join-cli', '/usr/sbin/univention-domain-join-cli'):
        if os.path.exists(candidate):
            return candidate
    return 'univention-domain-join-cli'


def parse_show_config_output(text: str) -> JoinConfig:
    """Parse the INI printed by ``univention-domain-join-cli --show-config``."""
    return config_module.from_ini(text, source='<show-config>')


def read_config_via(
    escalate: Sequence[str],
    timeout: int = 60,
) -> Optional[JoinConfig]:
    """Run ``<escalate> cli --show-config`` and parse the result.

    Returns ``None`` when there is no readable config or the call fails; the
    caller then falls back to a blank configuration.
    """
    command: List[str] = list(escalate) + [find_cli(), '--config', CONFIG_PATH, '--show-config']
    try:
        process = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if process.returncode != 0 or not process.stdout.strip():
        return None
    try:
        return parse_show_config_output(process.stdout.decode('utf-8', 'replace'))
    except (config_module.ConfigError, ValueError):
        return None


def read_config_with_sudo(interactive: bool = True) -> Optional[JoinConfig]:
    """Read the config through sudo.

    The TUI is interactive, so by default sudo may prompt for a password (a
    cached ``sudo -n`` credential is often not present, and non-interactive sudo
    would silently fail and leave the form blank). Pass ``interactive=False``
    for a non-blocking best-effort read.
    """
    escalate = ['sudo'] if interactive else ['sudo', '-n']
    return read_config_via(escalate)


def read_config_with_pkexec() -> Optional[JoinConfig]:
    return read_config_via(['pkexec'])
