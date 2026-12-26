#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Command line interface.

The CLI is strictly non-interactive: it never reads from a terminal. Credentials
are passed with ``--password``, ``--password-file`` or ``--password-fd`` (the
wrappers use a pipe/fd so nothing is written to disk). All other input comes
from the configuration file and from explicit flags, which override the file
for a single run.
"""

import argparse
import logging
import os
import sys
from typing import Dict, List, Optional

from univention_domain_join import adopt as adopt_module
from univention_domain_join import config as config_module
from univention_domain_join import runner
from univention_domain_join import state as state_module
from univention_domain_join.config import JoinConfig
from univention_domain_join.exit_codes import ERROR, OK, REQUIRES_DC, USAGE
from univention_domain_join.utils.general import LockError

EXIT_REQUIRES_DC = REQUIRES_DC


def set_up_logging(logfile: str) -> None:
    verbose_formatter = logging.Formatter('%(asctime)s %(name)s %(levelname)s %(message)s')
    plain_formatter = logging.Formatter('%(message)s')

    userinfo_logger = logging.getLogger('userinfo')
    userinfo_logger.setLevel(logging.DEBUG)
    debugging_logger = logging.getLogger('debugging')
    debugging_logger.setLevel(logging.DEBUG)

    for logger in (userinfo_logger, debugging_logger):
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.DEBUG)
    stdout_handler.setFormatter(plain_formatter)
    userinfo_logger.addHandler(stdout_handler)

    try:
        os.makedirs(os.path.dirname(logfile), exist_ok=True)
        file_handler = logging.FileHandler(logfile)
    except OSError as exc:
        userinfo_logger.warning('Cannot write log file %s: %s', logfile, exc)
        return
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(verbose_formatter)
    userinfo_logger.addHandler(file_handler)
    debugging_logger.addHandler(file_handler)


def check_if_run_as_root() -> None:
    if os.getuid() != 0:
        print('This tool must be executed as root.', file=sys.stderr)
        raise SystemExit(ERROR)


def read_password(args: argparse.Namespace) -> Optional[str]:
    if args.password is not None:
        return args.password
    if args.password_file:
        try:
            with open(args.password_file, encoding='utf-8') as handle:
                return handle.read().strip()
        except OSError:
            logging.getLogger('userinfo').error('Error: The password file could not be read.')
            return None
    if args.password_fd is not None:
        try:
            with os.fdopen(args.password_fd, 'r') as handle:
                return handle.read().strip()
        except OSError:
            logging.getLogger('userinfo').error('Error: The password could not be read from the file descriptor.')
            return None
    return None


def build_config(args: argparse.Namespace) -> JoinConfig:
    if args.config:
        config = config_module.load(args.config)
    else:
        config = config_module.load_or_default()

    overrides: Dict[str, object] = {
        'domain': args.domain,
        'dc_ip': args.dc_ip,
        'admin_username': args.username,
        'logfile': args.logfile,
    }
    if args.skip_login_manager:
        overrides['configure_login_manager'] = False
    if args.configure_login_manager:
        overrides['configure_login_manager'] = True
    if args.config_ssh:
        overrides['config_ssh'] = True
    if args.config_sudo:
        overrides['config_sudo'] = True
    if args.install_sudo_wrapper:
        overrides['install_sudo_wrapper'] = True
    if args.login_filter is not None:
        overrides['login_filter'] = args.login_filter
    if args.no_ntp_update:
        overrides['configure_ntp'] = False
    if args.ntp_required:
        overrides['ntp_required'] = True
    if args.force_ucs_dns:
        overrides['force_ucs_dns'] = True

    # --adopt fills in domain/DC from the joined machine, so validation is
    # deferred until after adoption.
    config, overridden = config_module.apply_overrides(config, overrides, validate=not args.adopt)
    if overridden:
        logging.getLogger('debugging').debug('Command line overrides: %r', overridden)
    return config


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description='Tool for joining a client computer into an UCS domain.'
    )
    parser.add_argument('--config', metavar='FILE', help='Configuration file (default: %s)' % (config_module.DEFAULT_CONFIG_PATH,))
    parser.add_argument('--save-config', metavar='FILE', help='Validate the configuration and write it to FILE (default with --config: FILE)')
    parser.add_argument('--show-config', action='store_true', help='Print the effective configuration (INI) to stdout and exit; usable to read a root-owned config file')
    parser.add_argument('--diagnose', nargs='?', const='', metavar='USER', help='Read-only: check that the machine can bind to the DC and resolve domain users; optionally test a specific USER against the login filter')
    parser.add_argument('--adopt', action='store_true', help='Adopt an already joined machine without contacting the DC')
    parser.add_argument('--check', action='store_true', help='Only report drift; exit non-zero if changes are needed')
    parser.add_argument('--dry-run', action='store_true', help='Show what would be changed without changing anything')
    parser.add_argument('--refresh-ucr', action='store_true', help='Fetch UCR variables from the DC (requires credentials)')
    parser.add_argument('--force-secret', action='store_true', help='Rotate /etc/machine.secret and update the LDAP object')

    parser.add_argument('--username', help='User name of a domain administrator')
    parser.add_argument('--password', help='Password for the domain administrator')
    parser.add_argument('--password-file', help='Path to a file containing the password for the domain administrator', metavar='FILE')
    parser.add_argument('--password-fd', type=int, help='File descriptor to read the password from', metavar='FD')
    parser.add_argument('--skip-login-manager', action='store_true', help='Do not configure the login manager')
    parser.add_argument('--configure-login-manager', action='store_true', help='Configure the login manager (overrides a config that disables it)')
    parser.add_argument('--config-ssh', action='store_true', help='Configure SSH to check SSH keys against the LDAP directory (compatibility with cool-solutions/univention-ssh-key-sync)')
    parser.add_argument('--config-sudo', action='store_true', help='Configure sudo to use LDAP for sudoers rules (similar to cool-solutions/univention-sudo-ldap-host, compatibility with sudo-rules created with cool-solutions/univention-sudo-ldap-server)')
    parser.add_argument('--install-sudo-wrapper', action='store_true', help='Install the sudo.ws wrapper for domain users on systems using sudo-rs (Ubuntu 26.04)')
    parser.add_argument('--login-filter', help='LDAP filter to restrict which users/groups can log in (e.g., "(memberOf=cn=allowed_group,cn=groups,dc=example,dc=com)"). Configures ldap_access_filter in SSSD.')
    parser.add_argument('--domain', help='Domain name. Can be left out if the domain is configured for this system')
    parser.add_argument('--dc-ip', help='IP address or hostname of the UCS domain controller to join to. Can be used if --domain does not work. If unsure, use the IP of the UCS Master', metavar='IP')
    parser.add_argument('--force-ucs-dns', action='store_true', help='Change the system\'s DNS settings and set the UCS DC as DNS nameserver (default is to use the standard network settings, but make sure that your system can resolve the hostname of the UCS DC and the UCS master system)')
    parser.add_argument('--no-ntp-update', action='store_true', help='Do not synchronize time with the DC via NTP')
    parser.add_argument('--ntp-required', action='store_true', help='Fail if time synchronization with the DC cannot be configured')
    parser.add_argument('--logfile', '-L', help='Path to log file (default: %s)' % (config_module.DEFAULT_LOG_PATH,), metavar='FILE')
    return parser.parse_args(argv)


def show_config(args: argparse.Namespace) -> int:
    """Print the effective configuration as INI on stdout.

    Used by the TUI/GUI to prefill their forms from the root-owned config file
    without granting them read access to it: they run the CLI through
    ``sudo``/``pkexec`` and parse the output.
    """
    try:
        config = build_config(args)
    except (config_module.ConfigError, FileNotFoundError) as exc:
        print('Invalid configuration: %s' % (exc,), file=sys.stderr)
        return USAGE
    sys.stdout.write(config_module.render(config))
    return OK


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)

    if args.check and args.dry_run:
        print('--check and --dry-run are mutually exclusive.', file=sys.stderr)
        return USAGE

    if args.show_config:
        return show_config(args)

    # Writing a config file to an arbitrary path does not need root; everything
    # that reads or writes the system configuration/state does.
    only_saving_config = bool(args.save_config) and not (args.adopt or args.check or args.dry_run)
    if not only_saving_config:
        check_if_run_as_root()

    config_target = args.save_config or args.config or config_module.DEFAULT_CONFIG_PATH

    # Logging must be configured before the configuration is loaded, because the
    # log path itself may come from the configuration file.
    set_up_logging(args.logfile or config_module.DEFAULT_LOG_PATH)
    userinfo_logger = logging.getLogger('userinfo')

    try:
        config = build_config(args)
    except config_module.ConfigError as exc:
        userinfo_logger.critical('Invalid configuration: %s', exc)
        return USAGE

    if config.logfile and config.logfile != args.logfile:
        set_up_logging(config.logfile)

    try:
        state = state_module.load()
    except state_module.StateError as exc:
        userinfo_logger.critical('%s', exc)
        return ERROR

    if args.diagnose is not None:
        from univention_domain_join import diagnose as diagnose_module
        result = diagnose_module.diagnose(config, state, user=args.diagnose or None)
        # A running-but-offline SSSD backend makes 'id' fail even when direct LDAP
        # works, so report its state too.
        online, detail = diagnose_module.sssd_status()
        result.add('sssd backend online', online, detail)
        print(result.report())
        return OK if result.ok else ERROR

    if args.adopt:
        try:
            config, state = adopt_module.adopt(config, state)
        except adopt_module.AdoptError as exc:
            userinfo_logger.critical('Adoption failed: %s', exc)
            return ERROR
        try:
            config_module.save(config, config_target)
            state_module.save(state)
        except (config_module.ConfigError, OSError, state_module.StateError) as exc:
            userinfo_logger.critical('Adoption failed: %s', exc)
            return ERROR
        userinfo_logger.info(
            'Adopted the existing domain join (machine DN %s).', state.machine_dn or '(unknown)'
        )
        userinfo_logger.info(
            'Wrote %s and the state file. If this machine was joined by an older '
            'version, run a normal apply (without --check) to converge the detected '
            'legacy layout, then --check should report no drift.', config_target,
        )
        return OK

    if args.save_config:
        try:
            config_module.save(config, config_target)
        except config_module.ConfigError as exc:
            userinfo_logger.critical('Invalid configuration: %s', exc)
            return USAGE
        except OSError as exc:
            userinfo_logger.critical('Could not write %s: %s', config_target, exc)
            return ERROR
        userinfo_logger.info('Wrote configuration to %s', config_target)
        if not (args.check or args.dry_run):
            return OK

    password = read_password(args)

    try:
        exit_code, context = runner.apply_config(
            config,
            state,
            admin_password=password,
            dry_run=args.dry_run,
            check_only=args.check,
            refresh=args.refresh_ucr,
            force_secret=args.force_secret,
            interactive=sys.stdin.isatty(),
        )
    except runner.UnsupportedDistribution as exc:
        userinfo_logger.critical('%s', exc)
        return ERROR
    except LockError as exc:
        userinfo_logger.critical('%s', exc)
        return ERROR
    except Exception as exc:  # noqa: BLE001 - top level guard for the CLI
        logfile = args.logfile or config.logfile or config_module.DEFAULT_LOG_PATH
        message = str(exc) or exc.__class__.__name__
        userinfo_logger.critical('The domain join failed: %s. Please check %s for more information.', message, logfile)
        logging.getLogger('debugging').critical(message, exc_info=True)
        return ERROR

    if args.check:
        if context.files.changed or exit_code == REQUIRES_DC:
            userinfo_logger.warning('Configuration drift detected:')
            for change in context.files.changes:
                userinfo_logger.warning('  - %s', change)
            for note in context.notes:
                userinfo_logger.warning('  - %s', note)
            return ERROR
        userinfo_logger.info('No drift detected; the machine matches the configuration.')
        return OK

    if args.dry_run:
        if context.files.changed:
            userinfo_logger.info('The following changes would be made:')
            for change in context.files.changes:
                userinfo_logger.info('  - %s', change)
        else:
            userinfo_logger.info('Nothing to do; the machine already matches the configuration.')
        return exit_code

    if exit_code == OK:
        if context.files.changed:
            userinfo_logger.info('The domain join was updated successfully.')
        else:
            userinfo_logger.info('The machine already matches the configuration; nothing to do.')
        if context.files.changed:
            userinfo_logger.info('Please reboot the system.')
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
