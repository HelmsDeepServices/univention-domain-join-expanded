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
            # Do NOT inject pam_sss into /etc/pam.d/sudo: common-auth already
            # contains "pam_sss use_first_pass" (from the sss pam-config profile),
            # and adding a second pam_sss stack made sudo prompt twice for local
            # users (our copy lacks use_first_pass and prompts before falling
            # through to common-auth's pam_unix). Strip any previously injected
            # block so upgraded machines stop double-prompting.
            context.files.rewrite(
                SUDO_PAM,
                self._sudo_pam_without_sss,
                description='Remove redundant pam_sss from sudo PAM',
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

    def _sudo_pam_without_sss(self, content: str) -> str:
        """Remove any pam_sss lines the tool previously injected into sudo PAM.

        common-auth already provides pam_sss (with use_first_pass); a duplicate
        stack in /etc/pam.d/sudo made sudo prompt twice for local users. This
        strips the injected lines so upgraded machines converge.
        """
        kept = []
        for line in content.splitlines(keepends=True):
            stripped = line.strip()
            if stripped.startswith('auth') and 'pam_sss.so' in stripped and 'use_first_pass' not in stripped:
                continue
            if stripped.startswith('account') and 'pam_sss.so' in stripped:
                continue
            if stripped.startswith('session') and 'pam_sss.so' in stripped:
                continue
            kept.append(line)
        return ''.join(kept)

    def update_pam(self) -> None:
        userinfo_logger.info('Updating PAM')
        env = os.environ.copy()
        env['DEBIAN_FRONTEND'] = 'noninteractive'
        subprocess.check_output(['pam-auth-update', '--force'], env=env, stderr=subprocess.STDOUT)
