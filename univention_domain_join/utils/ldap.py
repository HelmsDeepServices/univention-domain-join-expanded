#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Helpers for talking to the UCS domain controller over SSH/UDM.

These helpers are stateless and take a :class:`univention_domain_join.dc.DcSession`
so that credentials, logging and error handling stay in one place.
"""

import subprocess
from typing import Dict, List, Optional, Tuple

from univention_domain_join.dc import DcSession, RequiresDcException, password_path

PW = password_path


def resolve_ip_addresses(host: str) -> Tuple[str, ...]:
    import socket

    # aRecord LDAP attributes hold IP addresses, so a hostname given as dc_ip
    # has to be resolved first. Fall back to the raw value if resolution fails.
    addresses: List[str] = []
    try:
        for info in socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM):
            address = str(info[4][0])
            if address not in addresses:
                addresses.append(address)
    except (socket.gaierror, UnicodeError):
        pass
    if not addresses:
        addresses.append(host)
    return tuple(addresses)


def get_machines_udm(
    session: DcSession,
    admin_dn: str,
    udm_types: Tuple[str, ...] = ('computers/ubuntu', 'computers/linux', 'computers/ucc'),
) -> Tuple[str, str]:
    for udm_type in udm_types:
        dn = get_machines_ldap_dn_given_the_udm_type(udm_type, session, admin_dn)
        if dn:
            return (udm_type, dn)
    raise LookupError(session.dc_host)


def get_machines_ldap_dn_given_the_udm_type(udm_type: str, session: DcSession, admin_dn: str) -> Optional[str]:
    hostname = subprocess.check_output(['hostname', '-s']).strip().decode()
    command = [
        '/usr/sbin/udm', udm_type, 'list',
        '--binddn', admin_dn,
        '--bindpwdfile', PW(session.admin_username),
        '--filter', 'name=%s' % (hostname,),
    ]
    process = session.run(command, 'Looking up the computer object', check=False)
    for line in process.stdout.decode('utf-8', 'replace').splitlines():
        key, _, value = line.partition(': ')
        if key == 'DN':
            return value.strip()
    return None


def add_machine_to_ldap(session: DcSession, admin_dn: str, ldap_base: str, password: str) -> str:
    from univention_domain_join.utils.distributions import get_distribution, get_release
    hostname = subprocess.check_output(['hostname', '-s']).strip().decode()
    command = [
        '/usr/sbin/udm', 'computers/linux', 'create',
        '--binddn', admin_dn,
        '--bindpwdfile', PW(session.admin_username),
        '--position', 'cn=computers,%s' % (ldap_base,),
        '--set', 'name=%s' % (hostname,),
        '--set', 'password=%s' % (password,),
        '--set', 'operatingSystem=%s' % (get_distribution(),),
        '--set', 'operatingSystemVersion=%s' % (get_release(),),
    ]
    process = session.run(command, 'Creating the computer object', check=False)
    stdout = process.stdout.decode('utf-8', 'replace')
    stderr = process.stderr.decode('utf-8', 'replace') if process.stderr else ''
    if process.returncode != 0 or stderr.startswith('E: '):
        raise LookupError('Adding an LDAP object for this computer failed: %s' % (stderr.strip() or stdout.strip(),))
    prefix, _, dn = stdout.strip().partition(': ')
    if prefix != 'Object created':
        raise LookupError('Unexpected udm output: %r' % (stdout,))
    return dn


def modify_machine_in_ldap(
    session: DcSession,
    admin_dn: str,
    udm_type: str,
    dn: str,
    password: Optional[str] = None,
) -> None:
    from univention_domain_join.utils.distributions import get_distribution, get_release
    command = [
        '/usr/sbin/udm', udm_type, 'modify',
        '--binddn', admin_dn,
        '--bindpwdfile', PW(session.admin_username),
        '--dn', dn,
        '--set', 'operatingSystem=%s' % (get_distribution(),),
        '--set', 'operatingSystemVersion=%s' % (get_release(),),
    ]
    if password is not None:
        command.extend(['--set', 'password=%s' % (password,)])
    session.run(command, 'Updating the computer object')


def ensure_machine_object(
    session: DcSession,
    admin_dn: str,
    ldap_base: str,
    password: Optional[str],
    cached: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Return ``{'udm_type', 'dn'}``, creating/updating the object as needed.

    Without credentials this serves the cached result from the state file and
    raises :class:`RequiresDcException` if nothing is cached.
    """
    if not session.has_credentials:
        if cached and cached.get('dn'):
            return cached
        raise RequiresDcException(
            'Creating or updating the computer object in LDAP requires domain administrator credentials.'
        )

    existing = None
    try:
        udm_type, dn = get_machines_udm(session, admin_dn)
        existing = {'udm_type': udm_type, 'dn': dn}
    except LookupError:
        existing = None

    if existing is None:
        dn = add_machine_to_ldap(session, admin_dn, ldap_base, password or '')
        return {'udm_type': 'computers/linux', 'dn': dn}

    # Only touch the object when the secret was rotated or the OS changed.
    modify_machine_in_ldap(session, admin_dn, existing['udm_type'], existing['dn'], password)
    return existing
