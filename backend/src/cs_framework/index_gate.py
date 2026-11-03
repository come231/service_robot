"""Concurrent reads, exclusive index replacement; fail visibly during replacement."""
from contextlib import contextmanager
from threading import Lock


class IndexBusy(RuntimeError):
    pass


class IndexGate:
    def __init__(self):
        self._lock = Lock()
        self._readers = 0
        self._writing = False

    @contextmanager
    def read(self):
        with self._lock:
            if self._writing:
                raise IndexBusy("Knowledge index is being replaced")
            self._readers += 1
        try:
            yield
        finally:
            with self._lock:
                self._readers -= 1

    @contextmanager
    def write(self):
        with self._lock:
            if self._writing or self._readers:
                raise IndexBusy("Knowledge index is busy; retry later")
            self._writing = True
        try:
            yield
        finally:
            with self._lock:
                self._writing = False
