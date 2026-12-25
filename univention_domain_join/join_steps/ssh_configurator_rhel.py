#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import subprocess

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root
from univention_domain_join.utils.managed import has_block

userinfo_logger = logging.getLogger('userinfo')

SSHD_CONFIG = '/etc/ssh/sshd_config'
LDAP_KEYS_PATH = '/usr/local/bin/ldap-keys.sh'
BLOCK_KEY = 'ssh'


class ConflictChecker(object):
    def sshd_config_exists(self) -> bool:
        if os.path.isfile(SSHD_CONFIG):
            userinfo_logger.warn('Warning: %s already exists.', SSHD_CONFIG)
            return True
        return False

    def sshd_config_already_configured(self) -> bool:
        if not os.path.isfile(SSHD_CONFIG):
            return False
        if has_block(SSHD_CONFIG, BLOCK_KEY):
            return True
        with open(SSHD_CONFIG, 'r') as handle:
            for line in handle:
                stripped = line.strip()
                if stripped.startswith('AuthorizedKeysCommand'):
                    return True
        return False


class SshConfigurator(ConflictChecker):
    SSHD_CONFIG = SSHD_CONFIG
    LDAP_KEYS_PATH = LDAP_KEYS_PATH

    def ldap_keys_source(self) -> str:
        try:
            from importlib.resources import files
            return str(files('univention_domain_join').joinpath('utils/ldap-keys.sh'))
        except Exception as exc:  # pragma: no cover - very old Pythons
            userinfo_logger.warning('importlib.resources unavailable, using fallback: %s', exc)
            return os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'utils', 'ldap-keys.sh'
            )

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if self.sshd_config_exists():
            from shutil import copyfile
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc/ssh'), exist_ok=True)
            copyfile(self.SSHD_CONFIG, os.path.join(backup_dir, 'etc/ssh/sshd_config'))

    def setup_ssh(self, context: JoinContext) -> None:
        self.install_ldap_keys_script(context)
        with context.files.feature('ssh'):
            context.files.write_block(
                self.SSHD_CONFIG,
                BLOCK_KEY,
                [
                    'AuthorizedKeysCommand %s' % (self.LDAP_KEYS_PATH,),
                    'AuthorizedKeysCommandUser root',
                ],
            )
        if not context.read_only:
            self.restart_sshd()

    def revert_ssh(self, context: JoinContext) -> None:
        with context.files.feature('ssh'):
            context.files.remove_block(self.SSHD_CONFIG, BLOCK_KEY)
            context.files.remove_file(self.LDAP_KEYS_PATH)
        if not context.read_only:
            self.restart_sshd()

    @execute_as_root
    def install_ldap_keys_script(self, context: JoinContext) -> None:
        source = self.ldap_keys_source()
        if not os.path.exists(source):
            raise FileNotFoundError('ldap-keys.sh not found at %s' % (source,))
        with context.files.feature('ssh'):
            context.files.install_copy(
                source,
                self.LDAP_KEYS_PATH,
                mode=0o755,
                description='Install ldap-keys.sh to %s' % (self.LDAP_KEYS_PATH,),
            )

    @execute_as_root
    def restart_sshd(self) -> None:
        userinfo_logger.info('Restarting SSH daemon')
        subprocess.check_output(['systemctl', 'restart', 'sshd'], stderr=subprocess.STDOUT)
        userinfo_logger.info('SSH daemon restarted successfully')
