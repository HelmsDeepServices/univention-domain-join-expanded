#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import configparser
import logging
import os
import subprocess
from shutil import copyfile
from typing import List, Tuple

import dns.resolver

from univention_domain_join.context import JoinContext
from univention_domain_join.utils.general import execute_as_root

userinfo_logger = logging.getLogger('userinfo')

BLOCK_KEY = 'dns'


class DnsConfigurationException(Exception):
    pass


class DnsConfigurator(object):
    def __init__(self, context: JoinContext) -> None:
        self.nameservers = context.nameservers
        self.domain = context.domain
        self.working_configurator: BaseDnsConfigurator = (
            DnsConfiguratorNetworkManager() if DnsConfiguratorNetworkManager().works_on_this_system() else DnsConfiguratorTrusty()
        )

    def check_prerequisites(self) -> None:
        if not self.nameservers or self.nameservers[0] == '':
            userinfo_logger.critical(
                'No name servers are configured in the UCR of the DC master.\n'
                'Please repair it, before running this tool again.'
            )
            raise DnsConfigurationException()
        if self.domain == '':
            userinfo_logger.critical(
                'No domain name is configured in the UCR of the DC master.\n'
                'Please repair it, before running this tool again.'
            )
            raise DnsConfigurationException()

    def backup(self, context: JoinContext) -> None:
        if context.read_only:
            return
        self.working_configurator.backup(context)

    @execute_as_root
    def revert_dns(self, context: JoinContext) -> None:
        ns_string = ' '.join(filter(lambda x: x, self.nameservers))
        with context.files.feature('dns'):
            context.files.remove_block(DnsConfiguratorResolvconf.PATH, BLOCK_KEY)
            if ns_string:
                context.files.remove_line(
                    DnsConfiguratorDHClient.PATH,
                    'prepend domain-name-servers %s' % (ns_string,),
                    description='Revert /etc/dhcp/dhclient.conf',
                )

    @execute_as_root
    def configure_dns(self, context: JoinContext) -> None:
        self.check_prerequisites()
        self.working_configurator.configure_dns(context, self.nameservers, self.domain)
        if self.domain.endswith('.local'):
            with context.files.feature('dns'):
                context.files.rewrite(
                    '/etc/nsswitch.conf',
                    self._reorder_hosts_line,
                    description='Reorder hosts lookup for a .local domain in /etc/nsswitch.conf',
                )
        if not context.read_only:
            self.check_if_dns_works()

    def _reorder_hosts_line(self, content: str) -> str:
        """Put ``dns`` before ``mdns4_minimal`` for .local domains.

        ``mdns4_minimal`` answers ``[NOTFOUND=return]`` for names it does not
        handle, which would prevent resolving the UCS domain.
        """
        result = []
        for line in content.splitlines(keepends=True):
            if line.strip().startswith('hosts:') and 'mdns4_minimal' in line and 'dns' in line:
                prefix, _, services = line.partition(':')
                tokens = services.split()
                dns_tokens = [token for token in tokens if token.startswith('dns')]
                other_tokens = [token for token in tokens if not token.startswith('dns')]
                line = '%s: %s\n' % (prefix, ' '.join(other_tokens + dns_tokens))
            result.append(line)
        return ''.join(result)

    def check_if_dns_works(self) -> None:
        resolver = dns.resolver.Resolver()
        try:
            resolver.resolve('_domaincontroller_master._tcp.%s.' % (self.domain,), 'SRV')
        except dns.resolver.NXDOMAIN:
            userinfo_logger.critical(
                'Setting up DNS did not work. Try removing any DNS settings in '
                'the network-manager and give this tool the IP address of the DC master.'
            )
            raise DnsConfigurationException()


class BaseDnsConfigurator(object):
    def backup(self, context: JoinContext) -> None:
        raise NotImplementedError()

    def configure_dns(self, context: JoinContext, nameservers: List[str], domain: str) -> None:
        raise NotImplementedError()


class DnsConfiguratorTrusty(BaseDnsConfigurator):
    def __init__(self) -> None:
        self.sub_configurators: Tuple[BaseDnsConfigurator, ...] = (
            DnsConfiguratorDHClient(),
            DnsConfiguratorOldNetworkManager(),
            DnsConfiguratorResolvconf(),
        )

    def backup(self, context: JoinContext) -> None:
        for configurator in self.sub_configurators:
            configurator.backup(context)

    def configure_dns(self, context: JoinContext, nameservers: List[str], domain: str) -> None:
        for configurator in self.sub_configurators:
            configurator.configure_dns(context, nameservers, domain)


class DnsConfiguratorNetworkManager(BaseDnsConfigurator):
    def works_on_this_system(self) -> bool:
        proc = subprocess.Popen(['nmcli', '-v'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, stderr = proc.communicate()
        logging.getLogger('debugging').debug("%r returned %d: %s", proc.args, proc.returncode, stderr.decode())
        if proc.returncode != 0:
            return False
        nmcli_version = stdout.split()[-1]
        p = subprocess.Popen(['dpkg', '--compare-versions', nmcli_version, 'gt', '1'])
        return p.wait() == 0

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        # TODO: where does nmcli store the DNS settings?
        return

    @execute_as_root
    def configure_dns(self, context: JoinContext, nameservers: List[str], domain: str) -> None:
        p = subprocess.Popen(
            ['nmcli', '-t', '-f', 'NAME,UUID,DEVICE', 'connection', 'show', '--active'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        stdout, stderr = p.communicate()
        logging.getLogger('debugging').debug("%r returned %d: %s", p.args, p.returncode, stderr.decode())
        if p.returncode != 0:
            raise DnsConfigurationException()
        for line in stdout.decode().splitlines():
            conn_name, conn_uuid, conn_dev = line.split(':')
            userinfo_logger.info('%sConfiguring ipv4 DNS servers for %s.', '[dry-run] ' if context.read_only else '', conn_dev)
            if context.read_only:
                continue
            subprocess.call([
                'nmcli', 'connection', 'modify', conn_uuid,
                'ipv4.dns', " ".join(filter(lambda x: x, nameservers)).encode(),
                'ipv4.ignore-auto-dns', 'yes',
                'ipv4.dns-search', domain.encode()
            ])
            subprocess.call(['nmcli', 'connection', 'down', conn_uuid.encode()])
            subprocess.call(['nmcli', 'connection', 'up', conn_uuid.encode()])


class DnsConfiguratorOldNetworkManager(BaseDnsConfigurator):
    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        p = subprocess.Popen(
            ['nmcli', '-t', '-f', 'NAME,UUID', 'connection', 'list'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        stdout, stderr = p.communicate()
        logging.getLogger('debugging').debug("%r returned %d: %s", p.args, p.returncode, stderr.decode())
        if p.returncode != 0:
            raise DnsConfigurationException()
        backup_dir = context.ensure_backup_dir()
        for line in stdout.splitlines():
            conn_name, conn_uuid = line.decode().split(':')
            fn = '/etc/NetworkManager/system-connections/%s' % conn_name
            fn_backup = os.path.join(backup_dir, fn[1:])
            if os.path.isfile(fn):
                userinfo_logger.info('Backing up %s', fn)
                os.makedirs(os.path.join(backup_dir, 'etc/NetworkManager/system-connections'), exist_ok=True)
                copyfile(fn, fn_backup)
                os.chmod(fn_backup, 0o600)

    @execute_as_root
    def configure_dns(self, context: JoinContext, nameservers: List[str], domain: str) -> None:
        ns_string = ';'.join(filter(lambda x: x, nameservers)) + ';'
        p = subprocess.Popen(
            ['nmcli', '-t', '-f', 'NAME,UUID', 'connection', 'list'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        stdout, stderr = p.communicate()
        logging.getLogger('debugging').debug("%r returned %d: %s", p.args, p.returncode, stderr.decode())
        if p.returncode != 0:
            raise DnsConfigurationException()
        for line in stdout.splitlines():
            conn_name, conn_uuid = line.decode().split(':')
            fn = '/etc/NetworkManager/system-connections/%s' % conn_name
            if os.path.isfile(fn):
                userinfo_logger.info('%sConfiguring DNS in %s', '[dry-run] ' if context.read_only else '', fn)
                if context.read_only:
                    continue
                config = configparser.ConfigParser()
                config.read(fn)
                config.set('ipv4', 'dns', ns_string)
                config.set('ipv4', 'dns-search', '')
                config.set('ipv4', 'ignore-auto-dns', 'true')
                with open(fn, 'w') as f:
                    config.write(f)
        if not context.read_only:
            subprocess.check_output(['service', 'network-manager', 'restart'], stderr=subprocess.STDOUT)


class DnsConfiguratorDHClient(BaseDnsConfigurator):
    PATH = '/etc/dhcp/dhclient.conf'

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if os.path.isfile(self.PATH):
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc/dhcp'), exist_ok=True)
            copyfile(self.PATH, os.path.join(backup_dir, 'etc/dhcp/dhclient.conf'))

    @execute_as_root
    def configure_dns(self, context: JoinContext, nameservers: List[str], domain: str) -> None:
        ns_string = " ".join(filter(lambda x: x, nameservers))
        line = 'prepend domain-name-servers %s' % (ns_string,)
        with context.files.feature('dns'):
            context.files.append_once(self.PATH, line, description='Adjust /etc/dhcp/dhclient.conf')


class DnsConfiguratorResolvconf(BaseDnsConfigurator):
    PATH = '/etc/resolvconf/resolv.conf.d/base'

    @execute_as_root
    def backup(self, context: JoinContext) -> None:
        if os.path.isfile(self.PATH):
            userinfo_logger.warn('Warning: %s already exists.', self.PATH)
            backup_dir = context.ensure_backup_dir()
            os.makedirs(os.path.join(backup_dir, 'etc/resolvconf/resolv.conf.d'), exist_ok=True)
            copyfile(self.PATH, os.path.join(backup_dir, 'etc/resolvconf/resolv.conf.d/base'))

    @execute_as_root
    def configure_dns(self, context: JoinContext, nameservers: List[str], domain: str) -> None:
        lines = ['nameserver %s' % (nameserver,) for nameserver in nameservers if nameserver != '']
        lines.append('domain %s' % (domain,))
        userinfo_logger.info('Writing %s', self.PATH)
        with context.files.feature('dns'):
            context.files.write_block(self.PATH, BLOCK_KEY, lines)
        if context.read_only:
            return
        subprocess.check_output(['service', 'resolvconf', 'stop'], stderr=subprocess.STDOUT)
        subprocess.check_output(['service', 'resolvconf', 'start'], stderr=subprocess.STDOUT)
