#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
from shutil import copyfile

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')

KRB5_CONF = '/etc/krb5.conf'


class ConflictChecker(object):
    def config_file_exists(self) -> bool:
        if os.path.isfile(KRB5_CONF):
            userinfo_logger.warn('Warning: %s already exists.', KRB5_CONF)
            return True
        return False


class KerberosConfigurator(ConflictChecker):
    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if self.config_file_exists():
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc'), exist_ok=True)
            copyfile(KRB5_CONF, os.path.join(backup_dir, 'etc/krb5.conf'))

    def configure_kerberos(self, context: JoinContext) -> None:
        from univention_domain_join.join_steps.ntp_configurator import NtpConfigurator
        self.write_config_file(context)
        NtpConfigurator().configure_time_sync(context)

    def render_config(self, context: JoinContext) -> str:
        kpasswd_name = context.ldap_server_name if context.is_samba_dc else context.ldap_master
        return (
            '[libdefaults]\n'
            '    default_realm = %(kerberos_realm)s\n'
            '    kdc_timesync = 1\n'
            '    ccache_type = 4\n'
            '    forwardable = true\n'
            '    proxiable = true\n'
            '    default_tkt_enctypes = aes256-cts-hmac-sha1-96 aes128-cts-hmac-sha1-96 des3-hmac-sha1 des3-cbc-sha1 des-cbc-md5 des-cbc-crc des-cbc-md4 arcfour-hmac-md5\n'
            '    permitted_enctypes = aes256-cts-hmac-sha1-96 aes128-cts-hmac-sha1-96 des3-hmac-sha1 des3-cbc-sha1 des-cbc-md5 des-cbc-crc des-cbc-md4 arcfour-hmac-md5\n'
            '    allow_weak_crypto=true\n'
            '    rdns = false\n'
            '\n'
            '[realms]\n'
            '%(kerberos_realm)s = {\n'
            '   kdc = %(ldap_server_name)s\n'
            '   admin_server = %(ldap_server_name)s\n'
            '   kpasswd_server = %(kpasswd_name)s\n'
            '}\n'
            % {
                'kerberos_realm': context.kerberos_realm,
                'ldap_server_name': context.ldap_server_name,
                'kpasswd_name': kpasswd_name,
            }
        )

    def write_config_file(self, context: JoinContext) -> None:
        userinfo_logger.info('Writing %s', KRB5_CONF)
        with context.files.feature('kerberos'):
            context.files.write_file(
                KRB5_CONF,
                self.render_config(context),
                mode=0o644,
                backup=KRB5_CONF,
            )
