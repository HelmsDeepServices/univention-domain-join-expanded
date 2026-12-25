#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import subprocess
from shutil import copyfile

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')

MKHOMEDIR_CONF = '/usr/share/pam-configs/ucs_mkhomedir'
LOCAL_GROUPS_CONF = '/usr/share/pam-configs/local_groups'
GROUP_CONF = '/etc/security/group.conf'
SUDO_PAM = '/etc/pam.d/sudo'
BLOCK_KEY = 'pam'


class ConflictChecker(object):
    def home_dir_conf_file_exists(self) -> bool:
        if os.path.isfile(MKHOMEDIR_CONF):
            userinfo_logger.warn('Warning: %s already exists.', MKHOMEDIR_CONF)
            return True
        return False

    def group_conf_file_exists(self) -> bool:
        if os.path.isfile(LOCAL_GROUPS_CONF):
            userinfo_logger.warn('Warning: %s already exists.', LOCAL_GROUPS_CONF)
            return True
        return False


class PamConfigurator(ConflictChecker):

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        backup_dir = context.ensure_backup_dir()
        if self.home_dir_conf_file_exists() or self.group_conf_file_exists():
            os.makedirs(os.path.join(backup_dir, 'usr/share/pam-configs'), exist_ok=True)
        if os.path.isfile(MKHOMEDIR_CONF):
            copyfile(MKHOMEDIR_CONF, os.path.join(backup_dir, 'usr/share/pam-configs/ucs_mkhomedir'))
        if os.path.isfile(LOCAL_GROUPS_CONF):
            copyfile(LOCAL_GROUPS_CONF, os.path.join(backup_dir, 'usr/share/pam-configs/local_groups'))
        if os.path.isfile(GROUP_CONF):
            os.makedirs(os.path.join(backup_dir, 'etc/security'), exist_ok=True)
            copyfile(GROUP_CONF, os.path.join(backup_dir, 'etc/security/group.conf'))
        if os.path.isfile(SUDO_PAM):
            os.makedirs(os.path.join(backup_dir, 'etc/pam.d'), exist_ok=True)
            copyfile(SUDO_PAM, os.path.join(backup_dir, 'etc/pam.d/sudo'))

    def setup_pam(self, context: JoinContext) -> None:
        with context.files.feature('pam'):
            context.files.write_file(
                MKHOMEDIR_CONF,
                self.mkhomedir_config(),
                backup=MKHOMEDIR_CONF,
            )
            context.files.write_file(
                LOCAL_GROUPS_CONF,
                self.local_groups_config(),
                backup=LOCAL_GROUPS_CONF,
            )
            context.files.append_once(
                GROUP_CONF,
                self.group_conf_line(),
                description='Add groups to /etc/security/group.conf',
            )
            context.files.rewrite(
                SUDO_PAM,
                self._sudo_pam_with_sss,
                description='Configure sudo PAM for domain users',
            )
        if not context.read_only:
            self.update_pam()

    def revert_pam(self, context: JoinContext) -> None:
        with context.files.feature('pam'):
            context.files.remove_file(MKHOMEDIR_CONF)
            context.files.remove_file(LOCAL_GROUPS_CONF)
            context.files.remove_line(
                GROUP_CONF, self.group_conf_line(), description='Remove groups from /etc/security/group.conf'
            )
            context.files.rewrite(
                SUDO_PAM,
                self._sudo_pam_without_sss,
                description='Remove SSSD from sudo PAM',
            )
        if not context.read_only:
            self.update_pam()

    def mkhomedir_config(self) -> str:
        return (
            'Name: activate mkhomedir\n'
            'Default: yes\n'
            'Priority: 900\n'
            'Session-Type: Additional\n'
            'Session:\n'
            '    required    pam_mkhomedir.so umask=0022 skel=/etc/skel\n'
        )

    def local_groups_config(self) -> str:
        return (
            'Name: activate /etc/security/group.conf\n'
            'Default: yes\n'
            'Priority: 900\n'
            'Auth-Type: Primary\n'
            'Auth:\n'
            '\t    required    pam_group.so use_first_pass\n'
        )

    def group_conf_line(self) -> str:
        return '*;*;*;Al0000-2400;audio,cdrom,dialout,floppy,plugdev,adm'

    def _sudo_pam_with_sss(self, content: str) -> str:
        if 'pam_sss' in content:
            return content
        lines = [line for line in content.splitlines(keepends=True)]
        deduped = []
        seen_includes = set()
        for line in lines:
            stripped = line.strip()
            if stripped.startswith('@include'):
                if stripped in seen_includes:
                    continue
                seen_includes.add(stripped)
            deduped.append(line)
        sssd_lines = (
            'auth    sufficient pam_sss.so\n'
            'account sufficient pam_sss.so\n'
            'session sufficient pam_sss.so\n'
        )
        insert_index = len(deduped)
        for index, line in enumerate(deduped):
            if line.strip().startswith('@include'):
                insert_index = index
                break
        deduped.insert(insert_index, sssd_lines)
        return ''.join(deduped)

    def _sudo_pam_without_sss(self, content: str) -> str:
        kept = [line for line in content.splitlines(keepends=True) if 'pam_sss.so' not in line]
        return ''.join(kept)

    @execute_as_root
    def update_pam(self) -> None:
        userinfo_logger.info('Updating PAM')
        env = os.environ.copy()
        env['DEBIAN_FRONTEND'] = 'noninteractive'
        subprocess.check_output(['pam-auth-update', '--force'], env=env, stderr=subprocess.STDOUT)
