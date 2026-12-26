#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""PAM/authselect setup for the RHEL family.

Rather than creating a custom authselect profile and hand-editing its
``system-auth``/``password-auth`` (which is fragile and can corrupt the PAM stack
so that even *local* password logins break), this uses the stock ``sssd`` profile
plus authselect's own features:

* ``with-mkhomedir`` - create home directories for domain users (oddjob),
* ``with-sudo``      - let sudo read sudoers from SSSD.

That keeps ``pam_unix`` (local users) intact and adds ``pam_sss`` (domain users) in
the order authselect maintains, which is the supported configuration on
RHEL/Rocky/AlmaLinux.
"""

import logging
import os
import subprocess
from typing import List

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')

# authselect profile + features. with-sudo enables pam_sss for the sudo service;
# with-mkhomedir creates home directories for domain users via oddjob.
AUTHSELECT_PROFILE = 'sssd'
AUTHSELECT_FEATURES = ('with-mkhomedir', 'with-sudo')
# A custom profile written by an older version of this tool; switched away from.
LEGACY_CUSTOM_PROFILE = 'custom/ucs-join'


def _run(command: List[str], check: bool = True) -> subprocess.CompletedProcess:
    logging.getLogger('debugging').debug('Running %r', command)
    process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if check and process.returncode != 0:
        raise RuntimeError(
            'The command %r failed: %s'
            % (' '.join(command), process.stdout.decode('utf-8', 'replace').strip())
        )
    return process


def _feature_supported(feature: str) -> bool:
    # `authselect list-features` requires the profile id; without it the command
    # errors out with "Missing option: Profile identifier." and prints nothing.
    try:
        output = _run(['authselect', 'list-features', AUTHSELECT_PROFILE], check=False).stdout.decode('utf-8', 'replace')
    except (OSError, FileNotFoundError):
        return False
    return feature in output.split()


def _current_profile() -> str:
    process = _run(['authselect', 'current'], check=False)
    for line in process.stdout.decode('utf-8', 'replace').splitlines():
        if line.strip().lower().startswith('profile id'):
            return line.split(':', 1)[1].strip()
    return ''


class PamConfigurator(object):

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        # authselect keeps its own backups under /etc/authselect; capture the
        # generated PAM files so the operator has a copy too.
        from shutil import copyfile
        backup_dir = context.ensure_backup_dir()
        for path in ('/etc/pam.d/system-auth', '/etc/pam.d/password-auth'):
            if os.path.isfile(path):
                destination = os.path.join(backup_dir, path.lstrip('/'))
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                copyfile(path, destination)

    def setup_pam(self, context: JoinContext) -> None:
        if context.read_only:
            userinfo_logger.info(
                '[dry-run] Would select authselect profile %s with features %s',
                AUTHSELECT_PROFILE, ' '.join(AUTHSELECT_FEATURES),
            )
            return

        features = [feature for feature in AUTHSELECT_FEATURES if _feature_supported(feature)]
        command = ['authselect', 'select', AUTHSELECT_PROFILE] + features + ['--force']
        userinfo_logger.info('Configuring authselect profile %s (features: %s)', AUTHSELECT_PROFILE, ', '.join(features) or 'none')
        try:
            _run(command)
        except RuntimeError as exc:
            userinfo_logger.critical('Failed to configure authselect: %s', exc)
            raise

    def current_profile(self) -> str:
        return _current_profile()
