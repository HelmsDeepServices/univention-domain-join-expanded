#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Graphical front end.

The GUI is a thin client: it collects the desired state, validates it with the
shared configuration schema and then runs the non-interactive CLI through
``pkexec``. All privileged work (writing the root-owned config and applying it)
happens inside the CLI, never inside the GUI process.
"""

import os
import subprocess
import sys
import tempfile
from typing import List, Optional, Tuple

from PyQt5.QtCore import QRegExp, QThread, pyqtSignal
from PyQt5.QtGui import QFontMetrics, QIcon, QPixmap, QRegExpValidator
from PyQt5.QtWidgets import QAction, QApplication, QBoxLayout, QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenuBar, QMessageBox, QPushButton, QVBoxLayout, QWidget

from univention_domain_join import config as config_module
from univention_domain_join import wrapper
from univention_domain_join.config import JoinConfig
from univention_domain_join.exit_codes import OK, REQUIRES_DC
from univention_domain_join.utils.domain import get_master_ip_through_dns, get_ucs_domainname

LOG = '/var/log/univention/domain-join-gui.log'
CONFIG_PATH = config_module.DEFAULT_CONFIG_PATH


def find_cli() -> str:
    for candidate in ('/usr/bin/univention-domain-join-cli', '/usr/sbin/univention-domain-join-cli'):
        if os.path.exists(candidate):
            return candidate
    return 'univention-domain-join-cli'


def resource_path(name: str) -> str:
    """Locate an icon/asset next to the package or in the data directory."""
    candidates = [
        os.path.join(os.path.dirname(os.path.realpath(__file__)), 'data', name),
        os.path.join('/usr/share/univention_domain_join', name),
        os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'scripts', name),
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return name


class NotRootDialog(QMessageBox):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('Univention Domain Join')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))
        self.setText('This tool must be executed as root.')


class DomainJoinGui(QMainWindow):

    def __init__(self) -> None:
        super().__init__()

        self.regex_ipv4 = r'(25[0-5]|2[0-4][0-9]|1?[0-9]{1,2})(\.(25[0-5]|2[0-4][0-9]|1?[0-9]{1,2})){3}'
        self.regex_ipv6 = r'(([0-9a-fA-F]{1,4}:){7,7}[0-9a-fA-F]{1,4}|([0-9a-fA-F]{1,4}:){1,7}:|([0-9a-fA-F]{1,4}:){1,6}:[0-9a-fA-F]{1,4}|([0-9a-fA-F]{1,4}:){1,5}(:[0-9a-fA-F]{1,4}){1,2}|([0-9a-fA-F]{1,4}:){1,4}(:[0-9a-fA-F]{1,4}){1,3}|([0-9a-fA-F]{1,4}:){1,3}(:[0-9a-fA-F]{1,4}){1,4}|([0-9a-fA-F]{1,4}:){1,2}(:[0-9a-fA-F]{1,4}){1,5}|[0-9a-fA-F]{1,4}:((:[0-9a-fA-F]{1,4}){1,6})|:((:[0-9a-fA-F]{1,4}){1,7}|:)|fe80:(:[0-9a-fA-F]{0,4}){0,4}%[0-9a-zA-Z]{1,}|::(ffff(:0{1,4}){0,1}:){0,1}((25[0-5]|(2[0-4]|1{0,1}[0-9]){0,1}[0-9])\.){3,3}(25[0-5]|(2[0-4]|1{0,1}[0-9]){0,1}[0-9])|([0-9a-fA-F]{1,4}:){1,4}:((25[0-5]|(2[0-4]|1{0,1}[0-9]){0,1}[0-9])\.){3,3}(25[0-5]|(2[0-4]|1{0,1}[0-9]){0,1}[0-9]))'
        self.regex_domainname = r'(([a-zA-Z]{1})|([a-zA-Z]{1}[a-zA-Z]{1})|([a-zA-Z]{1}[0-9]{1})|([0-9]{1}[a-zA-Z]{1})|([a-zA-Z0-9][a-zA-Z0-9-_]{1,61}[a-zA-Z0-9]))\.([a-zA-Z]{2,8}|[a-zA-Z0-9-]{2,30}\.[a-zA-Z]{2,3})'

        self.setWindowTitle('Univention Domain Join')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))

        self.existing_config = self.load_existing_config()
        self.build_main_window()

        self.setTabOrder(self.join_button, self.cancel_button)
        self.setTabOrder(self.cancel_button, self.domainname_or_ip_input)
        self.setTabOrder(self.domainname_or_ip_input, self.admin_username_input)
        self.setTabOrder(self.admin_username_input, self.admin_password_input)

    def load_existing_config(self) -> Optional[JoinConfig]:
        # The config file is root-owned (0600); read it through the CLI via
        # pkexec so the GUI process never needs direct read access. Only prompt
        # for authentication when a config actually exists.
        if not wrapper.config_exists():
            return None
        return wrapper.read_config_with_pkexec()

    def build_main_window(self) -> None:
        main_layout = QVBoxLayout()

        self.add_menu_bar()
        self.add_general_description_group(main_layout)
        self.add_hline(main_layout)
        self.add_inputs_group(main_layout)
        main_layout.addStretch(1)
        self.add_buttons(main_layout)
        self.admin_password_input.returnPressed.connect(self.join_button.click)

        central_widget = QWidget()
        central_widget.setLayout(main_layout)
        self.setCentralWidget(central_widget)

    def add_menu_bar(self) -> None:
        menu_bar = QMenuBar(self)

        help_menu = menu_bar.addMenu('Help')
        about_action = QAction('About', self)
        about_action.triggered.connect(self.about)
        help_menu.addAction(about_action)

        self.setMenuBar(menu_bar)

    def about(self) -> None:
        QMessageBox.about(
            self, 'About',
            '<h1>Univention Domain Join</h1>'
            '<p>Univention Domain Join is a tool which helps you integrate a '
            'Linux computer into a Univention Corporate Server domain.</p>'
            '<p>Copyright: <a href="https://www.univention.com">Univention GmbH</a></p>',
        )

    def add_general_description_group(self, layout: QBoxLayout) -> None:
        description_group = QWidget()
        description_group_layout = QHBoxLayout()
        self.add_general_description(description_group_layout)
        description_group_layout.addStretch(1)
        self.add_domain_join_icon(description_group_layout)
        description_group.setLayout(description_group_layout)
        layout.addWidget(description_group)

    def add_general_description(self, layout: QBoxLayout) -> None:
        short_description = QLabel(
            '<h3>Univention Domain Join Assistant</h3>'
            '<p>Use this tool to configure this computer to be part of your UCS domain.</p>'
        )
        font_metrics = QFontMetrics(short_description.font())
        short_description.setMinimumWidth(40 * font_metrics.width('a'))
        short_description.setWordWrap(True)
        layout.addWidget(short_description, stretch=10)

    def add_domain_join_icon(self, layout: QBoxLayout) -> None:
        icon = QLabel()
        icon.setPixmap(QPixmap(resource_path('domain.png')))
        layout.addWidget(icon)

    def add_hline(self, layout: QBoxLayout) -> None:
        frame = QFrame()
        frame.setFrameShape(QFrame.HLine)
        layout.addWidget(frame)

    def add_inputs_group(self, layout: QBoxLayout) -> None:
        inputs_box = QWidget()
        inputs_box_layout = QVBoxLayout()
        self.add_inputs_description(inputs_box_layout)
        self.add_domainname_or_ip_input(inputs_box_layout)
        self.add_username_input(inputs_box_layout)
        self.add_password_input(inputs_box_layout)
        self.add_options(inputs_box_layout)
        inputs_box.setLayout(inputs_box_layout)
        layout.addWidget(inputs_box)

    def add_inputs_description(self, layout: QBoxLayout) -> None:
        inputs_description = QLabel(
            'To perform the domain join you need to provide the domain name or '
            'the IP address of a UCS DC and the credentials of a domain administrator. '
            'The settings are stored in %s so the join can be re-run later.' % (CONFIG_PATH,)
        )
        inputs_description.setWordWrap(True)
        layout.addWidget(inputs_description)

    def add_domainname_or_ip_input(self, layout: QBoxLayout) -> None:
        short_description = QLabel('Domain name or IP address:')
        short_description.setWordWrap(True)
        layout.addWidget(short_description)
        self.domainname_or_ip_input = QLineEdit()
        font_metrics = QFontMetrics(self.domainname_or_ip_input.font())
        self.domainname_or_ip_input.setFixedWidth(32 * font_metrics.width('a'))
        self.domainname_or_ip_input.setPlaceholderText('e.g. mydomain.com or 10.0.0.4')
        domainname_or_ip_validator = QRegExpValidator(QRegExp(
            r'%s|%s|%s' % (self.regex_ipv4, self.regex_ipv6, self.regex_domainname)
        ), self)
        self.domainname_or_ip_input.setValidator(domainname_or_ip_validator)
        if self.existing_config:
            self.domainname_or_ip_input.setText(self.existing_config.dc_ip or self.existing_config.domain)
        layout.addWidget(self.domainname_or_ip_input)
        self.try_filling_in_domainname()

    def try_filling_in_domainname(self) -> None:
        if self.existing_config:
            return
        self.domainname_thread = DomainnameDetectionThread()
        self.domainname_or_ip_input.setPlaceholderText('Detecting domain name...')
        self.domainname_thread.domain['QString'].connect(self.domainname_detection_successful)
        self.domainname_thread.finished.connect(self.domainname_detection_finished)
        self.domainname_thread.start()

    def domainname_detection_successful(self, domainname: str) -> None:
        domainname_qregex = QRegExp(self.regex_domainname)
        if not self.domainname_or_ip_input.text() and domainname_qregex.exactMatch(domainname):
            self.domainname_or_ip_input.setText(domainname)
            self.admin_password_input.setFocus()

    def domainname_detection_finished(self) -> None:
        self.domainname_or_ip_input.setPlaceholderText('e.g. mydomain.com or 10.0.0.4')

    def add_username_input(self, layout: QBoxLayout) -> None:
        short_description = QLabel('Domain administrator\'s username:')
        short_description.setWordWrap(True)
        layout.addWidget(short_description)
        self.admin_username_input = QLineEdit()
        font_metrics = QFontMetrics(self.domainname_or_ip_input.font())
        self.admin_username_input.setFixedWidth(32 * font_metrics.width('a'))
        self.admin_username_input.setPlaceholderText('Username')
        self.admin_username_input.setText(
            self.existing_config.admin_username if self.existing_config else 'Administrator'
        )
        self.admin_username_input.setValidator(QRegExpValidator(QRegExp(r'\w+'), self))
        layout.addWidget(self.admin_username_input)

    def add_password_input(self, layout: QBoxLayout) -> None:
        short_description = QLabel('Domain administrator\'s password:')
        short_description.setWordWrap(True)
        layout.addWidget(short_description)
        self.admin_password_input = QLineEdit()
        font_metrics = QFontMetrics(self.domainname_or_ip_input.font())
        self.admin_password_input.setFixedWidth(32 * font_metrics.width('a'))
        self.admin_password_input.setPlaceholderText('Password')
        self.admin_password_input.setEchoMode(QLineEdit.Password)
        self.admin_password_input.setValidator(QRegExpValidator(QRegExp(r'.+'), self))
        layout.addWidget(self.admin_password_input)

    def add_options(self, layout: QBoxLayout) -> None:
        config = self.existing_config
        self.force_ucs_dns_input = QCheckBox('Set the UCS DC as the DNS server')
        self.force_ucs_dns_input.setChecked(bool(config and config.force_ucs_dns))
        layout.addWidget(self.force_ucs_dns_input)

        self.skip_login_manager_input = QCheckBox('Skip login manager configuration')
        self.skip_login_manager_input.setChecked(bool(config and not config.configure_login_manager))
        layout.addWidget(self.skip_login_manager_input)

        self.config_ssh_input = QCheckBox('Configure SSH keys from LDAP (univention-ssh-key-sync)')
        self.config_ssh_input.setChecked(bool(config and config.config_ssh))
        layout.addWidget(self.config_ssh_input)

        self.config_sudo_input = QCheckBox('Configure sudo rules from LDAP (univention-sudo-ldap)')
        self.config_sudo_input.setChecked(bool(config and config.config_sudo))
        layout.addWidget(self.config_sudo_input)

        self.install_sudo_wrapper_input = QCheckBox('Install the sudo.ws wrapper for domain users (sudo-rs systems)')
        self.install_sudo_wrapper_input.setChecked(bool(config and config.install_sudo_wrapper))
        layout.addWidget(self.install_sudo_wrapper_input)

        self.no_ntp_input = QCheckBox('Do not synchronize time with the DC')
        self.no_ntp_input.setChecked(bool(config and not config.configure_ntp))
        layout.addWidget(self.no_ntp_input)

        self.login_filter_input = QLineEdit()
        self.login_filter_input.setPlaceholderText('Optional LDAP login filter, e.g. (memberOf=cn=allowed,cn=groups,dc=example,dc=com)')
        self.login_filter_input.setText(config.login_filter if config else '')
        layout.addWidget(self.login_filter_input)

    def add_buttons(self, layout: QBoxLayout) -> None:
        button_widget = QWidget()
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.join_button = QPushButton('Join')
        self.join_button.clicked.connect(self.join_domain_if_inputs_are_ok)
        self.join_button.setAutoDefault(True)
        button_layout.addWidget(self.join_button)
        self.cancel_button = QPushButton('Cancel')
        self.cancel_button.clicked.connect(self.close)
        button_layout.addWidget(self.cancel_button)
        button_widget.setLayout(button_layout)
        layout.addWidget(button_widget)

    def get_domainname_or_dc_ip(self) -> Tuple[Optional[str], Optional[str]]:
        input_text = self.domainname_or_ip_input.text()
        if QRegExp(self.regex_domainname).exactMatch(input_text):
            return None, input_text
        if QRegExp('%s|%s' % (self.regex_ipv4, self.regex_ipv6)).exactMatch(input_text):
            return input_text, None
        return None, None

    def collect_config(self) -> Optional[JoinConfig]:
        dc_ip, domain = self.get_domainname_or_dc_ip()
        config = JoinConfig(
            domain=domain or '',
            dc_ip=dc_ip or '',
            admin_username=str(self.admin_username_input.text()),
            configure_login_manager=not self.skip_login_manager_input.isChecked(),
            config_ssh=self.config_ssh_input.isChecked(),
            config_sudo=self.config_sudo_input.isChecked(),
            install_sudo_wrapper=self.install_sudo_wrapper_input.isChecked(),
            login_filter=str(self.login_filter_input.text()),
            configure_ntp=not self.no_ntp_input.isChecked(),
            force_ucs_dns=self.force_ucs_dns_input.isChecked(),
        )
        try:
            config.validate()
        except config_module.ConfigError as exc:
            MissingInputsDialog(str(exc)).exec_()
            return None
        if not config.dc_ip and config.domain:
            resolved = get_master_ip_through_dns(config.domain)
            if not resolved:
                DnsNotWorkingDialog().exec_()
                return None
            config.dc_ip = resolved
        return config

    def join_domain_if_inputs_are_ok(self) -> None:
        if not (self.admin_username_input.hasAcceptableInput() and self.admin_password_input.hasAcceptableInput()):
            MissingInputsDialog('At least one input field is not filled in, or filled with an invalid input.').exec_()
            return
        config = self.collect_config()
        if config is None:
            return
        password = str(self.admin_password_input.text())
        self.join_thread = JoinThread(config, password)
        self.join_thread.join_started.connect(self.join_started)
        self.join_thread.join_successful.connect(self.join_successful)
        self.join_thread.join_failed['QString'].connect(self.join_failed)
        self.join_thread.needs_credentials.connect(self.join_failed)
        self.join_thread.distribution_failed.connect(self.dist_failed)
        self.join_thread.start()

    def join_started(self) -> None:
        self.join_button.setText('Joining...')
        self.join_button.setEnabled(False)
        self.cancel_button.setEnabled(False)

    def join_successful(self) -> None:
        self.join_button.setText('Join')
        self.cancel_button.setText('Close')
        self.cancel_button.setEnabled(True)
        SuccessfulJoinDialog().exec_()

    def join_failed(self, err: str) -> None:
        self.join_button.setText('Join')
        self.join_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        FailedJoinDialog(err).exec_()

    def dist_failed(self) -> None:
        self.join_button.setText('Join')
        self.join_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        FailedDistDialog().exec_()


class SuccessfulJoinDialog(QMessageBox):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('Successful Join')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))
        self.setText('The domain join was successful. Please reboot the system.')


class FailedJoinDialog(QMessageBox):
    def __init__(self, err: str) -> None:
        super().__init__()
        self.setWindowTitle('Failed Join')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))
        self.setText('The domain join failed: {} For further information look at {}'.format(err, LOG))


class FailedDistDialog(QMessageBox):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('Distribution Check Failed')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))
        self.setText('The used distribution is not supported.')


class MissingInputsDialog(QMessageBox):
    def __init__(self, message: str) -> None:
        super().__init__()
        self.setWindowTitle('Missing Inputs')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))
        self.setText(message)


class DnsNotWorkingDialog(QMessageBox):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('DNS Not Working')
        self.setWindowIcon(QIcon(resource_path('univention_icon.svg')))
        self.setText(
            'No DNS record for the DC master could be found. Please make sure '
            'that the DC master is the DNS server for this computer or use this '
            'tool with the IP address of the DC master.'
        )


class DomainnameDetectionThread(QThread):
    domain = pyqtSignal('QString')

    def run(self) -> None:
        domainname = get_ucs_domainname()
        if domainname:
            self.domain.emit(domainname)


class JoinThread(QThread):
    join_started = pyqtSignal()
    join_successful = pyqtSignal()
    join_failed = pyqtSignal('QString')
    needs_credentials = pyqtSignal('QString')
    distribution_failed = pyqtSignal()

    def __init__(self, config: JoinConfig, password: str) -> None:
        super().__init__()
        self.config = config
        self.password = password

    def run(self) -> None:
        self.join_started.emit()
        try:
            exit_code = self.run_cli()
        except Exception as exc:  # noqa: BLE001
            self.join_failed.emit(str(exc))
            return
        if exit_code == OK:
            self.join_successful.emit()
        elif exit_code == REQUIRES_DC:
            self.needs_credentials.emit('The domain controller rejected the operation; please check the credentials.')
        else:
            self.join_failed.emit('The command line tool exited with status %d. See %s.' % (exit_code, LOG))

    def write_temp_config(self) -> str:
        descriptor, path = tempfile.mkstemp(prefix='domain-join-', suffix='.conf')
        os.close(descriptor)
        config_module.save(self.config, path)
        return path

    def run_cli(self) -> int:
        cli = find_cli()
        temp_config = self.write_temp_config()
        try:
            save = self.run_pkexec([
                cli, '--config', temp_config, '--save-config', CONFIG_PATH,
            ], None)
            if save != OK:
                return save
            return self.run_pkexec([
                cli, '--config', CONFIG_PATH, '--password-fd', '0',
            ], self.password.encode())
        finally:
            try:
                os.unlink(temp_config)
            except OSError:
                pass

    def run_pkexec(self, command: List[str], stdin: Optional[bytes]) -> int:
        process = subprocess.run(
            ['pkexec'] + command,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if process.stdout:
            with open(LOG, 'ab') as log:
                log.write(process.stdout)
        return process.returncode


def main() -> int:
    app = QApplication(sys.argv)
    form = DomainJoinGui()
    form.show()
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
