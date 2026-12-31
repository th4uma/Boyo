"""Always-expanded review groups with a real parent for each set of subgroups."""
from collections import OrderedDict

from PySide6.QtCore import Qt, QRectF, QSize, QEvent, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import QAbstractItemView, QStyle, QTreeWidget, QTreeWidgetItem

from .browser_widgets import QuietItemDelegate
from .grouping import REVIEW_LIMIT, group_members
from .native_delegates import font


META = Qt.ItemDataRole.UserRole + 1


class GroupDelegate(QuietItemDelegate):
    def paint(self, painter, option, index):
        data = index.data(META)
        painter.save()
        rect = QRectF(option.rect).adjusted(4, 0, -4, 0)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        text = rect.adjusted(10 if data['head'] else 24, 0, -10, 0)
        if selected:
            painter.fillRect(rect.adjusted(0, 2, 0, -2), QColor('#202127'))
        count = f"{data['count']}/{data['done']}"
        width = QFontMetrics(font(11)).horizontalAdvance(count) + 16
        line = QRectF(text.x(), text.y(), text.width(), 32)
        painter.setFont(font(13)); painter.setPen(QColor('#E4E7E4'))
        painter.drawText(line.adjusted(0, 0, -width, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, data['title'])
        painter.setFont(font(11)); painter.setPen(QColor('#9699A3'))
        painter.drawText(line, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, count)
        if data['can_split']:
            line.translate(0, 24); line.setHeight(24)
            painter.setPen(QColor('#B2B5BE'))
            painter.drawText(line, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, '重新分类')
        painter.restore()

    def sizeHint(self, option, index):
        data = index.data(META)
        return QSize(230, 52 if data['can_split'] else 32)

    def editorEvent(self, event, model, option, index):
        data = index.data(META)
        if data['can_split'] and event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            area = option.rect.adjusted(option.rect.width() - 90, 28, -10, -2)
            if area.contains(event.position().toPoint()):
                self.parent().splitRequested.emit(index.data(Qt.ItemDataRole.UserRole))
                return True
        return super().editorEvent(event, model, option, index)


class GroupNavigation(QTreeWidget):
    currentRowChanged = Signal(int)
    splitRequested = Signal(int)

    def __init__(self):
        super().__init__()
        self.rows = []; self.parents = {}; self.groups = []
        self.setHeaderHidden(True); self.setRootIsDecorated(False)
        self.setItemsExpandable(False); self.setExpandsOnDoubleClick(False)
        self.setIndentation(0); self.setUniformRowHeights(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setItemDelegate(GroupDelegate(self))
        self.currentItemChanged.connect(self.selected)

    def count(self):
        return len(self.rows)

    def item(self, row):
        return self.rows[row]

    def currentRow(self):
        item = self.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item is not None else -1

    def setCurrentRow(self, row):
        self.setCurrentItem(self.rows[row])
        self.scrollToItem(self.rows[row], QAbstractItemView.ScrollHint.EnsureVisible)

    def selected(self, item, previous):
        self.currentRowChanged.emit(item.data(0, Qt.ItemDataRole.UserRole) if item is not None else -1)

    def set_groups(self, groups, assets):
        position = self.verticalScrollBar().value()
        self.clear(); self.rows = []; self.parents = {}; self.groups = groups
        families = OrderedDict()
        for row, group in enumerate(groups):
            families.setdefault(group.get('split_parent', group['id']), []).append(row)
        for key, rows in families.items():
            first = groups[rows[0]]
            root = QTreeWidgetItem(self)
            if first.get('split_parent'):
                root.setFlags(Qt.ItemFlag.ItemIsEnabled)
                root.setData(0, Qt.ItemDataRole.UserRole, rows[0])
                for index, row in enumerate(rows):
                    item = QTreeWidgetItem(root)
                    item.setData(0, Qt.ItemDataRole.UserRole, row)
                    self.rows.append(item)
            else:
                root.setData(0, Qt.ItemDataRole.UserRole, rows[0])
                self.rows.append(root)
            self.parents[key] = (root, rows)
        self.update_rows(range(len(groups)), assets)
        self.expandAll()
        self.verticalScrollBar().setValue(position)

    def update_rows(self, rows, assets):
        keys = {self.groups[row].get('split_parent', self.groups[row]['id']) for row in rows}
        for key in keys:
            root, indices = self.parents[key]
            members = {aid for row in indices for aid in group_members(self.groups[row]) if aid in assets}
            split = root.childCount() > 0
            first = self.groups[indices[0]]
            data = dict(title=f"组{first['review_number']}", count=len(members),
                        done=sum(assets[aid]['decision'] != 'pending' for aid in members),
                        head=True, tail=not split, can_split=len(members) > REVIEW_LIMIT)
            root.setData(0, META, data)
            root.setText(0, f"{data['title']}\n{data['count']}张\n已决定{data['done']}张，共{data['count']}张")
            if split:
                for index, row in enumerate(indices):
                    group = self.groups[row]
                    active = [aid for aid in group_members(group) if aid in assets]
                    data = dict(title=f"小组{group['split_number']}", count=len(active),
                                done=sum(assets[aid]['decision'] != 'pending' for aid in active),
                                head=False, tail=index == len(indices) - 1, can_split=False)
                    item = self.rows[row]; item.setData(0, META, data)
                    item.setText(0, f"{data['title']}\n{data['count']}张\n已决定{data['done']}张，共{data['count']}张")
        self.viewport().update()
