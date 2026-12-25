#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

"""Idempotent, reversible edits of configuration files.

Two kinds of files are managed:

* **Owned files** are written completely by this tool (``/etc/sssd/sssd.conf``,
  ``/etc/krb5.conf`` ...). When a feature is disabled later, the file is
  restored from the backup directory, or removed if it did not exist before.
* **Shared files** already contain unrelated configuration
  (``/etc/ssh/sshd_config`` ...). Changes are wrapped in BEGIN/END marker
  blocks so they can be updated in place or removed again.

Every write goes through :class:`ManagedFiles`, which honours ``dry_run`` and
``check`` mode, tracks drift, and records which files belong to which feature
so disabled features can be reverted on a later run.
"""

import logging
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from typing import Callable, Dict, Iterator, List, Optional, Tuple

userinfo_logger = logging.getLogger('userinfo')

BEGIN_TEMPLATE = '# BEGIN UCS domain join ({key})'
END_TEMPLATE = '# END UCS domain join ({key})'


def _markers(key: str) -> Tuple[str, str]:
    return BEGIN_TEMPLATE.format(key=key), END_TEMPLATE.format(key=key)


def _atomic_write(path: str, content: str) -> None:
    """Atomically replace *path* with *content*, preserving its mode and owner.

    ``tempfile.mkstemp`` creates files with mode 0600. Writing through a temp
    file and ``os.replace``-ing it would silently downgrade a shared file such
    as ``/etc/nsswitch.conf`` to root-only, which breaks name lookups for every
    normal user (glibc then cannot read the file and never consults SSSD). Copy
    the existing file's mode and ownership onto the temp file before the swap;
    for a new file fall back to 0644.
    """
    directory = os.path.dirname(path) or '.'
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)

    try:
        existing_stat = os.stat(path)
        mode = stat.S_IMODE(existing_stat.st_mode)
        uid, gid = existing_stat.st_uid, existing_stat.st_gid
    except OSError:
        mode, uid, gid = 0o644, None, None

    descriptor, temporary_path = tempfile.mkstemp(prefix='.domain-join-', dir=directory)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.chmod(temporary_path, mode)
        if uid is not None and gid is not None and os.geteuid() == 0:
            try:
                os.chown(temporary_path, uid, gid)
            except OSError:
                pass
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise


def read(path: str) -> str:
    try:
        with open(path, encoding='utf-8') as handle:
            return handle.read()
    except OSError:
        return ''


def block_pattern(key: str) -> 're.Pattern[str]':
    begin, end = _markers(key)
    return re.compile(r'%s\n.*?%s\n?' % (re.escape(begin), re.escape(end)), re.DOTALL)


def block_text(key: str, lines: List[str]) -> str:
    begin, end = _markers(key)
    return '%s\n%s\n%s\n' % (begin, '\n'.join(lines), end)


def has_block(path: str, key: str) -> bool:
    return bool(block_pattern(key).search(read(path)))


def block_matches(path: str, key: str, lines: List[str]) -> bool:
    match = block_pattern(key).search(read(path))
    if not match:
        return False
    return match.group(0).rstrip('\n') == block_text(key, lines).rstrip('\n')


def _strip_bare_lines(content: str, lines: List[str]) -> str:
    """Remove lines outside any marker block that exactly match *lines*.

    Older versions of this tool appended raw directives (e.g.
    ``AuthorizedKeysCommand ...``) without BEGIN/END markers. When a marker
    block is added on top, those bare lines must be removed or sshd/nsswitch
    would end up with duplicate directives.
    """
    wanted = {line for line in lines}
    kept = []
    for line in content.splitlines(keepends=True):
        if line.rstrip('\n') in wanted:
            continue
        kept.append(line)
    return ''.join(kept)


def apply_block(content: str, key: str, lines: List[str]) -> str:
    """Return *content* with the marker block *key* set to *lines*.

    If a block already exists it is replaced in place; any bare (legacy,
    marker-less) copies of the same lines outside the block are removed.
    Otherwise bare copies are removed first and the block is appended. The
    result is stable: applying it twice is a no-op.
    """
    block = block_text(key, lines)
    pattern = block_pattern(key)
    match = pattern.search(content)
    if match:
        before = _strip_bare_lines(content[:match.start()], lines)
        after = _strip_bare_lines(content[match.end():], lines)
        return before + block + after
    content = _strip_bare_lines(content, lines)
    if content and not content.endswith('\n'):
        content += '\n'
    if content:
        content += '\n'
    return content + block


def backup_relative_path(path: str) -> str:
    return path.lstrip('/')


class ManagedFiles:
    """Apply changes while respecting dry-run/check mode and tracking drift."""

    def __init__(self, dry_run: bool = False, check_only: bool = False) -> None:
        self.dry_run = dry_run
        self.check_only = check_only
        self.changes: List[str] = []
        self._changed: List[str] = []
        self._feature = 'base'
        self._entries: Dict[str, List[Dict[str, str]]] = {}
        # Intended mode for each file this run touches. Shared files (rewritten
        # in place) default to 0644 so a normal user's glibc can read them (a
        # 0600 /etc/nsswitch.conf makes 'id' fail even when SSSD is healthy);
        # owned files record the explicit mode they were written with.
        self.expected_modes: Dict[str, int] = {}

    @property
    def read_only(self) -> bool:
        return self.dry_run or self.check_only

    @property
    def changed(self) -> bool:
        return bool(self._changed)

    def changed_paths(self) -> List[str]:
        return list(dict.fromkeys(self._changed))

    @contextmanager
    def feature(self, name: str) -> Iterator[None]:
        previous = self._feature
        self._feature = name
        self._entries.setdefault(name, [])
        try:
            yield
        finally:
            self._feature = previous

    def export_entries(self) -> Dict[str, List[Dict[str, str]]]:
        return {feature: list(entries) for feature, entries in self._entries.items() if entries}

    def _record_entry(self, kind: str, path: str, key: str = '', backup: str = '') -> None:
        entry = {'kind': kind, 'path': path}
        if key:
            entry['key'] = key
        if backup:
            entry['backup'] = backup
        entries = self._entries.setdefault(self._feature, [])
        if entry not in entries:
            entries.append(entry)

    def _record(self, path: str, description: str) -> None:
        self.changes.append(description)
        self._changed.append(path)
        userinfo_logger.info('%s%s', '[dry-run] ' if self.dry_run else '', description)

    def want_mode(self, path: str, mode: int) -> None:
        """Record the intended mode for *path* (used by --check and apply)."""
        self.expected_modes[path] = mode

    def _ensure_mode(self, path: str, mode: int) -> bool:
        """Set *path*'s mode to *mode* if it differs; return whether it changed.

        In check/dry-run mode this records drift but changes nothing.
        """
        try:
            current = stat.S_IMODE(os.stat(path).st_mode)
        except OSError:
            return False
        if current == mode:
            return False
        self._record(path, 'Fix permissions on %s (%s -> %s)' % (path, oct(current), oct(mode)))
        if self.read_only:
            return True
        try:
            os.chmod(path, mode)
        except OSError as exc:
            userinfo_logger.warning('Could not set mode %s on %s: %s', oct(mode), path, exc)
            return False
        return True

    def check_modes(self) -> bool:
        """Verify each touched file still has its intended mode.

        This catches drift the content comparison misses: e.g. a shared file that
        is byte-for-byte correct but was chmodded 0600, which makes glibc skip
        it for normal users. Records drift (and, outside check mode, fixes it).
        """
        drift = False
        for path, mode in self.expected_modes.items():
            if self._ensure_mode(path, mode):
                drift = True
        return drift

    def write_block(self, path: str, key: str, lines: List[str]) -> bool:
        """Create or update the marker block *key* in *path*.

        Drift is decided by comparing the *resulting* file, so a legacy bare
        copy of the same lines counts as drift once (it gets folded into the
        block) and is then stable.
        """
        content = read(path)
        new_content = apply_block(content, key, lines)
        self._record_entry('block', path, key)
        self.want_mode(path, 0o644)
        if new_content == content:
            return False
        self._record(path, 'Update %s block in %s' % (key, path))
        if self.read_only:
            return True
        _atomic_write(path, new_content)
        return True

    def remove_block(self, path: str, key: str) -> bool:
        """Remove the marker block *key* from *path* if present."""
        content = read(path)
        if not block_pattern(key).search(content):
            return False
        self.want_mode(path, 0o644)
        self._record(path, 'Remove %s block from %s' % (key, path))
        if self.read_only:
            return True
        _atomic_write(path, block_pattern(key).sub('', content))
        return True

    def write_file(
        self,
        path: str,
        content: str,
        mode: int = 0o644,
        description: Optional[str] = None,
        backup: str = '',
    ) -> bool:
        """Write a fully owned file, unless it already has the wanted content.

        The intended mode is recorded so that ``check_modes`` can verify it on
        later runs (a wrong mode, e.g. a 0600 ``/etc/nsswitch.conf``, breaks name
        lookups even when the content is correct). The mode is enforced on write
        and re-checked by ``check_modes``.
        """
        self._record_entry('file', path, backup=backup)
        self.want_mode(path, mode)
        existing = read(path)
        if existing == content:
            return False
        self._record(path, description or 'Write %s' % (path,))
        if self.read_only:
            return True
        _atomic_write(path, content)
        os.chmod(path, mode)
        return True

    def append_once(self, path: str, line: str, description: Optional[str] = None) -> bool:
        """Append *line* to *path* only if an identical line is not present."""
        self.want_mode(path, 0o644)
        content = read(path)
        if line in content.splitlines():
            return False
        self._record(path, description or 'Add line to %s' % (path,))
        if self.read_only:
            return True
        if content and not content.endswith('\n'):
            content += '\n'
        _atomic_write(path, content + line + '\n')
        return True

    def replace_line(self, path: str, pattern: str, replacement: str, description: Optional[str] = None) -> bool:
        """Rewrite lines matching *pattern* to *replacement* (single line)."""
        content = read(path)
        regex = re.compile(pattern, re.MULTILINE)
        if regex.search(content):
            new_content = regex.sub(replacement, content)
        else:
            new_content = content + ('' if not content or content.endswith('\n') else '\n') + replacement + '\n'
        self.want_mode(path, 0o644)
        if new_content == content:
            return False
        self._record(path, description or 'Update %s' % (path,))
        if self.read_only:
            return True
        _atomic_write(path, new_content)
        return True

    def remove_line(self, path: str, line: str, description: Optional[str] = None) -> bool:
        content = read(path)
        lines = content.splitlines(keepends=True)
        if not any(existing.rstrip('\n') == line for existing in lines):
            return False
        self._record(path, description or 'Remove line from %s' % (path,))
        if self.read_only:
            return True
        kept = [existing for existing in lines if existing.rstrip('\n') != line]
        _atomic_write(path, ''.join(kept))
        return True

    def rewrite(
        self,
        path: str,
        transform: 'Callable[[str], str]',
        description: Optional[str] = None,
    ) -> bool:
        """Apply *transform* to the current content of *path* and write it back."""
        self.want_mode(path, 0o644)
        content = read(path)
        new_content = transform(content)
        if new_content == content:
            return False
        self._record(path, description or 'Update %s' % (path,))
        if self.read_only:
            return True
        _atomic_write(path, new_content)
        return True

    def install_copy(
        self,
        source: str,
        destination: str,
        mode: int = 0o644,
        description: Optional[str] = None,
        backup: str = '',
    ) -> bool:
        """Copy *source* to *destination* unless the content already matches."""
        self._record_entry('file', destination, backup=backup or destination)
        self.want_mode(destination, mode)
        try:
            with open(source, 'rb') as handle:
                wanted = handle.read()
        except OSError as exc:
            raise FileNotFoundError('cannot read %s: %s' % (source, exc))
        try:
            with open(destination, 'rb') as handle:
                existing = handle.read()
        except OSError:
            existing = None
        if existing == wanted:
            return False
        self._record(destination, description or 'Install %s' % (destination,))
        if self.read_only:
            return True
        directory = os.path.dirname(destination) or '.'
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        descriptor, temporary_path = tempfile.mkstemp(prefix='.domain-join-', dir=directory)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(wanted)
            os.chmod(temporary_path, mode)
            os.replace(temporary_path, destination)
        except BaseException:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise
        return True

    def remove_file(self, path: str, description: Optional[str] = None) -> bool:
        if not os.path.exists(path) and not os.path.islink(path):
            return False
        self._record(path, description or 'Remove %s' % (path,))
        if self.read_only:
            return True
        try:
            os.unlink(path)
        except OSError as exc:
            userinfo_logger.warning('Could not remove %s: %s', path, exc)
            return False
        return True

    def restore_from_backup(self, path: str, backup_root: str) -> bool:
        """Restore *path* from ``backup_root``/``path`` if a copy exists."""
        source = os.path.join(backup_root, backup_relative_path(path))
        if not os.path.isfile(source):
            return False
        self._record(path, 'Restore %s from %s' % (path, source))
        if self.read_only:
            return True
        directory = os.path.dirname(path) or '.'
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        with open(source, 'rb') as handle:
            data = handle.read()
        try:
            existing_stat = os.stat(path)
            mode = stat.S_IMODE(existing_stat.st_mode)
            uid, gid = existing_stat.st_uid, existing_stat.st_gid
        except OSError:
            mode, uid, gid = 0o644, None, None
        descriptor, temporary_path = tempfile.mkstemp(prefix='.domain-join-', dir=directory)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(data)
            os.chmod(temporary_path, mode)
            if uid is not None and gid is not None and os.geteuid() == 0:
                try:
                    os.chown(temporary_path, uid, gid)
                except OSError:
                    pass
            os.replace(temporary_path, path)
        except BaseException:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
            raise
        return True
