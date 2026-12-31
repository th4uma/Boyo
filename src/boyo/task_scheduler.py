"""Bounded background task scheduling and lifecycle, independent of widgets."""
import logging
from collections import deque
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from .tasks import Control, ProgressReporter

READ_TASKS = {'扫描并分析','重新分析','废片筛查','高强度二次筛查'}
SELECT_TASKS = {'加入精选','移出精选'}
SPLIT_TASK = '本组重新分类'


class Worker(QObject):
    progress = Signal(int, int, str)
    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, fn, control):
        super().__init__(); self.fn, self.control = fn, control

    @Slot()
    def run(self):
        try:
            self.succeeded.emit(self.fn(ProgressReporter(self.progress.emit), self.control))
        except Exception as exc:
            logging.exception("后台任务失败")
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()



class TaskScheduler:
    """Schedule, preempt and resume tasks while keeping database/album identity."""
    def __init__(self):
        self.queue = deque()
        self.context = self.active = self.thread = self.worker = self.control = None
        self.callback = self.result = None
        self.restart_read = False

    @staticmethod
    def key(request):
        context = request[2]
        return (str(context['store'].path), context['album'], context['kind'], context['set_id'])

    def priority_index(self):
        return next((i for i, job in enumerate(self.queue) if job[2]['kind'] not in SELECT_TASKS),
                    len(self.queue))

    def submit(self, request):
        if self.thread is None and not self.queue:
            return 'start'
        kind = request[2]['kind']
        if kind not in {'执行文件清单','恢复文件','手动指定图集照片','加入图集',SPLIT_TASK,*SELECT_TASKS}:
            key = self.key(request)
            self.queue = deque(item for item in self.queue if self.key(item) != key)
        if len(self.queue) >= 4:
            return 'full'
        if kind in SELECT_TASKS:
            self.queue.insert(self.priority_index(), request)
            if self.control and self.context['kind'] in READ_TASKS and not self.control.cancel.is_set():
                self.restart_read = True
                self.control.cancel.set()
                self.control.pause.clear()
        else:
            self.queue.append(request)
        return 'queued'

    def prepare(self, request, *, parent, progress, succeeded, failed, finished):
        self.active = request
        fn, self.callback, self.context = request
        self.control = Control()
        self.result = None
        self.thread = QThread(parent)
        self.worker = Worker(fn, self.control)
        self.thread.worker = self.worker
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        queued = Qt.ConnectionType.QueuedConnection
        self.worker.progress.connect(progress, queued)
        self.worker.succeeded.connect(succeeded, queued)
        self.worker.failed.connect(failed, queued)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(finished, queued)

    def finish(self):
        context, result, callback = self.context, self.result, self.callback
        thread = self.thread
        self.thread = self.worker = self.control = None
        if thread:
            thread.deleteLater()
        self.result = self.callback = self.context = None
        restart = self.restart_read
        if restart:
            self.restart_read = False
            self.queue.insert(self.priority_index(), self.active)
        self.active = None
        return context, result, callback, restart

    def cancel(self):
        self.restart_read = False
        if self.control:
            self.control.cancel.set()
            self.control.pause.clear()
            return True
        return False
