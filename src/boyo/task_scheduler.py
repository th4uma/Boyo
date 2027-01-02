"""One cooperative worker per independent workspace, bounded across workspaces."""
import logging
from collections import deque
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .tasks import Control, ProgressReporter, TaskCancelled


READ_TASKS = {'扫描并分析','重新分析','废片筛查','高强度二次筛查'}
SELECT_TASKS = {'加入精选','移出精选'}
SPLIT_TASK = '本组重新分类'
GLOBAL_MAINTENANCE = '清理过期缓存'


class TaskThread(QThread):
    """Result/error live on their own job; the GUI consumes them at finished."""
    progress = Signal(int, int, str)

    def __init__(self, request, parent):
        super().__init__(parent)
        self.request = request
        self.context = request[2]
        self.control = Control()
        self.result = self.error = self.last_progress = None
        self.restart = self.skipped = False

    def run(self):
        try:
            if not self.control.checkpoint():
                self.skipped = True
                return
            self.result = self.request[0](ProgressReporter(self.progress.emit), self.control)
        except TaskCancelled:
            self.skipped = True
        except Exception as exc:
            # A cancel can arrive during a failed I/O too; do not hide that error.
            self.error = str(exc) or type(exc).__name__
            logging.exception("后台任务失败：%s", self.context['kind'])

    def stop(self):
        self.control.cancel.set()
        self.control.pause.clear()


class TaskScheduler:
    """GUI-thread only. Jobs on the same DB or overlapping roots never overlap."""
    max_running = 2
    max_waiting = 4

    def __init__(self):
        self.queue = deque()
        self.running = []
        self.stopping = False

    @staticmethod
    def conflicts(a, b):
        if GLOBAL_MAINTENANCE in (a['kind'], b['kind']):
            return True
        if a['store'].path == b['store'].path:
            return True
        # GUI workspace roots and Store paths are resolved on open.
        x, y = Path(a['root']), Path(b['root'])
        return x.is_relative_to(y) or y.is_relative_to(x)

    @staticmethod
    def key(request):
        c = request[2]
        return c['store'].path, c['root'], c['album'], c['kind'], c.get('set_id')

    def _index_after_selections(self):
        return next((i for i,job in enumerate(self.queue) if job[2]['kind'] not in SELECT_TASKS),len(self.queue))

    def _available(self, context):
        return (len(self.running) < self.max_running
                and not any(self.conflicts(job.context, context) for job in self.running))

    def submit(self, request):
        if self.stopping:
            return 'stopping'
        context = request[2]
        if self._available(context) and not any(self.conflicts(job[2],context) for job in self.queue):
            return 'start'
        # Only repeated analysis is interchangeable. Never drop a queued user edit.
        if context['kind'] in READ_TASKS:
            for i, job in enumerate(self.queue):
                if self.key(job) == self.key(request):
                    self.queue[i] = request
                    return 'queued'
        reserved=sum(bool(getattr(job,'restart',False)) for job in self.running)
        if len(self.queue)+reserved >= self.max_waiting:
            return 'full'
        if context['kind'] in SELECT_TASKS:
            self.queue.insert(self._index_after_selections(),request)
            for job in self.running:
                if (len(self.queue)+reserved < self.max_waiting
                        and self.conflicts(job.context,context) and job.context['kind'] in READ_TASKS
                        and not job.control.cancel.is_set()):
                    job.restart = True
                    reserved+=1
                    job.stop()
        else:
            self.queue.append(request)
        return 'queued'

    def take_ready(self):
        if self.stopping:
            return None
        blocked = []
        for i, request in enumerate(self.queue):
            context = request[2]
            if self._available(context) and not any(self.conflicts(other,context) for other in blocked):
                del self.queue[i]
                return request
            blocked.append(context)
        return None

    def finish(self, job):
        self.running.remove(job)
        if job.restart and not job.error:
            self.queue.insert(self._index_after_selections(), job.request)
        if not self.running:
            self.stopping = False
        job.deleteLater()

    def clear_waiting(self):
        removed = list(self.queue)
        self.queue.clear()
        for job in self.running:
            job.restart = False
        return removed

    def cancel_all(self):
        removed = self.clear_waiting()
        self.stopping = bool(self.running)
        for job in self.running:
            job.stop()
        return removed
