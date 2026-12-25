#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import logging
import os

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')


class RootCertificateProvider(object):
    CERT_PATH = '/etc/univention/ssl/ucsCA/CAcert.pem'
    ANCHOR_PATH = '/etc/pki/ca-trust/source/anchors/UCSdomain.crt'

    def provide_ucs_root_certififcate(self, context: JoinContext) -> None:
        if not self.ucs_root_certificate_available_locally():
            if context.read_only:
                userinfo_logger.info('[dry-run] Would download the UCS root certificate from %s', context.dc_host)
                return
            self.download_ucs_root_certificate(context)
            self.add_certificate_to_certificate_store(context)

    def ucs_root_certificate_available_locally(self) -> bool:
        return os.path.isfile(self.CERT_PATH) and os.path.islink(self.ANCHOR_PATH)

    @execute_as_root
    def download_ucs_root_certificate(self, context: JoinContext) -> None:
        import subprocess
        userinfo_logger.info('Downloading the UCS root certificate to %s', self.CERT_PATH)
        os.makedirs(os.path.dirname(self.CERT_PATH), exist_ok=True)
        subprocess.check_output(
            [
                'wget',
                '--no-check-certificate',
                '-O', self.CERT_PATH,
                'http://%s/ucs-root-ca.crt' % (context.dc_host,),
            ],
            stderr=subprocess.STDOUT,
        )

    @execute_as_root
    def add_certificate_to_certificate_store(self, context: JoinContext) -> None:
        import subprocess
        userinfo_logger.info('Adding the UCS root certificate to the certificate store')
        if os.path.islink(self.ANCHOR_PATH):
            userinfo_logger.warning('Warning: %s already exists as a symlink.', self.ANCHOR_PATH)
        else:
            os.makedirs(os.path.dirname(self.ANCHOR_PATH), exist_ok=True)
            os.symlink(self.CERT_PATH, self.ANCHOR_PATH)
        subprocess.check_output(['update-ca-trust'], stderr=subprocess.STDOUT)
