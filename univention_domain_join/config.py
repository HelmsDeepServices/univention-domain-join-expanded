#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Persistent, versioned configuration describing the desired join state.

The configuration only stores *intent* (what the administrator wants this
machine to look like). Values that are discovered from the UCS domain
controller (UCR variables, DNs, whether the DC is a Samba DC) are cached in
:mod:`univention_domain_join.state` instead, so that they are never mistaken
for user intent and can be refreshed independently.
"""

import configparser
import io
import os
import tempfile
from dataclasses import asdict, dataclass, fields
from typing import Any, Dict, List, Optional, Tuple

SCHEMA_VERSION = 1

DEFAULT_CONFIG_PATH = '/etc/univention/domain-join-expanded.conf'
DEFAULT_LOG_PATH = '/var/log/univention/domain-join-cli.log'

SECTION_META = 'meta'
SECTION_DOMAIN = 'domain'
SECTION_FEATURES = 'features'
SECTION_LOGGING = 'logging'


class ConfigError(Exception):
    """Raised when a configuration file is invalid or cannot be handled."""


def _get_version() -> str:
    try:
        from importlib.metadata import version
        return version('univention-domain-join-expanded')
    except Exception:
        return '0.0.0'


@dataclass
class JoinConfig:
    """Desired state for a domain join.

    ``configure_login_manager`` replaces the old ``--skip-login-manager`` flag
    (which is its inverse). All other feature flags map one-to-one to the
    historical command line options.
    """

    schema_version: int = SCHEMA_VERSION
    domain: str = ''
    dc_ip: str = ''
    admin_username: str = 'Administrator'
    configure_login_manager: bool = True
    config_ssh: bool = False
    config_sudo: bool = False
    install_sudo_wrapper: bool = False
    login_filter: str = ''
    configure_ntp: bool = True
    ntp_required: bool = False
    force_ucs_dns: bool = False
    logfile: str = DEFAULT_LOG_PATH

    def validate(self) -> None:
        """Raise :class:`ConfigError` if the configuration is not usable."""
        errors = _validate(self)
        if errors:
            raise ConfigError('; '.join(errors))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'JoinConfig':
        known = {field.name for field in fields(cls)}
        filtered = {key: value for key, value in data.items() if key in known}
        config = cls(**filtered)
        config.schema_version = int(config.schema_version)
        return config


def _validate(config: JoinConfig) -> List[str]:
    errors: List[str] = []
    if not config.domain and not config.dc_ip:
        errors.append('either a domain or a DC address must be configured')
    if config.domain and not _looks_like_domain(config.domain):
        errors.append('domain %r is not a valid DNS domain name' % (config.domain,))
    if not config.admin_username or config.admin_username.strip() == '':
        config.admin_username = 'Administrator'
    if config.login_filter:
        if not _balanced_parens(config.login_filter):
            errors.append('login_filter has unbalanced parentheses')
    if not config.logfile.startswith('/'):
        errors.append('logfile must be an absolute path')
    return errors


def _looks_like_domain(domain: str) -> bool:
    labels = domain.rstrip('.').split('.')
    if len(labels) < 2:
        return False
    for label in labels:
        if not label or len(label) > 63:
            return False
        if label.startswith('-') or label.endswith('-'):
            return False
        if not all(char.isalnum() or char == '-' for char in label):
            return False
    return True


def _balanced_parens(value: str) -> bool:
    depth = 0
    escaped = False
    for char in value:
        if escaped:
            escaped = False
            continue
        if char == '\\':
            escaped = True
        elif char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def load(path: Optional[str] = None) -> JoinConfig:
    path = path or DEFAULT_CONFIG_PATH
    """Load and validate the configuration file at *path*."""
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    try:
        with open(path, encoding='utf-8') as handle:
            text = handle.read()
    except OSError as exc:
        raise ConfigError('cannot read %s: %s' % (path, exc))
    return from_ini(text, source=path)


def from_ini(text: str, source: str = '<config>') -> JoinConfig:
    """Parse, migrate and validate configuration INI *text*."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read_file(io.StringIO(text))
    except configparser.Error as exc:
        raise ConfigError('cannot parse %s: %s' % (source, exc))

    raw = _parser_to_dict(parser)
    schema_version = int(raw.get('schema_version', SCHEMA_VERSION))
    if schema_version > SCHEMA_VERSION:
        raise ConfigError(
            '%s uses schema version %d, but this version only understands %d'
            % (source, schema_version, SCHEMA_VERSION)
        )
    config = JoinConfig.from_dict(raw)
    config = migrate(config)
    config.validate()
    return config


def load_or_default(path: Optional[str] = None) -> JoinConfig:
    path = path or DEFAULT_CONFIG_PATH
    if os.path.isfile(path):
        return load(path)
    return JoinConfig()


def migrate(config: JoinConfig) -> JoinConfig:
    """Upgrade an older config in memory to :data:`SCHEMA_VERSION`."""
    if config.schema_version < SCHEMA_VERSION:
        config.schema_version = SCHEMA_VERSION
    return config


def save(config: JoinConfig, path: Optional[str] = None) -> None:
    path = path or DEFAULT_CONFIG_PATH
    """Validate and atomically write *config* to *path* with mode 0600."""
    config.schema_version = SCHEMA_VERSION
    config.validate()
    parser = _dict_to_parser(config)
    directory = os.path.dirname(path) or '.'
    os.makedirs(directory, mode=0o750, exist_ok=True)
    content = _render(parser)
    _atomic_write(path, content, 0o600)


def _atomic_write(path: str, content: str, mode: int) -> None:
    directory = os.path.dirname(path) or '.'
    descriptor, temporary_path = tempfile.mkstemp(prefix='.domain-join-', dir=directory)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.chmod(temporary_path, mode)
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise


def _render(parser: configparser.ConfigParser) -> str:
    from io import StringIO
    buffer = StringIO()
    parser.write(buffer)
    return buffer.getvalue()


def render(config: JoinConfig) -> str:
    """Return the INI text for *config* without writing it to disk."""
    return _render(_dict_to_parser(config))


def _dict_to_parser(config: JoinConfig) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    parser[SECTION_META] = {
        'schema_version': str(config.schema_version),
        'generator_version': _get_version(),
    }
    parser[SECTION_DOMAIN] = {
        'domain': config.domain,
        'dc': config.dc_ip,
    }
    parser[SECTION_FEATURES] = {
        'configure_login_manager': _bool(config.configure_login_manager),
        'config_ssh': _bool(config.config_ssh),
        'config_sudo': _bool(config.config_sudo),
        'install_sudo_wrapper': _bool(config.install_sudo_wrapper),
        'login_filter': config.login_filter,
        'configure_ntp': _bool(config.configure_ntp),
        'ntp_required': _bool(config.ntp_required),
        'force_ucs_dns': _bool(config.force_ucs_dns),
    }
    parser[SECTION_LOGGING] = {
        'logfile': config.logfile,
    }
    return parser


def _parser_to_dict(parser: configparser.ConfigParser) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    if parser.has_section(SECTION_META):
        data['schema_version'] = _to_int(parser.get(SECTION_META, 'schema_version', fallback=str(SCHEMA_VERSION)))
    if parser.has_section(SECTION_DOMAIN):
        data['domain'] = parser.get(SECTION_DOMAIN, 'domain', fallback='')
        data['dc_ip'] = parser.get(SECTION_DOMAIN, 'dc', fallback='')
        # admin_username is intentionally not persisted; honour it only if an
        # older file still carries it, otherwise the dataclass default applies.
        if parser.has_option(SECTION_DOMAIN, 'admin_username'):
            data['admin_username'] = parser.get(SECTION_DOMAIN, 'admin_username', fallback='Administrator') or 'Administrator'
    if parser.has_section(SECTION_FEATURES):
        section = parser[SECTION_FEATURES]
        # ``skip_login_manager`` and ``no_ntp_update`` are the historical,
        # inverted spellings of ``configure_login_manager`` and
        # ``configure_ntp``. They are still accepted for hand-written files.
        if 'configure_login_manager' in section:
            data['configure_login_manager'] = _to_bool(section['configure_login_manager'])
        else:
            data['configure_login_manager'] = not _to_bool(section.get('skip_login_manager', 'false'))
        data['config_ssh'] = _to_bool(section.get('config_ssh', 'false'))
        data['config_sudo'] = _to_bool(section.get('config_sudo', 'false'))
        data['install_sudo_wrapper'] = _to_bool(section.get('install_sudo_wrapper', 'false'))
        data['login_filter'] = section.get('login_filter', '')
        if 'configure_ntp' in section:
            data['configure_ntp'] = _to_bool(section['configure_ntp'])
        else:
            data['configure_ntp'] = not _to_bool(section.get('no_ntp_update', 'false'))
        data['ntp_required'] = _to_bool(section.get('ntp_required', 'false'))
        data['force_ucs_dns'] = _to_bool(section.get('force_ucs_dns', 'false'))
    if parser.has_section(SECTION_LOGGING):
        data['logfile'] = parser.get(SECTION_LOGGING, 'logfile', fallback=DEFAULT_LOG_PATH)
    return data


def _bool(value: bool) -> str:
    return 'true' if value else 'false'


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _to_int(value: Any) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ConfigError('invalid integer %r' % (value,))


def apply_overrides(
    config: JoinConfig,
    overrides: Dict[str, Optional[Any]],
    validate: bool = True,
) -> Tuple[JoinConfig, Dict[str, Any]]:
    """Return a copy of *config* with explicit (non-``None``) values applied.

    The second return value is the set of keys that were overridden, so callers
    can log which values came from the command line instead of the file.
    Pass ``validate=False`` when the values will be filled in later (e.g. by
    ``--adopt``, which reconstructs the domain from ``sssd.conf``).
    """
    data = config.to_dict()
    overridden: Dict[str, Any] = {}
    for key, value in overrides.items():
        if value is None:
            continue
        if key not in data:
            continue
        data[key] = value
        overridden[key] = value
    result = JoinConfig.from_dict(data)
    if validate:
        result.validate()
    return result, overridden
