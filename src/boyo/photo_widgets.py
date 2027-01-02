from __future__ import annotations

from pathlib import Path
from collections import OrderedDict
from shiboken6 import isValid

from PySide6.QtCore import QObject, QRect, QRunnable, QSize, Qt, QThreadPool, Signal, Slot, QLineF
from PySide6.QtGui import QColor, QIcon, QImage, QImageIOHandler, QImageReader, QKeySequence, QPixmap, QShortcut, QPen
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,QSizePolicy,
)

from .fs import RAW_EXTS, checked
from .store import decision_version, decision_content
from .imaging import load_preview, thumbnail_path, content_revision
from .thumbnail_geometry import card_geometry


STATE_NAMES = {"pending": "未决定", "keep": "保留", "delete": "待删"}
STATE_COLORS = {'pending':'#A9B0AA','keep':'#9ed0ac','delete':'#e5a1a1'}


class ImageCache:
    """Bound decoded images by bytes, rather than keeping every browsed photo."""
    def __init__(self, max_bytes):
        self.max_bytes = max_bytes
        self.items = OrderedDict(); self.bytes = 0

    def get(self, key, touch=True):
        entry = self.items.get(key)
        if entry is not None:
            if touch:self.items.move_to_end(key)
            return entry[0]

    def put(self, key, image, protect=()):
        size = image.sizeInBytes() if isinstance(image, QImage) else image.width() * image.height() * 4
        if key in self.items:
            self.bytes -= self.items.pop(key)[1]
        if size > self.max_bytes:
            return
        while self.items and self.bytes + size > self.max_bytes:
            victim=next((item for item in self.items if item not in protect),None)
            if victim is None:return
            self.bytes-=self.items.pop(victim)[1]
        self.items[key] = (image, size); self.bytes += size


THUMBNAILS = ImageCache(32 * 1024 * 1024)
PREVIEWS = ImageCache(96 * 1024 * 1024)
ORIGINALS = ImageCache(256 * 1024 * 1024)


def preview_cache(limit):
    return PREVIEWS if limit else ORIGINALS


def display_pixmap(path, limit=QSize(2400, 2400)):
    """Read-only, EXIF-aware display. Decode a bounded size unless explicitly requested."""
    path = Path(path)
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns, limit.width(), limit.height()) if limit else None
    if key is not None:
        cached = PREVIEWS.get(key)
        if cached is not None:
            return QPixmap.fromImage(cached)
    image = read_image(path, limit)
    if key is not None: PREVIEWS.put(key, image)
    return QPixmap.fromImage(image)


def read_image(path, limit):
    """QImage decoding is safe in a worker; QPixmap stays on the UI thread."""
    path = Path(path)
    if path.suffix.lower() not in RAW_EXTS:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if limit and reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
            limit = limit.transposed()
        if limit and size.isValid() and (size.width() > limit.width() or size.height() > limit.height()):
            reader.setScaledSize(size.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            raise ValueError(reader.errorString())
        return image
    image = load_preview(path)
    if limit:
        image.thumbnail((limit.width(), limit.height()))
    rgb = image.convert("RGB")
    qimage = QImage(rgb.tobytes(), rgb.width, rgb.height, rgb.width * 3, QImage.Format.Format_RGB888).copy()
    return qimage


class DecodeSignals(QObject):
    done = Signal(object, QImage, str, bool)


class DecodeJob(QRunnable):
    def __init__(self, request, signals):
        super().__init__(); self.request, self.signals = request, signals

    def run(self):
        _, path, limit, key, root = self.request
        cacheable = False
        try:
            if root is not None:
                path = checked(root, path.relative_to(root).as_posix(), True)
            before = path.stat()
            result = read_image(path, limit)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('照片在读取时发生变化')
            cacheable = (before.st_size, before.st_mtime_ns) == key[1:3]
            error = ""
        except Exception as exc:
            result, error = QImage(), str(exc)
        self.signals.done.emit(self.request, result, error, cacheable)


class PreviewQueue(QObject):
    """Keep the latest request per viewer and reserve decode capacity for navigation."""
    ready = Signal(int, QImage, str)

    def __init__(self):
        super().__init__(QApplication.instance())
        self.pool = QThreadPool(self); self.pool.setMaxThreadCount(3)
        self.signals = DecodeSignals(self); self.signals.done.connect(self.finished)
        self.running = {}; self.pending = OrderedDict(); self.owners = {}; self.serial = 0
        self.warming = None; self.neighbors = []; self.cancelled = set(); self.warm_obsolete = False
        self.warm_owner = None
        self.current = None

    @property
    def active(self):
        return next(iter(self.running.values()), None)

    def token(self):
        self.serial += 1; return self.serial

    @staticmethod
    def make_request(token, path, limit, root=None, stamp=None):
        path = Path(path) if root is None else root / path
        if stamp is None:
            stat = path.stat()
            stamp = (stat.st_size, stat.st_mtime_ns)
        size = (limit.width(), limit.height()) if limit else (None, None)
        return token, path, limit, (str(path), *stamp, *size), root

    def request(self, token, path, limit, *, root=None, stamp=None, owner=None):
        try:
            request = self.make_request(token, path, limit, root, stamp)
            self.current=request[3]
            image = preview_cache(limit).get(request[3])
            if image is not None:
                self.pending.pop(owner, None)
                self.ready.emit(token, image, ""); return
        except Exception as exc:
            self.ready.emit(token, QImage(), str(exc)); return
        self.pending[owner] = request
        self.pending.move_to_end(owner, last=False)
        self.start_latest()

    def prefetch(self, paths=(), limit=None, *, root=None, owner=None):
        self.neighbors = [(who, request) for who, request in self.neighbors if who is not owner]
        if self.warming is not None and self.warm_owner is owner:self.warm_obsolete = True
        for entry in paths[:2]:
            path, stamp = (entry, None) if root is None else entry
            try:
                request = self.make_request(None, path, limit, root, stamp)
                if self.warming is not None and self.warming[3] == request[3]:
                    self.warm_obsolete = False
                else:
                    self.neighbors.append((owner, request))
            except OSError:
                continue
        self.start_latest()

    def start_latest(self):
        for owner, request in list(self.pending.items()):
            if len(self.running) >= 2:break
            key = request[3]
            if self.warming is not None and self.warming[3] == key:continue
            if any(job[3] == key for job in self.running.values()):continue
            del self.pending[owner]
            self.running[request[0]] = request; self.owners[request[0]] = owner
            self.pool.start(DecodeJob(request, self.signals), 1)
        if not self.pending and not self.running and self.warming is None:
            while self.neighbors:
                owner, request = self.neighbors.pop(0)
                if preview_cache(request[2]).get(request[3],touch=False) is None:
                    self.warming = request; self.warm_owner = owner
                    self.warm_obsolete = False
                    self.pool.start(DecodeJob(request, self.signals))
                    break

    @Slot(object, QImage, str, bool)
    def finished(self, request, image, error, cacheable):
        token, _, limit, key, _ = request
        stale = self.warm_obsolete if token is None else token in self.cancelled
        if token is None:
            self.warming = None; self.warm_owner = None
        else:
            self.running.pop(token, None)
            self.cancelled.discard(token)
        owner = self.owners.pop(token, None)
        pending = [(who, job) for who, job in self.pending.items() if job[3] == key]
        reused = bool(pending)
        if cacheable and (limit or not stale or reused):preview_cache(limit).put(key,image,protect=(self.current,) if token is None and not reused else ())
        for who, job in pending:
            del self.pending[who]
        if token is not None and not any(who is owner for who, _ in pending):
            self.ready.emit(token, image, error)
        for _, job in pending:
            self.ready.emit(job[0], image, error)
        self.start_latest()

    def cancel(self, token):
        for owner, request in list(self.pending.items()):
            if request[0] == token:del self.pending[owner]
        if token in self.running:
            self.cancelled.add(token)


def preview_queue():
    app = QApplication.instance()
    if not hasattr(app, "boyo_preview_queue"):
        app.boyo_preview_queue = PreviewQueue()
    return app.boyo_preview_queue


def asset_thumbnail(runtime, root, asset, limit=QSize(320, 220), allow_source=True):
    cached = thumbnail_path(runtime, asset)
    key = (str(root), str(cached), limit.width(), limit.height())
    pix = THUMBNAILS.get(key)
    if pix is not None:
        return pix
    if not allow_source:return QPixmap()
    if cached.exists():
        pix = QPixmap(str(cached))
    else:
        try:
            # No feature extraction or AI calls: only the currently displayed page.
            pix = display_pixmap(checked(root, asset["path"], True), limit)
        except (OSError, ValueError):
            return QPixmap()
    if not pix.isNull(): THUMBNAILS.put(key, pix)
    return pix


def file_operation_locked(widget,store,root,asset):
    """The same file lock applies inside nested previews and plan dialogs."""
    parent=widget
    while parent is not None:
        contexts=getattr(parent,'task_contexts',None)
        if contexts is not None:
            return any(c['store'].path==store.path and Path(c['root'])==Path(root)
                       and (asset['id'] in c.get('locked_ids',()) or asset['logical_key'] in c.get('locked_keys',()))
                       for c in contexts)
        parent=parent.parent()
    return False


class ThumbnailButton(QPushButton):
    doubleClicked=Signal()

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:self.doubleClicked.emit();event.accept()
        else:super().mouseDoubleClickEvent(event)


class PhotoCard(QFrame):
    previewRequested = Signal(int)
    decisionRequested = Signal(int, str)
    selectionRequested = Signal(int)

    def __init__(self, asset, runtime, root, suggestion="", editable=True, parent=None):
        super().__init__(parent)
        self.asset_id = asset["id"]
        self.editable = editable
        self.setObjectName("photoCard")
        layout = QVBoxLayout(self); layout.setContentsMargins(10, 10, 10, 10); layout.setSpacing(7)
        self.image_button = ThumbnailButton()
        self.image_button.setFixedHeight(205)
        self.thumb_request=None;self.thumb_owner=None;self.thumb_ready=False
        self.image_button.setToolTip('双击查看大图')
        self.image_button.clicked.connect(lambda: self.selectionRequested.emit(self.asset_id))
        self.image_button.doubleClicked.connect(lambda:self.previewRequested.emit(self.asset_id))
        layout.addWidget(self.image_button)
        self.name_label = QLabel()
        self.name_label.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.name_label)
        self.hint_label = QLabel();self.hint_label.setWordWrap(True);self.hint_label.setObjectName('muted')
        self.hint_label.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred);layout.addWidget(self.hint_label)
        self.state_label = QLabel();self.state_label.setWordWrap(True);self.state_label.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred);layout.addWidget(self.state_label)
        bar = QHBoxLayout()
        self.keep_button = QPushButton("保留")
        self.delete_button = QPushButton("待删")
        self.pending_button = QPushButton("撤销决定")
        for btn, value in ((self.keep_button, "keep"), (self.delete_button, "delete"), (self.pending_button, "pending")):
            btn.setProperty('photoDecision',value)
            btn.clicked.connect(lambda checked=False, decision=value: self.decisionRequested.emit(self.asset_id, decision))
            bar.addWidget(btn)
        layout.addLayout(bar)
        self.bind(asset,runtime,root,suggestion)

    def showEvent(self,event):
        super().showEvent(event)
        if self.thumb_ready:return
        self.request_thumbnail()

    def hideEvent(self,event):
        if self.thumb_owner is not None:
            from .thumbnail_loader import thumbnail_loader
            thumbnail_loader().cancel(self.thumb_owner)
        super().hideEvent(event)

    def set_thumbnail(self,pix):
        self.image_button.setText('');self.image_button.setIcon(QIcon(pix));self.update_image_geometry()
        self.thumb_ready=True

    def bind(self,asset,runtime,root,suggestion):
        from .thumbnail_loader import thumbnail_loader
        loader=thumbnail_loader()
        current=self.thumb_request
        same=current is not None and current[0].home==runtime.home and current[1]==root and current[2]['id']==asset['id'] and thumbnail_path(runtime,current[2])==thumbnail_path(runtime,asset)
        self.filename=Path(asset['path']).name;self.name_label.setToolTip(asset['path'])
        self.image_button.setAccessibleName('查看照片 '+self.filename)
        self.suggestion_text=suggestion;self.hint_label.setToolTip(suggestion)
        if not getattr(self,'compact',False):self.hint_label.setText(suggestion)
        if same:self.update_state(asset);self.update_image_geometry();return
        if self.thumb_owner is not None:loader.cancel(self.thumb_owner)
        self.asset_id=asset['id'];self.thumb_request=(runtime,root,dict(asset))
        pix=asset_thumbnail(runtime,root,asset,allow_source=False);self.thumb_ready=not pix.isNull()
        self.image_button.setIcon(QIcon(pix));self.image_button.setText('' if self.thumb_ready else '预览加载中')
        self.update_state(asset);self.update_image_geometry()
        if self.isVisible() and not self.thumb_ready:self.request_thumbnail()

    def request_thumbnail(self):
        from .thumbnail_loader import thumbnail_loader
        loader=thumbnail_loader()
        if self.thumb_owner is None:
            self.thumb_owner=loader.new_owner();owner=self.thumb_owner
            self.destroyed.connect(lambda:loader.cancel(owner))
        loader.request(*self.thumb_request,self.thumb_owner,self.set_thumbnail)

    def set_card_width(self,width):
        if getattr(self,'compact',False):
            width,height,image_height=card_geometry(width)
            if self.size()!=QSize(width,height):
                self.setFixedSize(width,height);self.image_button.setFixedHeight(image_height)
                self.name_label.setFixedHeight(20);self.state_label.setFixedHeight(20);self.hint_label.setFixedHeight(18)
                self.layout().activate()
            self.update_image_geometry();return height
        height=max(145,min(230,round((width-20)*.64)))
        if self.image_button.height()!=height:self.image_button.setFixedHeight(height)
        line=self.fontMetrics().lineSpacing()
        self.hint_label.setMinimumHeight(2*line);self.state_label.setMinimumHeight(2*line)
        self.update_image_geometry()
        return height+5*line+106

    def set_compact(self):
        if getattr(self,'compact',False):return
        self.compact=True;layout=self.layout();self.saved_layout_items=[]
        while layout.count():self.saved_layout_items.append(layout.takeAt(0))
        layout.setContentsMargins(6,6,6,6);layout.setSpacing(5);layout.addWidget(self.image_button)
        self.image_button.setObjectName('thumbnailImage')
        row=QHBoxLayout();row.setSpacing(6);self.name_label.setObjectName('photoMeta');self.state_label.setObjectName('photoMeta')
        self.name_label.setWordWrap(False)
        self.state_label.setWordWrap(False);self.state_label.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Preferred)
        row.addWidget(self.name_label,1);row.addWidget(self.state_label);layout.addLayout(row)
        self.hint_label.setWordWrap(False);self.suggestion_text=self.hint_label.text();layout.addWidget(self.hint_label)
        for button in (self.keep_button,self.delete_button,self.pending_button):button.hide()
        self.update_state(self.asset_snapshot);self.set_card_width(max(160,self.width()))

    def update_image_geometry(self):
        inset=0 if getattr(self,'compact',False) else 1
        self.image_button.setIconSize(QSize(max(32,self.image_button.width()-max(4,16*inset)),max(32,self.image_button.height()-max(4,12*inset))))
        if hasattr(self,'filename'):
            self.name_label.setText(self.name_label.fontMetrics().elidedText(self.filename,Qt.TextElideMode.ElideRight,max(1,self.name_label.width())))
        if getattr(self,'compact',False):self.hint_label.setText(self.hint_label.fontMetrics().elidedText(self.suggestion_text,Qt.TextElideMode.ElideRight,max(1,self.hint_label.width())))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.update_image_geometry()

    def update_state(self, asset):
        self.asset_snapshot=dict(asset)
        self.state_label.setText(STATE_NAMES[asset["decision"]] + ("　精选保护" if asset["protected"] else ""))
        self.image_button.setAccessibleDescription(self.state_label.text())
        self.keep_button.setAccessibleName('保留 '+self.filename)
        self.delete_button.setAccessibleName('待删 '+self.filename)
        self.pending_button.setAccessibleName('撤销决定 '+self.filename)
        if getattr(self,'compact',False):
            self.state_label.setText('已保护' if asset['protected'] else STATE_NAMES[asset['decision']])
            if self.property('decision')!=asset['decision']:
                self.setProperty('decision',asset['decision'])
        color = STATE_COLORS[asset['decision']]
        style=f"color:{color};font-weight:600;"
        if self.state_label.styleSheet()!=style:self.state_label.setStyleSheet(style)
        ordinary = self.editable and asset["role"] == "ordinary_jpeg" and asset["present"]
        self.keep_button.setEnabled(ordinary)
        self.delete_button.setToolTip('受保护照片不能加入待删' if asset['protected'] else '')
        self.delete_button.setEnabled(ordinary and not asset["protected"])
        self.pending_button.setEnabled(ordinary and not asset["protected"])


class ImageView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.scene = QGraphicsScene(self); self.setScene(self.scene)
        self.item = QGraphicsPixmapItem(); self.scene.addItem(self.item)
        self.item.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(Qt.GlobalColor.black)
        self.fitted = True
        self.guides = False

    def set_guides(self, enabled):
        self.guides = enabled
        self.viewport().update()

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if not self.guides:return
        bounds=self.item.boundingRect()
        pen=QPen(QColor(255,255,255,160));pen.setCosmetic(True)
        painter.save();painter.setClipRect(bounds);painter.setPen(pen)
        for fraction in (.25,.5,.75):
            x=bounds.left()+bounds.width()*fraction;y=bounds.top()+bounds.height()*fraction
            painter.drawLine(QLineF(x,bounds.top(),x,bounds.bottom()))
            painter.drawLine(QLineF(bounds.left(),y,bounds.right(),y))
        painter.restore()

    def set_pixmap(self, pixmap):
        self.item.setPixmap(pixmap)
        self.scene.setSceneRect(self.item.boundingRect())
        self.fit_image()

    def actual_size(self):
        ratio = self.viewport().devicePixelRatioF()
        self.resetTransform(); self.scale(1 / ratio, 1 / ratio)
        self.centerOn(self.item.boundingRect().center())
        self.fitted = False

    def fit_image(self):
        self.resetTransform(); self.fitInView(self.item, Qt.AspectRatioMode.KeepAspectRatio); self.fitted = True

    def zoom(self, factor):
        current = self.transform().m11()
        if 0.02 <= current * factor <= 16:
            self.scale(factor, factor); self.fitted = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fitInView(self.item, Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta and not self.item.pixmap().isNull():
            self.zoom(1.2 if delta > 0 else 1 / 1.2)
        event.accept()


class PhotoPreviewDialog(QDialog):
    decisionChanged = Signal(int, str)

    def __init__(self, store, runtime, root, asset_ids, current_id, context="manual", editable_ids=None, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint | Qt.WindowType.WindowCloseButtonHint)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.store, self.runtime, self.root, self.context = store, runtime, root, context
        self.asset_ids = list(dict.fromkeys(asset_ids))
        self.album=(self.indexed_assets().get(current_id) or self.store.asset(current_id))['album']
        if current_id not in self.asset_ids:
            self.asset_ids.append(current_id)
        self.index = self.asset_ids.index(current_id)
        self.editable_ids = set(self.asset_ids if editable_ids is None else editable_ids)
        self.all_editable=editable_ids is None
        self.loader = preview_queue(); self.loader.ready.connect(self.image_ready)
        self.load_token = None; self.actual = False
        self.displayed_asset = None
        self.read_error = ''
        self.decision_submit = None; self.decision_saves = {}
        self.step = 1
        screen = parent.window().screen() if parent is not None else self.screen()
        available = screen.availableGeometry()
        bounds = QRect(available.topLeft(), available.size() * 0.7)
        bounds.moveCenter(available.center())
        self.setGeometry(bounds)
        layout = QVBoxLayout(self);layout.setContentsMargins(8,8,8,8);layout.setSpacing(6)
        top=QHBoxLayout();self.info = QLabel(); self.info.setWordWrap(True);self.info.setTextFormat(Qt.TextFormat.PlainText);top.addWidget(self.info,1)
        self.position=QLabel();top.addWidget(self.position)
        self.notice=QLabel();self.notice.setObjectName('muted');self.notice.setTextFormat(Qt.TextFormat.PlainText);self.notice.setWordWrap(True);self.notice.setMaximumWidth(340);top.addWidget(self.notice)
        close=QPushButton('关闭 ×');close.setObjectName('quiet');close.clicked.connect(self.accept);top.addWidget(close);layout.addLayout(top)
        self.previous_button = QPushButton(self);self.previous_button.hide();self.previous_button.clicked.connect(lambda: self.navigate(-1))
        self.next_button = QPushButton(self);self.next_button.hide();self.next_button.clicked.connect(lambda: self.navigate(1))
        self.view = ImageView(); layout.addWidget(self.view, 1)
        self.view.setBackgroundBrush(QColor('#101114'))
        self.state = QLabel()
        actions = QHBoxLayout()
        self.guides_button=QPushButton('辅助线');self.guides_button.setCheckable(True)
        self.guides_button.setStyleSheet('QPushButton:checked {background:#254D3C;color:#E6F5EC;}')
        self.guides_button.toggled.connect(self.view.set_guides);actions.addWidget(self.guides_button)
        actions.addStretch();actions.addWidget(self.state)
        self.keep_button = QPushButton("保留  K")
        self.delete_button = QPushButton("标记待删  D")
        self.pending_button = QPushButton("撤销决定  U")
        for btn, decision in ((self.keep_button, "keep"), (self.delete_button, "delete"), (self.pending_button, "pending")):
            btn.setProperty('photoDecision',decision)
            btn.clicked.connect(lambda checked=False, value=decision: self.decide(value)); actions.addWidget(btn)
        layout.addLayout(actions)
        shortcuts = {"Left": lambda: self.navigate(-1), "Right": lambda: self.navigate(1),
                     "K": lambda: self.decide("keep"), "D": lambda: self.decide("delete"),
                     "U": lambda: self.decide("pending"), 'Ctrl+Z':lambda:self.decide('pending'), "Home": lambda: self.view.fit_image(), '1':self.load_full}
        self.shortcuts = []
        for key, fn in shortcuts.items():
            shortcut = QShortcut(QKeySequence(key), self)
            if key in {"K", "D", "U"}: shortcut.setAutoRepeat(False)
            shortcut.activated.connect(fn); self.shortcuts.append(shortcut)
        self.show_current()

    @property
    def current_id(self):
        return self.asset_ids[self.index] if self.asset_ids else None

    def synchronize(self,asset_ids):
        """Refresh a live queue without decoding the same current image again."""
        current=self.current_id;index=self.index
        ids=list(dict.fromkeys(asset_ids));changed=ids!=self.asset_ids;self.asset_ids=ids
        if self.all_editable:self.editable_ids=set(self.asset_ids)
        else:self.editable_ids.intersection_update(self.asset_ids)
        if not self.asset_ids:self.reject();return
        self.index=self.asset_ids.index(current) if current in self.asset_ids else min(index,len(self.asset_ids)-1)
        asset=self.indexed_assets().get(self.current_id) or self.store.asset(self.current_id)
        signature=(asset['id'],asset['path'],asset['size'],asset['mtime_ns'],content_revision(asset))
        if signature!=getattr(self,'display_identity',None):self.show_current()
        else:
            self.asset=asset; self.update_info(); self.update_state()
            if changed and self.isVisible() and self.load_token is None:self.prefetch_neighbors()

    def update_info(self):
        asset=self.displayed_asset or self.asset
        self.info.setText(Path(asset['path']).name);self.info.setToolTip(asset['path']);self.setWindowTitle(Path(asset['path']).name)
        self.position.setText(f'第{self.index+1}张，共{len(self.asset_ids)}张')
        caption=''
        if self.load_token is not None:
            caption = '正在读取…'
        elif self.read_error:
            caption = f'读取失败：{self.read_error}'
        if self.displayed_asset and self.displayed_asset['id'] != self.current_id:
            caption += f"\n当前画面：{Path(self.displayed_asset['path']).name}"
        self.notice.setText(caption.strip())

    def indexed_assets(self):
        parent = self.parentWidget()
        if getattr(parent, 'store', None) is self.store and getattr(parent, 'root', None) == self.root:
            return getattr(parent, 'asset_by_id', {})
        return {}

    def show_current(self):
        self.asset = asset = self.indexed_assets().get(self.current_id) or self.store.asset(self.current_id)
        self.display_identity=(asset['id'],asset['path'],asset['size'],asset['mtime_ns'],content_revision(asset))
        self.previous_button.setEnabled(self.index > 0); self.next_button.setEnabled(self.index < len(self.asset_ids)-1)
        self.stop_loading()
        self.actual = False
        if self.isVisible(): self.request_image()
        else:
            self.update_info(); self.update_state()

    def request_image(self):
        if not self.isVisible(): return
        self.loader.cancel(self.load_token)
        self.read_error = ''
        self.load_token = self.loader.token()
        self.loader.request(self.load_token, self.asset['path'], None,
                            root=Path(self.root), stamp=(self.asset['size'], self.asset['mtime_ns'],content_revision(self.asset)) if content_revision(self.asset) else (self.asset['size'],self.asset['mtime_ns']), owner=self)
        if self.load_token is not None:
            self.update_info(); self.update_state()

    def image_ready(self, token, image, error):
        if token != self.load_token: return
        self.load_token = None
        self.read_error = error
        if not error:
            self.displayed_asset = self.asset
            self.view.set_pixmap(QPixmap.fromImage(image))
            if self.actual: self.view.actual_size()
        self.actual = False
        self.update_info(); self.update_state()
        if not error: self.prefetch_neighbors()

    def prefetch_neighbors(self):
        index = self.index + self.step
        if not self.isVisible() or not 0 <= index < len(self.asset_ids): return
        assets = self.indexed_assets()
        asset = assets.get(self.asset_ids[index])
        if asset and asset['present']:
            stamp=(asset['size'],asset['mtime_ns'])
            if revision:=content_revision(asset):stamp=(*stamp,revision)
            self.loader.prefetch([(asset['path'],stamp)], root=Path(self.root), owner=self)

    def action_asset(self):
        asset = self.displayed_asset or self.asset
        return self.indexed_assets().get(asset['id']) or self.store.asset(asset['id'])

    def update_state(self, asset=None):
        asset = asset or self.action_asset()
        aid = asset['id']
        editable = aid in self.editable_ids and asset["present"] and asset["role"] == "ordinary_jpeg" and not file_operation_locked(self,self.store,self.root,asset)
        self.keep_button.setEnabled(editable)
        self.delete_button.setEnabled(editable and not asset["protected"])
        self.pending_button.setEnabled(editable and not asset["protected"])
        suffix = "　受保护，不能淘汰" if asset["protected"] else ""
        if aid not in self.editable_ids:
            suffix += "　仅作比较参照"
        if self.decision_saves.get(aid): suffix += '　保存中…'
        prefix = f"{Path(asset['path']).name}　" if aid != self.current_id else '当前：'
        self.state.setText(prefix + STATE_NAMES[asset["decision"]] + suffix)
        self.state.setStyleSheet('color:'+STATE_COLORS[asset['decision']])

    def navigate(self, delta):
        index = self.index + delta
        if 0 <= index < len(self.asset_ids):
            self.index = index; self.step = 1 if delta > 0 else -1; self.show_current()

    def load_full(self):
        if self.load_token is not None:
            self.actual = True
        elif not self.view.item.pixmap().isNull():
            self.view.actual_size()

    def stop_loading(self):
        self.loader.cancel(self.load_token); self.load_token = None
        self.loader.prefetch(owner=self)

    def done(self, result):
        self.stop_loading()
        super().done(result)

    def showEvent(self, event):
        super().showEvent(event)
        self.layout().activate()
        self.request_image()

    def hideEvent(self, event):
        self.stop_loading()
        super().hideEvent(event)

    def decide(self, decision):
        btn = {"keep": self.keep_button, "delete": self.delete_button, "pending": self.pending_button}[decision]
        if not btn.isEnabled():
            return
        # The visible image can be the previous frame during navigation or
        # while a rescan replaces an asset. Freeze its version, not the DB's
        # current version returned by action_asset().
        visible = self.displayed_asset or self.asset
        asset = self.action_asset()
        aid = asset['id']
        expected={aid:decision_version(visible)}
        try:
            if file_operation_locked(self,self.store,self.root,asset):
                raise ValueError('此照片正在执行文件操作，请完成后再修改')
            context = self.context.get(aid, "manual") if isinstance(self.context, dict) else self.context
            if self.decision_submit is not None:
                def done(error):
                    if not isValid(self): return
                    self.decision_saves[aid] -= 1
                    if not self.decision_saves[aid]: del self.decision_saves[aid]
                    if self.action_asset()['id'] == aid:
                        self.update_state()
                        if error: self.state.setText('状态未保存　'+error)

                self.decision_submit({aid: decision}, context, done=done,expected=expected)
                self.decision_saves[aid] = self.decision_saves.get(aid, 0) + 1
                self.update_state(asset)
                return
            self.store.decide([aid], decision, context,expected=expected,content=decision_content(self.root,{aid:decision},expected,self.store))
        except ValueError as exc:
            QMessageBox.warning(self, "未修改状态", str(exc)); return
        saved = self.store.asset(aid)
        if self.displayed_asset and self.displayed_asset['id'] == aid: self.displayed_asset = saved
        if self.current_id == aid: self.asset = saved
        self.update_state(saved); self.decisionChanged.emit(aid, decision)
