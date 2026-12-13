"""Local OS locks, released by the OS on process death. No lock-file deletion."""
import os
import time
from .errors import JournalError


class ProcessLease:
    def __init__(self, path):
        self.path = os.path.realpath(os.path.abspath(path))
        self.handle = None

    def acquire(self, timeout_s=0):
        if self.handle is not None:
            raise JournalError("LOCK_ALREADY_HELD")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        handle = open(self.path, "a+b")
        deadline = time.monotonic() + max(0, timeout_s)
        if os.name == "nt" and os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"0"); handle.flush()
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    handle.close()
                    raise JournalError("CONTROL_LOCK_UNAVAILABLE: another local writer or filesystem error") from exc
                time.sleep(min(.002, remaining))
        self.handle = handle
        return self

    def release(self):
        handle, self.handle = self.handle, None
        if handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0); msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
