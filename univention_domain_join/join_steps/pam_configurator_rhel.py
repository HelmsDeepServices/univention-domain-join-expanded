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

GROUP_CONF = '/etc/security/group.conf'
AUTHSELECT_PROFILE = '/etc/authselect/custom/ucs-join'


class ConflictChecker(object):
    def group_conf_file_exists(self) -> bool:
        if os.path.isfile(GROUP_CONF):
            userinfo_logger.warn('Warning: %s already exists.', GROUP_CONF)
            return True
        return False

    def custom_authselect_profile_exists(self) -> bool:
        if os.path.isdir(AUTHSELECT_PROFILE):
            userinfo_logger.warn('Warning: Custom authselect profile already exists.')
            return True
        return False


class PamConfigurator(ConflictChecker):

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        backup_dir = context.ensure_backup_dir()
        if os.path.isfile(GROUP_CONF):
            os.makedirs(os.path.join(backup_dir, 'etc/security'), exist_ok=True)
            copyfile(GROUP_CONF, os.path.join(backup_dir, 'etc/security/group.conf'))
        if self.custom_authselect_profile_exists():
            os.makedirs(os.path.join(backup_dir, 'etc/authselect/custom'), exist_ok=True)
            subprocess.check_output(
                ['cp', '-r', AUTHSELECT_PROFILE, os.path.join(backup_dir, 'etc/authselect/custom/')],
                stderr=subprocess.STDOUT,
            )

    def setup_pam(self, context: JoinContext) -> None:
        with context.files.feature('pam'):
            context.files.append_once(
                GROUP_CONF,
                self.group_conf_line(),
                description='Add groups to /etc/security/group.conf',
            )
        self.create_custom_authselect_profile(context)
        self.apply_custom_authselect_profile(context)

    def revert_pam(self, context: JoinContext) -> None:
        with context.files.feature('pam'):
            context.files.remove_line(
                GROUP_CONF, self.group_conf_line(), description='Remove groups from /etc/security/group.conf'
            )
            if context.read_only:
                context.files.remove_file(AUTHSELECT_PROFILE)
            else:
                subprocess.call(['rm', '-rf', AUTHSELECT_PROFILE])
        if not context.read_only:
            subprocess.call(['authselect', 'select', 'sssd', '--force'], stderr=subprocess.STDOUT)

    def group_conf_line(self) -> str:
        return '*;*;*;Al0000-2400;audio,cdrom,dialout,floppy,plugdev,adm'

    @execute_as_root
    def create_custom_authselect_profile(self, context: JoinContext) -> None:
        if self.custom_authselect_profile_exists():
            return
        userinfo_logger.info('Creating custom authselect profile')
        if context.read_only:
            userinfo_logger.info('[dry-run] Would create authselect profile custom/ucs-join')
            return
        try:
            subprocess.check_output(['authselect', 'create-profile', 'ucs-join', '-b', 'sssd'], stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError:
            userinfo_logger.info('authselect create-profile failed, will use the default profile with manual edits')
            return

        system_auth_path = os.path.join(AUTHSELECT_PROFILE, 'system-auth')
        if os.path.isfile(system_auth_path):
            content = open(system_auth_path).read()
            if 'pam_group.so' not in content:
                with open(system_auth_path, 'a') as handle:
                    handle.write('auth        required      pam_group.so use_first_pass\n')

        for auth_file in ('system-auth', 'password-auth'):
            auth_path = os.path.join(AUTHSELECT_PROFILE, auth_file)
            if not os.path.isfile(auth_path):
                continue
            content = open(auth_path).read()
            if 'pam_mkhomedir.so' in content:
                continue
            new_lines = []
            for line in content.split('\n'):
                new_lines.append(line)
                if line.strip().startswith('session') and 'pam_mkhomedir.so' not in '\n'.join(new_lines):
                    new_lines.append('session     required      pam_mkhomedir.so umask=0022 skel=/etc/skel')
            with open(auth_path, 'w') as handle:
                handle.write('\n'.join(new_lines))

    @execute_as_root
    def apply_custom_authselect_profile(self, context: JoinContext) -> None:
        userinfo_logger.info('Applying custom authselect profile')
        if context.read_only:
            userinfo_logger.info('[dry-run] Would select authselect profile custom/ucs-join')
            return
        try:
            subprocess.check_output(['authselect', 'select', 'custom/ucs-join', '--force'], stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError:
            subprocess.check_output(
                ['authselect', 'select', 'custom/ucs-join', 'with-mkhomedir', '--force'],
                stderr=subprocess.STDOUT,
            )
