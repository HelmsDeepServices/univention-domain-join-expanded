#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Minimal, dependency-free DNS SRV lookup.

The tool only needs one kind of DNS query: the SRV record that advertises the UCS
domain controller (``_domaincontroller_master._tcp.<domain>``). Rather than pull in
dnspython (which is not in the base repositories on RHEL-family systems), this
issues the query directly over UDP with the standard library. It is intentionally
small: it handles the SRV record type and the normal (non-truncated) response
path, which is all a domain-join tool requires.
"""

import random
import socket
import struct
from typing import List, Optional, Tuple

SRV = 33
_TYPE_A = 1
_CLASS_IN = 1


class DnsError(Exception):
    pass


def _encode_name(name: str) -> bytes:
    out = bytearray()
    for label in name.rstrip('.').split('.'):
        if not label:
            continue
        encoded = label.encode('idna')
        if len(encoded) > 63:
            raise DnsError('DNS label too long: %r' % (label,))
        out.append(len(encoded))
        out.extend(encoded)
    out.append(0)
    return bytes(out)


def _decode_name(data: bytes, offset: int, depth: int = 0) -> Tuple[str, int]:
    if depth > 20:
        raise DnsError('DNS name compression loop')
    labels = []
    while True:
        if offset >= len(data):
            raise DnsError('truncated DNS name')
        length = data[offset]
        if length == 0:
            offset += 1
            break
        if length & 0xC0 == 0xC0:  # pointer
            pointer = ((length & 0x3F) << 8) | data[offset + 1]
            name, _ = _decode_name(data, pointer, depth + 1)
            labels.append(name)
            offset += 2
            return '.'.join(filter(None, labels)), offset
        offset += 1
        labels.append(data[offset:offset + length].decode('ascii', 'replace'))
        offset += length
    return '.'.join(labels), offset


def _nameservers() -> List[str]:
    servers: List[str] = []
    try:
        with open('/etc/resolv.conf', encoding='utf-8') as handle:
            for line in handle:
                parts = line.split()
                if len(parts) >= 2 and parts[0] == 'nameserver':
                    servers.append(parts[1])
    except OSError:
        pass
    return servers or ['127.0.0.53', '127.0.0.1']


def query_srv(name: str, timeout: float = 4.0) -> List[Tuple[int, int, int, str]]:
    """Return SRV records for *name* as (priority, weight, port, target) tuples.

    Raises :class:`DnsError` on network/parse failure. Returns an empty list when
    the name exists but has no SRV records.
    """
    query_id = random.randint(0, 0xFFFF)
    header = struct.pack('!HHHHHH', query_id, 0x0100, 1, 0, 0, 0)
    packet = header + _encode_name(name) + struct.pack('!HH', SRV, _CLASS_IN)

    last_error: Optional[Exception] = None
    for server in _nameservers():
        family = socket.AF_INET6 if ':' in server else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                sock.settimeout(timeout)
                sock.sendto(packet, (server, 53))
                data, _ = sock.recvfrom(4096)
        except (socket.timeout, OSError) as exc:
            last_error = exc
            continue
        return _parse_srv_response(data, query_id)
    raise DnsError('no DNS server answered (%s)' % (last_error,))


def _parse_srv_response(data: bytes, query_id: int) -> List[Tuple[int, int, int, str]]:
    if len(data) < 12:
        raise DnsError('short DNS response')
    resp_id, flags, qdcount, ancount, _nscount, _arcount = struct.unpack('!HHHHHH', data[:12])
    if resp_id != query_id:
        raise DnsError('DNS response id mismatch')
    rcode = flags & 0x000F
    if rcode == 3:  # NXDOMAIN
        return []
    if rcode != 0:
        raise DnsError('DNS rcode %d' % (rcode,))

    offset = 12
    for _ in range(qdcount):
        _name, offset = _decode_name(data, offset)
        offset += 4  # QTYPE + QCLASS

    records: List[Tuple[int, int, int, str]] = []
    for _ in range(ancount):
        _name, offset = _decode_name(data, offset)
        if offset + 10 > len(data):
            break
        rtype, _rclass, _ttl, rdlength = struct.unpack('!HHIH', data[offset:offset + 10])
        offset += 10
        rdata_end = offset + rdlength
        if rtype == SRV and rdlength >= 7:
            priority, weight, port = struct.unpack('!HHH', data[offset:offset + 6])
            target, _ = _decode_name(data, offset + 6)
            records.append((priority, weight, port, target))
        offset = rdata_end
    return records


def master_ip(domain: str, timeout: float = 4.0) -> str:
    """Resolve the UCS DC master's IP from the SRV record for *domain*."""
    try:
        records = query_srv('_domaincontroller_master._tcp.%s' % (domain,), timeout=timeout)
    except DnsError:
        return ''
    if not records:
        return ''
    # Lowest priority (then highest weight) is the preferred target.
    records.sort(key=lambda record: (record[0], -record[1]))
    target = records[0][3].rstrip('.')
    try:
        return socket.gethostbyname(target)
    except OSError:
        return ''


def domain_has_ucs_srv(domain: str, timeout: float = 4.0) -> bool:
    """Whether the domain advertises a UCS DC master SRV record."""
    try:
        return bool(query_srv('_domaincontroller_master._tcp.%s' % (domain,), timeout=timeout))
    except DnsError:
        return False
