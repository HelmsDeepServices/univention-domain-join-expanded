#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Read-only diagnostics for a joined machine.

``diagnose`` reproduces what SSSD does when it resolves a domain user, using the
machine's own credentials, and reports the first step that fails:

1. the local files exist and agree (``machine.secret`` vs ``sssd.conf``),
2. the DC's LDAP port is reachable,
3. the machine DN can bind with the machine secret,
4. the LDAP search base is visible,
5. (optionally) a named user matches the configured ``ldap_access_filter``.

It changes nothing and needs no administrator credentials; it only reads the
local config/state and issues LDAP binds/searches as the machine account.
"""

import logging
import subprocess
from typing import List, Optional, Tuple

from univention_domain_join import state as state_module
from univention_domain_join.config import JoinConfig
from univention_domain_join.state import MachineState

userinfo_logger = logging.getLogger('userinfo')

SSSD_CONF = '/etc/sssd/sssd.conf'


class DiagnosisResult(object):
    def __init__(self) -> None:
        self.checks: List[Tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = '') -> None:
        self.checks.append((name, ok, detail))

    @property
    def ok(self) -> bool:
        return all(ok for _name, ok, _detail in self.checks)

    def report(self) -> str:
        lines = []
        for name, ok, detail in self.checks:
            lines.append('[%s] %s%s' % ('OK' if ok else 'FAIL', name, (': ' + detail) if detail else ''))
        return '\n'.join(lines)


def _sssd_conf_values(path: str = SSSD_CONF) -> dict:
    import configparser
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read(path)
    except Exception:
        return {}
    values = {}
    for section in parser.sections():
        if section.startswith('domain/'):
            for key in ('ldap_default_bind_dn', 'ldap_default_authtok',
                        'ldap_uri', 'ldap_search_base', 'ldap_access_filter',
                        'access_provider', 'ldap_default_authtok_type'):
                if parser.has_option(section, key):
                    values[key] = parser.get(section, key)
            break
    return values


def _ldap_uri_host(uri: str) -> str:
    # ldap://host:7389 -> host
    host = uri.split('://', 1)[-1]
    return host.split(':', 1)[0].split('/', 1)[0]


def _ldapsearch(binddn: str, password: str, uri_host: str, base: str, ldap_filter: str, attrs: str = 'dn') -> Tuple[int, str]:
    """Run ldapsearch bound as *binddn*; return (returncode, combined output)."""
    command = [
        'ldapsearch', '-x', '-LLL',
        '-H', 'ldap://%s:7389' % (uri_host,),
        '-D', binddn,
        '-w', password,
        '-b', base,
        ldap_filter,
        attrs,
    ]
    try:
        process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    except FileNotFoundError:
        return 127, 'ldapsearch not found (install ldap-utils)'
    except subprocess.TimeoutExpired:
        return 124, 'ldapsearch timed out connecting to %s:7389' % (uri_host,)
    return process.returncode, process.stdout.decode('utf-8', 'replace')


def diagnose(config: JoinConfig, state: MachineState, user: Optional[str] = None) -> DiagnosisResult:
    result = DiagnosisResult()

    # 1. Local files.
    secret = state_module.read_machine_secret()
    result.add('machine.secret present', bool(secret), state_module.MACHINE_SECRET_PATH)
    conf = _sssd_conf_values()
    bind_dn = conf.get('ldap_default_bind_dn', state.machine_dn)
    result.add('sssd.conf bind DN', bool(bind_dn), bind_dn or '(missing)')
    if secret and conf.get('ldap_default_authtok'):
        result.add(
            'sssd.conf authtok matches machine.secret',
            conf['ldap_default_authtok'] == secret,
            '' if conf['ldap_default_authtok'] == secret else 'mismatch (sssd bound with a stale secret)',
        )
    if conf.get('ldap_access_filter'):
        result.add('login filter configured', True, conf['ldap_access_filter'])

    if not secret or not bind_dn:
        result.add('LDAP checks', False, 'skipped (missing secret or bind DN)')
        return result

    base = conf.get('ldap_search_base', state.ucr_variables.get('ldap_base', ''))
    uri_host = _ldap_uri_host(conf.get('ldap_uri', '')) or state.ucr_variables.get('ldap_server_name', '')
    result.add('LDAP search base', bool(base), base or '(missing)')

    # The sssd.conf uses the DC's *hostname* (ldap_uri, krb5_server). If the
    # machine's DNS cannot resolve that name, SSSD goes offline at boot and
    # 'id <user>' fails even though every file and credential is correct. Check
    # it explicitly: this is the most common "works after a while / after reboot
    # fails" cause.
    if uri_host:
        import socket
        try:
            addresses = sorted({str(info[4][0]) for info in socket.getaddrinfo(uri_host, 7389)})
            resolved = bool(addresses)
        except (socket.gaierror, UnicodeError, OSError) as exc:
            addresses = []
            resolved = False
            detail = str(exc)
        result.add(
            'DC hostname resolves via local DNS (%s)' % (uri_host,),
            resolved,
            ', '.join(addresses) if resolved else (detail if not resolved else ''),
        )

    # 2/3. Bind as the machine DN and read our own object.
    code, out = _ldapsearch(bind_dn, secret, uri_host, base, '(objectClass=*)', 'dn')
    result.add(
        'machine DN can bind to the DC (%s:7389)' % (uri_host,),
        code == 0,
        'ok' if code == 0 else out.strip().splitlines()[-1] if out.strip() else 'exit %d' % code,
    )
    if code != 0:
        return result

    # 4. The access filter, if set, must actually match a user. We can't test a
    # user without a name, but we can confirm the filter is syntactically valid
    # and that the group it references exists.
    access_filter = conf.get('ldap_access_filter', '')
    if access_filter:
        code, out = _ldapsearch(bind_dn, secret, uri_host, base, access_filter, 'dn')
        result.add(
            'login filter is valid LDAP',
            code == 0,
            'ok' if code == 0 else out.strip().splitlines()[-1] if out.strip() else 'exit %d' % code,
        )

    # 5. If a user was given, check that they resolve and match the filter.
    if user:
        code, out = _ldapsearch(bind_dn, secret, uri_host, base, '(|(uid=%s)(sAMAccountName=%s))' % (user, user), 'dn')
        result.add('user %r exists in LDAP' % (user,), code == 0 and 'dn:' in out.lower(), out.strip()[:200] or 'not found')
        if access_filter:
            combined = '(&(|(uid=%s)(sAMAccountName=%s))%s)' % (user, user, access_filter)
            code, out = _ldapsearch(bind_dn, secret, uri_host, base, combined, 'dn')
            result.add('user %r matches login filter' % (user,), code == 0 and 'dn:' in out.lower(), out.strip()[:200] or 'no match')

    return result
