# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for marker-based, idempotent and reversible file management."""

import os

from univention_domain_join.utils import managed


def test_block_write_is_idempotent(tmp_path):
    path = str(tmp_path / 'sshd_config')
    with open(path, 'w') as handle:
        handle.write('Port 22\n')
    lines = ['AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh', 'AuthorizedKeysCommandUser root']

    first = managed.ManagedFiles()
    with first.feature('ssh'):
        assert first.write_block(path, 'ssh', lines) is True
    assert first.changed is True

    second = managed.ManagedFiles()
    with second.feature('ssh'):
        assert second.write_block(path, 'ssh', lines) is False
    assert second.changed is False


def test_block_is_reversible(tmp_path):
    path = str(tmp_path / 'sshd_config')
    with open(path, 'w') as handle:
        handle.write('Port 22\n')

    writer = managed.ManagedFiles()
    with writer.feature('ssh'):
        writer.write_block(path, 'ssh', ['AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh'])

    remover = managed.ManagedFiles()
    with remover.feature('ssh'):
        assert remover.remove_block(path, 'ssh') is True
    assert 'UCS domain join' not in open(path).read()
    assert 'Port 22' in open(path).read()


def test_dry_run_does_not_touch_disk(tmp_path):
    path = str(tmp_path / 'file')
    with open(path, 'w') as handle:
        handle.write('original\n')

    files = managed.ManagedFiles(dry_run=True)
    with files.feature('x'):
        assert files.write_block(path, 'x', ['line']) is True
    assert open(path).read() == 'original\n'
    assert files.changed is True


def test_check_reports_drift_without_writing(tmp_path):
    path = str(tmp_path / 'file')
    with open(path, 'w') as handle:
        handle.write('original\n')

    files = managed.ManagedFiles(check_only=True)
    with files.feature('x'):
        assert files.write_block(path, 'x', ['line']) is True
    assert open(path).read() == 'original\n'
    assert files.changed_paths() == [path]


def test_entries_are_grouped_by_feature(tmp_path):
    path = str(tmp_path / 'file')
    with open(path, 'w') as handle:
        handle.write('')

    files = managed.ManagedFiles()
    with files.feature('a'):
        files.write_block(path, 'a', ['one'])
    with files.feature('b'):
        files.write_block(path, 'b', ['two'])

    entries = files.export_entries()
    assert set(entries) == {'a', 'b'}
    assert entries['a'][0]['key'] == 'a'


def test_append_once_is_idempotent(tmp_path):
    path = str(tmp_path / 'group.conf')
    with open(path, 'w') as handle:
        handle.write('existing\n')
    line = '*;*;*;Al0000-2400;audio,cdrom'

    files = managed.ManagedFiles()
    assert files.append_once(path, line) is True
    assert files.append_once(path, line) is False
    assert open(path).read().count(line) == 1


def test_rewrite_is_a_noop_when_unchanged(tmp_path):
    path = str(tmp_path / 'nsswitch.conf')
    with open(path, 'w') as handle:
        handle.write('sudoers: files sss\n')

    def add_sss(content):
        return content.replace('sudoers: files\n', 'sudoers: files sss\n')

    files = managed.ManagedFiles()
    assert files.rewrite(path, add_sss) is False
    assert files.changed is False


def test_restore_from_backup(tmp_path):
    backup_root = tmp_path / 'backup'
    backup_root.mkdir()
    target = tmp_path / 'etc' / 'sssd.conf'
    target.parent.mkdir()
    target.write_text('current\n')
    # Backups mirror the absolute path of the original file, minus the leading '/'.
    source = backup_root / str(target).lstrip('/')
    source.parent.mkdir(parents=True)
    source.write_text('backup\n')

    files = managed.ManagedFiles()
    assert files.restore_from_backup(str(target), str(backup_root)) is True
    assert target.read_text() == 'backup\n'


def test_restore_from_backup_missing_source(tmp_path):
    files = managed.ManagedFiles()
    target = tmp_path / 'etc' / 'sssd.conf'
    target.parent.mkdir()
    target.write_text('current\n')
    assert files.restore_from_backup(str(target), str(tmp_path / 'empty')) is False
    assert target.read_text() == 'current\n'


def test_mode_only_difference_is_not_drift(tmp_path):
    path = str(tmp_path / 'sssd.conf')
    with open(path, 'w') as handle:
        handle.write('content\n')
    # Another tool (e.g. sssd or a package) tightened the mode.
    os.chmod(path, 0o640)

    files = managed.ManagedFiles(check_only=True)
    assert files.write_file(path, 'content\n', mode=0o600) is False
    assert files.changed is False


def test_content_change_is_drift_even_with_matching_mode(tmp_path):
    path = str(tmp_path / 'sssd.conf')
    with open(path, 'w') as handle:
        handle.write('old\n')
    os.chmod(path, 0o600)

    files = managed.ManagedFiles()
    assert files.write_file(path, 'new\n', mode=0o600) is True
    assert open(path).read() == 'new\n'
    assert oct(os.stat(path).st_mode & 0o777) == '0o600'


def test_legacy_bare_lines_are_folded_into_block(tmp_path):
    """Old script appended raw directives without markers; adopt must not duplicate them."""
    path = str(tmp_path / 'sshd_config')
    with open(path, 'w') as handle:
        handle.write(
            'Subsystem sftp /usr/libexec/openssh/sftp-server\n\n'
            'AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh\n'
            'AuthorizedKeysCommandUser root\n'
        )
    lines = ['AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh', 'AuthorizedKeysCommandUser root']

    files = managed.ManagedFiles()
    with files.feature('ssh'):
        assert files.write_block(path, 'ssh', lines) is True

    content = open(path).read()
    assert content.count('AuthorizedKeysCommand ') == 1
    assert '# BEGIN UCS domain join (ssh)' in content


def test_legacy_migration_is_idempotent(tmp_path):
    path = str(tmp_path / 'sshd_config')
    with open(path, 'w') as handle:
        handle.write('AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh\n')
    lines = ['AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh']

    first = managed.ManagedFiles()
    with first.feature('ssh'):
        assert first.write_block(path, 'ssh', lines) is True
    second = managed.ManagedFiles()
    with second.feature('ssh'):
        assert second.write_block(path, 'ssh', lines) is False
    assert second.changed is False


def test_stale_bare_line_outside_existing_block_is_removed(tmp_path):
    path = str(tmp_path / 'sshd_config')
    with open(path, 'w') as handle:
        handle.write(
            'AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh\n'
            '# BEGIN UCS domain join (ssh)\n'
            'AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh\n'
            '# END UCS domain join (ssh)\n'
        )
    files = managed.ManagedFiles()
    with files.feature('ssh'):
        files.write_block(path, 'ssh', ['AuthorizedKeysCommand /usr/local/bin/ldap-keys.sh'])
    content = open(path).read()
    assert content.count('AuthorizedKeysCommand ') == 1


def test_install_copy_is_idempotent_and_detects_drift(tmp_path):
    source = tmp_path / 'ldap-keys.src'
    source.write_text('#!/bin/sh\necho one\n')
    destination = tmp_path / 'ldap-keys.sh'

    files = managed.ManagedFiles()
    assert files.install_copy(str(source), str(destination), mode=0o755) is True
    assert oct(os.stat(destination).st_mode & 0o777) == '0o755'

    again = managed.ManagedFiles()
    assert again.install_copy(str(source), str(destination), mode=0o755) is False
    assert again.changed is False

    source.write_text('#!/bin/sh\necho two\n')
    drift = managed.ManagedFiles(check_only=True)
    assert drift.install_copy(str(source), str(destination), mode=0o755) is True
    assert drift.changed is True
    # check mode must not modify the destination
    assert destination.read_text() == '#!/bin/sh\necho one\n'


def test_atomic_write_preserves_existing_mode(tmp_path):
    """Shared files like /etc/nsswitch.conf must keep their mode (0644), or glibc
    cannot read them as a normal user and never consults SSSD."""
    path = tmp_path / 'nsswitch.conf'
    path.write_text('passwd: files\n')
    os.chmod(path, 0o644)

    files = managed.ManagedFiles()
    files.rewrite(str(path), lambda c: c.replace('files', 'files sss'))
    assert (os.stat(path).st_mode & 0o777) == 0o644
    assert 'sss' in path.read_text()


def test_write_block_preserves_existing_mode(tmp_path):
    path = tmp_path / 'sshd_config'
    path.write_text('Port 22\n')
    os.chmod(path, 0o644)

    files = managed.ManagedFiles()
    with files.feature('ssh'):
        files.write_block(str(path), 'ssh', ['AuthorizedKeysCommand /x'])
    assert (os.stat(path).st_mode & 0o777) == 0o644


def test_atomic_write_new_file_is_world_readable(tmp_path):
    path = tmp_path / 'new.conf'
    files = managed.ManagedFiles()
    files.rewrite(str(path), lambda c: 'created\n')
    assert (os.stat(path).st_mode & 0o777) == 0o644


def test_check_modes_detects_wrong_mode_without_changing(tmp_path):
    """A shared file can be byte-correct but chmodded 0600; --check must flag it."""
    path = tmp_path / 'nsswitch.conf'
    path.write_text('passwd: files sss\n')
    os.chmod(path, 0o600)

    files = managed.ManagedFiles(check_only=True)
    files.rewrite(str(path), lambda c: c)   # content already correct
    assert files.check_modes() is True
    assert files.changed is True
    assert (os.stat(path).st_mode & 0o777) == 0o600   # not changed in check mode


def test_check_modes_fixes_wrong_mode_on_apply(tmp_path):
    path = tmp_path / 'nsswitch.conf'
    path.write_text('passwd: files sss\n')
    os.chmod(path, 0o600)

    files = managed.ManagedFiles()
    files.rewrite(str(path), lambda c: c)
    files.check_modes()
    assert (os.stat(path).st_mode & 0o777) == 0o644


def test_check_modes_clean_when_mode_correct(tmp_path):
    path = tmp_path / 'nsswitch.conf'
    path.write_text('passwd: files sss\n')
    os.chmod(path, 0o644)

    files = managed.ManagedFiles(check_only=True)
    files.rewrite(str(path), lambda c: c)
    assert files.check_modes() is False
    assert files.changed is False


def test_write_file_enforces_mode_on_write(tmp_path):
    path = tmp_path / 'machine.secret'
    files = managed.ManagedFiles()
    files.write_file(str(path), 'secret', mode=0o400)
    assert (os.stat(path).st_mode & 0o777) == 0o400


def test_owned_files_are_not_mode_checked(tmp_path):
    # Owned files (sssd.conf, krb5.conf, ...) may legitimately be set to 0640 by
    # external tooling; --check must not flag that as drift.
    path = tmp_path / 'sssd.conf'
    files = managed.ManagedFiles()
    files.write_file(str(path), 'conf', mode=0o600)
    os.chmod(path, 0o640)  # e.g. the package or admin tightened it
    check = managed.ManagedFiles(check_only=True)
    check.write_file(str(path), 'conf', mode=0o600)
    assert check.check_modes() is False
    assert check.changed is False
