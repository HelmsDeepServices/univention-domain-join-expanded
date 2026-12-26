#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Text user interface built on ``dialog``/``whiptail``.

The TUI collects the desired state, validates it with the shared configuration
schema and then hands off to the CLI through ``sudo``. It never performs any
privileged work itself.
"""

import logging
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import List, Optional, Tuple

from univention_domain_join import config as config_module
from univention_domain_join import wrapper
from univention_domain_join.config import JoinConfig
from univention_domain_join.exit_codes import OK, REQUIRES_DC
from univention_domain_join.utils.domain import get_master_ip_through_dns

CONFIG_PATH = config_module.DEFAULT_CONFIG_PATH


class DialogError(Exception):
    pass


class Dialog:
    """Thin wrapper around ``dialog`` (or ``whiptail`` when dialog is missing).

    The widget must be drawn on the real terminal, so stdin/stdout/stderr are
    left connected to the terminal and only the *result* is captured: ``dialog``
    writes it to a dedicated ``--output-fd`` pipe, ``whiptail`` to stderr.
    Piping stdout/stderr would swallow the UI and look like a hang.
    """

    def __init__(self) -> None:
        if shutil.which('dialog'):
            self.binary = 'dialog'
        elif shutil.which('whiptail'):
            self.binary = 'whiptail'
        else:
            raise DialogError(
                'Neither "dialog" nor "whiptail" is installed. Install the dialog package.'
            )

    def _run(self, args: List[str]) -> Tuple[int, str]:
        if self.binary == 'dialog':
            return self._run_dialog(args)
        return self._run_whiptail(args)

    def _run_dialog(self, args: List[str]) -> Tuple[int, str]:
        read_fd, write_fd = os.pipe()
        try:
            process = subprocess.run(
                [self.binary, '--output-fd', str(write_fd)] + args,
                pass_fds=(write_fd,),
                close_fds=True,
            )
        finally:
            os.close(write_fd)
        with os.fdopen(read_fd, 'r', encoding='utf-8', errors='replace') as handle:
            output = handle.read()
        if process.returncode == 255:
            raise KeyboardInterrupt()
        return process.returncode, output

    def _run_whiptail(self, args: List[str]) -> Tuple[int, str]:
        # whiptail draws on the terminal and writes the result to stderr, so only
        # stderr is captured (to a temporary file) and stdout stays on the tty.
        with tempfile.TemporaryFile('w+', encoding='utf-8') as errfile:
            process = subprocess.run(
                [self.binary] + args,
                stderr=errfile,
            )
            errfile.seek(0)
            output = errfile.read()
        if process.returncode == 255:
            raise KeyboardInterrupt()
        return process.returncode, output

    def message(self, text: str, title: str = 'Univention Domain Join') -> None:
        self._run(['--title', title, '--msgbox', text, '20', '78'])

    def yesno(self, text: str, title: str = 'Univention Domain Join') -> bool:
        code, _ = self._run(['--title', title, '--yesno', text, '20', '78'])
        return code == 0

    def inputbox(self, text: str, default: str = '', title: str = 'Univention Domain Join', password: bool = False) -> Optional[str]:
        box = '--passwordbox' if password and self.binary == 'dialog' else '--inputbox'
        args = ['--title', title]
        if password and self.binary == 'dialog':
            # Allow non-ASCII characters in passwords.
            args.append('--insecure')
        args.extend([box, text, '12', '78'])
        if not (password and self.binary == 'dialog'):
            args.append(default)
        code, output = self._run(args)
        if code != 0:
            return None
        return output.rstrip('\n')

    def menu(self, text: str, choices: List[Tuple[str, str]], title: str = 'Univention Domain Join') -> Optional[str]:
        args = ['--title', title, '--menu', text, '22', '78', '14']
        for tag, label in choices:
            args.extend([tag, label])
        code, output = self._run(args)
        if code != 0:
            return None
        return output.strip()

    def checklist(self, text: str, choices: List[Tuple[str, str, bool]], title: str = 'Univention Domain Join') -> Optional[List[str]]:
        args = ['--title', title, '--checklist', text, '22', '78', '12']
        for tag, label, checked in choices:
            args.extend([tag, label, 'on' if checked else 'off'])
        code, output = self._run(args)
        if code != 0:
            return None
        # dialog/whiptail quote each selected tag (which may contain spaces), so
        # split shell-style rather than on whitespace.
        return shlex.split(output)


def load_config(dialog: 'Dialog') -> JoinConfig:
    """Read the existing config through the CLI (it is root-owned, 0600).

    The TUI is interactive, so sudo may prompt for a password to read the file.
    If a config file exists but cannot be read, say so instead of silently
    starting from a blank form.
    """
    config = wrapper.read_config_with_sudo(interactive=True)
    if config is None and wrapper.config_exists():
        dialog.message(
            'A configuration file exists at %s but could not be read (sudo was '
            'cancelled or failed). The form starts blank; values you enter will '
            'overwrite it when you save.' % (CONFIG_PATH,),
            title='Could not read configuration',
        )
    return config or JoinConfig()


def edit_features(dialog: Dialog, config: JoinConfig) -> Optional[JoinConfig]:
    selected = dialog.checklist(
        'Select the features to enable:',
        [
            ('login_manager', 'Configure the login manager (disable for KDE/SDDM or newer GNOME)', config.configure_login_manager),
            ('ssh', 'Configure SSH keys from LDAP (univention-ssh-key-sync)', config.config_ssh),
            ('sudo', 'Configure sudo rules from LDAP (univention-sudo-ldap)', config.config_sudo),
            ('sudo_wrapper', 'Install the sudo.ws wrapper for domain users (sudo-rs systems)', config.install_sudo_wrapper),
            ('ntp', 'Synchronize time with the UCS DC', config.configure_ntp),
            ('force_dns', 'Set the UCS DC as the DNS server', config.force_ucs_dns),
            ('ntp_required', 'Fail if time synchronization cannot be configured', config.ntp_required),
        ],
    )
    if selected is None:
        return None
    config.configure_login_manager = 'login_manager' in selected
    config.config_ssh = 'ssh' in selected
    config.config_sudo = 'sudo' in selected
    config.install_sudo_wrapper = 'sudo_wrapper' in selected
    config.configure_ntp = 'ntp' in selected
    config.force_ucs_dns = 'force_dns' in selected
    config.ntp_required = 'ntp_required' in selected
    return config


def prompt_domain(dialog: Dialog, config: JoinConfig) -> Optional[JoinConfig]:
    value = dialog.inputbox(
        'Enter the UCS domain name:',
        default=config.domain,
    )
    if value is None:
        return None
    config.domain = value.strip()
    logging.getLogger('debugging').debug('prompt_domain: domain=%r', config.domain)
    return config


def prompt_dc_ip(dialog: Dialog, config: JoinConfig) -> Optional[JoinConfig]:
    value = dialog.inputbox(
        'Enter the IP address or hostname of the DC if different from the domain '
        '(leave blank to use the domain name):',
        default=config.dc_ip,
    )
    if value is None:
        return None
    value = value.strip()
    # Blank means "same as the domain": clear dc_ip so the engine derives the DC
    # address from the domain. Otherwise it is the explicit DC address.
    config.dc_ip = value
    logging.getLogger('debugging').debug('prompt_dc_ip: dc_ip=%r (domain=%r)', config.dc_ip, config.domain)
    return config


def prompt_admin_username(dialog: Dialog, config: JoinConfig) -> Optional[JoinConfig]:
    value = dialog.inputbox(
        'Domain administrator username (default: Administrator):',
        default=config.admin_username or 'Administrator',
    )
    if value is None:
        return None
    value = value.strip()
    config.admin_username = value or 'Administrator'
    return config


def prompt_login_filter(dialog: Dialog, config: JoinConfig) -> Optional[JoinConfig]:
    value = dialog.inputbox(
        'Optional LDAP filter restricting which users may log in (leave empty for none):',
        default=config.login_filter,
    )
    if value is None:
        return None
    config.login_filter = value.strip()
    return config


def review(dialog: Dialog, config: JoinConfig) -> Optional[str]:
    """Show the summary and let the user choose what to do.

    Returns ``'apply'`` (write and apply), ``'write'`` (write only) or ``None``
    when the user cancels.
    """
    lines = [
        'Domain: %s' % (config.domain or '(none)'),
        'DC address: %s' % (config.dc_ip or '(none)'),
        'Administrator: %s' % (config.admin_username,),
        'Login manager: %s' % ('configure' if config.configure_login_manager else 'skip'),
        'SSH keys from LDAP: %s' % ('yes' if config.config_ssh else 'no'),
        'sudo from LDAP: %s' % ('yes' if config.config_sudo else 'no'),
        'sudo.ws wrapper: %s' % ('yes' if config.install_sudo_wrapper else 'no'),
        'NTP: %s%s' % (
            'configure' if config.configure_ntp else 'skip',
            ' (required)' if config.ntp_required else '',
        ),
        'UCS DNS: %s' % ('yes' if config.force_ucs_dns else 'no'),
        'Login filter: %s' % (config.login_filter or '(none)'),
        '',
        'What would you like to do?',
    ]
    return dialog.menu(
        '\n'.join(lines),
        [
            ('apply', 'Write the configuration and apply it now'),
            ('write', 'Write the configuration only (do not apply)'),
            ('cancel', 'Cancel without writing'),
        ],
        title='Review',
    )


def find_cli() -> str:
    for candidate in ('/usr/bin/univention-domain-join-cli', '/usr/sbin/univention-domain-join-cli'):
        if os.path.exists(candidate):
            return candidate
    return 'univention-domain-join-cli'


def run_sudo(command: List[str], stdin: Optional[bytes] = None) -> int:
    process = subprocess.run(['sudo'] + command, input=stdin)
    return process.returncode


def write_config(config: JoinConfig) -> int:
    descriptor, path = tempfile.mkstemp(prefix='domain-join-', suffix='.conf')
    os.close(descriptor)
    try:
        config_module.save(config, path)
        os.chmod(path, 0o644)
        return run_sudo([find_cli(), '--config', path, '--save-config', CONFIG_PATH])
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def apply_config(password: Optional[str]) -> int:
    command = [find_cli(), '--config', CONFIG_PATH]
    if password:
        command.extend(['--password-fd', '0'])
        return run_sudo(command, password.encode())
    return run_sudo(command)


def main() -> int:
    try:
        dialog = Dialog()
    except DialogError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    config: JoinConfig = load_config(dialog)

    try:
        new_config = prompt_domain(dialog, config)
        if new_config is None:
            return 0
        config = new_config
        new_config = prompt_dc_ip(dialog, config)
        if new_config is None:
            return 0
        config = new_config
        if config.domain and not config.dc_ip:
            resolved = get_master_ip_through_dns(config.domain)
            if resolved:
                config.dc_ip = resolved
        new_config = prompt_admin_username(dialog, config)
        if new_config is None:
            return 0
        config = new_config
        new_config = edit_features(dialog, config)
        if new_config is None:
            return 0
        config = new_config
        new_config = prompt_login_filter(dialog, config)
        if new_config is None:
            return 0
        config = new_config

        try:
            config.validate()
        except config_module.ConfigError as exc:
            dialog.message('The configuration is invalid:\n\n%s' % (exc,), title='Invalid configuration')
            return 1

        action = review(dialog, config)
        if action is None or action == 'cancel':
            return 0

        if write_config(config) != OK:
            dialog.message('Writing %s failed.' % (CONFIG_PATH,), title='Error')
            return 1

        if action == 'write':
            dialog.message(
                'The configuration was written to %s and was not applied.\n'
                'Run univention-domain-join-cli to apply it later.' % (CONFIG_PATH,),
                title='Configuration written',
            )
            return 0

        password = dialog.inputbox(
            'Password for %s (leave empty if no domain controller changes are needed):' % (config.admin_username,),
            password=True,
        )
        exit_code = apply_config(password or None)
    except KeyboardInterrupt:
        return 0

    if exit_code == OK:
        dialog.message('The domain join was successful. Please reboot the system.', title='Success')
    elif exit_code == REQUIRES_DC:
        dialog.message(
            'Some changes require domain administrator credentials. '
            'Re-run this tool and provide the password.',
            title='Credentials required',
        )
    else:
        dialog.message(
            'The domain join failed (exit code %d). See %s for details.'
            % (exit_code, config.logfile),
            title='Failed',
        )
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
