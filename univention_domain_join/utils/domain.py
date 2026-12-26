#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import socket
import subprocess
from ipaddress import ip_address
from typing import Iterable, List, Set

from univention_domain_join.utils import dns_srv


def get_master_ip_through_dns(domain: str) -> str:
    return dns_srv.master_ip(domain)


def get_ucs_domainname() -> str:
    domainname = get_ucs_domainname_via_local_configuration()
    if not domainname:
        domainname = get_ucs_domainname_via_reverse_dns()
    if not domainname:
        domainname = get_ucs_domainname_of_dns_server()
    return domainname


def get_ucs_domainname_via_local_configuration() -> str:
    try:
        domainname = socket.getfqdn().split('.', 1)[1]
    except Exception:
        return ""
    return domainname


def get_ucs_domainname_via_reverse_dns() -> str:
    return ips2name(get_all_ip_addresses())


def get_ucs_domainname_of_dns_server() -> str:
    return ips2name(get_nameservers())


def get_nameservers() -> Set[str]:
    """Return configured nameservers.

    ``resolvectl`` is used when available; otherwise the nameservers are read
    from ``/etc/resolv.conf`` so that headless systems and containers without
    systemd-resolved still work.
    """
    nameservers = _get_nameservers_via_resolvectl()
    if nameservers:
        return nameservers
    return _get_nameservers_via_resolv_conf()


def _get_nameservers_via_resolvectl() -> Set[str]:
    try:
        output = subprocess.check_output(['resolvectl'], stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return set()

    nameservers = set()
    last_line_was_dns_servers_line = False
    for line in output.decode('utf-8', 'replace').splitlines():
        if last_line_was_dns_servers_line and is_only_ip(line):
            nameservers.add(line.strip())

        if 'DNS Servers:' in line:
            last_line_was_dns_servers_line = True
            nameservers.add(line.split('DNS Servers:')[1].strip())
        else:
            last_line_was_dns_servers_line = False
    return nameservers


def _get_nameservers_via_resolv_conf(path: str = '/etc/resolv.conf') -> Set[str]:
    nameservers = set()
    try:
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                stripped = line.strip()
                if stripped.startswith('nameserver'):
                    parts = stripped.split()
                    if len(parts) >= 2 and is_only_ip(parts[1]):
                        nameservers.add(parts[1])
    except OSError:
        return set()
    return nameservers


def is_only_ip(line: str) -> bool:
    try:
        ip_address(line.strip())
        return True
    except ValueError:
        return False


def get_all_ip_addresses() -> List[str]:
    """Return this host's non-loopback IP addresses.

    Uses the standard library only: the addresses the hostname resolves to, plus
    anything gleaned from ``ip addr`` when available. ``netifaces`` is no longer
    required.
    """
    addresses: List[str] = []

    def _add(value: str) -> None:
        value = value.split('/', 1)[0]
        if value and not value.startswith('127.') and value != '::1' and '%' not in value:
            if value not in addresses:
                addresses.append(value)

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            _add(str(info[4][0]))
    except (socket.gaierror, UnicodeError, OSError):
        pass

    if not addresses:
        for address in _ip_addr_addresses():
            _add(address)
    return addresses


def _ip_addr_addresses() -> List[str]:
    try:
        output = subprocess.check_output(['ip', '-o', 'addr'], stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return []
    addresses = []
    for line in output.decode('utf-8', 'replace').splitlines():
        # Format: "2: eth0    inet 10.0.0.5/24 brd ..." / "... inet6 fe80::1/64 ..."
        parts = line.split()
        for index, token in enumerate(parts):
            if token in ('inet', 'inet6') and index + 1 < len(parts):
                addresses.append(parts[index + 1])
    return addresses


def ips2name(addrs: Iterable[str]) -> str:
    for addr in addrs:
        fqdn = socket.getfqdn(addr)
        domainname = get_ucs_domainname_from_fqdn(fqdn)
        if domainname:
            return domainname
    return ""


def get_ucs_domainname_from_fqdn(fqdn: str) -> str:
    try:
        domainname = fqdn.split('.', 1)[1]
    except IndexError:
        return ""
    # Ensure this is a UCS domain by checking for the DC master SRV record.
    if dns_srv.domain_has_ucs_srv(domainname):
        return domainname
    return ""
