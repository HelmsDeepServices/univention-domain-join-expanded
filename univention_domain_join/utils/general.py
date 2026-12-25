#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2017-2025 Univention GmbH
# SPDX-License-Identifier: AGPL-3.0-only

import errno
import fcntl
import os
import socket
import subprocess
from contextlib import contextmanager
from functools import wraps
from shlex import quote
from typing import Any, Callable, Iterator, List, TypeVar, Union, cast

F = TypeVar('F', bound=Callable[..., Any])

LOCK_PATH = '/run/lock/univention-domain-join-expanded.lock'


class LockError(Exception):
    pass


def execute_as_root(func: F) -> F:
    """Temporarily switch to uid 0 for *func*.

    The packaged tools run as root already (pkexec/sudo), so this is a no-op in
    that case. It is kept so the tools can still be started as an unprivileged
    user during development.
    """
    @wraps(func)
    def root_wrapper(*args: Any, **kwargs: Any) -> Any:
        if os.getuid() == 0:
            return func(*args, **kwargs)
        (ruid, euid, suid) = os.getresuid()
        try:
            os.setresuid(0, 0, suid)
        except OSError:
            # Not privileged and not setuid-root: run unprivileged. This keeps
            # dry-run and unit tests usable without root; real runs go through
            # pkexec/sudo and are already uid 0.
            return func(*args, **kwargs)
        try:
            return_value = func(*args, **kwargs)
        finally:
            os.setresuid(ruid, euid, suid)
        return return_value
    return cast(F, root_wrapper)


@contextmanager
def exclusive_lock(path: str = LOCK_PATH) -> Iterator[None]:
    """Hold an exclusive, non-blocking ``flock`` for the duration of the block."""
    directory = os.path.dirname(path)
    if directory:
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            if exc.errno != errno.EEXIST:
                raise
    handle = open(path, 'a+')
    try:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise LockError('Another domain join process is already running (lock %s).' % (path,))
        handle.seek(0)
        handle.truncate()
        handle.write('%d\n' % (os.getpid(),))
        handle.flush()
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def name_is_resolvable(name: str) -> bool:
    try:
        return bool(socket.getaddrinfo(name, 22, socket.AF_UNSPEC, socket.SOCK_STREAM, socket.IPPROTO_TCP))
    except Exception:
        return False


def ssh(username: str, password: str, hostname: str, command: Union[str, List[str]], **kwargs: Any) -> subprocess.Popen:
    cmd = [
        "sshpass",
        "-e",  # Password is passed as env-var "SSHPASS"
        "ssh",
        "-F", "none",
        # "-o", "BatchMode=yes",  # conflicts with `sshpass`
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-l", username,
        hostname,
        command if isinstance(command, str) else " ".join(quote(arg) for arg in command),
    ]
    env = dict(kwargs.pop("env", os.environ), SSHPASS=password)
    proc = subprocess.Popen(cmd, env=env, **kwargs)
    return proc
