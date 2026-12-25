#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Join steps for the RHEL family (Rocky Linux, AlmaLinux, RHEL, Fedora)."""

from univention_domain_join.distributions.ubuntu import DebianJoiner


class Joiner(DebianJoiner):
    family = 'rocky'
    pam_module = 'univention_domain_join.join_steps.pam_configurator_rhel'
    sssd_module = 'univention_domain_join.join_steps.sssd_configurator_rhel'
    dns_module = 'univention_domain_join.join_steps.dns_configurator_rhel'
    ldap_module = 'univention_domain_join.join_steps.ldap_configurator_rhel'
    login_manager_module = 'univention_domain_join.join_steps.login_manager_configurator_rhel'
    ssh_module = 'univention_domain_join.join_steps.ssh_configurator_rhel'
    certificate_module = 'univention_domain_join.join_steps.root_certificate_provider_rhel'
