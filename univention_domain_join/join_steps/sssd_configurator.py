#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import stat
import subprocess
from shutil import copyfile
from typing import Callable

from univention_domain_join.context import JoinContext
from univention_domain_join.join_steps.root_certificate_provider import RootCertificateProvider
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')

SSSD_CONF = '/etc/sssd/sssd.conf'


class ConflictChecker(object):
    def sssd_conf_file_exists(self) -> bool:
        if os.path.isfile(SSSD_CONF):
            userinfo_logger.warn('Warning: %s already exists.', SSSD_CONF)
            return True
        return False


class SssdConfigurator(ConflictChecker):

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if self.sssd_conf_file_exists():
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc/sssd'), exist_ok=True)
            copyfile(SSSD_CONF, os.path.join(backup_dir, 'etc/sssd/sssd.conf'))

    @execute_as_root
    def backup_nsswitch(self, context: JoinContext) -> None:
        if os.path.isfile('/etc/nsswitch.conf'):
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc'), exist_ok=True)
            copyfile('/etc/nsswitch.conf', os.path.join(backup_dir, 'etc/nsswitch.conf'))

    def setup_sssd(self, context: JoinContext) -> None:
        RootCertificateProvider().provide_ucs_root_certififcate(context)
        self.write_sssd_conf(context)
        self.configure_nsswitch_for_sss(context)
        self.configure_sssd(context)
        self.restart_sssd(context)

    def render_sssd_conf(self, context: JoinContext) -> str:
        if context.is_samba_dc:
            kpasswd_server = context.ldap_server_name
        else:
            kpasswd_server = context.ldap_master

        sudo_config = ''
        if context.config_sudo:
            sudo_config = 'ldap_sudo_search_base = cn=sudo-ldap,cn=univention,%s\n' % (context.ldap_base,)
            sudo_config += 'ldap_sudo_full_refresh_interval = 180\n'

        access_config = ''
        if context.login_filter:
            access_config = 'access_provider = ldap\nldap_access_filter = %s\n' % (context.login_filter,)

        return (
            '[sssd]\n'
            'config_file_version = 2\n'
            'reconnection_retries = 3\n'
            'sbus_timeout = 30\n'
            'services = nss, pam, sudo\n'
            'domains = %(kerberos_realm)s\n'
            '\n'
            '[nss]\n'
            'reconnection_retries = 3\n'
            '\n'
            '[pam]\n'
            'reconnection_retries = 3\n'
            '\n'
            '[sudo]\n'
            '\n'
            '[domain/%(kerberos_realm)s]\n'
            'auth_provider = krb5\n'
            'krb5_realm = %(kerberos_realm)s\n'
            'krb5_server = %(ldap_server_name)s\n'
            'krb5_kpasswd = %(kpasswd_server)s\n'
            'id_provider = ldap\n'
            'ldap_uri = ldap://%(ldap_server_name)s:7389\n'
            'ldap_search_base = %(ldap_base)s\n'
            'ldap_tls_reqcert = never\n'
            'ldap_tls_cacert = /etc/univention/ssl/ucsCA/CAcert.pem\n'
            'cache_credentials = true\n'
            'enumerate = true\n'
            'ldap_default_bind_dn = %(machines_ldap_dn)s\n'
            'ldap_default_authtok_type = password\n'
            'ldap_default_authtok = %(ldap_password)s\n'
            '%(sudo_config)s%(access_config)s'
            % {
                'kerberos_realm': context.kerberos_realm,
                'kpasswd_server': kpasswd_server,
                'ldap_base': context.ldap_base,
                'ldap_server_name': context.ldap_server_name,
                'ldap_password': context.state_machine_secret() or context.machine_secret or '',
                'machines_ldap_dn': context.machine_dn,
                'sudo_config': sudo_config,
                'access_config': access_config,
            }
        )

    @execute_as_root
    def write_sssd_conf(self, context: JoinContext) -> None:
        with context.files.feature('sssd'):
            context.files.write_file(
                SSSD_CONF,
                self.render_sssd_conf(context),
                mode=stat.S_IREAD | stat.S_IWRITE,
                backup=SSSD_CONF,
            )

    @execute_as_root
    def configure_sssd(self, context: JoinContext) -> None:
        if context.read_only:
            if context.files.dry_run:
                userinfo_logger.info('[dry-run] Would run pam-auth-update --enable mkhomedir')
            return
        userinfo_logger.info('Configuring auth config profile for sssd')
        subprocess.check_output(['pam-auth-update', '--enable', 'mkhomedir'], stderr=subprocess.STDOUT)

    @execute_as_root
    def restart_sssd(self, context: JoinContext) -> None:
        if context.read_only:
            return
        userinfo_logger.info('Restarting sssd')
        subprocess.check_output(['service', 'sssd', 'restart'], stderr=subprocess.STDOUT)

    def nsswitch_sudoers_line(self) -> str:
        return 'sudoers: files sss'

    def _updated_sudoers_line(self, content: str) -> str:
        lines = content.splitlines(keepends=True)
        found = False
        result = []
        for line in lines:
            if line.strip().startswith('sudoers:'):
                found = True
                services = line.split(':', 1)[1].split()
                if 'sss' not in services:
                    services.append('sss')
                if 'files' in services:
                    services.remove('files')
                services.insert(0, 'files')
                result.append('sudoers: %s\n' % (' '.join(services),))
            else:
                result.append(line)
        if not found:
            if result and not result[-1].endswith('\n'):
                result[-1] += '\n'
            result.append(self.nsswitch_sudoers_line() + '\n')
        return ''.join(result)

    def _sudoers_line_without_sss(self, content: str) -> str:
        lines = content.splitlines(keepends=True)
        result = []
        for line in lines:
            if line.strip().startswith('sudoers:'):
                services = [service for service in line.split(':', 1)[1].split() if service != 'sss']
                if not services:
                    continue
                result.append('sudoers: %s\n' % (' '.join(services),))
            else:
                result.append(line)
        return ''.join(result)

    @execute_as_root
    def configure_nsswitch_for_sudo(self, context: JoinContext) -> None:
        with context.files.feature('sudo'):
            context.files.rewrite(
                '/etc/nsswitch.conf',
                self._updated_sudoers_line,
                description='Configure sudoers in /etc/nsswitch.conf',
            )

    def _ensure_sss_in_line(self, content: str, database: str) -> str:
        """Ensure the *database* line lists ``sss``.

        ``libnss-sss`` normally adds ``sss`` to ``passwd``/``group``/``shadow``,
        but if its maintainer script did not run, ``id``/``getent`` never consult
        SSSD and domain users are invisible even though SSSD itself works. Add it
        (before any ``compat``/``systemd`` fallback) so lookups actually reach it.
        """
        lines = content.splitlines(keepends=True)
        result = []
        found = False
        for line in lines:
            stripped = line.strip()
            if stripped.startswith(database + ':'):
                found = True
                services = line.split(':', 1)[1].split()
                if 'sss' not in services:
                    # Insert sss after local sources (files/compat) but before the
                    # network/name-service fallbacks, matching SSSD's guidance.
                    insert_at = len(services)
                    for index, service in enumerate(services):
                        if service in ('systemd', 'mdns4_minimal', 'mdns', 'dns', 'nis', 'nisplus'):
                            insert_at = index
                            break
                    services.insert(insert_at, 'sss')
                result.append('%s: %s\n' % (database, ' '.join(services)))
            else:
                result.append(line)
        if not found:
            if result and not result[-1].endswith('\n'):
                result[-1] += '\n'
            result.append('%s: files sss\n' % (database,))
        return ''.join(result)

    @execute_as_root
    def configure_nsswitch_for_sss(self, context: JoinContext) -> None:
        for database in ('passwd', 'group', 'shadow'):
            with context.files.feature('sssd'):
                context.files.rewrite(
                    '/etc/nsswitch.conf',
                    self._sss_rewriter(database),
                    description='Ensure sss is used for %s lookups in /etc/nsswitch.conf' % (database,),
                )

    def _sss_rewriter(self, database: str) -> 'Callable[[str], str]':
        def rewrite(content: str) -> str:
            return self._ensure_sss_in_line(content, database)
        return rewrite

    @execute_as_root
    def revert_nsswitch_for_sudo(self, context: JoinContext) -> None:
        with context.files.feature('sudo'):
            context.files.rewrite(
                '/etc/nsswitch.conf',
                self._sudoers_line_without_sss,
                description='Remove sudoers sss entry from /etc/nsswitch.conf',
            )
