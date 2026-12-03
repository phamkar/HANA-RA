"""Background work for the GUI: a generic task runner and the PyMOL thread."""
from __future__ import annotations

import queue
import traceback

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, Signal

from ..visualization import pymol_controller as pc


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)


class Task(QRunnable):
    """Run *fn* on the thread pool; results come back as Qt signals."""

    def __init__(self, fn, *args, with_progress=False, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Signals()
        self.with_progress = with_progress
        self.cancelled = False
        self.setAutoDelete(True)

    def run(self):
        try:
            if self.with_progress:
                self.kwargs['progress'] = self._progress
                self.kwargs['cancelled'] = lambda: self.cancelled
            result = self.fn(*self.args, **self.kwargs)
        except Exception as exc:    # report, never crash the window
            self._emit(self.signals.failed, f'{exc}\n\n{traceback.format_exc(limit=4)}')
            return
        self._emit(self.signals.done, result)

    def _progress(self, k, n, msg=''):
        try:
            self.signals.progress.emit(k, n, msg)
        except RuntimeError:
            pass

    @staticmethod
    def _emit(signal, value):
        # The window may have closed while this ran; its receiver is gone then.
        try:
            signal.emit(value)
        except RuntimeError:
            pass


def submit(task):
    QThreadPool.globalInstance().start(task)
    return task


class PymolWorker(QThread):
    """Owns the PyMOL process; applies scene updates off the GUI thread.

    Jobs are keyed ('structure', 'restraints', 'selection', 'preview' ...):
    when several of one key are queued, only the newest is applied, so rapid
    edits never pile up behind a slow PyMOL.
    """
    status = Signal(str, bool)        # message, connected
    failed = Signal(str)
    finished_job = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.q = queue.Queue()
        self.client = None
        self._stop = False

    # -- called from the GUI thread ---------------------------------------
    def request(self, key, calls):
        self.q.put((key, calls))

    def connect_pymol(self):
        self.q.put(('__start__', None))

    def shutdown(self):
        self._stop = True
        self.q.put(('__stop__', None))

    # -- worker thread ----------------------------------------------------
    def _ensure(self):
        if self.client is not None and self.client.alive():
            return True
        if self.client is not None:
            self.client.stop()
        found = pc.find_pymol()
        if not found:
            self.status.emit('PyMOL not found - restraint analysis works without it; '
                             'install PyMOL (HANA\'s PyMOL button can) or set HANA_PYMOL.', False)
            self.client = None
            return False
        self.status.emit(f'Starting PyMOL ({found[1]}) ...', False)
        self.client = pc.PymolClient(found[0])
        self.client.where = found[1]
        try:
            self.client.start()
        except pc.PymolUnavailable as exc:
            self.status.emit(f'PyMOL could not be started: {exc}', False)
            self.client = None
            return False
        self.status.emit(f'PyMOL connected ({found[1]})', True)
        return True

    def run(self):
        while not self._stop:
            key, calls = self.q.get()
            if key == '__stop__':
                break
            # coalesce: keep only the newest job of each key, in order
            pending = [(key, calls)]
            try:
                while True:
                    pending.append(self.q.get_nowait())
            except queue.Empty:
                pass
            if any(k == '__stop__' for k, _ in pending):
                break
            latest, last = {}, {}
            for n, (k, cl) in enumerate(pending):
                latest[k] = cl
                last[k] = n
            # in the order of each key's newest request
            order = sorted(latest, key=lambda k: last[k])
            for k in order:
                if k == '__start__':
                    self._ensure()
                    continue
                if self.client is None or not self.client.alive():
                    # PyMOL closed by the user: say so; reopen on request only
                    if self.client is not None:
                        self.status.emit('PyMOL window was closed - press '
                                         '"Open PyMOL" to reconnect.', False)
                        self.client = None
                    continue
                try:
                    results = self.client.run(latest[k])
                    errs = [r['error'] for r in results if isinstance(r, dict) and 'error' in r]
                    if errs:
                        self.failed.emit(f'PyMOL ({k}): ' + '; '.join(errs[:3]))
                    self.finished_job.emit(k)
                except pc.PymolUnavailable as exc:
                    self.status.emit(str(exc), False)
                    self.client = None
        if self.client is not None:
            self.client.stop()
            self.client = None
