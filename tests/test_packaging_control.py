# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Guard the deb control relationships that replace the official packages.

These relationships are easy to break silently; the tests pin the intent:
our packages must replace the whole official set, and the versioned Breaks must
only target the official (epoch 0) packages, never our own (epoch 1).
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

CONTROLS = {
    'lib': ROOT / 'packaging/lib/debian/control',
    'cli': ROOT / 'packaging/cli/debian/control',
    'gui': ROOT / 'packaging/gui/debian/control',
    'tui': ROOT / 'packaging/tui/debian/control',
}


def _fields(text):
    fields = {}
    for line in text.splitlines():
        if not line.strip() or line[0] in ' \t':
            continue
        key, _, value = line.partition(':')
        fields[key.strip()] = value.strip()
    return fields


@pytest.mark.parametrize('name', list(CONTROLS))
def test_no_comments_in_control(name):
    # deb822 control files have no comment syntax; a '#' line breaks parsing.
    for line in CONTROLS[name].read_text().splitlines():
        assert not line.lstrip().startswith('#'), '%s has a comment: %r' % (name, line)


def test_lib_replaces_official_python_module_and_pulls_dependents():
    f = _fields(CONTROLS['lib'].read_text())
    assert f['Provides'] == 'python3-univention-domain-join'
    assert f['Conflicts'] == 'python3-univention-domain-join'
    assert f['Replaces'] == 'python3-univention-domain-join'
    # Breaks the official GUI and CLI so nothing keeps a dangling dependency on
    # the official python3 module.
    breaks = f['Breaks']
    assert 'univention-domain-join-cli (<< 1:0~)' in breaks
    assert 'univention-domain-join (<< 1:0~)' in breaks


def test_cli_replaces_official_cli_and_breaks_official_gui():
    f = _fields(CONTROLS['cli'].read_text())
    assert f['Provides'] == 'univention-domain-join-cli'
    assert f['Conflicts'] == 'univention-domain-join-cli'
    assert f['Replaces'] == 'univention-domain-join-cli'
    # Removing the official CLI leaves the official GUI with a dangling dep, so
    # break it too (versioned: only epoch-0 official, never our epoch-1 GUI).
    assert f['Breaks'] == 'univention-domain-join (<< 1:0~)'


def test_gui_replaces_official_gui():
    f = _fields(CONTROLS['gui'].read_text())
    assert f['Provides'] == 'univention-domain-join'
    assert f['Conflicts'] == 'univention-domain-join'
    assert f['Replaces'] == 'univention-domain-join'


def test_tui_does_not_claim_official_names():
    f = _fields(CONTROLS['tui'].read_text())
    # The TUI is a new addition; it must not Provide/Conflicts official names.
    for key in ('Provides', 'Conflicts', 'Replaces', 'Breaks'):
        assert key not in f
