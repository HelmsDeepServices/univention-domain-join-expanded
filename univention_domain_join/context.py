#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Shared objects passed to every join step."""

import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from univention_domain_join.config import JoinConfig
from univention_domain_join.dc import DcSession
from univention_domain_join.state import MachineState, read_machine_secret
from univention_domain_join.utils.managed import ManagedFiles

BACKUP_ROOT = '/var/univention-backup'


@dataclass
class JoinContext:
    config: JoinConfig
    state: MachineState
    session: DcSession
    files: ManagedFiles
    force_secret: bool = False
    refresh_ucr: bool = False
    interactive: bool = False
    backup_dir: str = ''
    machine_secret: Optional[str] = None
    notes: List[str] = field(default_factory=list)

    # -- convenience accessors --------------------------------------------

    @property
    def read_only(self) -> bool:
        return self.files.read_only

    @property
    def dc_host(self) -> str:
        return self.session.dc_host

    @property
    def domain(self) -> str:
        return self.session.ucr_variables.get('domainname', self.config.domain)

    @property
    def ldap_base(self) -> str:
        return self.session.ucr_variables.get('ldap_base', '')

    @property
    def ldap_server_name(self) -> str:
        return self.session.ucr_variables.get('ldap_server_name', '')

    @property
    def ldap_master(self) -> str:
        return self.session.ucr_variables.get('ldap_master', '')

    @property
    def kerberos_realm(self) -> str:
        return self.session.ucr_variables.get('kerberos_realm', '')

    @property
    def nameservers(self) -> List[str]:
        variables = self.session.ucr_variables
        result = []
        for key in ('nameserver1', 'nameserver2', 'nameserver3'):
            value = variables.get(key, '')
            result.append('' if value in ("''", '""', None) else value)
        return result

    @property
    def admin_username(self) -> str:
        return self.session.admin_username

    @property
    def admin_password(self) -> str:
        return self.session.admin_password or ''

    @property
    def skip_login_manager(self) -> bool:
        return not self.config.configure_login_manager

    @property
    def configure_ntp(self) -> bool:
        return self.config.configure_ntp

    @property
    def config_ssh(self) -> bool:
        return self.config.config_ssh

    @property
    def config_sudo(self) -> bool:
        return self.config.config_sudo

    @property
    def login_filter(self) -> str:
        return self.config.login_filter

    @property
    def force_ucs_dns(self) -> bool:
        return self.config.force_ucs_dns

    @property
    def ntp_required(self) -> bool:
        return self.config.ntp_required

    @property
    def admin_dn(self) -> str:
        return self.state.admin_dn

    @property
    def machine_dn(self) -> str:
        return self.state.machine_dn

    @property
    def is_samba_dc(self) -> bool:
        return self.state.is_samba_dc

    def state_machine_secret(self) -> Optional[str]:
        return read_machine_secret()

    # -- backup ----------------------------------------------------------

    def ensure_backup_dir(self) -> str:
        if self.backup_dir:
            return self.backup_dir
        if self.read_only:
            self.backup_dir = '<dry-run>'
            return self.backup_dir
        self.backup_dir = os.path.join(
            BACKUP_ROOT, time.strftime('%Y%m%d%H%M%S_domain-join', time.gmtime())
        )
        os.makedirs(self.backup_dir, exist_ok=True)
        self.state.backup_dir = self.backup_dir
        return self.backup_dir

    def note(self, message: str) -> None:
        self.notes.append(message)

    def dc_data(self) -> Dict[str, str]:
        return dict(self.session.ucr_variables)
