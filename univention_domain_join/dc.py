#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Single owner of everything that talks to the UCS domain controller.

All DC access (SSH, UDM, ``ldapsearch``, ``ucr shell``) is funneled through
:class:`DcSession`, so credentials, logging and retries have exactly one home.
The session can operate in two modes:

* **authenticated**: an administrator username and password were supplied for
  this run. Needed to create/update the computer object and to refresh UCR.
* **cached**: no credentials are available. The session serves the UCR snapshot
  and DNs cached in the state file and refuses every operation that would need
  the DC, raising :class:`RequiresDcException`.
"""

import logging
import subprocess
from typing import Dict, List, Optional, Union

from univention_domain_join.utils.general import ssh

log = logging.getLogger('debugging')
userinfo_logger = logging.getLogger('userinfo')

PW_TEMPLATE = "/dev/shm/{}domain-join".format


class DcError(Exception):
    """A domain controller operation failed."""


class RequiresDcException(DcError):
    """The operation needs live DC access, but no credentials were supplied."""


def password_path(username: str) -> str:
    return PW_TEMPLATE(username)


class DcSession:
    def __init__(
        self,
        dc_host: str,
        admin_username: str = '',
        admin_password: Optional[str] = None,
        ucr_variables: Optional[Dict[str, str]] = None,
    ) -> None:
        self.dc_host = dc_host
        self.admin_username = admin_username
        self.admin_password = admin_password
        self.ucr_variables: Dict[str, str] = dict(ucr_variables or {})
        self._authenticated = False

    @property
    def has_credentials(self) -> bool:
        return bool(self.admin_username) and self.admin_password is not None

    def require_credentials(self, operation: str) -> None:
        if not self.has_credentials:
            raise RequiresDcException(
                '%s requires domain administrator credentials; re-run interactively.' % (operation,)
            )

    # -- low level ---------------------------------------------------------

    def run(
        self,
        command: Union[str, List[str]],
        operation: str = 'DC command',
        stdin: Optional[bytes] = None,
        stdout: int = subprocess.PIPE,
        stderr: int = subprocess.PIPE,
        check: bool = True,
    ) -> subprocess.CompletedProcess:
        self.require_credentials(operation)
        process = ssh(
            self.admin_username or '',
            self.admin_password or '',
            self.dc_host,
            command,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
        )
        out, err = process.communicate(stdin)
        log.debug('%r returned %d: %s', command, process.returncode, err.decode('utf-8', 'replace') if err else '')
        if check and process.returncode != 0:
            raise DcError(
                '%s failed on %s: %s'
                % (operation, self.dc_host, err.decode('utf-8', 'replace').strip() if err else process.returncode)
            )
        return subprocess.CompletedProcess(process.args, process.returncode, out, err)

    def check_ssh(self) -> None:
        self.require_credentials('Connecting to the UCS DC via SSH')
        process = ssh(
            self.admin_username or '',
            self.admin_password or '',
            self.dc_host,
            'true',
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        _, stderr = process.communicate()
        log.debug("'true' returned %d: %s", process.returncode, stderr.decode('utf-8', 'replace'))
        if process.returncode != 0:
            raise DcError('It\'s not possible to connect to the UCS DC via ssh, with the given credentials.')

    # -- authentication ----------------------------------------------------

    def authenticate(self) -> None:
        """``kinit`` on the DC so that later UDM/ldap calls can use GSSAPI."""
        self.require_credentials('Authenticating against the UCS DC')
        path = password_path(self.admin_username)
        command = ['sh', '-e', '-u', '-c', 'cat >"$0"; chmod 600 "$0"; kinit --password-file="$0"', path]
        process = self.run(command, 'Kerberos authentication', stdin=(self.admin_password or '').encode(), check=False)
        if process.returncode != 0:
            stderr = process.stderr.decode('utf-8', 'replace') if process.stderr else ''
            raise DcError('Kerberos authentication as %s failed: %s' % (self.admin_username, stderr.strip()))
        self._authenticated = True

    def cleanup(self) -> None:
        if not self.has_credentials:
            return
        try:
            self.run(['rm', '-f', password_path(self.admin_username)], 'Cleanup', check=False)
        except DcError:
            pass

    def __enter__(self) -> 'DcSession':
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.cleanup()

    # -- UCR ---------------------------------------------------------------

    def fetch_ucr_variables(self) -> Dict[str, str]:
        process = self.run('/usr/sbin/ucr shell', 'Fetching UCR variables')
        variables: Dict[str, str] = {}
        for line in process.stdout.decode('utf-8', 'replace').splitlines():
            if '=' not in line:
                continue
            key, value = line.split('=', 1)
            variables[key] = value
        variables.pop('hostname', None)
        variables['dc_ip'] = self.dc_host
        self.ucr_variables = variables
        return variables

    def ucr(self, key: str) -> str:
        try:
            return self.ucr_variables[key]
        except KeyError:
            raise DcError('UCR variable %r is missing from the cached DC data; re-run with --refresh-ucr.' % (key,))

    # -- LDAP / UDM --------------------------------------------------------

    def admin_dn(self) -> str:
        process = self.run(['ldapwhoami', '-QY', 'GSSAPI'], 'Getting the DN of the administrator')
        prefix, _, dn = process.stdout.decode('utf-8', 'replace').strip().partition(':')
        if prefix != 'dn':
            raise DcError('Unexpected ldapwhoami output: %r' % (process.stdout,))
        return dn.strip()

    def is_samba_dc(self, admin_dn: str) -> bool:
        from univention_domain_join.utils.ldap import resolve_ip_addresses
        addresses = resolve_ip_addresses(self.dc_host)
        address_filter = ''.join('(aRecord=%s)' % (address,) for address in addresses)
        if len(addresses) > 1:
            address_filter = '(|%s)' % (address_filter,)
        process = self.run(
            ['ldapsearch', '-QLLL', '(&%s(univentionService=Samba 4))' % (address_filter,), '1.1'],
            'Checking for a Samba DC',
            check=False,
        )
        return bool(process.stdout.lstrip())

    def find_machine(self, admin_dn: str) -> Optional[Dict[str, str]]:
        """Return ``{'udm_type', 'dn'}`` for this hostname, or ``None``."""
        from univention_domain_join.utils.ldap import get_machines_udm
        try:
            udm_type, dn = get_machines_udm(self, admin_dn)
        except LookupError:
            return None
        return {'udm_type': udm_type, 'dn': dn}
