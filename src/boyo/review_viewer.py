"""JPG preview for file pairing checks."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .photo_widgets import ImageView, preview_queue


class PhotoViewer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.asset=None; self.runtime=None; self.root=None; self.key=None; self.load_token=None
        self.actual=False; self.displayed_asset=None; self.caption_text=''
        self.loader=preview_queue()
        self.loader.ready.connect(self.image_ready)
        layout=QVBoxLayout(self); layout.setContentsMargins(0,0,0,0)
        self.caption=QLabel('选择照片'); self.caption.setWordWrap(True); self.caption.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.caption)
        self.view=ImageView(); self.view.setMinimumHeight(96); layout.addWidget(self.view,1)
        bar=QHBoxLayout()
        fit=QPushButton('适应窗口'); fit.clicked.connect(self.view.fit_image); bar.addWidget(fit)
        self.full_button=QPushButton('100%'); self.full_button.clicked.connect(self.load_full); bar.addWidget(self.full_button)
        self.message=QLabel(); self.message.setObjectName('muted'); self.message.setWordWrap(True); bar.addWidget(self.message,1)
        layout.addLayout(bar)

    def set_asset(self,asset,runtime,root,caption=None):
        self.runtime,self.root=runtime,Path(root)
        key=(str(root),asset['id'],asset['path'],asset['size'],asset['mtime_ns']) if asset else None
        self.asset=asset
        self.caption_text=caption or (Path(asset['path']).name if asset else '没有可显示的照片')
        self.update_caption()
        self.full_button.setEnabled(bool(asset and asset.get('present',1)))
        if self.key==key:return
        self.key=key; self.loader.cancel(self.load_token); self.load_token=None
        self.actual=False; self.message.clear()
        if not asset:
            self.displayed_asset=None;self.view.set_pixmap(QPixmap());return
        self.message.setText('正在读取…')
        if self.isVisible():self.request_image()

    def request_image(self):
        if not self.asset or not self.isVisible():return
        self.load_token=self.loader.token()
        try:
            self.loader.request(self.load_token,self.asset['path'],None,root=self.root,
                                stamp=(self.asset['size'],self.asset['mtime_ns']),owner=self)
        except (OSError,ValueError) as exc:self.image_ready(self.load_token,QImage(),str(exc))

    def image_ready(self,token,image,error):
        if token!=self.load_token:return
        self.load_token=None
        if error:self.message.setText('无法读取　'+error);return
        self.view.set_pixmap(QPixmap.fromImage(image));self.displayed_asset=self.asset;self.message.clear()
        self.update_caption()
        if self.actual:self.view.actual_size()

    def update_caption(self):
        caption=self.caption_text
        if self.asset and self.displayed_asset and self.asset['id']!=self.displayed_asset['id']:
            caption+='\n当前画面：'+Path(self.displayed_asset['path']).name
        self.caption.setText(caption)

    def load_full(self):
        if self.load_token is not None:self.actual=True
        elif not self.view.item.pixmap().isNull():self.view.actual_size()

    def showEvent(self,event):
        super().showEvent(event)
        if self.asset:self.request_image()

    def hideEvent(self,event):
        self.loader.cancel(self.load_token);self.load_token=None
        super().hideEvent(event)
