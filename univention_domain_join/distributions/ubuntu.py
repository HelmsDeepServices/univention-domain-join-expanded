#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Converge a machine to the desired join state.

The joiner is intentionally small: it compares the configuration with the
recorded state, runs the enabled join steps, reverts steps whose feature was
disabled, and records what it did. Steps themselves are idempotent and
marker-based, so running the joiner twice makes no changes the second time.
"""

import importlib
import logging
import subprocess
from typing import List, Optional

from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcError, RequiresDcException
from univention_domain_join.distributions import AbstractJoiner
from univention_domain_join.exit_codes import REQUIRES_DC
from univention_domain_join.join_steps.ntp_configurator import NtpConfigurator
from univention_domain_join.state import DEFAULT_STATE_PATH, machine_secret_fingerprint
from univention_domain_join.utils.general import name_is_resolvable

userinfo_logger = logging.getLogger('userinfo')

SUDO_WRAPPER_PATH = '/usr/local/bin/sudo'


class DomainJoinException(DcError):
    pass


class DcResolveException(DcError):
    pass


class DebianJoiner(AbstractJoiner):
    """Join steps shared by Debian and Ubuntu."""

    family = 'ubuntu'
    pam_module = 'univention_domain_join.join_steps.pam_configurator'
    sssd_module = 'univention_domain_join.join_steps.sssd_configurator'
    dns_module = 'univention_domain_join.join_steps.dns_configurator'
    ldap_module = 'univention_domain_join.join_steps.ldap_configurator'
    login_manager_module = 'univention_domain_join.join_steps.login_manager_configurator'
    ssh_module = 'univention_domain_join.join_steps.ssh_configurator'
    certificate_module = 'univention_domain_join.join_steps.root_certificate_provider'
    sssd_restart_command: Optional[List[str]] = None

    # -- module helpers ----------------------------------------------------

    def _load(self, module_name: str, attribute: str) -> object:
        module = importlib.import_module(module_name)
        return getattr(module, attribute)

    def _pam(self) -> object:
        return self._load(self.pam_module, 'PamConfigurator')()

    def _sssd(self) -> object:
        return self._load(self.sssd_module, 'SssdConfigurator')()

    def _ldap(self) -> object:
        return self._load(self.ldap_module, 'LdapConfigurator')()

    def _login_manager(self) -> object:
        return self._load(self.login_manager_module, 'LoginManagerConfigurator')()

    def _ssh(self) -> object:
        return self._load(self.ssh_module, 'SshConfigurator')()

    def _certificate(self) -> object:
        return self._load(self.certificate_module, 'RootCertificateProvider')()

    # -- AbstractJoiner ----------------------------------------------------

    def check_if_join_is_possible_without_problems(self, context: JoinContext) -> None:
        if context.skip_login_manager:
            return
        login_manager = self._login_manager()
        if login_manager.configuration_conflicts():  # type: ignore[attr-defined]
            userinfo_logger.critical(
                'Joining the UCS domain is not safe.\n'
                'Please resolve all problems and run this tool again.'
            )
            raise DomainJoinException()

    def create_backup_of_config_files(self, context: JoinContext) -> None:
        if context.read_only:
            return
        backup_dir = context.ensure_backup_dir()
        if context.force_ucs_dns:
            from univention_domain_join.join_steps.hosts_configurator import HostsConfigurator
            HostsConfigurator().backup(context)
        self._ldap().backup(context)  # type: ignore[attr-defined]
        self._sssd().backup(context)  # type: ignore[attr-defined]
        self._pam().backup(context)  # type: ignore[attr-defined]
        if not context.skip_login_manager:
            self._login_manager().backup(context)  # type: ignore[attr-defined]
        if context.config_ssh:
            self._ssh().backup(context)  # type: ignore[attr-defined]
        if context.config_sudo:
            self._sssd().backup_nsswitch(context)  # type: ignore[attr-defined]
        from univention_domain_join.join_steps.kerberos_configurator import KerberosConfigurator
        KerberosConfigurator().backup(context)
        if context.configure_ntp:
            NtpConfigurator().backup(context)
        userinfo_logger.info("Created a backup of all configuration files that will be modified at '%s'.", backup_dir)

    def join_domain(self, context: JoinContext) -> int:
        """Apply the configuration; return a process exit code.

        Local steps are always applied, even when a change needs the DC. When
        that happens the pending DC work is recorded and ``REQUIRES_DC`` is
        returned, so a wrapper can prompt for credentials and re-run.
        """
        self.revert_disabled_features(context)
        exit_code = 0
        try:
            self._configure_dns(context)
            self._verify_dc_resolution(context)
            self._configure_identity(context)
        except RequiresDcException as exc:
            userinfo_logger.warning('%s', exc)
            context.note(str(exc))
            exit_code = REQUIRES_DC
        except DcResolveException as exc:
            userinfo_logger.critical('%s', exc)
            raise
        except DcError as exc:
            userinfo_logger.critical('%s', exc)
            raise

        # Steps that only touch the local machine and can always be applied.
        self._configure_pam(context)
        self._configure_login_manager(context)
        self._configure_ssh(context)
        self._configure_sudo(context)
        self._configure_kerberos(context)

        # Enforce (apply) / report (check) the intended mode of every file we
        # touched. A shared file left 0600 (e.g. /etc/nsswitch.conf) breaks name
        # lookups for normal users even when its content is correct.
        context.files.check_modes()
        return exit_code

    # -- steps -------------------------------------------------------------

    def _configure_dns(self, context: JoinContext) -> None:
        if not context.force_ucs_dns:
            return
        userinfo_logger.info('Ensuring the UCS DC resolves (force_ucs_dns).')
        from univention_domain_join.join_steps.hosts_configurator import HostsConfigurator
        HostsConfigurator().ensure_dc_resolves(context)

    def _verify_dc_resolution(self, context: JoinContext) -> None:
        for name in (context.ldap_master, context.ldap_server_name):
            if name and not name_is_resolvable(name):
                if context.read_only:
                    userinfo_logger.warning(
                        'The UCS system name %s can not be resolved; check the DNS settings.', name
                    )
                    continue
                raise DcResolveException(
                    'The UCS system name %s can not be resolved, please check your DNS settings' % (name,)
                )

    def _configure_identity(self, context: JoinContext) -> None:
        """Create/refresh the computer object and write ldap.conf + sssd.conf."""
        if context.read_only:
            # Check/dry-run never contact the DC.
            if not context.state.machine_dn:
                raise RequiresDcException(
                    'The computer object is not known locally; an interactive run is required.'
                )
        elif context.session.has_credentials:
            context.session.authenticate()
            context.state.admin_dn = context.session.admin_dn()
            context.state.is_samba_dc = context.session.is_samba_dc(context.state.admin_dn)
            machine = context.session.find_machine(context.state.admin_dn)
            if machine is not None:
                context.state.machine_dn = machine['dn']
            elif context.state.machine_dn:
                # The cached DN is about to be used, but the object could not be
                # found on the DC. Writing ldap/sssd config bound to a DN that
                # does not exist would make domain lookups fail, so say so loudly.
                userinfo_logger.warning(
                    'The computer object for this host was not found on the DC, but a cached '
                    'DN (%s) is recorded. If domain users cannot be resolved, remove the state '
                    'file (%s) and re-run interactively to recreate the object.',
                    context.state.machine_dn, DEFAULT_STATE_PATH,
                )
        elif not context.state.machine_dn:
            raise RequiresDcException(
                'The computer object is not known locally; an interactive run with domain '
                'administrator credentials is required.'
            )

        self._ldap().configure_ldap(context)  # type: ignore[attr-defined]
        self._sssd().setup_sssd(context)  # type: ignore[attr-defined]

    def _configure_pam(self, context: JoinContext) -> None:
        self._pam().setup_pam(context)  # type: ignore[attr-defined]

    def _configure_login_manager(self, context: JoinContext) -> None:
        if context.skip_login_manager:
            return
        self._login_manager().enable_login_with_foreign_usernames(context)  # type: ignore[attr-defined]

    def _configure_ssh(self, context: JoinContext) -> None:
        if not context.config_ssh:
            return
        self._ssh().setup_ssh(context)  # type: ignore[attr-defined]

    def _configure_sudo(self, context: JoinContext) -> None:
        if context.config_sudo:
            self._sssd().configure_nsswitch_for_sudo(context)  # type: ignore[attr-defined]
        # The wrapper is meaningful whenever sudo comes from LDAP, so install it
        # independently of the nsswitch setting.
        if context.config.install_sudo_wrapper:
            self.install_sudo_wrapper(context)

    def _configure_kerberos(self, context: JoinContext) -> None:
        from univention_domain_join.join_steps.kerberos_configurator import KerberosConfigurator
        KerberosConfigurator().configure_kerberos(context)

    # -- sudo-rs workaround ------------------------------------------------

    def sudo_rs_is_used(self) -> bool:
        try:
            result = subprocess.run(['sudo', '--version'], capture_output=True, text=True)
        except OSError:
            return False
        return 'sudo-rs' in result.stdout

    def install_sudo_wrapper(self, context: JoinContext) -> None:
        if not self.sudo_rs_is_used():
            return
        wrapper = (
            '#!/bin/bash\n'
            '# Wrapper for sudo-rs to use traditional sudo for domain users.\n'
            '# Created by univention-domain-join-expanded for Ubuntu 26.04 compatibility.\n'
            '\n'
            'if [ -f /etc/nsswitch.conf ] && grep -q "sudoers:.*sss" /etc/nsswitch.conf; then\n'
            '    UID_NUM=$(id -u 2>/dev/null)\n'
            '    if [ -n "$UID_NUM" ] && [ "$UID_NUM" -gt 1000 ]; then\n'
            '        exec /usr/bin/sudo.ws "$@"\n'
            '    fi\n'
            'fi\n'
            '\n'
            'exec /usr/bin/sudo-rs "$@"\n'
        )
        with context.files.feature('sudo'):
            context.files.write_file(SUDO_WRAPPER_PATH, wrapper, mode=0o755, backup=SUDO_WRAPPER_PATH)
        userinfo_logger.info('Sudo wrapper installed at %s', SUDO_WRAPPER_PATH)

    # -- revert ------------------------------------------------------------

    def revert_disabled_features(self, context: JoinContext) -> None:
        applied = context.state.applied_config or {}
        if not applied:
            return

        def was(key: str) -> bool:
            return bool(applied.get(key, False))

        if was('force_ucs_dns') and not context.force_ucs_dns:
            userinfo_logger.info('Reverting DNS changes (feature disabled).')
            from univention_domain_join.join_steps.hosts_configurator import HostsConfigurator
            HostsConfigurator().revert(context)

        if was('configure_login_manager') and context.skip_login_manager:
            self._login_manager().revert_login_manager(context)  # type: ignore[attr-defined]

        if was('config_ssh') and not context.config_ssh:
            self._ssh().revert_ssh(context)  # type: ignore[attr-defined]

        if was('config_sudo') and not context.config_sudo:
            self._sssd().revert_nsswitch_for_sudo(context)  # type: ignore[attr-defined]

        if was('install_sudo_wrapper') and not context.config.install_sudo_wrapper:
            with context.files.feature('sudo'):
                context.files.remove_file(SUDO_WRAPPER_PATH, description='Remove the sudo.ws wrapper')

        if was('configure_ntp') and not context.configure_ntp:
            NtpConfigurator().revert_time_sync(context)

        # A changed or removed login_filter needs no explicit revert step: the
        # sssd.conf file is fully rewritten from the configuration on every run,
        # so an empty filter simply drops the ldap_access_filter line.

    # -- state -------------------------------------------------------------

    def snapshot_state(self, context: JoinContext, result: str) -> None:
        context.state.joined = True
        context.state.ucr_variables = context.dc_data()
        context.state.config_schema_version = context.config.schema_version
        context.state.machine_secret_fingerprint = machine_secret_fingerprint()
        context.state.managed_files = context.files.export_entries()
        context.state.record_apply(context.config.to_dict(), result)


class Joiner(DebianJoiner):
    family = 'ubuntu'
