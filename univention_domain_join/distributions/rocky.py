#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import time
from typing import Dict

from univention_domain_join.distributions import AbstractJoiner
from univention_domain_join.join_steps.dns_configurator_rhel import DnsConfigurator
from univention_domain_join.join_steps.kerberos_configurator import KerberosConfigurator
from univention_domain_join.join_steps.ldap_configurator_rhel import LdapConfigurator
from univention_domain_join.join_steps.login_manager_configurator_rhel import LoginManagerConfigurator
from univention_domain_join.join_steps.ntp_configurator import NtpConfigurator
from univention_domain_join.join_steps.pam_configurator_rhel import PamConfigurator
from univention_domain_join.join_steps.ssh_configurator_rhel import SshConfigurator
from univention_domain_join.join_steps.sssd_configurator_rhel import SssdConfigurator
from univention_domain_join.utils import ldap
from univention_domain_join.utils.general import execute_as_root, name_is_resolvable

userinfo_logger = logging.getLogger('userinfo')


class DomainJoinException(Exception):
    pass


class DcResolveException(Exception):
    pass


class Joiner(AbstractJoiner):
    def __init__(self, ucr_variables: Dict[str, str], admin_username: str, admin_pw: str, dc_ip: str, skip_login_manager: bool, config_ssh: bool, config_sudo: bool, login_filter: str, force_ucs_dns: bool, no_ntp_update: bool) -> None:
        self.admin_username = admin_username
        self.admin_pw = admin_pw
        self.dc_ip = dc_ip
        self.skip_login_manager = skip_login_manager
        self.config_ssh = config_ssh
        self.config_sudo = config_sudo
        self.login_filter = login_filter
        self.force_ucs_dns = force_ucs_dns
        self.no_ntp_update = no_ntp_update
        self.domain = ucr_variables['domainname']
        self.nameservers = [
            ucr_variables['nameserver1'] if ucr_variables['nameserver1'] != "''" else '',
            ucr_variables['nameserver2'] if ucr_variables['nameserver2'] != "''" else '',
            ucr_variables['nameserver3'] if ucr_variables['nameserver3'] != "''" else ''
        ]
        self.ldap_master = ucr_variables['ldap_master']
        self.ldap_base = ucr_variables['ldap_base']
        self.ldap_server_name = ucr_variables['ldap_server_name']
        self.kerberos_realm = ucr_variables['kerberos_realm']

    def check_if_join_is_possible_without_problems(self) -> None:
        if not self.skip_login_manager and LoginManagerConfigurator().configuration_conflicts():
            userinfo_logger.critical(
                'Joining the UCS domain is not safely possible.\n'
                'Please resolve all problems and run this tool again.'
            )
            raise DomainJoinException()

    def create_backup_of_config_files(self) -> None:
        backup_dir = self.create_backup_dir()
        if self.force_ucs_dns:
            DnsConfigurator(self.nameservers, self.domain).backup(backup_dir)
        LdapConfigurator().backup(backup_dir)
        SssdConfigurator().backup(backup_dir)
        PamConfigurator().backup(backup_dir)
        if not self.skip_login_manager:
            LoginManagerConfigurator().backup(backup_dir)
        if self.config_ssh:
            SshConfigurator().backup(backup_dir)
        if self.config_sudo:
            SssdConfigurator().backup_nsswitch(backup_dir)
        KerberosConfigurator().backup(backup_dir)
        if not self.no_ntp_update:
            NtpConfigurator().backup(backup_dir)
        userinfo_logger.info('Created a backup of all configuration files, that will be modified at \'%s\'.' % backup_dir)

    @execute_as_root
    def create_backup_dir(self) -> str:
        backup_dir = os.path.join('/var/univention-backup', time.strftime("%Y%m%d%H%M%S_domain-join", time.gmtime()))
        os.makedirs(backup_dir)
        return backup_dir

    def join_domain(self) -> None:
        try:
            if self.force_ucs_dns:
                userinfo_logger.info('changing network/dns configuration as requested.')
                DnsConfigurator(self.nameservers, self.domain).configure_dns()
            # check if we can resolve the ldap_server_name and ldap_master
            if not name_is_resolvable(self.ldap_master):
                raise DcResolveException('The UCS master name %s can not be resolved, please check your DNS settings' % self.ldap_master)
            if not name_is_resolvable(self.ldap_server_name):
                raise DcResolveException('The UCS DC name %s can not be resolved, please check your DNS settings' % self.ldap_server_name)
            ldap.authenticate_admin(self.dc_ip, self.admin_username, self.admin_pw)
            admin_dn = LdapConfigurator().get_admin_dn(self.dc_ip, self.admin_username, self.admin_pw, self.ldap_base)
            is_samba_dc = ldap.is_samba_dc(self.admin_username, self.admin_pw, self.dc_ip, admin_dn)
            LdapConfigurator().configure_ldap(self.dc_ip, self.ldap_server_name, self.admin_username, self.admin_pw, self.ldap_base, admin_dn)
            SssdConfigurator().setup_sssd(self.dc_ip, self.ldap_master, self.ldap_server_name, self.admin_username, self.admin_pw, self.ldap_base, self.kerberos_realm, admin_dn, is_samba_dc, self.config_sudo, self.login_filter)
            PamConfigurator().setup_pam()
            if not self.skip_login_manager:
                LoginManagerConfigurator().enable_login_with_foreign_usernames()
            if self.config_ssh:
                SshConfigurator().setup_ssh()
            if self.config_sudo:
                SssdConfigurator().configure_nsswitch_for_sudo()
            KerberosConfigurator().configure_kerberos(self.kerberos_realm, self.ldap_master, self.ldap_server_name, is_samba_dc, self.dc_ip, self.no_ntp_update)
            # TODO: Stop avahi service to prevent problems with sssd?
            userinfo_logger.info('The domain join was successful.')
            userinfo_logger.info('Please reboot the system.')
        finally:
            ldap.cleanup_authentication(self.dc_ip, self.admin_username, self.admin_pw)
