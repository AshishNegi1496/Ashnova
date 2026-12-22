"""Only one worker at a time. The operating system frees the lock if the worker dies."""
import sys
from pathlib import Path


class AlreadyRunning(Exception):
    pass


def hold(path: Path):
    """Return an open file that holds the lock for as long as it stays open."""
    file = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        file.close()
        raise AlreadyRunning("Another worker is already running.") from error
    return file
