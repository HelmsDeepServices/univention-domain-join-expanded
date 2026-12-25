# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the dialog/whiptail wrapper's terminal I/O contract.

The wrapper must draw the widget on the terminal and capture only the result
(via ``--output-fd`` for dialog, stderr for whiptail). Piping both streams made
the UI invisible and looked like a hang, so these tests pin the behaviour with
fake binaries that mimic the real stream split.

The fakes are written in Python (not shell) so the tests behave identically
regardless of whether /bin/sh is bash or dash.
"""

import os
import sys

import pytest

from univention_domain_join import tui

# A fake dialog: parse --output-fd, "draw" on stdout, write the widget result to
# the requested fd, and exit 0.
DIALOG_FAKE = r'''#!{python}
import os, sys
args = sys.argv[1:]
outfd = 1
if len(args) >= 2 and args[0] == '--output-fd':
    outfd = int(args[1])
    args = args[2:]
box = ''
for a in args:
    if a in ('--inputbox', '--passwordbox', '--checklist', '--yesno', '--msgbox', '--menu'):
        box = a
        break
sys.stdout.write('FAKE-DIALOG-UI\n')
sys.stdout.flush()
if box == '--inputbox':
    result = 'typed\n'
elif box == '--passwordbox':
    result = 'secret\n'
elif box == '--checklist':
    result = '"ssh" "sudo"\n'
elif box in ('--yesno', '--msgbox'):
    sys.exit(0)
else:
    result = 'x\n'
os.write(outfd, result.encode())
sys.exit(0)
'''

# A fake whiptail: "draw" on stdout, write the result to stderr, exit 0.
WHIPTAIL_FAKE = r'''#!{python}
import sys
args = sys.argv[1:]
box = ''
for a in args:
    if a in ('--inputbox', '--passwordbox', '--checklist', '--yesno', '--msgbox', '--menu'):
        box = a
        break
sys.stdout.write('FAKE-WHIPTAIL-UI\n')
sys.stdout.flush()
if box == '--inputbox':
    result = 'wt-typed\n'
elif box == '--passwordbox':
    result = 'wt-secret\n'
elif box == '--checklist':
    result = '"ssh" "sudo"\n'
elif box in ('--yesno', '--msgbox'):
    sys.exit(0)
else:
    result = 'x\n'
sys.stderr.write(result)
sys.exit(0)
'''


def _install(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body.format(python=sys.executable))
    path.chmod(0o755)
    return str(tmp_path)


def test_dialog_captures_result_not_ui(tmp_path, monkeypatch):
    bindir = _install(tmp_path, 'dialog', DIALOG_FAKE)
    monkeypatch.setenv('PATH', bindir + os.pathsep + os.environ.get('PATH', ''))
    dialog = tui.Dialog()
    assert dialog.binary == 'dialog'
    assert dialog.inputbox('domain:', default='example.com') == 'typed'
    assert dialog.checklist('pick', [('ssh', 'SSH', True), ('sudo', 'sudo', False)]) == ['ssh', 'sudo']
    assert dialog.yesno('ok?') is True


def test_dialog_passwordbox(tmp_path, monkeypatch):
    bindir = _install(tmp_path, 'dialog', DIALOG_FAKE)
    monkeypatch.setenv('PATH', bindir + os.pathsep + os.environ.get('PATH', ''))
    assert tui.Dialog().inputbox('pw:', password=True) == 'secret'


def test_whiptail_fallback_uses_stderr(tmp_path, monkeypatch):
    bindir = _install(tmp_path, 'whiptail', WHIPTAIL_FAKE)
    # Force the whiptail path regardless of what is installed on the runner, and
    # make the bare name resolvable by the subprocess.
    monkeypatch.setenv('PATH', bindir + os.pathsep + os.environ.get('PATH', ''))
    monkeypatch.setattr(
        tui.shutil, 'which',
        lambda name: os.path.join(bindir, 'whiptail') if name == 'whiptail' else None,
    )
    dialog = tui.Dialog()
    assert dialog.binary == 'whiptail'
    assert dialog.inputbox('domain:') == 'wt-typed'
    assert dialog.checklist('pick', [('ssh', 'SSH', True)]) == ['ssh', 'sudo']


def test_cancel_raises_keyboard_interrupt(tmp_path, monkeypatch):
    cancel = tmp_path / 'dialog'
    cancel.write_text('#!%s\nimport sys\nsys.exit(255)\n' % sys.executable)
    cancel.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ.get('PATH', ''))
    with pytest.raises(KeyboardInterrupt):
        tui.Dialog().yesno('ok?')


def test_no_dialog_available(monkeypatch):
    monkeypatch.setattr(tui.shutil, 'which', lambda name: None)
    with pytest.raises(tui.DialogError):
        tui.Dialog()
