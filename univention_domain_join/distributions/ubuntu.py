#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os
import subprocess
import time
from typing import Dict

from univention_domain_join.distributions import AbstractJoiner
from univention_domain_join.join_steps.dns_configurator import DnsConfigurator
from univention_domain_join.join_steps.kerberos_configurator import KerberosConfigurator
from univention_domain_join.join_steps.ldap_configurator import LdapConfigurator
from univention_domain_join.join_steps.login_manager_configurator import LoginManagerConfigurator
from univention_domain_join.join_steps.ntp_configurator import NtpConfigurator
from univention_domain_join.join_steps.pam_configurator import PamConfigurator
from univention_domain_join.join_steps.ssh_configurator import SshConfigurator
from univention_domain_join.join_steps.sssd_configurator import SssdConfigurator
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

    @execute_as_root
    def prompt_sudo_rs_workaround(self) -> None:
        """Prompt user about sudo-rs workaround for Ubuntu 26.04"""
        try:
            # Check if sudo-rs is being used
            result = subprocess.run(['sudo', '--version'], capture_output=True, text=True)
            if 'sudo-rs' not in result.stdout:
                return  # Not using sudo-rs, no workaround needed
            
            userinfo_logger.info('')
            userinfo_logger.info('=' * 70)
            userinfo_logger.info('Ubuntu 26.04 SUDO-RS DETECTED')
            userinfo_logger.info('=' * 70)
            userinfo_logger.info('')
            userinfo_logger.info('Ubuntu 26.04 uses sudo-rs (a Rust implementation of sudo)')
            userinfo_logger.info('which does NOT support LDAP sudo lookups via SSSD.')
            userinfo_logger.info('')
            userinfo_logger.info('Domain users will not be able to use sudo unless you:')
            userinfo_logger.info('  1. Use "sudo.ws" instead of "sudo" (traditional sudo binary)')
            userinfo_logger.info('  2. Install a wrapper script that automatically uses sudo.ws')
            userinfo_logger.info('     for domain users while keeping sudo-rs for local users')
            userinfo_logger.info('')
            userinfo_logger.info('The wrapper script will be installed at /usr/local/bin/sudo')
            userinfo_logger.info('and will:')
            userinfo_logger.info('  - Use sudo.ws for domain users (UID > 1000)')
            userinfo_logger.info('  - Use sudo-rs for local users (UID <= 1000)')
            userinfo_logger.info('')
            
            response = input('Install sudo wrapper script for domain users? [y/N]: ').strip().lower()
            
            if response == 'y':
                self.install_sudo_rs_wrapper()
            else:
                userinfo_logger.info('')
                userinfo_logger.info('Wrapper not installed. Domain users will need to use "sudo.ws" manually.')
                userinfo_logger.info('')
        except Exception as e:
            userinfo_logger.warning('Could not check sudo-rs status: %s' % e)

    @execute_as_root
    def install_sudo_rs_wrapper(self) -> None:
        """Install sudo wrapper script for sudo-rs workaround"""
        wrapper_path = '/usr/local/bin/sudo'
        wrapper_content = '''#!/bin/bash
# Wrapper for sudo-rs to use traditional sudo for domain users
# Created by univention-domain-join for Ubuntu 26.04 compatibility

# Check if sudoers is configured to use SSSD
if [ -f /etc/nsswitch.conf ] && grep -q "sudoers:.*sss" /etc/nsswitch.conf; then
    # Check if the current user is a domain user (UID > 1000)
    UID_NUM=$(id -u 2>/dev/null)
    if [ -n "$UID_NUM" ] && [ "$UID_NUM" -gt 1000 ]; then
        # Domain user - use traditional sudo which supports LDAP
        exec /usr/bin/sudo.ws "$@"
    fi
fi

# Local user or no SSSD sudo - use sudo-rs
exec /usr/bin/sudo-rs "$@"
'''
        try:
            with open(wrapper_path, 'w') as f:
                f.write(wrapper_content)
            os.chmod(wrapper_path, 0o755)
            userinfo_logger.info('')
            userinfo_logger.info('✓ Sudo wrapper installed at %s' % wrapper_path)
            userinfo_logger.info('  Domain users will now be able to use "sudo" normally.')
            userinfo_logger.info('')
        except Exception as e:
            userinfo_logger.error('Failed to install sudo wrapper: %s' % e)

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
                self.prompt_sudo_rs_workaround()
            KerberosConfigurator().configure_kerberos(self.kerberos_realm, self.ldap_master, self.ldap_server_name, is_samba_dc, self.dc_ip, self.no_ntp_update)
            # TODO: Stop avahi service to prevent problems with sssd?
            userinfo_logger.info('The domain join was successful.')
            userinfo_logger.info('Please reboot the system.')
        finally:
            ldap.cleanup_authentication(self.dc_ip, self.admin_username, self.admin_pw)
