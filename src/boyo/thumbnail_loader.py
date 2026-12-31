"""Bounded background thumbnails for the currently visible page only."""
from collections import OrderedDict
import logging

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QSize, QSaveFile, QIODevice, QByteArray, Signal, Slot
from PySide6.QtGui import QImage, QPixmap, QImageWriter
from PySide6.QtWidgets import QApplication

from .fs import checked
from .imaging import thumbnail_path
from .photo_widgets import THUMBNAILS, read_image


class ThumbSignals(QObject):
    done = Signal(object, QImage, bool)
    saved = Signal()


class ThumbJob(QRunnable):
    def __init__(self, key, request, signals):
        super().__init__(); self.key, self.request, self.signals = key, request, signals

    def run(self):
        image = QImage()
        generated = False
        try:
            if self.request["thumb"].exists():
                try: image = read_image(self.request["thumb"], QSize(320, 220))
                except (OSError, ValueError): pass
            if image.isNull():
                a = self.request["asset"]
                path = checked(self.request["root"], a["path"], True)
                before = path.stat()
                if (before.st_size, before.st_mtime_ns) != (a["size"], a["mtime_ns"]): raise ValueError("changed")
                image = read_image(path, QSize(320, 220)); generated = True
                after = path.stat()
                if (after.st_size, after.st_mtime_ns) != (a["size"], a["mtime_ns"]): raise ValueError("changed")
        except (OSError, ValueError) as exc:
            logging.warning("缩略图读取失败：%s", exc)
            image = QImage()
        except Exception:
            logging.exception("缩略图任务出错")
            image = QImage()
        self.signals.done.emit(self.key, image, generated)


class SaveThumb(QRunnable):
    def __init__(self, path, image, signals):
        super().__init__(); self.path, self.image, self.signals = path, image, signals

    def run(self):
        try:
            if self.path.exists(): return
            output = QSaveFile(str(self.path))
            if output.open(QIODevice.OpenModeFlag.WriteOnly):
                writer = QImageWriter(); writer.setDevice(output)
                writer.setFormat(QByteArray(b"webp")); writer.setQuality(80)
                if writer.write(self.image): output.commit()
                else: output.cancelWriting()
        except Exception:
            logging.exception("缩略图缓存保存失败")
        finally:
            self.signals.saved.emit()


class ThumbnailLoader(QObject):
    def __init__(self):
        super().__init__(QApplication.instance())
        self.pool = QThreadPool(self); self.pool.setMaxThreadCount(1)
        self.cache_pool = QThreadPool(self); self.cache_pool.setMaxThreadCount(1)
        self.signals = ThumbSignals(self); self.signals.done.connect(self.finished)
        self.signals.saved.connect(self.saved)
        self.requests = OrderedDict(); self.active = None; self.serial = 0
        self.writes = OrderedDict(); self.saving = False

    def new_owner(self):
        self.serial += 1; return self.serial

    def cancel(self, owner, keep=()):
        for key, request in list(self.requests.items()):
            if key in keep: continue
            request["callbacks"] = [(o, fn) for o, fn in request["callbacks"] if o != owner]
            if not request["callbacks"] and key != self.active: self.requests.pop(key)

    def request(self, runtime, root, asset, owner, callback):
        thumb = thumbnail_path(runtime, asset)
        key = (str(root), str(thumb), 320, 220)
        self.enqueue(key, root, thumb, asset, owner, callback)
        self.start_next()

    def request_window(self, runtime, root, owner, entries):
        wanted = {}
        for asset, callback in entries:
            thumb = thumbnail_path(runtime, asset)
            key = (str(root), str(thumb), 320, 220)
            wanted[key] = (thumb, asset, callback)
        self.cancel(owner, keep=wanted)
        if not wanted: return
        for key, (thumb, asset, callback) in wanted.items():
            self.enqueue(key, root, thumb, asset, owner, callback, replace=True)
        for key in reversed(wanted):
            if key in self.requests: self.requests.move_to_end(key, last=False)
        self.start_next()

    def enqueue(self, key, root, thumb, asset, owner, callback, replace=False):
        pix = THUMBNAILS.get(key)
        if pix is not None: callback(pix); return
        if key not in self.requests:
            self.requests[key] = {"asset": dict(asset), "root": root, "thumb": thumb, "callbacks": []}
        callbacks = self.requests[key]["callbacks"]
        if replace:
            for index, (who, _) in enumerate(callbacks):
                if who == owner:
                    callbacks[index] = (owner, callback)
                    return
        callbacks.append((owner, callback))

    def start_next(self):
        if self.active is None and self.requests:
            key = next(iter(self.requests)); self.active = key
            self.pool.start(ThumbJob(key, self.requests[key], self.signals))

    @Slot(object, QImage, bool)
    def finished(self, key, image, generated):
        request = self.requests.pop(key, None); self.active = None
        if request and not image.isNull():
            pix = QPixmap.fromImage(image); THUMBNAILS.put(key, pix)
            for owner, callback in request["callbacks"]: callback(pix)
            if generated and request['callbacks']:
                self.writes[request['thumb']] = image
                if len(self.writes) > 32: self.writes.popitem(last=False)
        self.start_next()
        self.save_when_idle()

    def save_when_idle(self):
        if self.active is None and not self.saving and self.writes:
            path, image = self.writes.popitem(last=False)
            self.saving = True
            self.cache_pool.start(SaveThumb(path, image, self.signals))

    @Slot()
    def saved(self):
        self.saving = False
        self.save_when_idle()


def thumbnail_loader():
    app = QApplication.instance()
    if not hasattr(app, "boyo_thumbnail_loader"): app.boyo_thumbnail_loader = ThumbnailLoader()
    return app.boyo_thumbnail_loader
