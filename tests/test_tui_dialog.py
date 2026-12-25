# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the dialog/whiptail wrapper's terminal I/O contract.

The wrapper must draw the widget on the terminal and capture only the result
(via ``--output-fd`` for dialog, stderr for whiptail). Piping both streams made
the UI invisible and looked like a hang, so these tests pin the behaviour with
fake binaries that mimic the real stream split.
"""

import os
import stat

import pytest

from univention_domain_join import tui

DIALOG_FAKE = """#!/bin/sh
outfd=1
if [ "$1" = "--output-fd" ]; then outfd="$2"; shift 2; fi
box=""
for a in "$@"; do
  case "$a" in
    --inputbox|--passwordbox|--checklist|--yesno|--msgbox|--menu) box="$a"; break;;
  esac
done
case "$box" in
  --inputbox) printf 'typed\\n' >&"$outfd" ;;
  --passwordbox) printf 'secret\\n' >&"$outfd" ;;
  --checklist) printf '"ssh" "sudo"\\n' >&"$outfd" ;;
  --yesno|--msgbox) exit 0 ;;
esac
exit 0
"""

WHIPTAIL_FAKE = """#!/bin/sh
echo UI >&1
box=""
for a in "$@"; do
  case "$a" in
    --inputbox|--passwordbox|--checklist|--yesno|--msgbox|--menu) box="$a"; break;;
  esac
done
case "$box" in
  --inputbox) printf 'wt-typed\\n' >&2 ;;
  --passwordbox) printf 'wt-secret\\n' >&2 ;;
  --checklist) printf '"ssh" "sudo"\\n' >&2 ;;
  --yesno|--msgbox) exit 0 ;;
esac
exit 0
"""


def _install(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(tmp_path)


def test_dialog_captures_result_not_ui(tmp_path, monkeypatch):
    bindir = _install(tmp_path, 'dialog', DIALOG_FAKE)
    monkeypatch.setenv('PATH', bindir + os.pathsep + os.environ['PATH'])
    dialog = tui.Dialog()
    assert dialog.binary == 'dialog'
    assert dialog.inputbox('domain:', default='example.com') == 'typed'
    assert dialog.checklist('pick', [('ssh', 'SSH', True), ('sudo', 'sudo', False)]) == ['ssh', 'sudo']
    assert dialog.yesno('ok?') is True


def test_dialog_passwordbox(tmp_path, monkeypatch):
    bindir = _install(tmp_path, 'dialog', DIALOG_FAKE)
    monkeypatch.setenv('PATH', bindir + os.pathsep + os.environ['PATH'])
    assert tui.Dialog().inputbox('pw:', password=True) == 'secret'


def test_whiptail_fallback_uses_stderr(tmp_path, monkeypatch):
    bindir = _install(tmp_path, 'whiptail', WHIPTAIL_FAKE)
    # Hide any real dialog so the whiptail path is chosen.
    monkeypatch.setenv('PATH', bindir + os.pathsep + '/usr/bin' + os.pathsep + '/bin')
    monkeypatch.setattr(tui.shutil, 'which', lambda name: bindir + '/whiptail' if name == 'whiptail' else None)
    dialog = tui.Dialog()
    assert dialog.binary == 'whiptail'
    assert dialog.inputbox('domain:') == 'wt-typed'
    assert dialog.checklist('pick', [('ssh', 'SSH', True)]) == ['ssh', 'sudo']


def test_cancel_raises_keyboard_interrupt(tmp_path, monkeypatch):
    cancel = tmp_path / 'dialog'
    cancel.write_text('#!/bin/sh\nexit 255\n')
    cancel.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    with pytest.raises(KeyboardInterrupt):
        tui.Dialog().yesno('ok?')


def test_no_dialog_available(monkeypatch):
    monkeypatch.setattr(tui.shutil, 'which', lambda name: None)
    with pytest.raises(tui.DialogError):
        tui.Dialog()
