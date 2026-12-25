#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Distribution detection and family registry.

Instead of guessing a Python module name from ``/etc/os-release`` (and mapping
Debian to Ubuntu, or Linux Mint through a symlink), distributions are grouped
into *families* that share the same join steps. The registry below is the only
place that knows about concrete distributions.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Distribution:
    id: str
    name: str
    version: str
    family: str
    codename: str = ''
    package_manager: str = 'apt'

    @property
    def joiner_module(self) -> str:
        return 'univention_domain_join.distributions.%s' % (self.family,)

    @property
    def version_label(self) -> str:
        return self.version

    def __str__(self) -> str:
        return '%s %s' % (self.name, self.version)


# Distributions listed in the README. ``family`` selects the join steps.
KNOWN_DISTRIBUTIONS: Dict[str, Distribution] = {
    'ubuntu': Distribution('ubuntu', 'Ubuntu', '', 'ubuntu', package_manager='apt'),
    'debian': Distribution('debian', 'Debian', '', 'ubuntu', package_manager='apt'),
    'linuxmint': Distribution('linuxmint', 'Linux Mint', '', 'ubuntu', package_manager='apt'),
    'rocky': Distribution('rocky', 'Rocky Linux', '', 'rocky', package_manager='dnf'),
    'almalinux': Distribution('almalinux', 'AlmaLinux', '', 'rocky', package_manager='dnf'),
    'centos': Distribution('centos', 'CentOS', '', 'rocky', package_manager='dnf'),
    'rhel': Distribution('rhel', 'Red Hat Enterprise Linux', '', 'rocky', package_manager='dnf'),
    'fedora': Distribution('fedora', 'Fedora', '', 'rocky', package_manager='dnf'),
}

# Debian releases map onto the Ubuntu code base whose join steps they follow.
# The value is what gets reported to UDM as operatingSystemVersion for Debian,
# because UDM has no Debian-specific operating system entry for these releases.
_DEBIAN_VERSION_ALIAS = {
    '12': '24.04',
    '13': '26.04',
}

# Ubuntu releases this project targets (codename -> marketing version). Ubuntu
# reports its own VERSION_ID to UDM; the codename is used only for the build
# matrix and the apt suite name.
_UBUNTU_CODENAMES = {
    'jammy': '22.04',
    'noble': '24.04',
    'resolute': '26.04',
}

# Families whose join steps this project implements and supports.
_SUPPORTED_FAMILIES = ('ubuntu', 'rocky')


def _read_os_release(path: str = '/etc/os-release') -> Dict[str, str]:
    values: Dict[str, str] = {}
    try:
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                line = line.strip()
                if not line or '=' not in line:
                    continue
                key, value = line.split('=', 1)
                values[key] = value.strip().strip('"').strip("'")
    except OSError:
        return values
    return values


def get_os_release() -> Dict[str, str]:
    return _read_os_release()


def get_distribution() -> str:
    """Return the distribution family used to import the join steps.

    Historically this returned a Python module name (``Ubuntu``, ``Rocky``).
    It is kept for backwards compatibility and now returns the capitalised
    family name.
    """
    return detect_distribution().family.capitalize()


def detect_distribution() -> Distribution:
    os_release = get_os_release()
    distro_id = os_release.get('ID', '').strip().lower() or 'unknown'
    version = os_release.get('VERSION_ID', '').strip()
    codename = os_release.get('VERSION_CODENAME', '').strip()

    base = KNOWN_DISTRIBUTIONS.get(distro_id)
    if base is None:
        # Unknown derivative: fall back to the ID_LIKE chain.
        for like in os_release.get('ID_LIKE', '').split():
            base = KNOWN_DISTRIBUTIONS.get(like.strip().lower())
            if base is not None:
                break
    if base is None:
        return Distribution(distro_id, os_release.get('PRETTY_NAME', distro_id), version, 'unknown', codename)

    return Distribution(base.id, base.name, version, base.family, codename, base.package_manager)


def get_release() -> str:
    """Return the version reported to UDM as ``operatingSystemVersion``."""
    distribution = detect_distribution()
    if distribution.id == 'debian':
        return _DEBIAN_VERSION_ALIAS.get(distribution.version.split('.')[0], distribution.version)
    return distribution.version


def supported_distribution(distribution: Optional[Distribution] = None) -> bool:
    distribution = distribution or detect_distribution()
    return distribution.family in _SUPPORTED_FAMILIES


def is_rhel_family() -> bool:
    return detect_distribution().family == 'rocky'


def is_ubuntu() -> bool:
    return detect_distribution().id == 'ubuntu'


def supported_codenames() -> List[str]:
    """Suite codenames the release pipeline builds and publishes for."""
    return ['bookworm', 'trixie'] + sorted(_UBUNTU_CODENAMES)


def package_manager() -> str:
    return detect_distribution().package_manager
