# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the dependency-free SRV resolver."""

import struct

from univention_domain_join.utils import dns_srv


def _encode_name(name):
    out = bytearray()
    for label in name.rstrip('.').split('.'):
        if label:
            out.append(len(label))
            out.extend(label.encode('ascii'))
    out.append(0)
    return bytes(out)


def _build_srv_response(query_id, name, records):
    """Build a minimal DNS response with SRV answers for testing."""
    qname = _encode_name(name)
    header = struct.pack('!HHHHHH', query_id, 0x8180, 1, len(records), 0, 0)
    question = qname + struct.pack('!HH', dns_srv.SRV, 1)
    body = b''
    for priority, weight, port, target in records:
        rdata = struct.pack('!HHH', priority, weight, port) + _encode_name(target)
        body += qname + struct.pack('!HHIH', dns_srv.SRV, 1, 60, len(rdata)) + rdata
    return header + question + body


def test_encode_name():
    assert dns_srv._encode_name('a.bc.com') == b'\x01a\x02bc\x03com\x00'


def test_decode_name_roundtrip():
    encoded = _encode_name('_domaincontroller_master._tcp.example.com')
    name, offset = dns_srv._decode_name(encoded, 0)
    assert name == '_domaincontroller_master._tcp.example.com'
    assert offset == len(encoded)


def test_parse_srv_response():
    data = _build_srv_response(0x1234, '_domaincontroller_master._tcp.example.com',
                               [(0, 0, 0, 'ucs.example.com')])
    records = dns_srv._parse_srv_response(data, 0x1234)
    assert records == [(0, 0, 0, 'ucs.example.com')]


def test_parse_srv_prioritises_lowest_priority(monkeypatch):
    data = _build_srv_response(1, '_domaincontroller_master._tcp.example.com',
                               [(20, 0, 0, 'backup.example.com'), (10, 0, 0, 'master.example.com')])
    # master_ip sorts by priority; patch gethostbyname to observe the chosen target
    monkeypatch.setattr(dns_srv.socket, 'gethostbyname', lambda h: '10.0.0.' + ('1' if 'master' in h else '2'))
    monkeypatch.setattr(dns_srv, 'query_srv', lambda name, timeout=4.0: dns_srv._parse_srv_response(data, 1))
    assert dns_srv.master_ip('example.com') == '10.0.0.1'


def test_master_ip_empty_when_no_records(monkeypatch):
    monkeypatch.setattr(dns_srv, 'query_srv', lambda name, timeout=4.0: [])
    assert dns_srv.master_ip('example.com') == ''


def test_domain_has_ucs_srv(monkeypatch):
    monkeypatch.setattr(dns_srv, 'query_srv', lambda name, timeout=4.0: [(0, 0, 0, 'dc.example.com')])
    assert dns_srv.domain_has_ucs_srv('example.com') is True
    monkeypatch.setattr(dns_srv, 'query_srv', lambda name, timeout=4.0: [])
    assert dns_srv.domain_has_ucs_srv('example.com') is False
