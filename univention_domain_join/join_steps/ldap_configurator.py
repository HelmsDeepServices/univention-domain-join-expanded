#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import stat
from shutil import copyfile

from univention_domain_join.context import JoinContext
from univention_domain_join.join_steps.root_certificate_provider import RootCertificateProvider
from univention_domain_join.utils.general import execute_as_root
from univention_domain_join.utils.ldap import ensure_machine_object

userinfo_logger = logging.getLogger('userinfo')


class LdapConfutationException(Exception):
    pass


class ConflictChecker(object):
    def ldap_conf_exists(self) -> bool:
        if os.path.isfile('/etc/ldap/ldap.conf'):
            userinfo_logger.warn('Warning: /etc/ldap/ldap.conf already exists.')
            return True
        return False


class LdapConfigurator(ConflictChecker):
    LDAP_CONF = '/etc/ldap/ldap.conf'

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if self.ldap_conf_exists():
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc/ldap'), exist_ok=True)
            copyfile(self.LDAP_CONF, os.path.join(backup_dir, 'etc/ldap/ldap.conf'))

    def configure_ldap(self, context: JoinContext) -> None:
        RootCertificateProvider().provide_ucs_root_certififcate(context)
        secret = self.machine_secret(context)
        if context.state.machine_dn:
            # The computer object already exists; only touch the DC when the
            # secret is being rotated or an update is explicitly requested.
            if context.force_secret and context.session.has_credentials:
                ensure_machine_object(
                    context.session,
                    context.admin_dn,
                    context.ldap_base,
                    password=secret,
                    cached={'udm_type': '', 'dn': context.state.machine_dn},
                )
        else:
            machine = ensure_machine_object(
                context.session,
                context.admin_dn,
                context.ldap_base,
                password=secret,
                cached=None,
            )
            context.state.machine_dn = machine['dn']
        self.create_ldap_conf_file(context)
        self.create_machine_secret_file(context, secret)

    def machine_secret(self, context: JoinContext) -> str:
        """Reuse ``/etc/machine.secret`` unless it is missing or rotation is forced."""
        if context.machine_secret:
            return context.machine_secret
        existing = context.state_machine_secret()
        if existing and not context.force_secret:
            context.machine_secret = existing
            return existing
        secret = self.random_password()
        context.machine_secret = secret
        return secret

    @execute_as_root
    def create_ldap_conf_file(self, context: JoinContext) -> None:
        userinfo_logger.info('Writing %s', self.LDAP_CONF)
        content = (
            'TLS_CACERT /etc/univention/ssl/ucsCA/CAcert.pem\n'
            'URI ldap://%s:7389\n'
            'BASE %s\n' % (context.ldap_server_name, context.ldap_base)
        )
        with context.files.feature('ldap'):
            context.files.write_file(self.LDAP_CONF, content, mode=0o644, backup=self.LDAP_CONF)

    @execute_as_root
    def create_machine_secret_file(self, context: JoinContext, password: str) -> None:
        userinfo_logger.info('Writing /etc/machine.secret')
        with context.files.feature('ldap'):
            context.files.write_file('/etc/machine.secret', password, mode=stat.S_IREAD, backup='/etc/machine.secret')

    def random_password(self, length: int = 20) -> str:
        chars = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!"#$%&\'()*+,-./:;<=>?@[]^_`{|}~'
        return ''.join(chars[ord(os.urandom(1)) % len(chars)] for _ in range(length))
