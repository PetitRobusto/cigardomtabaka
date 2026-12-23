"""Reuse the scheduler's open file description across both CLI stages."""
import fcntl
import os
from contextlib import contextmanager


@contextmanager
def run_lock(status_file):
    path = status_file + '.lock'
    if os.environ.get('PRICE_PIPELINE_LOCK') == '9':
        if not os.path.samefile(9, path):
            raise RuntimeError('Unexpected pipeline lock')
        lock = os.fdopen(os.dup(9), 'a')
    else:
        lock = open(path, 'a')
    with lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
