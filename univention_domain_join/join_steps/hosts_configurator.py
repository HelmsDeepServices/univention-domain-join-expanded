#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Ensure the DC resolves, in a way that works on any network stack.

The point of ``force_ucs_dns`` is to make the UCS DC reachable by name. There is
no single, portable API to change DNS on every distribution (NetworkManager,
netplan, systemd-resolved, ifupdown, a container's static /etc/resolv.conf ...),
so rather than driving a specific manager this step uses the lowest common
denominator:

* an ``/etc/hosts`` entry mapping the DC's IP to its hostname(s), which every
  resolver honours and which needs no daemon, and
* a best-effort static ``/etc/resolv.conf`` update only when nothing else manages
  the file (a plain file, no systemd-resolved / NetworkManager / resolvconf).

The hosts entry is the guarantee; the resolv.conf update is a convenience. Both
are managed blocks/markers, so they revert cleanly.
"""

import logging
import os
import subprocess
from typing import List

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root, name_is_resolvable
from univention_domain_join.utils.managed import has_block

userinfo_logger = logging.getLogger('userinfo')

HOSTS_PATH = '/etc/hosts'
RESOLV_CONF = '/etc/resolv.conf'
HOSTS_BLOCK_KEY = 'dc-hosts'


def _manager_active(unit: str) -> bool:
    """Whether a systemd unit is active, without failing if systemctl is absent."""
    try:
        process = subprocess.run(
            ['systemctl', 'is-active', '--quiet', unit],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, FileNotFoundError):
        return False
    return process.returncode == 0


def _command_exists(name: str) -> bool:
    from shutil import which
    return which(name) is not None


def resolv_conf_is_managed() -> bool:
    """Whether something other than us owns /etc/resolv.conf.

    If it is a symlink (systemd-resolved, resolvconf, etc.), or one of the known
    managers is active, we must not overwrite it.
    """
    if os.path.islink(RESOLV_CONF):
        return True
    for unit in ('systemd-resolved', 'NetworkManager', 'resolvconf'):
        if _manager_active(unit):
            return True
    return False


class HostsConfigurator(object):
    def hostnames(self, context: JoinContext) -> List[str]:
        names = []
        for name in (context.ldap_master, context.ldap_server_name):
            if name and name not in names:
                names.append(name)
        return names

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        from shutil import copyfile
        if context.read_only:
            return
        backup_dir = context.ensure_backup_dir()
        if os.path.isfile(HOSTS_PATH):
            os.makedirs(os.path.join(backup_dir, 'etc'), exist_ok=True)
            copyfile(HOSTS_PATH, os.path.join(backup_dir, 'etc/hosts'))
        if os.path.isfile(RESOLV_CONF) and not resolv_conf_is_managed():
            copyfile(RESOLV_CONF, os.path.join(backup_dir, 'etc/resolv.conf'))

    def ensure_dc_resolves(self, context: JoinContext) -> None:
        """Guarantee the DC hostnames resolve, via the most portable mechanism."""
        names = self.hostnames(context)
        if not names:
            userinfo_logger.warning('No DC hostname is known; cannot add an /etc/hosts entry.')
            return

        # If every name already resolves, there is nothing to do.
        if all(name_is_resolvable(name) for name in names):
            userinfo_logger.info('The DC hostnames already resolve; no /etc/hosts change needed.')
            return

        self._write_hosts_entry(context, names)
        # A freshly written /etc/hosts is picked up by the resolver immediately,
        # but nsswitch may cache negative answers; nothing further is needed.
        self._maybe_update_resolv_conf(context)

        if not context.read_only and not all(name_is_resolvable(name) for name in names):
            userinfo_logger.warning(
                'The DC hostnames still do not resolve after adding an /etc/hosts entry. '
                'Check that %s is reachable and the entry is correct.', HOSTS_PATH,
            )

    def _write_hosts_entry(self, context: JoinContext, names: List[str]) -> None:
        dc_ip = context.dc_host
        lines = ['%s %s' % (dc_ip, ' '.join(names))]
        userinfo_logger.info(
            '%sAdding DC to %s: %s',
            '[dry-run] ' if context.read_only else '', HOSTS_PATH, lines[0],
        )
        with context.files.feature('dns'):
            context.files.write_block(HOSTS_PATH, HOSTS_BLOCK_KEY, lines)

    def _maybe_update_resolv_conf(self, context: JoinContext) -> None:
        if resolv_conf_is_managed():
            userinfo_logger.info(
                '/etc/resolv.conf is managed by the system; leaving it alone '
                '(the /etc/hosts entry is sufficient).'
            )
            return
        nameservers = [ns for ns in context.nameservers if ns]
        if not nameservers:
            return
        lines = ['nameserver %s' % (ns,) for ns in nameservers]
        if context.domain:
            lines.append('search %s' % (context.domain,))
        userinfo_logger.info(
            '%sWriting static %s (not managed by any resolver): %s',
            '[dry-run] ' if context.read_only else '', RESOLV_CONF, ', '.join(nameservers),
        )
        with context.files.feature('dns'):
            context.files.write_file(
                RESOLV_CONF,
                '\n'.join(lines) + '\n',
                mode=0o644,
                backup=RESOLV_CONF,
            )

    @execute_as_root
    def revert(self, context: JoinContext) -> None:
        with context.files.feature('dns'):
            # The /etc/hosts entry is a managed block; removing it restores the
            # original file exactly.
            context.files.remove_block(HOSTS_PATH, HOSTS_BLOCK_KEY)
        # If we wrote a static /etc/resolv.conf, restore the backup taken before.
        backup_dir = context.state.backup_dir
        if backup_dir and not resolv_conf_is_managed():
            with context.files.feature('dns'):
                context.files.restore_from_backup(RESOLV_CONF, backup_dir)

    def is_configured(self, context: JoinContext) -> bool:
        return has_block(HOSTS_PATH, HOSTS_BLOCK_KEY)
