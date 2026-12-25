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

LIGHTDM_CONF = '/etc/lightdm/lightdm.conf.d/99-show-manual-userlogin.conf'
DISPLAY_MANAGER_FILE = '/etc/X11/default-display-manager'


class LoginManagerException(Exception):
    pass


class ConflictChecker(object):
    def configuration_conflicts(self) -> bool:
        if not os.path.isfile(DISPLAY_MANAGER_FILE):
            # No display manager (e.g. a server or container): there is nothing
            # to configure and nothing that can conflict.
            userinfo_logger.info(
                'No login manager configuration found; skipping login manager setup.'
            )
            return False
        login_manager = self.determin_used_login_manager()
        if login_manager in ('lightdm', 'gdm3', 'gdm', 'sddm'):
            return False
        elif login_manager == 'lightdm_account_service':
            userinfo_logger.error('Error: The login won\'t work with your system, because you are using an incompatible login theme.')
            userinfo_logger.error('       Please go to "System Settings" -> "Login Screen (LightDM)" and set your login theme to "Classic".')
        else:
            userinfo_logger.error('Error: Can\'t enable login with the login manager of your system.')
            userinfo_logger.error('       Please use LightDM, SDDM or GDM for full compatibility with UCS.')
            userinfo_logger.error('       This error can be avoided by using the --skip-login-manager parameter.')
        return True

    def has_display_manager(self) -> bool:
        return os.path.isfile(DISPLAY_MANAGER_FILE)

    def determin_used_login_manager(self) -> str:
        with open(DISPLAY_MANAGER_FILE, 'r') as login_manager_file:
            login_manager = os.path.basename(login_manager_file.read()).strip()

        # The lightdm config files will be ignored with a certain setup (e.g. in
        # Kubuntu 14.04), so check for that.
        if login_manager == 'lightdm' and self.kde_greeter_is_installed():
            if not self.theme_with_accountsservice_is_ok():
                return 'lightdm_account_service'

        return login_manager

    def lightdm_config_file_exists(self) -> bool:
        if os.path.isfile(LIGHTDM_CONF):
            userinfo_logger.warn('Warning: %s already exists.', LIGHTDM_CONF)
            return True
        return False

    def kde_greeter_is_installed(self) -> bool:
        return 0 == subprocess.call(
            ['dpkg', '-s', 'lightdm-kde-greeter'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def theme_with_accountsservice_is_ok(self) -> bool:
        if os.path.isfile('/etc/lightdm/lightdm-kde-greeter.conf'):
            with open('/etc/lightdm/lightdm-kde-greeter.conf', 'r') as greeter_config_file:
                for line in greeter_config_file:
                    if 'theme-name' in line:
                        greeter = line.split('=', 1)[-1].strip()
                        if greeter == 'classic':
                            return True
        return False


class LoginManagerConfigurator(ConflictChecker):

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if self.lightdm_config_file_exists():
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc/lightdm/lightdm.conf.d'), exist_ok=True)
            copyfile(LIGHTDM_CONF, os.path.join(backup_dir, 'etc/lightdm/lightdm.conf.d/99-show-manual-userlogin.conf'))

    def enable_login_with_foreign_usernames(self, context: JoinContext) -> None:
        if not self.has_display_manager():
            return
        login_manager = self.determin_used_login_manager()
        if login_manager == 'lightdm':
            with context.files.feature('login_manager'):
                context.files.write_file(
                    LIGHTDM_CONF,
                    '[SeatDefaults]\ngreeter-show-manual-login=true\ngreeter-hide-users=true\n',
                    backup=LIGHTDM_CONF,
                )

    def revert_login_manager(self, context: JoinContext) -> None:
        with context.files.feature('login_manager'):
            context.files.remove_file(LIGHTDM_CONF)
