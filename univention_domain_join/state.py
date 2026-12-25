#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Observed state of the local machine and cached UCS domain information.

State is everything the engine learned while joining the machine: the UCR
snapshot fetched from the domain controller, resolved distinguished names,
whether the DC is a Samba DC, a fingerprint of ``/etc/machine.secret`` and the
list of files this tool manages (so disabled features can be reverted).

Keeping this separate from :mod:`univention_domain_join.config` lets local-only
re-runs converge the machine without contacting the DC again.
"""

import hashlib
import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

STATE_SCHEMA_VERSION = 1

DEFAULT_STATE_DIR = '/var/lib/univention-domain-join-expanded'
DEFAULT_STATE_PATH = os.path.join(DEFAULT_STATE_DIR, 'state.json')
MACHINE_SECRET_PATH = '/etc/machine.secret'


class StateError(Exception):
    """Raised when the state file is unreadable or inconsistent."""


@dataclass
class MachineState:
    state_schema_version: int = STATE_SCHEMA_VERSION
    generator_version: str = ''
    config_schema_version: int = 0

    # Cached values fetched from the DC during an interactive run.
    ucr_variables: Dict[str, str] = field(default_factory=dict)
    admin_dn: str = ''
    machine_dn: str = ''
    is_samba_dc: bool = False

    # Fingerprint (sha256 hex) of /etc/machine.secret at the time of joining,
    # so we can detect that the secret changed and the DC object is stale.
    machine_secret_fingerprint: str = ''

    # Files and markers this tool wrote, keyed by logical feature name. Each
    # entry is ``{"kind": "block"|"file", "path": ..., "key": ...}``. Used to
    # revert features that are disabled in a later configuration.
    managed_files: Dict[str, List[Dict[str, str]]] = field(default_factory=dict)

    # Backup directory created before the last apply, used to restore owned
    # files (sssd.conf, krb5.conf ...) when a feature is disabled.
    backup_dir: str = ''

    joined: bool = False
    applied_config: Dict[str, Any] = field(default_factory=dict)
    last_apply: str = ''
    last_result: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'MachineState':
        state = cls()
        for key, value in (data or {}).items():
            if hasattr(state, key):
                setattr(state, key, value)
        return state

    def record_apply(self, config: Dict[str, Any], result: str) -> None:
        self.applied_config = dict(config)
        self.last_apply = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        self.last_result = result


def load(path: Optional[str] = None) -> MachineState:
    path = path or DEFAULT_STATE_PATH
    if not os.path.isfile(path):
        return MachineState()
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise StateError('cannot read state %s: %s' % (path, exc))
    state = MachineState.from_dict(data)
    if int(state.state_schema_version) > STATE_SCHEMA_VERSION:
        raise StateError(
            'state %s uses schema version %s, newer than supported %s'
            % (path, state.state_schema_version, STATE_SCHEMA_VERSION)
        )
    state.state_schema_version = STATE_SCHEMA_VERSION
    return state


def save(state: MachineState, path: Optional[str] = None) -> None:
    path = path or DEFAULT_STATE_PATH
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, mode=0o700, exist_ok=True)
    state.state_schema_version = STATE_SCHEMA_VERSION
    content = json.dumps(state.to_dict(), indent=2, sort_keys=True) + '\n'
    descriptor, temporary_path = tempfile.mkstemp(prefix='.state-', dir=directory)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise


def machine_secret_fingerprint(secret_path: str = MACHINE_SECRET_PATH) -> str:
    """Return the sha256 of the machine secret, or '' when it does not exist."""
    try:
        with open(secret_path, 'rb') as handle:
            secret = handle.read().strip()
    except OSError:
        return ''
    if not secret:
        return ''
    return hashlib.sha256(secret).hexdigest()


def read_machine_secret(secret_path: str = MACHINE_SECRET_PATH) -> Optional[str]:
    try:
        with open(secret_path, encoding='utf-8') as handle:
            secret = handle.read().strip()
    except OSError:
        return None
    return secret or None


# UCR values a local-only (no-credentials) run needs to converge the machine
# without contacting the DC. ``ldap_master`` is only required for a non-Samba
# DC: on a Samba DC the master is the DC itself and ``ldap_master`` is empty
# (the join steps use ``ldap_server_name`` in that case).
REQUIRED_UCR = ('domainname', 'ldap_base', 'ldap_server_name', 'kerberos_realm')
REQUIRED_UCR_NON_SAMBA = REQUIRED_UCR + ('ldap_master',)


def _required_ucr(state: 'MachineState') -> tuple:
    return REQUIRED_UCR if state.is_samba_dc else REQUIRED_UCR_NON_SAMBA


def has_cached_dc_data(state: 'MachineState') -> bool:
    return all(state.ucr_variables.get(name) for name in _required_ucr(state))


def staleness_reasons(state: 'MachineState', config: Any) -> List[str]:
    """Return why the cached DC data cannot be trusted for *config*.

    An empty list means a local-only run may use the cache. A non-empty list
    means the run must refresh from the DC (interactive credentials or
    ``--refresh-ucr``). The checks are deliberately network-free and only flag
    changes that make the cache unambiguous-wrong: missing data, a rotated
    machine secret, or a different domain.
    """
    reasons: List[str] = []
    missing = [name for name in _required_ucr(state) if not state.ucr_variables.get(name)]
    if missing:
        reasons.append(
            'no cached UCS data (%s); an interactive run is required' % (', '.join(missing),)
        )
        return reasons

    actual = machine_secret_fingerprint()
    recorded = state.machine_secret_fingerprint
    if actual and recorded and actual != recorded:
        reasons.append('the machine secret changed since the last join')
    elif actual and not recorded:
        reasons.append('the machine secret is not recorded in the cached state')

    cached_domain = state.ucr_variables.get('domainname', '')
    configured_domain = getattr(config, 'domain', '') or ''
    if configured_domain and cached_domain and configured_domain.lower() != cached_domain.lower():
        reasons.append(
            "the configured domain '%s' differs from the cached domain '%s'"
            % (configured_domain, cached_domain)
        )
    return reasons
