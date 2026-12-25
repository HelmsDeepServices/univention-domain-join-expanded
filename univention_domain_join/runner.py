#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Glue between the CLI, the configuration/state files and the join steps.

This module replaces the duplicated bootstrap that used to live in both
``scripts/cli.py`` and ``scripts/gui.py``.
"""

import importlib
import logging
from typing import Dict, Optional, Tuple

from univention_domain_join import config as config_module
from univention_domain_join import state as state_module
from univention_domain_join.context import JoinContext
from univention_domain_join.dc import DcError, DcSession, RequiresDcException
from univention_domain_join.distributions import AbstractJoiner
from univention_domain_join.exit_codes import ERROR, OK, REQUIRES_DC
from univention_domain_join.utils.distributions import detect_distribution, supported_distribution
from univention_domain_join.utils.general import exclusive_lock
from univention_domain_join.utils.managed import ManagedFiles

userinfo_logger = logging.getLogger('userinfo')


class UnsupportedDistribution(Exception):
    pass


def get_joiner(family: str) -> AbstractJoiner:
    module = importlib.import_module('univention_domain_join.distributions.%s' % (family,))
    return module.Joiner()


def check_distribution() -> AbstractJoiner:
    distribution = detect_distribution()
    if not supported_distribution(distribution):
        raise UnsupportedDistribution(
            'The used distribution "%s" is not supported.' % (distribution,)
        )
    return get_joiner(distribution.family)


def build_session(config: config_module.JoinConfig, admin_password: Optional[str], state: state_module.MachineState) -> DcSession:
    dc_host = config.dc_ip or state.ucr_variables.get('dc_ip', '') or state.ucr_variables.get('ldap_server_name', '')
    if not dc_host:
        dc_host = config.domain
    session = DcSession(
        dc_host=dc_host,
        admin_username=config.admin_username if admin_password is not None else '',
        admin_password=admin_password,
        ucr_variables=state.ucr_variables,
    )
    return session


def refresh_ucr(session: DcSession, config: config_module.JoinConfig, state: state_module.MachineState) -> Dict[str, str]:
    """Fetch UCR from the DC (interactive only) and cache it in *state*."""
    session.check_ssh()
    variables = session.fetch_ucr_variables()
    state.ucr_variables = variables
    return variables


def resolve_dc_ip(config: config_module.JoinConfig, state: state_module.MachineState) -> str:
    """Determine the DC address from config, cached state or DNS."""
    if config.dc_ip:
        return config.dc_ip
    cached = state.ucr_variables.get('dc_ip', '')
    if cached:
        return cached
    from univention_domain_join.utils.domain import get_master_ip_through_dns, get_ucs_domainname
    domain = config.domain or get_ucs_domainname()
    if not domain:
        raise DcError(
            'Unable to determine the UCS domain automatically. Please provide it using '
            '--domain or use the tool with --dc-ip.'
        )
    dc_ip = get_master_ip_through_dns(domain)
    if not dc_ip:
        raise DcError(
            'No DNS record for the DC master could be found. Please make sure that the DC '
            'master is the DNS server for this computer or use this tool with --dc-ip.'
        )
    return dc_ip


def adopt_state(config: config_module.JoinConfig, state: state_module.MachineState) -> state_module.MachineState:
    """Synthesize state for a machine joined by an older version of the tool.

    Nothing on the DC is touched and ``/etc/machine.secret`` is not rotated; the
    local configuration files are inspected to reconstruct what was applied.
    """
    from univention_domain_join.utils.domain import get_master_ip_through_dns, get_ucs_domainname

    if not config.domain:
        config.domain = get_ucs_domainname()
    if not config.dc_ip and config.domain:
        config.dc_ip = get_master_ip_through_dns(config.domain)

    state.joined = True
    state.machine_secret_fingerprint = state_module.machine_secret_fingerprint()
    state.ucr_variables.setdefault('domainname', config.domain)
    state.ucr_variables.setdefault('dc_ip', config.dc_ip)

    applied = config.to_dict()
    state.applied_config = applied
    state.config_schema_version = config.schema_version
    return state


def apply_config(
    config: config_module.JoinConfig,
    state: state_module.MachineState,
    admin_password: Optional[str] = None,
    dry_run: bool = False,
    check_only: bool = False,
    refresh: bool = False,
    force_secret: bool = False,
    interactive: bool = False,
) -> Tuple[int, JoinContext]:
    """Run the join steps for *config*; return an exit code and the context."""
    joiner = check_distribution()
    files = ManagedFiles(dry_run=dry_run, check_only=check_only)
    session = build_session(config, admin_password, state)

    context = JoinContext(
        config=config,
        state=state,
        session=session,
        files=files,
        force_secret=force_secret,
        refresh_ucr=refresh,
        interactive=interactive,
    )

    try:
        if refresh or (session.has_credentials and not state.ucr_variables):
            refresh_ucr(session, config, state)
    except RequiresDcException as exc:
        userinfo_logger.error('%s', exc)
        context.note(str(exc))
        return REQUIRES_DC, context
    except DcError as exc:
        userinfo_logger.error('%s', exc)
        return ERROR, context

    if not session.dc_host:
        try:
            session.dc_host = resolve_dc_ip(config, state)
        except DcError as exc:
            userinfo_logger.error('%s', exc)
            return ERROR, context

    with exclusive_lock():
        try:
            joiner.check_if_join_is_possible_without_problems(context)
            joiner.create_backup_of_config_files(context)
            exit_code = joiner.join_domain(context)
        except RequiresDcException as exc:
            userinfo_logger.error('%s', exc)
            context.note(str(exc))
            exit_code = REQUIRES_DC
        except DcError as exc:
            userinfo_logger.critical('%s', exc)
            exit_code = ERROR

        if exit_code == OK:
            joiner.snapshot_state(context, 'check' if check_only else ('dry-run' if dry_run else 'ok'))
            if not check_only and not dry_run:
                state_module.save(state)
        elif exit_code == REQUIRES_DC:
            userinfo_logger.error(
                'Some changes require an interactive run with domain administrator credentials:'
            )
            for note in context.notes:
                userinfo_logger.error('  - %s', note)
            if not check_only and not dry_run:
                state_module.save(state)

    return exit_code, context
