"""Explicit root relocation dialogs, separate from opening a new library."""
from pathlib import Path
from PySide6.QtWidgets import QFileDialog,QMessageBox
from .portability import repair_workspace

def select_relocation(parent,runtime,old):
    folder=QFileDialog.getExistingDirectory(parent,'选择原图库的新位置',str(Path(old).parent))
    if not folder:return None
    new=Path(folder).resolve()
    answer=QMessageBox.question(parent,'确认重新定位原图库',
        f'原图库：{old}\n新位置：{new}\n\n请确认是同一个图库，而非另一批相似照片。原记录将继续使用，不移动照片或数据库。',
        QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)
    if answer!=QMessageBox.StandardButton.Yes:return None
    repair_workspace(runtime,new,previous=old,confirmed=True)
    return new

def recover_missing(parent,runtime,old):
    dialog=QMessageBox(parent)
    dialog.setWindowTitle('找不到原图库')
    dialog.setText(f'原图库目录不可用：\n{old}')
    dialog.setInformativeText('移动原图库请重新定位，打开另一图库将使用独立状态库。')
    repair=dialog.addButton('重新定位原图库',QMessageBox.ButtonRole.AcceptRole)
    choose=dialog.addButton('打开另一图库',QMessageBox.ButtonRole.ActionRole)
    dialog.addButton(QMessageBox.StandardButton.Cancel);dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
    dialog.exec()
    if dialog.clickedButton() is repair:return select_relocation(parent,runtime,old)
    if dialog.clickedButton() is choose:
        folder=QFileDialog.getExistingDirectory(parent,'选择另一图库')
        return Path(folder).resolve() if folder else None
    return None

def choose_initial_workspace(parent=None):
    """Ask what to open before displaying the system directory picker."""
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout
    dialog = QDialog(parent)
    dialog.setWindowTitle('选择摄影图库')
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(22, 20, 22, 18)
    layout.setSpacing(14)

    intro = QLabel('请选择包含各次拍摄文件夹的总目录。例如：')
    layout.addWidget(intro)
    example = QLabel('摄影\n　├ 2026-01 上海\n　├ 2026-02 杭州\n　└ 2026-03 北京')
    layout.addWidget(example)
    detail = QLabel('Boyo 会记住这个位置，筛选记录存在软件自己的目录中。选择图库不会移动或删除照片。')
    detail.setWordWrap(True)
    layout.addWidget(detail)

    buttons = QDialogButtonBox(dialog)
    choose = buttons.addButton('选择图库', QDialogButtonBox.ButtonRole.AcceptRole)
    buttons.addButton('取消', QDialogButtonBox.ButtonRole.RejectRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    choose.setDefault(True)
    layout.addWidget(buttons)
    dialog.setFixedWidth(418)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None

    from PySide6.QtCore import QStandardPaths
    start = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
    if not start or not Path(start).is_dir():
        start = str(Path.home())
    folder = QFileDialog.getExistingDirectory(parent, '选择照片图库所在目录', start)
    return Path(folder).resolve() if folder and Path(folder).is_dir() else None


def startup_workspace(runtime, settings, requested=None, screenshot=False):
    """Never bind a default directory before the user has chosen a library."""
    root = (requested or Path(settings['workspace'])).resolve()
    if not requested and not screenshot and not (runtime.home / 'settings/settings.json').exists():
        from .portability import read_binding
        if len(read_binding(runtime)['entries']) != 1:
            return choose_initial_workspace()
    if not root.is_dir():
        return recover_missing(None, runtime, root)
    return root
