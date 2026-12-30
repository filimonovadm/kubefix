"""The only module that writes or deletes files in KUBEFIX_HOME.

The folder may hold files of the user. So every write and every removal
goes through a path without symlinks, and a file is removed or replaced
only if its content is what kubefix wrote. What is in the way raises
ForeignFiles and stays as it is.
"""

import fcntl
import json
import os
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from kubefix.errors import EnvironmentProblem, ForeignFiles

# Marks a copied folder as created by kubefix.
MARKER = '.kubefix'
ADVICE = 'Move it away or use another KUBEFIX_HOME.'


# Paths


def is_folder(path: Path) -> bool:
    """Tell a folder from a missing path. Refuse anything else."""
    return has_type(path, stat.S_ISDIR, 'a folder')


def is_file(path: Path) -> bool:
    """Tell a regular file from a missing path. Refuse anything else."""
    return has_type(path, stat.S_ISREG, 'a regular file')


def has_type(path: Path, matches: Callable[[int], bool], name: str) -> bool:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    except OSError as error:
        raise EnvironmentProblem(
            f'{path} cannot be used: {error.strerror}.') from None
    if not matches(mode):
        raise ForeignFiles(f'{path} is not {name}. {ADVICE}')
    return True


def check_parents(home: Path, path: Path) -> None:
    """Require that only real folders lead from the home to the path.

    The home itself may be reached through a symlink.
    """
    if os.path.lexists(home) and not home.is_dir():
        raise EnvironmentProblem(
            f'KUBEFIX_HOME is {home}, and that is not a folder.')
    folder = home
    for part in path.relative_to(home).parts[:-1]:
        folder /= part
        is_folder(folder)


def make_folder(home: Path, path: Path) -> None:
    check_parents(home, path / 'file')
    path.mkdir(parents=True, exist_ok=True)


def refuse_links(folder: Path) -> None:
    """Another program writes here, and it would follow a symlink."""
    if not is_folder(folder):
        return
    for parent, folders, names in os.walk(folder):
        for name in folders + names:
            path = Path(parent) / name
            if path.is_symlink():
                raise ForeignFiles(f'{path} is a symlink. {ADVICE}')


# JSON files


def encode(data: Any) -> bytes:
    return (json.dumps(data, indent=2) + '\n').encode()


def write_json(home: Path, path: Path, data: Any) -> None:
    make_folder(home, path.parent)
    is_file(path)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix='.', suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'wb') as file:
            file.write(encode(data))
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def read_json(path: Path) -> Any:
    """Return the content of the file, or None if it does not exist."""
    if not is_file(path):
        return None
    try:
        data = json.loads(path.read_bytes())
    except ValueError:
        raise EnvironmentProblem(f'{path} is damaged. {ADVICE}') from None
    if data is None:
        raise not_written(path)
    return data


def read_own(
        home: Path, path: Path, is_complete: Callable[[Any], bool]) -> Any:
    """Read a file that nobody but kubefix has written.

    Return None if it does not exist.
    """
    check_parents(home, path)
    data = read_json(path)
    if data is None:
        return None
    if not is_complete(data) or path.read_bytes() != encode(data):
        raise not_written(path)
    return data


def not_written(path: Path) -> ForeignFiles:
    return ForeignFiles(
        f'{path} was not written by kubefix, or it was changed. {ADVICE}')


def remove_file(home: Path, path: Path) -> None:
    """Remove a file whose content the caller has checked."""
    check_parents(home, path)
    if is_file(path):
        path.unlink()


# Other files


def append_line(home: Path, path: Path, line: str) -> None:
    make_folder(home, path.parent)
    if is_file(path) and path.stat().st_nlink > 1:
        raise ForeignFiles(f'{path} is a hard link. {ADVICE}')
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), 'a', encoding='utf-8') as file:
        file.write(f'{line}\n')


@contextmanager
def lock(home: Path, name: str, timeout: float) -> Iterator[None]:
    path = home / 'locks' / name
    make_folder(home, path.parent)
    is_file(path)
    deadline = time.monotonic() + timeout
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), 'w') as file:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise EnvironmentProblem(
                        'Another kubefix command is still running. Wait for '
                        'it to finish and try again.') from None
                time.sleep(0.2)
        yield


# Copied folders


def copy_folder(home: Path, source: Path, target: Path) -> None:
    """Replace an earlier copy, refuse to replace anything else."""
    remove_copy(home, source, target)
    if os.path.lexists(target):
        raise ForeignFiles(
            f'{target} holds files that kubefix did not create, or that were '
            f'changed. {ADVICE}')
    make_folder(home, target)
    (target / MARKER).touch()
    shutil.copytree(source, target, dirs_exist_ok=True)


def remove_copy(home: Path, source: Path, target: Path) -> None:
    """Remove the unchanged files of a copy. Everything else stays."""
    check_parents(home, target)
    marker = target / MARKER
    if not is_real(target, stat.S_ISDIR) or not has_content(marker, b''):
        return
    for path in sorted(source.rglob('*'), reverse=True):
        copy = target / path.relative_to(source)
        if any(
                not is_real(parent, stat.S_ISDIR)
                for parent in copy.parents
                if parent.is_relative_to(target)):
            continue
        if path.is_file():
            if has_content(copy, path.read_bytes()):
                copy.unlink()
        elif is_real(copy, stat.S_ISDIR):
            remove_empty(copy)
    marker.unlink()
    remove_empty(target)


def is_real(path: Path, matches: Callable[[int], bool]) -> bool:
    """Compare the type of the path itself and follow no symlink."""
    try:
        return matches(path.lstat().st_mode)
    except OSError:
        return False


def has_content(path: Path, content: bytes) -> bool:
    return is_real(path, stat.S_ISREG) and path.read_bytes() == content


def remove_empty(folder: Path) -> None:
    with suppress(OSError):
        folder.rmdir()
