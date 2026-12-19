"""Bounded metadata cache, one instance per local business project."""

import subprocess
from threading import Lock
from time import monotonic


class ProjectIndex:
    def __init__(self, load):
        self._lock = Lock()
        self._reader = load
        self._root = self._data = None
        self._until = 0

    def invalidate(self):
        with self._lock:
            self._until = 0

    def get(self, root):
        with self._lock:
            if self._root != root or monotonic() >= self._until:
                try:
                    self._data = self._reader(root)
                except (OSError, ValueError, subprocess.SubprocessError):
                    self._data = None
                self._root = root
                self._until = monotonic() + (60 if self._data is not None else 15)
            return self._data
