#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Ensure the DC resolves, in a way that works on any network stack.

The point of ``force_ucs_dns`` is to make the UCS DC reachable by name. There is
no single, portable API to change DNS on every distribution (NetworkManager,
netplan, systemd-resolved, ifupdown, a container's static /etc/resolv.conf ...),
so rather than driving a specific manager this step uses the lowest common
denominator: an ``/etc/hosts`` entry mapping the DC's IP to its hostname(s).

Every resolver honours ``/etc/hosts``, it needs no daemon, and it reverts cleanly
as a managed block. The hostname is what SSSD and Kerberos use to reach the DC, so
this is sufficient for the join and for boot-time resolution. Configuring the
system's nameservers is left to the administrator (and is typically regenerated
by the network stack on boot anyway), so we do not overwrite /etc/resolv.conf.
"""

import logging
import os
from typing import List

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root, name_is_resolvable
from univention_domain_join.utils.managed import has_block

userinfo_logger = logging.getLogger('userinfo')

HOSTS_PATH = '/etc/hosts'
HOSTS_BLOCK_KEY = 'dc-hosts'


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

    def ensure_dc_resolves(self, context: JoinContext) -> None:
        """Guarantee the DC hostnames resolve, via /etc/hosts."""
        names = self.hostnames(context)
        if not names:
            userinfo_logger.warning('No DC hostname is known; cannot add an /etc/hosts entry.')
            return

        # If every name already resolves, there is nothing to do.
        if all(name_is_resolvable(name) for name in names):
            userinfo_logger.info('The DC hostnames already resolve; no /etc/hosts change needed.')
            return

        self._write_hosts_entry(context, names)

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

    @execute_as_root
    def revert(self, context: JoinContext) -> None:
        with context.files.feature('dns'):
            # The /etc/hosts entry is a managed block; removing it restores the
            # original file exactly.
            context.files.remove_block(HOSTS_PATH, HOSTS_BLOCK_KEY)

    def is_configured(self, context: JoinContext) -> bool:
        return has_block(HOSTS_PATH, HOSTS_BLOCK_KEY)
