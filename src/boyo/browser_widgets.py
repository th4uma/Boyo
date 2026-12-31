"""Scroll metadata freely and decode only the visible thumbnail range."""
from PySide6.QtCore import QPoint,QTimer,QEvent,QObject,Qt
from PySide6.QtWidgets import QAbstractItemView,QListView,QStyledItemDelegate,QStyle,QStyleOptionViewItem


class QuietItemDelegate(QStyledItemDelegate):
    def paint(self,painter,option,index):
        clean=QStyleOptionViewItem(option)
        clean.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter,clean,index)


def visible_rows(grid,margin=True):
    if not grid.count():return []
    size=grid.gridSize();width=grid.viewport().width();height=grid.viewport().height()
    step_x=max(12,size.width()//2) if size.width()>0 else max(12,width//2)
    step_y=max(12,size.height()//2) if size.height()>0 else max(12,grid.sizeHintForRow(0)//2)
    found=set()
    for y in range(1,max(2,height),step_y):
        for x in range(1,max(2,width),step_x):
            index=grid.indexAt(QPoint(x,y))
            if index.isValid():found.add(index.row())
    if not found:
        # Before thumbnails arrive the painted item can be much shorter than
        # its grid cell. Sampling may hit only padding, especially at the end.
        # Find the visible metadata range without walking the entire album.
        horizontal=not grid.isWrapping() and grid.flow()==QListView.Flow.LeftToRight
        def edge(row,last):
            rect=grid.visualItemRect(grid.item(row))
            return (rect.right() if last else rect.left()) if horizontal else (rect.bottom() if last else rect.top())
        lo,hi=0,grid.count()
        while lo<hi:
            mid=(lo+hi)//2
            if edge(mid,True)<0:lo=mid+1
            else:hi=mid
        start=lo;hi=grid.count();limit=width if horizontal else height
        while lo<hi:
            mid=(lo+hi)//2
            if edge(mid,False)<limit:lo=mid+1
            else:hi=mid
        if start==lo:return []
        found={start,lo-1}
    columns=max(1,width//max(1,size.width())) if size.width()>0 else 1
    extra=columns if margin else 0
    return list(range(max(0,min(found)-extra),min(grid.count(),max(found)+extra+1)))


class ScrollUpdates(QObject):
    def __init__(self,owner,grids,callback):
        super().__init__(owner)
        self.timer=QTimer(self);self.timer.setSingleShot(True);self.timer.setInterval(16)
        self.timer.timeout.connect(callback)
        for grid in grids:
            grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            grid.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
            grid.setItemDelegate(QuietItemDelegate(grid))
            grid.viewport().installEventFilter(self)
            grid.verticalScrollBar().valueChanged.connect(self.schedule)
            grid.horizontalScrollBar().valueChanged.connect(self.schedule)

    def schedule(self,*args):
        if not self.timer.isActive():self.timer.start()

    def eventFilter(self,watched,event):
        if event.type() in (QEvent.Type.Resize,QEvent.Type.Show):self.schedule()
        return False


def capture_grid_position(grid):
    current=grid.currentItem();rows=visible_rows(grid,False)
    anchor=grid.item(rows[0]) if rows else current
    return {'current':current.data(Qt.ItemDataRole.UserRole) if current else None,
            'row':grid.currentRow(),'selected':{item.data(Qt.ItemDataRole.UserRole) for item in grid.selectedItems()},
            'anchor':anchor.data(Qt.ItemDataRole.UserRole) if anchor else None,
            'offset':grid.visualItemRect(anchor).top() if anchor else 0,'scroll':grid.verticalScrollBar().value()}


def restore_grid_position(grid,state):
    from PySide6.QtCore import QItemSelectionModel
    from PySide6.QtWidgets import QAbstractItemView
    by_id={grid.item(row).data(Qt.ItemDataRole.UserRole):grid.item(row) for row in range(grid.count())}
    current=by_id.get(state['current'])
    if current is None and state['row']>=0 and grid.count():current=grid.item(min(state['row'],grid.count()-1))
    grid.blockSignals(True);grid.clearSelection()
    if current:grid.setCurrentItem(current,QItemSelectionModel.SelectionFlag.NoUpdate)
    for aid in state['selected']:
        if aid in by_id:by_id[aid].setSelected(True)
    grid.blockSignals(False)
    anchor=by_id.get(state['anchor'])
    if anchor:
        grid.scrollToItem(anchor,QAbstractItemView.ScrollHint.PositionAtTop)
        grid.verticalScrollBar().setValue(grid.verticalScrollBar().value()-state['offset'])
    else:grid.verticalScrollBar().setValue(state['scroll'])
