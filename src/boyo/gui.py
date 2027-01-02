from __future__ import annotations
import json
import sys
from pathlib import Path
from PySide6.QtCore import QSize,Qt,QTimer,Signal,Slot,QItemSelectionModel,QSignalBlocker
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication,QAbstractItemView,QAbstractSpinBox,QComboBox,QDialog,QDialogButtonBox,QFileDialog,QInputDialog,QLabel,QLineEdit,QListWidgetItem,QMainWindow,QMenu,QMessageBox,QTableWidgetItem,QTextEdit,QVBoxLayout,QWidget
from .library_loader import LibraryLoader,list_albums,read_review
from .decision_writer import DecisionWriter
from .file_workflow import FileWorkflow
from .task_scheduler import TaskScheduler,TaskThread,READ_TASKS,SELECT_TASKS,SPLIT_TASK
from .collections import Collections
from .photo_widgets import PhotoCard,PhotoPreviewDialog,file_operation_locked
from .plan_dialog import PlanDialog
from .scanner import Scanner
from .store import decision_version, decision_content, STALE_DECISION
from .thumbnail_loader import thumbnail_loader
from .grouping import REVIEW_LIMIT,group_members,group_references,member_context,decision_contexts
from .auto_learning import AutoLearning
from .branding import APP_TITLE,app_icon
from .settings_io import SettingsWriter
from .native_theme import BOYO_STYLE
from .native_delegates import NavigationDelegate,ThumbnailDelegate,FixedItemDelegate
from .thumbnail_geometry import card_geometry,CELL_GUTTER
from .browser_widgets import ScrollUpdates,visible_rows,capture_grid_position,restore_grid_position
from .view_models import gallery_projection,review_projection,review_anchor,workspace_summary,quality_projection,set_slot_projection
from .screening import SECONDARY
from .review_workflow import adoption_decisions,split_job,secondary_job,scan_job,analysis_job,quality_job
from .ui import build_ui,build_files


ROLES = {"ordinary_jpeg": "普通 JPG", "ordinary_raw": "RAW", "selected_jpeg": "精选 JPG",
         "selected_raw": "精选 RAW", "finished": "成片", "extra_image": "附加图片", "sidecar": "附属文件", "other": "其他"}
DECISIONS = {"pending": "未决定", "keep": "保留", "delete": "待删"}


class MainWindow(QMainWindow):
    decision_saved=Signal(object,object,object)
    secondary_marks_cleared=Signal(object)
    read_ready=Signal(object,object,object)
    ready=Signal()

    def __init__(self, store, runtime, root, settings, defer_loading=False, initial_view=None):
        super().__init__()
        self.native_ready=False;self.native_set_members={};self.native_set_conflicts={}
        self.asynchronous=defer_loading;self.restoring=False;self.closing=False;self.dirty=set()
        self.initial_view=initial_view
        self.loaded=False;self.first_paint=False
        self.library_loader=LibraryLoader()
        self.read_ready.connect(self.finish_refresh,Qt.ConnectionType.QueuedConnection)
        self.photo_counts=None;self.review_screening_mode=None;self.quality_screening_mode=None;self.secondary_resolved_ids=set()
        self.pending_queue_ids=None;self.deferred_results=False
        self.tasks=TaskScheduler()
        self.file_workflow=FileWorkflow()
        self.delete_after_save=None
        self.review_candidate=None;self.gallery_id=None;self.last_photo_task='ordinary'
        self.workspace_counts=None;self.analysis_report_ready=False;self.quality_report_ready=False
        self.gallery_items={};self.quality_items={};self.review_items={};self.completion_context=None
        self.store,self.runtime,self.root,self.settings=store,runtime,root,settings
        self.settings.setdefault('all_review_large',True);self.settings.setdefault('auto_advance',False)
        self.settings_writer=SettingsWriter(runtime,self)
        self.decisions=DecisionWriter(self.decision_saved.emit)
        self.decision_saved.connect(self.finish_decisions,Qt.ConnectionType.QueuedConnection)
        self.secondary_marks_cleared.connect(self.refresh_secondary_marks)
        self.album=None;self.assets=[];self.group_data=[]
        self.asset_by_id={};self.group_rows={};self.selected_keys=set();self.gallery_dirty=False;self.previews=set();self.review_card_pool=[]
        self.quality_results=[];self.quality_entries={}
        self.thumbnail_loader=thumbnail_loader()
        self.gallery_thumb_owner=self.thumbnail_loader.new_owner();self.set_thumb_owner=self.thumbnail_loader.new_owner()
        self.quality_thumb_owner=self.thumbnail_loader.new_owner()
        self.set_candidate_thumb_owner=self.thumbnail_loader.new_owner()
        loader=self.thumbnail_loader
        owners=(self.gallery_thumb_owner,self.set_thumb_owner,self.quality_thumb_owner,self.set_candidate_thumb_owner)
        self.destroyed.connect(lambda:[loader.cancel(owner) for owner in owners])
        self.collections=Collections(store,root)
        self.setWindowTitle(APP_TITLE);self.setWindowIcon(app_icon())
        self.setMinimumSize(800,480)
        available=self.screen().availableGeometry()
        self.resize(min(1400,available.width()),min(900,available.height()))
        self.setStyleSheet(BOYO_STYLE)
        build_ui(self)
        self.auto_learning=AutoLearning(self);self.auto_learning.updated.connect(self.learning_updated)
        self.auto_learning.activityChanged.connect(self.update_learning_activity)
        self.scroll_updates=ScrollUpdates(self,[self.gallery,self.compare,self.quality_grid,self.set_grid,self.set_candidates],self.load_visible_thumbnails)
        for navigation in (self.photo_navigation,self.file_navigation,self.set_list):navigation.setItemDelegate(NavigationDelegate(navigation))
        for grid,kind in ((self.gallery,'gallery'),(self.quality_grid,'quality'),(self.set_grid,'set'),(self.set_candidates,'candidate')):grid.setItemDelegate(ThumbnailDelegate(self,kind,grid))
        self.compare.setItemDelegate(FixedItemDelegate(self.compare))
        self.native_ready=True
        self.update_busy_controls();self.update_learning_activity()
        if defer_loading:QTimer.singleShot(0,self.load_albums)
        else:self.load_albums()

    @property
    def read_context(self):
        return self.library_loader.context

    @property
    def task_queue(self):
        return self.tasks.queue

    @property
    def thread(self):
        # Prefer the workspace on screen; a background worker still counts as busy.
        return next((job for job in self.tasks.running if self.context_matches(job.context)),
                    next(iter(self.tasks.running), None))

    @property
    def task_contexts(self):
        return tuple(job.context for job in self.tasks.running)

    @property
    def task_context(self):
        return self.thread.context if self.thread is not None else None

    @property
    def decision_pool(self):
        return self.decisions.pool

    @property
    def saving_decisions(self):
        return self.decisions.pending

    @property
    def saving_ids(self):
        return self.decisions.ids

    @property
    def file_results(self):
        return self.file_workflow.records

    @property
    def closed_export_panels(self):
        return self.file_workflow.closed_exports

    def save_setting(self, key, value):
        if self.settings.get(key) == value: return
        self.settings[key] = value
        self.settings_writer.save(self.settings)

    @Slot(str)
    def show_error(self,error):
        context=(self.completion_context or self.task_context)
        if context and context['kind'] in SELECT_TASKS:
            text=f"{context['album']}　{context['kind']}未完成　{error}"
            self.status.setText(text);self.status.setToolTip(text);return
        if context and context.get('operation_key'):
            key=context['operation_key'];previous=self.file_results.get(key,{})
            self.set_file_result(key,dict(previous,context=dict(context),state='error',message='未完成：'+str(error)))
            self.status.setText(f"{context['album']}　未完成：{error}");self.sync_file_results();return
        QMessageBox.warning(self, "未完成", str(error))

    @Slot(str)
    def settings_saved(self, error):
        if error:
            self.settings_notice.setToolTip(error); self.settings_notice.show()
        elif self.settings_writer.unsaved is None:
            self.settings_notice.hide()

    def safe(self, fn):
        try:
            return fn()
        except Exception as exc:
            self.show_error(exc)

    def load_albums(self,context=None):
        context=context or self.current_context()
        preferred = self.settings.get("last_album")
        self.album_picker.blockSignals(True); self.album_picker.clear()
        self.album_picker.addItems(list_albums(context['root']))
        if preferred and self.album_picker.findText(preferred) >= 0:
            self.album_picker.setCurrentText(preferred)
        self.album_picker.blockSignals(False)
        if self.album_picker.count():
            self.select_album(self.album_picker.currentText(),context=context)
        else:self.refresh(context={**context,'album':None},restore=True)
        self.album_picker.currentTextChanged.connect(self.select_album, Qt.ConnectionType.UniqueConnection)

    def choose_workspace(self):
        self.remember_work_position();self.flush_work_position()
        folder = QFileDialog.getExistingDirectory(self, "选择包含多个拍摄组的工作区", str(self.root))
        if folder:
            self.auto_learning.suspend()
            root=Path(folder).resolve()
            from .portability import open_workspace
            try:store=open_workspace(self.runtime,root)
            except (OSError,ValueError) as error:
                self.auto_learning.resume();self.show_error(error);return
            self.save_setting("workspace", str(root));self.load_albums({**self.current_context(),'store':store,'root':root})
            self.auto_learning.dirty=True; self.auto_learning.resume()
        if self.thread is not None:self.auto_learning.suspend()

    def relocate_workspace(self):
        if self.thread is not None or self.saving_decisions or self.previews or self.read_context:
            self.show_error('请等待任务结束并关闭预览窗口，再重新定位图库。')
            return
        from .workspace_choice import select_relocation
        from .portability import open_workspace
        self.remember_work_position();self.flush_work_position()
        self.settings_writer.pool.submit(lambda: None).result()
        self.auto_learning.suspend()
        try:
            root=select_relocation(self,self.runtime,self.root)
            if root is None:return
            store=open_workspace(self.runtime,root)
            self.save_setting('workspace',str(root))
            self.load_albums({**self.current_context(),'store':store,'root':root})
            self.auto_learning.dirty=True
        except (OSError,ValueError) as error:
            self.show_error(error)
        finally:
            self.auto_learning.resume()

    def select_album(self,album,context=None):
        self.remember_work_position()
        self.pending_queue_ids=None;self.deferred_results=False
        self.new_results_button.hide()
        if album:
            self.save_setting("last_album", album)
        self.refresh(album=album,restore=True,context=context)

    def refresh(self,*,album=None,restore=None,context=None):
        context=context or self.read_context or self.current_context()
        album=context['album'] if album is None else album
        restore=context.get('restore',False) if restore is None else restore
        same=self.context_matches({**context,'album':album})
        context={**context,'album':album,'restore':restore,
                 'position':self.capture_view_position() if same else None,'task':self.last_photo_task}
        if self.asynchronous and not self.context_matches(context):
            self.status.setText(f'正在读取{album or "工作区"}')
        self.library_loader.submit(context,asynchronous=self.asynchronous,
                                   emit=self.read_ready.emit,finish=self.finish_refresh)

    @Slot(object,object,object)
    def finish_refresh(self,context,result,error):
        if self.closing or not self.library_loader.accept(context):return
        if error:self.show_error(error);return
        self.store,self.root=context['store'],context['root'];self.collections=Collections(self.store,self.root)
        position=context['position'];self.album=context['album']
        if not (position and self.pending_queue_ids is not None):self.pending_queue_ids=None
        self.assets,self.asset_by_id,review,report=result
        for asset in self.assets:
            if asset['id'] in self.library_loader.changes:asset['decision']=self.library_loader.changes[asset['id']]
        self.selected_keys={a['logical_key'] for a in self.assets if a['role']=='selected_jpeg'}
        self.dirty={0,2,3,4,5};self.restoring=True
        try:self.refresh_review(review);self.refresh_quality(report)
        finally:self.restoring=False
        if not self.album:
            self.refresh_gallery();self.refresh_sets();self.refresh_quality_grid()
            if self.file_panels:self.refresh_journal()
        if context['restore']:self.restore_work_position()
        else:self.refresh_page(self.tabs.currentIndex())
        if self.initial_view:
            view,self.initial_view=self.initial_view,None
            self.navigate_initial_view(view)
        if self.settings_dialog.isVisible():self.refresh_page(4)
        self.deferred_results=False;self.new_results_button.hide()
        if position and self.context_matches(position['context']):
            old=position['group'];candidate=position['grids']['compare']['current']
            if old and self.group_data:
                members=set(group_members(old))
                target=max(range(len(self.group_data)),key=lambda row:(candidate in group_members(self.group_data[row]),
                    len(members.intersection(group_members(self.group_data[row]))),self.group_data[row]['id']==old['id']))
                if self.group_list.currentRow()!=target:self.group_list.setCurrentRow(target)
            self.restore_view_position(position)
            self._view_refresh_serial=getattr(self,'_view_refresh_serial',0)+1;serial=self._view_refresh_serial
            QTimer.singleShot(0,lambda:self.restore_view_position(position) if serial==self._view_refresh_serial and self.context_matches(position['context']) else None)
        self.update_busy_controls(all_viewers=True)
        self.show_running_status()
        self.load_visible_thumbnails()
        if self.status.text()==f'正在读取{self.album or "工作区"}':self.status.clear()
        self.loaded=True;self.update()

    def paintEvent(self,event):
        super().paintEvent(event)
        if self.loaded and not self.first_paint:
            self.first_paint=True;QTimer.singleShot(0,self,self.ready.emit)

    def refresh_page(self,index):
        if self.restoring or not self.album or index not in self.dirty:return
        callbacks={0:self.refresh_gallery,2:self.refresh_journal,3:self.refresh_sets,4:self.refresh_learning,5:self.refresh_quality_grid}
        if index==2 and self.file_navigation.currentRow()!=2:return
        self.dirty.discard(index);callbacks[index]()

    def decisions_changed(self, decisions, source='manual'):
        if self.read_context and self.context_matches(self.read_context):self.library_loader.changes.update(decisions)
        cached=self.photo_counts
        if cached and cached[1] is self.asset_by_id:
            ids,counts=cached[-2:]
            for aid,new in decisions.items():
                asset=self.asset_by_id.get(aid)
                if asset and aid in ids:
                    counts[self.photo_bucket(asset,asset['decision'])]-=1
                    counts[self.photo_bucket(asset,new)]+=1
        if source!='refresh':self.secondary_resolved_ids.update(decisions)
        if source!='refresh':self.auto_learning.changed(len(decisions),source)
        if self.settings_dialog.isVisible():self.learning_refresh_timer.start()
        counts=self.workspace_counts
        for aid,state in decisions.items():
            asset=self.asset_by_id.get(aid)
            if asset:
                asset['decision']=state
                if counts and counts['sources'][0] is self.assets and asset['role']=='ordinary_jpeg':
                    if state=='delete':counts['pending'].add(aid)
                    else:counts['pending'].discard(aid)
                if aid in self.review_cards:self.review_cards[aid].update_state(asset)
        self.group_list.update_rows({row for aid in decisions for row in self.group_rows.get(aid,[])},self.asset_by_id)
        for aid in decisions:
            item=self.gallery_items.get(aid)
            if item is not None:item.setText(self.gallery_label(self.asset_by_id[aid]))
            item=self.quality_items.get(aid)
            if item is not None:item.setText(self.quality_label(self.quality_entries[aid]))
        self.update_review_summary();self.update_workspace_counts()
        if self.filter.currentText()=='待删 JPG' and self.tabs.currentIndex()!=0:self.gallery_dirty=True
        self.synchronize_open_viewers()

    def tab_changed(self,index):
        if index==0 and self.gallery_dirty:
            self.pending_queue_ids=None;self.dirty.add(0)
        self.refresh_page(index)
        self.load_visible_thumbnails()

    def load_visible_thumbnails(self):
        if self.restoring:return
        self.relayout_thumbnail_grids()
        for grid,owner in ((self.gallery,self.gallery_thumb_owner),(self.quality_grid,self.quality_thumb_owner),
                           (self.set_grid,self.set_thumb_owner),(self.set_candidates,self.set_candidate_thumb_owner)):
            entries=[]
            rows=visible_rows(grid,margin=False) if grid.isVisible() else []
            if rows:
                cols=max(1,grid.viewport().width()//max(1,grid.gridSize().width()))
                margin=range(max(0,rows[0]-cols),min(grid.count(),rows[-1]+cols+1))
                visible=set(rows)
                nearby=[row for row in margin if row not in visible]
                for row in rows+nearby:
                    item=grid.item(row)
                    if not item.icon().isNull():continue
                    asset=self.asset_by_id.get(item.data(Qt.ItemDataRole.UserRole))
                    if asset:entries.append((asset,lambda pix,item=item:item.setIcon(QIcon(pix))))
            self.thumbnail_loader.request_window(self.runtime,self.root,owner,entries)
        if self.compare.isVisible():self.sync_review_cards(visible_rows(self.compare))

    def apply_decisions(self,decisions,context,source='manual'):
        self.check_decision_locks(decisions)
        expected=self.decision_versions(decisions,self.current_context())
        self.store.decide_many(decisions, context, source=source,expected=expected,
                               content=decision_content(self.root,decisions,expected,self.store))
        self.decisions_changed(decisions,source)

    def decision_versions(self, ids, target):
        assets=self.asset_by_id if self.context_matches(target) else {aid:target['store'].asset(aid) for aid in ids}
        return {aid:decision_version(assets[aid]) for aid in ids if assets.get(aid)}

    def submit_decisions(self, decisions, context, source='manual', done=None, target=None, *, expected=None):
        if not decisions: return
        target=target or self.current_context()
        self.check_decision_locks(decisions,target)
        if expected is None: expected=self.decision_versions(decisions,target)
        self.submit_review(lambda: (decisions, context), source, done, ids=decisions,target=target,expected=expected)

    def check_decision_locks(self,decisions,target=None):
        target=target or self.current_context()
        assets=self.asset_by_id if self.context_matches(target) else {aid:target['store'].asset(aid) for aid in decisions}
        locked=[aid for aid in decisions if assets.get(aid) and file_operation_locked(self,target['store'],target['root'],assets[aid])]
        if locked:raise ValueError('这些照片正在执行文件操作，完成后可继续决定')

    def submit_review(self, prepare, source, done=None, *, ids=(),target=None,persist=True,expected=None):
        target=target or self.current_context()
        self.status.setText('正在保存照片状态…')
        self.auto_learning.changed(source='adopt')
        self.decisions.submit(target,prepare,source,done,ids=ids,persist=persist,expected=expected)

    def clear_marks(self):
        if not self.album:return
        target=self.current_context()
        ids=[a['id'] for a in self.assets if a['role'] in {'ordinary_jpeg','selected_jpeg','finished','extra_image'}]
        self.check_decision_locks(ids)
        buttons=QMessageBox.StandardButton
        if QMessageBox.question(self,'清除标记',f'清除当前拍摄组全部{len(ids)}张照片的保留和待删决定？\n精选保护保留。',buttons.Yes|buttons.Cancel,buttons.Cancel)!=buttons.Yes:return
        def done(error):
            self.status.setText(f"{target['album']}标记未清除　{error}" if error else f"已清除{target['album']}的保留和待删标记")
        self.submit_review(lambda:(target['store'].clear_marks(target['album']),'manual'),'refresh',done,ids=ids,target=target,persist=False)

    def finish_decisions(self,key,result,error):
        decisions, source, done, ids = result
        self.decisions.settle(key,ids)
        if not error and self.read_context and key==(self.read_context['store'].path,self.read_context['album']):self.library_loader.changes.update(decisions)
        if key == (self.store.path, self.album):
            if not error and decisions: self.decisions_changed(decisions, source)
            if error:
                if error==STALE_DECISION and (not self.read_context or self.context_matches(self.read_context)):
                    self.refresh()
                self.status.setText('照片状态未保存　'+error)
            elif self.saving_decisions[key]: self.status.setText('正在保存照片状态…')
            elif decisions: self.status.setText('照片状态已保存')
            else: self.status.setText('本组没有可采纳的有效建议')
        elif not error and decisions:self.synchronize_open_viewers(key)
        if done is not None: done(error)
        if self.delete_after_save and self.delete_after_save[:2]==key:
            if error:self.delete_after_save=None
            elif not self.saving_decisions[key]:
                _,_,context,scope=self.delete_after_save
                self.delete_after_save=None
                self.execute_delete(context,scope)

    def run_task(self,fn,callback=None,*,kind=None,locked_ids=(),set_id=None,context=None):
        context=dict(context or self.current_context())
        name=getattr(callback,'__name__','')
        kind=kind or {'scan_finished':'扫描并分析','quality_finished':'废片筛查'}.get(name,'重新分析')
        context.update(kind=kind,locked_ids=set(locked_ids),set_id=set_id)
        if self.context_matches(context):
            context['locked_keys']={self.asset_by_id[aid]['logical_key'] for aid in context['locked_ids'] if aid in self.asset_by_id}
        else:
            context['locked_keys']=set()
        request=(fn,callback,context)
        state=self.tasks.submit(request)
        if state=='stopping':
            self.status.setText('任务正在取消');return False
        if state=='full':
            self.queue_label.setText('队列已满（4 项），请完成或取消后重试')
            return False
        if state=='queued':
            if kind in SELECT_TASKS:
                self.status.setText(f'{kind}　等待当前任务退出文件检查…')
            self.queue_label.setText(f'排队 {len(self.task_queue)} 项')
            self.start_next_request()
        else:self.start_request(request)
        return True

    def set_busy(self,busy):
        if busy:self.auto_learning.suspend()
        else:self.auto_learning.resume()
        # Read work never disables the workspace or the photo decisions.
        self.tabs.setEnabled(True);self.album_picker.setEnabled(True);self.workspace_button.setEnabled(True)
        self.scan_button.setEnabled(True);self.analyze_button.setEnabled(True);self.quality_button.setEnabled(True);self.strength.setEnabled(True)
        self.pause_button.setVisible(busy);self.cancel_button.setVisible(busy);self.progress.setVisible(busy)
        self.pause_button.setEnabled(busy);self.cancel_button.setEnabled(busy)
        self.update_busy_controls();QTimer.singleShot(0,self.load_visible_thumbnails)

    @Slot(int,int,str)
    def task_progress(self,n,total,label):
        job=self.sender()
        if isinstance(job,TaskThread):
            if job not in self.tasks.running or job.restart or job.control.cancel.is_set():return
            job.last_progress=(n,total,label)
            if job is not self.thread:return
        self.render_progress(n,total,label)

    def render_progress(self,n,total,label):
        validating=label.startswith('执行前内容校验 ')
        if validating:self.progress.setRange(0,0)
        elif total>0:self.progress.setRange(0,100);self.progress.setValue(int(100*n/max(total,1)))
        else:self.progress.setRange(0,0)
        context=self.task_context or self.current_context()
        count='' if validating else f'　{n}/{total}' if total>0 else '　总量待确定'
        self.status.setText(f"{context['album']}　{context.get('kind','任务')}　{label}{count}")
        self.status.setToolTip(self.status.text())

    @Slot()
    def task_finished(self):
        job=self.sender()
        if job not in self.tasks.running:return
        context,result,callback=job.context,job.result,job.request[1]
        self.tasks.finish(job)
        try:
            self.completion_context=context
            if job.error is not None:
                self.show_error(job.error)
            elif job.skipped and not job.restart:
                self.file_workflow.cancel_queued([job.request])
                self.status.setText(f"{context['album']}　{context['kind']}　已取消")
            elif not job.restart:
                self.deliver_task_result(context,result,callback)
        finally:
            self.completion_context=None
            self.start_next_request()
            self.set_busy(bool(self.tasks.running))
            self.show_running_status()

    def deliver_task_result(self,context,result,callback):
        changes_files=context['kind'] in {'执行文件清单','恢复文件','核对中断记录',*SELECT_TASKS}
        if result is not None:
            read=context['kind'] in READ_TASKS
            same=self.context_matches(context,self.read_context)
            if same and read:
                self.refresh()
            elif same and (changes_files or context.get('operation_key')):self.refresh()
            if changes_files:
                self.file_workflow.invalidate_album(context)
            if callback:self.safe(lambda:callback(result))
            elif read:
                self.status.setText(f"{context['album']}　分析完成，结果已自动更新" if not result.get('cancelled') else f"{context['album']}　已取消，完整旧结果保留")
            else:
                message=result.get('message','') if isinstance(result,dict) else str(result)
                if isinstance(result,dict) and 'done' in result:
                    message=f"实际完成 {result['done']}/{result['total']} 个文件　{result['state']}"+('　'+result['error'] if result.get('error') else '')
                self.status.setText(f"{context['album']}　{context['kind']}　{message}")
            if not self.status.text().startswith(str(context['album'])):self.status.setText(str(context['album'])+'　'+self.status.text())
            if read:self.auto_learning.data_ready()
        elif self.context_matches(context) and changes_files:self.refresh()
    def show_running_status(self):
        job=self.thread
        if job is None:return
        self.pause_button.setText('继续' if job.control.pause.is_set() else '暂停')
        self.pause_button.setEnabled(not job.control.cancel.is_set())
        self.cancel_button.setEnabled(not self.tasks.stopping)
        if self.tasks.stopping:
            self.status.setText('正在取消，当前文件处理完毕后停止')
        elif job.last_progress:
            self.render_progress(*job.last_progress)
        else:
            self.progress.setRange(0,0)
            self.status.setText(f"{job.context['album']}　{job.context['kind']}　正在处理")

    def pause(self):
        job=self.thread
        if job and not job.control.cancel.is_set():
            if job.control.pause.is_set():job.control.pause.clear()
            else:job.control.pause.set()
            self.show_running_status()

    def cancel(self):
        self.file_workflow.cancel_queued(self.tasks.cancel_all())
        self.delete_after_save=None
        self.update_busy_controls(all_viewers=True)
        self.show_running_status()

    def scan(self):
        album = self.album
        if album:
            work=scan_job(self.current_context(),dict(self.settings),lambda *args: Scanner(*args))
            self.run_task(work, self.scan_finished)

    def scan_finished(self, result):
        analysis = result.get("analysis")
        if analysis is not None:
            if analysis.get("cancelled"):
                self.status.setText("已取消分析，已完成的缓存会保留。")
            else:
                self.progress.setValue(100)
                text = f"扫描并分析完成　重复候选{analysis['candidates']}张　疑似废片{analysis.get('quality_candidates',0)}张　复用缓存{analysis['cached']}张"
                if analysis.get("failures"): text += f" 读取失败 {len(analysis['failures'])} 张。"
                self.status.setText(text)
        elif result.get("cancelled"):
            self.status.setText("已取消扫描，未开始分析。")
        else:
            errors = result.get("errors", [])
            self.status.setText("扫描未完整完成，未开始分析。" + (str(errors[0]) if errors else ""))

    def start_analysis(self):
        album = self.album
        if album:
            work=analysis_job(self.current_context(),dict(self.settings))
            self.run_task(work)

    def gallery_assets(self):
        assets,self.pending_queue_ids=gallery_projection(
            self.filter.currentText(),self.assets,self.asset_by_id,self.pending_queue_ids)
        return assets

    def refresh_gallery(self):
        self.dirty.discard(0)
        self.thumbnail_loader.cancel(self.gallery_thumb_owner);self.gallery.blockSignals(True);self.gallery.clear();self.gallery_dirty=False
        assets=self.gallery_assets()
        self.gallery_items={}
        self.used_in_sets={r['logical_key']:r['name'] for r in self.collections.membership_names()}
        for asset in assets:
            item=QListWidgetItem(self.gallery_label(asset));item.setData(Qt.ItemDataRole.UserRole,asset['id']);item.setToolTip(asset['path']);self.gallery.addItem(item)
            self.gallery_items[asset['id']]=item
        self.gallery.blockSignals(False)
        if self.gallery_id not in self.gallery_items:self.gallery_id=next(iter(self.gallery_items),None)
        self.update_gallery_selection();self.load_visible_thumbnails()
        self.update_native_header()

    def gallery_label(self,asset):
        label = ("[保护] " if asset["protected"] else "") + Path(asset["path"]).name + "\n" + ROLES[asset["role"]] + "　" + DECISIONS[asset["decision"]]
        if asset["logical_key"] in self.used_in_sets: label += "\n" + self.used_in_sets[asset["logical_key"]]
        text=label
        if self.filter.currentText()=='待删 JPG' and asset['decision']!='delete':text+='\n本轮已救回' if asset['decision']=='keep' else '\n本轮已撤销'
        return text

    def gallery_decide(self, decision):
        ids = [i.data(Qt.ItemDataRole.UserRole) for i in self.gallery.selectedItems()]
        if ids:
            self.safe(lambda: self.submit_decisions(dict.fromkeys(ids, decision), "manual"))

    def preview(self, item):
        aid = item.data(Qt.ItemDataRole.UserRole)
        if self.sender() is self.set_grid:
            ids = [self.set_grid.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.set_grid.count())]
            self.open_preview(aid, ids, editable_ids=[])
        else:
            self.open_preview(aid, [a["id"] for a in self.gallery_assets()])

    def open_preview(self,aid,ids,context='manual',editable_ids=None):
        grid={0:self.gallery,1:self.compare,5:self.quality_grid}.get(self.tabs.currentIndex())
        target=self.current_context();item=grid.currentItem() if grid else None
        anchor=(item,item.data(Qt.ItemDataRole.UserRole) if item else None,(self.current_group() or {}).get('id'))
        dialog = PhotoPreviewDialog(self.store, self.runtime, self.root, ids, aid,
                                    context=context, editable_ids=editable_ids, parent=self)
        dialog.decision_submit = lambda decisions,context,**kwargs:self.submit_decisions(decisions,context,target=target,**kwargs)
        if editable_ids is None:
            dialog.review_scope={0:'gallery',1:'similar',5:'quality'}.get(self.tabs.currentIndex())
            dialog.review_filter=self.filter.currentText()
        offset=len(self.previews)%5*24
        dialog.move(dialog.pos().x()+offset,dialog.pos().y()+offset)
        self.previews.add(dialog)
        dialog.finished.connect(lambda:self.finish_preview(dialog,grid,target,anchor))
        dialog.show();dialog.raise_();dialog.activateWindow()
        return dialog

    def finish_preview(self,dialog,grid,target,anchor):
        current=dialog.current_id
        self.previews.discard(dialog);dialog.deleteLater()
        if self.gallery_dirty and self.tabs.currentIndex() == 0:
            self.refresh_gallery()
        if grid and isinstance(current,int) and self.context_matches(target) and grid.currentItem() is anchor[0] and (anchor[0] is None or anchor[0].data(Qt.ItemDataRole.UserRole)==anchor[1]) and (grid is not self.compare or (self.current_group() or {}).get('id')==anchor[2]):
            names={self.gallery:'gallery_items',self.compare:'review_items',self.quality_grid:'quality_items'}
            item=getattr(self,names[grid],{}).get(current)
            if item is not None:
                grid.setCurrentItem(item);grid.scrollToItem(item);self.load_visible_thumbnails()

    def open_review_preview(self, aid):
        g = self.current_group()
        if g:
            ids = group_members(g)
            self.open_preview(aid, ids, context=decision_contexts(g,ids))

    def link_source(self):
        selected = self.gallery.selectedItems()
        if len(selected) != 1:
            self.show_error("请只选一张需要关联的成片或精选副本"); return
        a = self.store.asset(selected[0].data(Qt.ItemDataRole.UserRole))
        sources = [i for i in self.assets if i["role"] == "ordinary_jpeg"]
        choices = [i["path"] for i in sources]
        text, ok = QInputDialog.getItem(self, "关联同一张原片", "选择对应普通 JPG。用于保护及图集去重，不是相似分组。", choices, 0, False)
        if ok:
            source = sources[choices.index(text)]
            self.safe(lambda: self.store.alias(a["id"], source["id"])); self.scan()

    def refresh_review(self,review=None,*,anchor_group=None,anchor_photo=None):
        groups,analysis,stamps=review or read_review(self.store,self.album)
        self.analysis_report_ready=analysis is not None
        if anchor_group is None:
            current = self.current_group()
            anchor_group = current['id'] if current else None
            item = self.compare.currentItem()
            anchor_photo = item.data(Qt.ItemDataRole.UserRole) if item else None
        previous = self.group_list.currentRow(); self.group_list.blockSignals(True)
        self.group_data,self.group_rows=review_projection(groups,self.asset_by_id)
        self.group_list.set_groups(self.group_data,self.asset_by_id)
        self.group_list.blockSignals(False)
        self.compare.setMinimumWidth(444)
        if self.group_data:
            self.group_list.setCurrentRow(review_anchor(self.group_data,previous,anchor_group,anchor_photo))
        else:
            for aid in list(self.review_cards):self.release_review_card(aid)
            self.compare.clear();self.review_items={};self.review_candidate=None
            self.adopt_button.setEnabled(False)
        self.review_screening_mode=(analysis or {}).get('screening_mode')
        secondary_groups=[g for g in self.group_data if g.get('screening_mode')==SECONDARY]
        self.secondary_resolved_ids=set()
        if secondary_groups:
            if self.library_loader.changes:stamps=self.store.review_stamps(self.album)
            if not self.review_screening_mode:self.review_screening_mode=SECONDARY
            self.secondary_resolved_ids={int(aid) for group in secondary_groups for aid,baseline in group.get('review_stamps',{}).items() if baseline!=stamps.get(aid)}
        self.update_review_summary()

    def current_group(self):
        index = self.group_list.currentRow()
        return self.group_data[index] if 0 <= index < len(self.group_data) else None

    def select_group(self, index):
        self.review_candidate=None
        self.render_review_page()
        self.update_native_header()

    def render_review_page(self):
        group=self.current_group()
        members=[aid for aid in group_members(group) if aid in self.asset_by_id and self.asset_by_id[aid]['present']] if group else []
        for aid in list(self.review_cards):
            if self.compare.row(self.review_items[aid])>=len(members):self.release_review_card(aid)
        cards={self.compare.row(self.review_items[aid]):card for aid,card in self.review_cards.items()}
        self.compare.blockSignals(True);self.compare.clearSelection();self.review_cards={};self.review_items={};self.review_hints={}
        if not group:self.compare.clear();self.compare.blockSignals(False);return
        if self.review_candidate not in members:
            self.review_candidate=next((aid for aid in members if aid!=group['keep']),None)
        suggestions={m['id']:m for m in group['candidates']};refs=set(group_references(group))
        for row,aid in enumerate(members):
            asset=self.asset_by_id.get(aid)
            member=suggestions.get(aid);detail='比较参照' if aid in refs else '未生成建议'
            if member and aid not in refs:
                reference=self.asset_by_id.get(member.get('reference',group['keep']))
                detail='建议精简，对照'+(Path(reference['path']).name if reference else '参照已移出')
                evidence=member.get('evidence',{})
                if evidence.get('method')=='sift':detail+=f"，重合{evidence['overlap']:.0%}"
                if member.get('quality_note'):detail+='，'+member['quality_note']
            self.review_hints[aid]=detail
            item=self.compare.item(row)
            if item is None:item=QListWidgetItem();self.compare.addItem(item)
            item.setData(Qt.ItemDataRole.UserRole,aid);item.setToolTip(asset['path'])
            self.review_items[aid]=item
            if row in cards:
                card=cards[row];card.bind(asset,self.runtime,self.root,detail);self.review_cards[aid]=card
        while self.compare.count()>len(members):self.compare.takeItem(self.compare.count()-1)
        self.compare.blockSignals(False)
        self.update_review_summary();self.load_visible_thumbnails()

    def update_review_summary(self):
        g = self.current_group()
        if not g: return
        from .screening import evidence_matches_asset
        valid_refs={aid for aid in group_references(g) if self.asset_by_id.get(aid) and self.asset_by_id[aid]['decision']!='delete'
                    and evidence_matches_asset(g,self.asset_by_id[aid])}
        secondary=g.get('screening_mode')=='secondary-v1'
        actionable=False
        for member in g['candidates']:
            a=self.asset_by_id.get(member['id'])
            eligible=(a and a['decision'] in {'pending','keep'} and not a['protected'] and a['role']=='ordinary_jpeg'
                      and a['id'] not in getattr(self,'secondary_resolved_ids',set())) if secondary else (a and a['decision']=='pending')
            if eligible and evidence_matches_asset(g,a) and member.get('reference',g['keep']) in valid_refs: actionable=True
        self.adopt_button.setEnabled(bool(g.get('kind')!='quality' and actionable))
        self.adopt_button.setToolTip('照片变化或旧分析缺少校验记录时，请重新分析。仅采纳当前仍有有效直接参照的建议。')

    def accept_group(self):
        group=self.current_group()
        if not group or group.get('kind')=='quality':return
        store,root,album=self.store,self.root,self.album
        try:self.check_decision_locks(group_members(group))
        except ValueError as exc:self.show_error(exc);return
        prepare=lambda: adoption_decisions(store,root,album,group)
        ids=group_members(group)
        self.submit_review(prepare,'adopt',ids=ids,expected=self.decision_versions(ids,self.current_context()))

    def review_photo_decide(self, aid, decision):
        g = self.current_group()
        if g:
            self.safe(lambda: self.submit_decisions({aid: decision}, member_context(g,aid)))

    def review_decide(self,state):
        g = self.current_group()
        if g:
            ids = [i.data(Qt.ItemDataRole.UserRole) for i in self.compare.selectedItems()]
            self.safe(lambda: self.submit_decisions(dict.fromkeys(ids, state), decision_contexts(g,ids)))

    def keep_group(self):
        g = self.current_group()
        if g:
            ids = group_members(g)
            self.safe(lambda: self.submit_decisions(dict.fromkeys(ids, "keep"), decision_contexts(g,ids)))

    def start_quality(self):
        self.workspaces.setCurrentIndex(0);self.photo_navigation.setCurrentRow(2)
        if not self.album: return
        self.tabs.setCurrentWidget(self.quality_pane)
        work=quality_job(self.current_context(),dict(self.settings),lambda *args: Scanner(*args))
        self.run_task(work,self.quality_finished)

    def quality_finished(self,result):
        if result.get('cancelled'):
            self.status.setText('已取消废片筛查；旧的完整结果保留，已完成的缓存下次可用。')
        elif result.get('complete') is False:
            self.status.setText('扫描未完整完成，未开始废片筛查。')
        else:
            self.progress.setValue(100)
            self.status.setText(f"废片筛查完成　检查 {result['total']} 张　保护 {result['protected']} 张　疑似废片 {result['candidates']} 张　读取失败 {len(result['failures'])} 张。")

    def refresh_quality(self,report):
        self.quality_report_ready,self.quality_screening_mode,self.quality_results=report
        if self.quality_screening_mode==SECONDARY:
            self.quality_results=[r for r in self.quality_results if self.asset_by_id[r['id']]['decision']!='delete']
        self.quality_entries={r['id']:r for r in self.quality_results}
        self.dirty.add(5)
        if not self.restoring and self.tabs.currentIndex()==5:self.refresh_page(5)

    def filtered_quality(self):
        return quality_projection(self.quality_results,self.quality_filter.currentText(),
                                  self.issue_filter.currentIndex())

    def quality_label(self,result):
        a=self.asset_by_id[result['id']]
        hint='　按以往习惯可能想保留' if (result.get('personal_keep') or 0)>=.75 else ''
        return Path(a['path']).name+'\n'+result['severity']+'　'+' / '.join(i['label'] for i in result['issues'])+'\n'+DECISIONS[a['decision']]+hint

    def refresh_quality_grid(self):
        self.dirty.discard(5)
        self.thumbnail_loader.cancel(self.quality_thumb_owner);self.quality_grid.blockSignals(True);self.quality_grid.clear()
        rows=self.filtered_quality()
        self.quality_items={}
        for row in rows:
            asset=self.asset_by_id[row['id']]
            item=QListWidgetItem(self.quality_label(row));item.setData(Qt.ItemDataRole.UserRole,asset['id'])
            item.setToolTip(asset['path']+'\n'+'\n'.join(i['detail'] for i in row['issues']));self.quality_grid.addItem(item)
            self.quality_items[asset['id']]=item
        self.quality_grid.blockSignals(False)
        self.load_visible_thumbnails()
        self.update_native_header()

    def quality_preview(self,item):
        self.open_preview(item.data(Qt.ItemDataRole.UserRole),[r['id'] for r in self.filtered_quality()],context='quality:standalone')

    def quality_decide(self,state):
        ids=[i.data(Qt.ItemDataRole.UserRole) for i in self.quality_grid.selectedItems()]
        if ids:self.safe(lambda:self.submit_decisions(dict.fromkeys(ids,state),'quality:standalone'))

    def make_plan(self,kind):
        if not self.album:return
        if kind=='delete':return self.execute_delete()
        if self.operation_pending(kind):return
        context=self.current_context()
        key=self.file_result_key(kind,context);context['operation_key']=key
        previous=self.file_results.get(key)
        self.set_file_result(key,dict(context=context,state='busy',message='正在后台检查，完成后直接显示在本页。'))
        work=self.file_workflow.check_job(context,kind)
        accepted=self.run_task(work,self.plan_ready,kind={'fill_raw':'检查精选 RAW','orphan':'检查孤立 RAW'}[kind],context=context)
        if not accepted:self.set_file_result(key,previous or dict(context=context,state='cancelled',message='队列已满，请稍后重试。'))
        self.sync_file_results()

    def show_plan(self,plan,context=None):
        context=dict(context or self.completion_context or self.current_context())
        key=self.file_result_key(plan['kind'],context)
        self.set_file_result(key,dict(plan=plan,context=context,state='ready',message=f"可处理 {len(plan['actions'])} 个文件。"));self.sync_file_results()

    def refresh_journal(self):
        self.ensure_files()
        self.dirty.discard(2)
        context=(str(self.store.path),self.album)
        same=getattr(self,'history_context',None)==context
        if not same:self.history_limit=300
        selected=self.journal.item(self.journal.currentRow(),0) if same and self.journal.currentRow()>=0 else None
        selected_id=selected.text() if selected else None;scroll=self.journal.verticalScrollBar().value() if same else 0
        self.history_context=context
        totals,rows=self.store.journal_page(self.album,self.history_limit)
        self.history_interrupted = self.store.has_interrupted_operations(self.album)
        self.journal.blockSignals(True);self.journal.setUpdatesEnabled(False);self.journal.setRowCount(len(rows))
        states={'done':'已完成','restored':'已恢复','intent':'待核对','failed':'未完成','restoring':'恢复中'}
        current=-1
        for index,row in enumerate(rows):
            if str(row['id'])==selected_id:current=index
            for col,key in enumerate(('id','state','action','src','dst')):
                value=states.get(row[key],row[key]) if key=='state' else {'move':'移动','copy':'复制'}.get(row[key],row[key]) if key=='action' else str(row[key])
                item=QTableWidgetItem(value);item.setToolTip(value+(('\n'+row['error']) if row.get('error') else ''))
                if col==0:item.setData(Qt.ItemDataRole.UserRole,row)
                self.journal.setItem(index,col,item)
        self.journal.setCurrentCell(current,0);self.journal.setUpdatesEnabled(True);self.journal.blockSignals(False)
        self.journal.verticalScrollBar().setValue(scroll)
        total=sum(totals.values());self.history_summary.setText(f'{self.album or "未选择照片组"}　已显示 {len(rows)}/{total} 条　移动 {totals.get("move",0)}　复制 {totals.get("copy",0)}')
        self.history_more.setVisible(len(rows)<total);self.history_stack.setCurrentIndex(0 if rows else 1)
        self.update_history_controls()

    def reconcile_interrupted(self):
        if not self.album or self.album_is_moving():
            return
        context = self.current_context()
        def finished(result):
            self.status.setText(f"已核对 {result['repaired']} 条，{result['manual']} 条需人工确认" +
                                ('，已取消其余核对' if result['cancelled'] else ''))
        self.run_task(self.file_workflow.reconcile_job(context), finished, kind='核对中断记录', context=context)

    def restore_item(self):
        row=self.journal.currentRow()
        if row<0:return
        journal_id=int(self.journal.item(row,0).text());context=self.current_context()
        if QMessageBox.question(self,'恢复移动','恢复选中项目到记录中的原位置？已有文件不会覆盖。')!=QMessageBox.StandardButton.Yes:return
        asset=self.store.journal_source_asset(journal_id)
        self.run_task(self.file_workflow.restore_job(context,journal_id),kind='恢复文件',locked_ids=[asset['id']] if asset else (),context=context)

    def selected_set(self):
        item=self.set_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh_sets(self, preferred=None):
        self.dirty.discard(3)
        previous=preferred or self.selected_set();entries=self.collections.list(self.album)
        self.set_list.blockSignals(True);self.set_list.clear()
        counts=self.collections.member_counts()
        index=0
        for row,entry in enumerate(entries):
            item=QListWidgetItem(f"{entry['name']}　{counts.get(entry['id'],0)} 张");item.setData(Qt.ItemDataRole.UserRole,entry['id']);self.set_list.addItem(item)
            if entry['id']==previous:index=row
        if entries:self.set_list.setCurrentRow(index)
        self.set_list.blockSignals(False);self.refresh_set_items()

    @staticmethod
    def set_slot_label(index, asset, conflict=None):
        label=f'{index+1:02d}　'+(Path(asset['path']).name if asset else '空位　成片封面' if index==0 else '空位')
        if asset:label+='\n'+('锁定　手动保留位置' if asset['locked'] else '已占用　可自动替换')
        if conflict:label+='\n'+conflict
        return label

    def update_set_summary(self):
        available=sum(item['present'] for item in self.native_set_members.values());missing=len(self.native_set_members)-available
        conflicts=self.native_set_conflicts
        self.set_summary.setText(f"{available}/{self.set_grid.count()}张　锁定{sum(item['locked'] for item in self.native_set_members.values())}"+(f'　已移出{missing}张' if missing else '')+(f'　{len(conflicts)}张内容重复' if conflicts else ''))
        self.set_summary.setToolTip('\n'.join(f'第 {slot+1} 张 {note}' for slot,note in sorted(conflicts.items())))

    def refresh_set_items(self):
        previous=self.set_grid.currentItem();slot=previous.data(Qt.ItemDataRole.UserRole+1) if previous else 0
        self.thumbnail_loader.cancel(self.set_thumb_owner);self.set_grid.blockSignals(True);self.set_grid.clear()
        set_id=self.selected_set()
        if set_id and self.current_set_view!=set_id:
            options=self.collections.options(set_id)
            self.set_count.blockSignals(True);self.second_cover.blockSignals(True)
            self.set_count.setValue(options['requested']);self.second_cover.setChecked(bool(options['second_cover']))
            self.set_count.blockSignals(False);self.second_cover.blockSignals(False)
        self.current_set_view=set_id
        items=self.collections.items(set_id) if set_id else []
        by_slot,size=set_slot_projection(items,self.set_count.value(),bool(set_id))
        self.native_set_members=by_slot
        self.native_set_conflicts=self.collections.member_conflicts(set_id) if set_id else {}
        for index in range(size):
            asset=by_slot.get(index)
            conflict=self.native_set_conflicts.get(index)
            item=QListWidgetItem(self.set_slot_label(index,asset,conflict))
            if conflict:item.setToolTip(conflict)
            item.setData(Qt.ItemDataRole.UserRole,asset['id'] if asset else None);item.setData(Qt.ItemDataRole.UserRole+1,index);self.set_grid.addItem(item)
        self.set_grid.blockSignals(False)
        if size:self.set_grid.setCurrentRow(min(slot or 0,size-1))
        self.refresh_set_candidates();self.update_set_slot_info();self.load_visible_thumbnails();self.sync_file_results()
        entry=self.collections.name_entry(set_id) if set_id else None
        self.native_set_title.setText(entry['name'] if entry else '暂无图集')
        self.update_set_summary()
        busy=self.set_is_busy(self.selected_set());enabled=bool(self.selected_set()) and not busy
        self.fill_set_action.setEnabled(enabled);self.redo_set_action.setEnabled(enabled)
        self.set_grid.viewport().update()

    def new_set(self):
        if self.album:
            set_id = self.collections.create(self.album); self.refresh_sets(set_id)

    def drop_set(self):
        if self.set_is_busy(self.selected_set()):return
        set_id = self.selected_set()
        if set_id and QMessageBox.question(self, "删除图集记录", "释放此图集占用的照片？照片文件及导出副本不受影响。") == QMessageBox.StandardButton.Yes:
            self.collections.drop(set_id); self.refresh()

    def generate_set(self):self.generate_set_mode(True)

    def add_to_set(self):
        ids=[item.data(Qt.ItemDataRole.UserRole) for item in self.gallery.selectedItems()]
        if not ids:return
        sets=self.collections.list(self.album)
        dialog=QDialog(self);dialog.setWindowTitle('加入图集')
        layout=QVBoxLayout(dialog);layout.addWidget(QLabel('选择目标图集；手选照片自动锁定'))
        targets=QComboBox(dialog)
        counts=self.collections.member_counts()
        for entry in sets:
            targets.addItem(f"{entry['name']}　{counts.get(entry['id'],0)} 张",entry['id'])
        targets.addItem('新建图集',None)
        targets.setCurrentIndex(max(0,targets.findData(self.selected_set())) if self.selected_set() else 0)
        layout.addWidget(targets)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel,dialog)
        buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);layout.addWidget(buttons)
        accepted=dialog.exec()==QDialog.DialogCode.Accepted
        set_id=targets.currentData()
        dialog.deleteLater()
        if not accepted:return
        service=self.collections;album=self.album
        work=lambda progress,control:service.add_batch(album,set_id,ids,control)
        self.run_task(work,self.generation_finished,kind='加入图集',set_id=set_id)

    def set_item(self):
        item = self.set_grid.currentItem()
        return (self.selected_set(), item.data(Qt.ItemDataRole.UserRole+1)) if item else (None, None)

    def toggle_set_lock(self):
        set_id,slot=self.set_item()
        if not set_id or self.set_is_busy(set_id):return
        item=self.native_set_members.get(slot)
        if item:
            locked=not item['locked']
            self.collections.lock(set_id,slot,locked)
            item['locked']=int(locked)
            self.set_grid.currentItem().setText(self.set_slot_label(slot,item,self.native_set_conflicts.get(slot)))
            self.update_set_summary()

    def remove_set_item(self):
        set_id,slot=self.set_item()
        if set_id and not self.set_is_busy(set_id):self.collections.remove(set_id,slot);self.refresh_sets()

    def reorder_set(self,delta):
        set_id,slot=self.set_item()
        if set_id and not self.set_is_busy(set_id):self.safe(lambda:self.collections.reorder(set_id,slot,delta));self.refresh_set_items()

    def export_set(self):
        set_id=self.selected_set()
        if not set_id or self.set_is_busy(set_id):return
        self.ensure_files()
        context=self.current_context();context['set_id']=set_id
        key=self.file_result_key('export',context);context['operation_key']=key
        self.closed_export_panels.discard(key)
        previous=self.file_results.get(key)
        self.set_file_result(key,dict(context=context,state='busy',message='正在检查图集导出文件。'))
        check=self.file_workflow.check_job(context,'export')
        if not self.run_task(check,self.plan_ready,kind='检查图集导出',set_id=set_id,context=context):
            self.set_file_result(key,previous or dict(context=context,state='cancelled',message='队列已满，请稍后重试。'))
        self.sync_file_results()

    def refresh_learning(self):
        self.dirty.discard(4)
        from .learning_report import learning_report
        self.learning_snapshot=learning_report(self.store,self.runtime)
        self.learning_panel.bind(self.learning_snapshot,self.auto_learning.activity())
        self.update_learning_activity()

    def learning_updated(self,message):
        self.update_learning_activity()
        self.learning_panel.last_result.setToolTip(message)
        if not self.auto_learning.closed and (self.settings_dialog.isVisible() or self.auto_learning.process is None):self.learning_refresh_timer.start()

    def train_preferences(self):
        self.auto_learning.maybe_start(force=True)

    def closeEvent(self,event):
        self.scroll_updates.timer.stop()
        self.learning_refresh_timer.stop()
        self.clear_queued_tasks();self.position_timer.stop();self.remember_work_position();self.position_timer.stop();self.flush_work_position()
        self.thumbnail_loader.cancel(self.set_candidate_thumb_owner)
        for dialog in self.findChildren(PlanDialog):self.thumbnail_loader.cancel(dialog.thumb_owner)
        for card in self.findChildren(PhotoCard):
            if card.thumb_owner is not None:self.thumbnail_loader.cancel(card.thumb_owner)
        if self.thread is not None:
            self.cancel(); self.status.setText("正在取消任务，请任务停止后再关闭。"); event.ignore()
        else:
            self.auto_learning.close()
            self.thumbnail_loader.cancel(self.gallery_thumb_owner); self.thumbnail_loader.cancel(self.set_thumb_owner)
            self.thumbnail_loader.cancel(self.quality_thumb_owner)
            event.accept()
        if event.isAccepted():self.thumbnail_loader.pool.waitForDone(1000)
        if event.isAccepted():
            self.closing=True;self.library_loader.close()
            for dialog in list(self.previews):dialog.close()

    def showEvent(self,event):
        super().showEvent(event)
        QTimer.singleShot(0, self.load_visible_thumbnails)
        if sys.platform=='win32' and QApplication.platformName()!='offscreen':
            import ctypes
            dark=ctypes.c_int(1)
            try:ctypes.windll.dwmapi.DwmSetWindowAttribute(int(self.winId()),20,ctypes.byref(dark),ctypes.sizeof(dark))
            except (OSError,AttributeError):pass

    def open_settings(self):self.refresh_learning();self.settings_dialog.show();self.settings_dialog.raise_()

    def prune_cache(self):
        if self.thread is not None:
            return
        from .imaging import prune_thumbnail_cache
        context = self.current_context()
        def done(result):
            self.status.setText(f"已清理 {result['removed']} 个旧缓存，释放 {result['bytes']/1048576:.1f} MB" +
                                ('，已取消剩余清理' if result.get('cancelled') else ''))
        self.run_task(lambda progress,control:prune_thumbnail_cache(self.runtime,control,progress),
                      done,kind='清理过期缓存',context=context)

    def open_learning_details(self):self.open_settings()

    def workspace_changed(self,index):
        self.side_stack.setCurrentIndex(index)
        if index==0:
            row=next((i for i in range(self.photo_navigation.count()) if self.photo_navigation.item(i).data(Qt.ItemDataRole.UserRole)==self.last_photo_task),0)
            if self.photo_navigation.currentRow()==row:self.photo_task_changed(row)
            else:self.photo_navigation.setCurrentRow(row)
        elif index==1:
            self.ensure_files()
            self.tabs.setCurrentIndex(2);self.file_navigation.setCurrentRow(max(0,self.file_navigation.currentRow()))
        else:self.tabs.setCurrentIndex(3);self.refresh_page(3)
        self.sync_file_results()
        self.load_visible_thumbnails();self.remember_work_position()
        self.photo_heading.setVisible(index==0);self.photo_tools.setVisible(index==0);self.new_set_native.setVisible(index==2);self.side_caption.setText(('照片精简','文件工具','我的图集')[index]);self.update_native_header()

    def photo_task_changed(self,row):
        if row<0:return
        task=self.photo_navigation.item(row).data(Qt.ItemDataRole.UserRole);previous=self.last_photo_task;self.last_photo_task=task
        if self.read_context and not self.restoring and task!=self.read_context['task']:self.read_context['restore']=False
        if task!=previous:
            for grid in (self.gallery,self.compare,self.quality_grid):grid.clearSelection()
        if task=='similar':self.tabs.setCurrentIndex(1)
        elif task=='quality':self.tabs.setCurrentIndex(5)
        else:
            mode={'ordinary':'普通 JPG','pending':'待删 JPG','protected':'受保护图片'}[task]
            if task=='pending' and previous!='pending':self.pending_queue_ids=None
            if self.filter.currentText()!=mode:
                with QSignalBlocker(self.filter):self.filter.setCurrentText(mode)
                self.dirty.add(0)
            elif task=='pending' and previous!='pending':
                self.dirty.add(0)
            self.tabs.setCurrentIndex(0)
            self.refresh_page(0)
            self.update_gallery_actions(task=='pending')
            self.save_setting('view_'+task,'网格')
        self.remember_work_position()
        self.update_native_header()

    def ensure_files(self):
        if not self.file_panels and not self.closing:
            build_files(self)
            self.sync_file_results()

    def file_task_changed(self,row):
        self.ensure_files()
        self.tabs.setCurrentIndex(2)
        self.file_stack.setCurrentIndex(max(0,row))
        if row==2:self.refresh_page(2);self.journal.setFocus()
        self.sync_file_results()

    def load_older_history(self):
        self.history_limit+=300;self.refresh_journal()

    def update_history_controls(self):
        item=self.journal.item(self.journal.currentRow(),0) if self.journal.currentRow()>=0 else None
        row=item.data(Qt.ItemDataRole.UserRole) if item else None
        self.history_restore.setEnabled(bool(row and row['action']=='move' and row['state'] in {'done','intent','failed'}) and not self.album_is_moving())
        self.history_reconcile.setVisible(bool(getattr(self,'history_interrupted',False)))
        self.history_reconcile.setEnabled(not self.album_is_moving())

    def update_workspace_counts(self):
        cached=workspace_summary(self.assets,self.group_data,self.quality_results,self.workspace_counts)
        self.workspace_counts=cached
        photos,protected,cull,similar,quality,pending=(cached[k] for k in ('photos','protected','cull','similar','quality','pending'))
        analyzed=bool(self.analysis_report_ready)
        screened=bool(self.quality_report_ready)
        union=f'{cached["both"]} 张' if analyzed and screened else '部分结果' if analyzed or screened else '尚未分析'
        self.summary.setText(f'{self.album or "选择拍摄组"} 　 普通 JPG {photos} 张 　 保护 {protected} 张 　 可精简 {cull} 张 　 候选并集 {union} 　 待删 {len(pending)} 张')
        labels=[f'普通照片\n{photos} 张' if self.assets else '普通照片\n未扫描',f'相似复核\n{similar} 张　{len(self.group_data)} 组' if analyzed else '相似复核\n尚未分析',f'废片筛查\n{quality} 张' if screened else '废片筛查\n尚未检测',f'待删复核\n{len(pending)} 张',f'精选与成片\n{cached["selected"]} 张']
        values=(photos if self.assets else None,similar if analyzed else None,quality if screened else None,len(pending),cached['selected'])
        for row,label in enumerate(labels):
            item=self.photo_navigation.item(row);item.setText(label);item.setToolTip(label.replace('\n','　'))
            item.setData(Qt.ItemDataRole.UserRole+3,str(values[row]) if values[row] is not None else None)
        self.summary.setToolTip(cached['tooltip'])
        self.delete_entry.setEnabled(bool(pending) and not self.album_is_moving() and not self.operation_pending('delete'))
        self.update_native_header()

    def gallery_filter_changed(self,text):
        if text=='待删 JPG':self.pending_queue_ids=None
        self.update_gallery_actions(text=='待删 JPG')

    def update_gallery_actions(self,pending):
        self.delete_bar.setVisible(pending)
        self.delete_entry.setVisible(pending)
        if not pending:self.delete_report.hide()
        else:self.sync_file_results()
        self.native_gallery_footer.setVisible(not pending and self.last_photo_task!='protected')

    def update_gallery_selection(self):
        self.gallery_selection.setText(f'已选 {len(self.gallery.selectedItems())} 张')
        item=self.gallery.currentItem()
        if item:self.gallery_id=item.data(Qt.ItemDataRole.UserRole)

    def expand_quality(self,item):self.quality_grid.setCurrentItem(item);self.quality_preview(item)

    def expand_gallery(self,item):
        self.gallery.setCurrentItem(item);self.preview(item)

    def expand_review_asset(self,aid):
        self.open_review_preview(aid)

    def can_split_review_group(self):
        group = self.current_group()
        return bool(group and group.get('parent_count',len(group['members'])) > REVIEW_LIMIT)

    def split_review_group(self):
        if not self.can_split_review_group(): return
        group, context = self.current_group(), self.current_context()
        if group.get('split_parent'):
            group = next(g for g in self.store.groups(self.album) if g['id']==group['split_parent'])
        parent = group['id']
        running = [*self.task_contexts, *(job[2] for job in self.task_queue)]
        if any(self.context_matches(job) and job.get('split_parent')==parent for job in running): return
        context['split_parent'] = parent
        photos = sorted((self.asset_by_id[aid] for aid in group_members(group)), key=lambda asset: asset['path'])

        work=split_job(context,group,photos)

        def finished(result):
            if result.get('cancelled'):
                self.status.setText('本组重新分类已取消');return
            if result.get('changed'):
                self.status.setText('原组已更新，请在当前复核结果中重新选择');return
            if self.context_matches(context):
                current = self.current_group()
                item = self.compare.currentItem()
                aid = item.data(Qt.ItemDataRole.UserRole) if item else None
                self.refresh_review(anchor_group=current['id'] if current else None,anchor_photo=aid)
                item = self.review_items.get(aid)
                if item is not None:self.compare.setCurrentItem(item)
                self.update_workspace_counts()
                self.remember_work_position()
                self.synchronize_open_viewers()
            self.status.setText(f"已重新分类为 {result['parts']} 个小组")

        if self.run_task(work,finished,kind=SPLIT_TASK,context=context) and any(job[2].get('split_parent')==parent for job in self.task_queue):
            self.status.setText('本组重新分类已排队')

    def shortcut_action(self,fn):
        if QApplication.activeModalWidget():return
        if isinstance(QApplication.focusWidget(),(QLineEdit,QTextEdit,QAbstractSpinBox,QComboBox)):return
        fn()

    def decide_current(self,state):
        if self.tabs.currentIndex()==0:self.gallery_decide(state)
        elif self.tabs.currentIndex()==1:self.review_decide(state)
        elif self.tabs.currentIndex()==5:self.quality_decide(state)

    def expand_current(self):
        grid={0:self.gallery,1:self.compare,5:self.quality_grid}.get(self.tabs.currentIndex())
        if grid and grid.currentItem():
            item=grid.currentItem()
            if grid is self.gallery:self.expand_gallery(item)
            elif grid is self.compare:self.open_review_preview(item.data(Qt.ItemDataRole.UserRole))
            else:self.expand_quality(item)

    def select_current_page(self):
        grid={0:self.gallery,1:self.compare,5:self.quality_grid}.get(self.tabs.currentIndex())
        if grid:
            grid.clearSelection()
            for row in visible_rows(grid,margin=False):grid.item(row).setSelected(True)

    def remember_work_position(self):
        if self.restoring:return
        if not self.album:return
        positions=self.settings.setdefault('ui_positions',{})
        positions[self.store.path.stem+'|'+self.album]={'workspace':('photos','files','sets')[self.workspaces.currentIndex()],'task':self.last_photo_task,'page':0,
            'group':(self.current_group() or {}).get('id'),'candidate':self.review_candidate,'gallery':self.gallery_id}
        self.position_timer.start()

    def flush_work_position(self):
        self.settings_writer.save(self.settings)

    def navigate_initial_view(self,view):
        if view in {'图库','精简复核'}:
            self.last_photo_task='ordinary' if view=='图库' else 'similar'
            with QSignalBlocker(self.workspaces):self.workspaces.setCurrentIndex(0)
            self.workspace_changed(0)
        elif view in {'文件整理','图集'}:
            index=1 if view=='文件整理' else 2
            with QSignalBlocker(self.workspaces):self.workspaces.setCurrentIndex(index)
            self.workspace_changed(index)
        elif view=='学习与资源':
            self.open_settings()

    def restore_work_position(self):
        position=self.settings.get('ui_positions',{}).get(self.store.path.stem+'|'+str(self.album),{})
        self.last_photo_task=position.get('task','ordinary')
        workspace=position.get('workspace','photos')
        # Read positions saved before the file-tools tab moved to second place.
        if isinstance(workspace,int):workspace={0:'photos',1:'sets',2:'files'}.get(workspace,'photos')
        self.restoring=True
        try:
            with QSignalBlocker(self.workspaces):self.workspaces.setCurrentIndex({'photos':0,'files':1,'sets':2}.get(workspace,0))
            self.workspace_changed(self.workspaces.currentIndex())
        finally:self.restoring=False
        self.refresh_page(self.tabs.currentIndex())
        for row,group in enumerate(self.group_data):
            if group['id']==position.get('group'):self.group_list.setCurrentRow(row);break
        if position.get('candidate') in self.review_items:self.review_candidate=position['candidate']
        if position.get('gallery') in self.asset_by_id:self.gallery_id=position['gallery']

    def start_secondary_screening(self):
        if not self.album:return
        context=self.current_context();store,runtime,root,album=(context[k] for k in ('store','runtime','root','album'))
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(self, '高强度二次筛查',
            f'将把拍摄组「{album}」中未受保护的普通照片清回「未决定」。\n\n清空保留和待删标记并开始筛查？',
            buttons.Yes | buttons.Cancel, buttons.Cancel)
        if answer != buttons.Yes:return
        context['origin_photo_view']=self.photo_navigation.currentRow() if self.workspaces.currentIndex()==0 else None
        settings=dict(self.settings,screening_mode=SECONDARY)
        work=secondary_job(context,settings,lambda *args: Scanner(*args),self.decisions.pool,self.secondary_marks_cleared.emit)
        self.run_task(work,self.secondary_screening_finished,kind='高强度二次筛查',context=context)

    def refresh_secondary_marks(self,context):
        if self.context_matches(context):
            self.pending_queue_ids=None
            self.refresh()

    def secondary_screening_finished(self,result):
        count = result.get('reset_count')
        cleared = f'　已清空 {count} 张照片的标记' if count else ''
        if result.get('cancelled'):
            self.status.setText(f'已取消高强度二次筛查{cleared}');return
        if result.get('complete') is False:
            self.status.setText(f'扫描未完整完成，未开始高强度二次筛查{cleared}');return
        self.progress.setValue(100)
        self.status.setText(f"高强度二次筛查完成　相似候选 {result['candidates']} 张　疑似废片 {result.get('quality_candidates',0)} 张{cleared}")
        origin=(self.completion_context or {}).get('origin_photo_view')
        if self.context_matches(self.completion_context,self.read_context) and self.workspaces.currentIndex()==0 and origin in {0,1} and self.photo_navigation.currentRow()==origin:
            self.workspaces.setCurrentIndex(0)
            self.photo_navigation.setCurrentRow(1 if result.get('groups') else 2)

    def update_learning_activity(self):
        activity=self.auto_learning.activity()
        if activity['code']=='collecting' and getattr(self,'learning_snapshot',{}).get('enabled'):activity={**activity,'label':'已启用'}
        self.learning_status.setText('偏好学习');self.learning_status.setToolTip(activity['message'])
        self.learning_panel.set_activity(activity)

    def current_context(self):
        return dict(store=self.store,runtime=self.runtime,root=self.root,album=self.album)

    def context_matches(self,context,target=None):
        target=target or self.current_context()
        return bool(context and context['store'].path==target['store'].path and context['root']==target['root'] and context['album']==target['album'])

    def start_request(self,request):
        context=request[2]
        job=TaskThread(request,self)
        job.progress.connect(self.task_progress,Qt.ConnectionType.QueuedConnection)
        job.finished.connect(self.task_finished,Qt.ConnectionType.QueuedConnection)
        self.tasks.running.append(job)
        self.set_busy(True)
        self.show_running_status()
        job.start()

    def update_busy_controls(self,*,all_viewers=False):
        counts=[]
        if len(self.tasks.running)>1:counts.append(f'运行 {len(self.tasks.running)} 项')
        if self.task_queue:counts.append(f'排队 {len(self.task_queue)} 项')
        self.queue_label.setText('　'.join(counts))
        self.sync_file_results()
        self.update_workspace_counts()
        set_busy=self.set_is_busy(self.selected_set())
        self.set_count.setEnabled(not set_busy);self.second_cover.setEnabled(not set_busy)
        self.fill_set_action.setEnabled(bool(self.selected_set()) and not set_busy);self.redo_set_action.setEnabled(bool(self.selected_set()) and not set_busy)
        if hasattr(self,'style_set_button'):self.style_set_button.setEnabled(bool(self.selected_set()) and not set_busy and not self.style_set_pending(self.selected_set()))
        self.synchronize_open_viewers(None if all_viewers else (self.store.path,self.album))

    def style_set_pending(self,set_id):
        return bool(set_id and any(c.get('set_id')==set_id and c['kind']=='图集调色导出' and self.context_matches(c) for _,_,c in self.task_queue))

    def style_current_set(self):
        from .xmp_style import XmpStyle
        from PySide6.QtWidgets import QFileDialog
        set_id=self.selected_set()
        if not set_id or self.set_is_busy(set_id) or self.style_set_pending(set_id):return
        context=self.current_context();service=XmpStyle(self.store,self.runtime,self.root)
        saved=self.settings.get('set_xmp_references',{}).get(set_id)
        override=(self.root/saved if saved and not Path(saved).is_absolute() else Path(saved)) if saved else None
        try:reference=service.reference(set_id,override)
        except FileNotFoundError:
            filename,_=QFileDialog.getOpenFileName(self,'选择封面成片对应的 XMP',str(self.root/self.album),'Camera Raw 参数 (*.xmp *.XMP)')
            if not filename:return
            try:reference=service.reference(set_id,filename)
            except (ValueError,OSError) as exc:self.show_error(exc);return
        except (ValueError,OSError) as exc:self.show_error(exc);return
        refs=dict(self.settings.get('set_xmp_references',{}))
        refs[set_id]=reference.relative_to(self.root).as_posix() if reference.is_relative_to(self.root) else str(reference)
        self.save_setting('set_xmp_references',refs)
        work=self.file_workflow.style_job(context,service,set_id,reference)
        self.run_task(work,self.style_set_finished,kind='图集调色导出',set_id=set_id,context=context)

    def style_set_finished(self,result):
        if result.get('cancelled'):self.status.setText('图集调色已取消，原图未修改');return
        if self.context_matches(self.completion_context,self.read_context):self.refresh()
        message=f"图集调色副本已导出 {result['done']}/{result['total']}：{result['folder']}"
        if result.get('warnings'):message+=f"　{len(result['warnings'])} 张缺少唯一 RAW，使用封面参考匹配"
        if result.get('conflicts'):message+='　'+'；'.join(result['conflicts'])
        if result.get('error'):message+='　'+result['error']
        self.status.setText(message);self.status.setToolTip(message)

    def clear_queued_tasks(self):
        self.file_workflow.cancel_queued(self.tasks.clear_waiting())
        self.update_busy_controls()

    def start_next_request(self):
        while (request := self.tasks.take_ready()) is not None:
            self.start_request(request)

    def apply_new_results(self):
        group=(self.current_group() or {}).get('id');candidate=self.review_candidate
        self.deferred_results=False;self.new_results_button.hide();self.refresh()
        for row,item in enumerate(self.group_data):
            if item['id']==group:self.group_list.setCurrentRow(row);break
        if candidate in self.review_items:self.review_candidate=candidate

    def photo_is_locked(self,asset):
        return file_operation_locked(self,self.store,self.root,asset)

    def album_is_moving(self):
        return any(self.context_matches(c) and c['kind'] in {'执行文件清单','恢复文件','核对中断记录'} for c in self.task_contexts)

    def set_is_busy(self,set_id):
        return bool(set_id and any(self.context_matches(c) and c.get('set_id')==set_id for c in self.task_contexts))

    def plan_ready(self,plan):
        context=self.completion_context or self.current_context()
        key=context.get('operation_key') or self.file_result_key(plan.get('kind','fill_raw'),context)
        count=len(plan['actions']);checks=len(plan.get('checks',[]));kind=plan.get('kind',key[3])
        if kind=='fill_raw':
            copies=sum(a['action']=='copy' for a in plan['actions']);moves=count-copies
            message=f"{context['album']}　待补齐 {copies} 个文件　精选孤立 RAW/XMP 待移入备份 {moves} 个文件"
        elif kind=='export':message=f"{context['album']}　待导出 {count} 张照片（复制）"
        else:message=f"{context['album']}　检查 {checks} 项　可处理 {count} 个文件"
        self.set_file_result(key,dict(plan=plan,context=dict(context),state='ready',message=message))
        self.status.setText(message);self.sync_file_results()

    def file_result_key(self,kind,context=None):
        context=context or self.current_context()
        return self.file_workflow.key(kind,context)

    def set_file_result(self,key,record):
        self.file_workflow.set_record(key,record)

    def operation_pending(self,kind):
        key=self.file_result_key(kind)
        return any(context and context.get('operation_key')==key for context in [*self.task_contexts,*(request[2] for request in self.task_queue)])

    def sync_file_results(self):
        record=self.file_results.get(self.file_result_key('delete'))
        self.delete_report.setVisible(bool(record) and self.filter.currentText()=='待删 JPG')
        if record:
            text=record.get('message','')
            warnings=record.get('plan',{}).get('warnings',[])
            if warnings:text+='\n'+'\n'.join(warnings)
            if text!=self.delete_report.toPlainText():self.delete_report.setPlainText(text)
        if not self.file_panels:return
        for kind,panel in self.file_panels.items():
            record=self.file_results.get(self.file_result_key(kind))
            if panel.record is not record:panel.bind(record)
            panel.check_button.setEnabled(bool(self.album) and not self.operation_pending(kind) and not self.album_is_moving())
            panel.execute_button.setEnabled(bool(record and record.get('plan',{}).get('actions') and record['state']=='ready') and not self.album_is_moving())
        context=self.current_context();context['set_id']=self.selected_set()
        record=self.file_results.get(self.file_result_key('export',context))
        if self.export_panel.record is not record:self.export_panel.bind(record)
        self.export_panel.setVisible(bool(record) and self.file_result_key('export',context) not in self.closed_export_panels)
        self.export_panel.check_button.setEnabled(not self.set_is_busy(self.selected_set()))
        self.export_panel.execute_button.setEnabled(bool(record and record.get('plan',{}).get('actions') and record['state']=='ready') and not self.album_is_moving())

    def execute_inline_plan(self,kind):
        context=self.current_context()
        if kind=='export':context['set_id']=self.selected_set()
        key=self.file_result_key(kind,context);record=self.file_results.get(key)
        if not record or record['state']!='ready' or self.album_is_moving():return
        plan=record.get('plan')
        if not plan or not plan['actions']:return
        context=dict(record['context'],operation_key=key)
        ids={a['asset_id'] for a in plan['actions'] if a.get('asset_id')}
        self.set_file_result(key,dict(record,state='busy',message='正在执行；文件逐项记录，不覆盖已有目标。'))
        execute=self.file_workflow.execute_job(context,plan)
        if not self.run_task(execute,self.file_execution_finished,kind='执行文件清单',locked_ids=ids,set_id=context.get('set_id'),context=context):self.set_file_result(key,record)
        self.sync_file_results()

    def close_export_panel(self):
        context=self.current_context();context['set_id']=self.selected_set()
        self.closed_export_panels.add(self.file_result_key('export',context));self.export_panel.hide()

    def execute_delete(self,context=None,scope=None):
        context=context or self.current_context()
        if not self.context_matches(context):
            self.status.setText('拍摄组已切换，请在原拍摄组重新确认删除。');return
        if not self.album or self.album_is_moving() or self.operation_pending('delete'):return
        save_key=(self.store.path,self.album)
        ids={a['id'] for a in self.assets if a['role']=='ordinary_jpeg' and a['decision']=='delete'}
        if self.saving_decisions[save_key]:
            self.delete_after_save=(*save_key,context,ids | self.saving_ids[save_key].keys())
            self.status.setText('正在保存照片状态，保存后执行删除…');return
        if scope is not None:ids &= scope
        if not ids:return
        key=self.file_result_key('delete',context);context['operation_key']=key
        previous=self.file_results.get(key)
        self.set_file_result(key,dict(context=context,state='busy',message='正在检查并移至备份；JPG 与对应 RAW / XMP 联动处理。'))
        execute=self.file_workflow.deletion_job(context,ids)
        if not self.run_task(execute,self.file_execution_finished,kind='执行文件清单',locked_ids=ids,context=context):
            self.set_file_result(key,previous or dict(context=context,state='cancelled',message='队列已满，请稍后重试。'))
        self.sync_file_results()

    def add_photo_to_selected(self, asset):
        self.change_selection(asset)

    def change_selection(self, asset, remove=False):
        if asset['album'] != self.album or self.photo_is_locked(asset):return
        context=self.current_context()
        kind='移出精选' if remove else '加入精选'
        self.status.setText(f'{kind}　{Path(asset["path"]).name}')

        work=self.file_workflow.selection_job(context,asset,remove)

        def finished(result):
            message=f'{kind}未完成'
            if remove and result['done']:
                message='已移出精选，可在文件工具中恢复'
            elif result.get('selected'):
                message='已在精选中' if result['already'] else '已加入精选'
                synced=result['done']-int(not result['already'])
                if synced:message+=f'　已同步 {synced} 个 RAW / XMP 文件'
            details=[*result['warnings']]
            if result.get('error'):details.append(result['error'])
            text='　'.join([context['album'],Path(asset['path']).name,message,*details])
            self.status.setText(text);self.status.setToolTip(text)

        self.run_task(work,finished,kind=kind,locked_ids=(asset['id'],),context=context)

    def file_execution_finished(self,result):
        context=self.completion_context;plan=result['plan'];key=context['operation_key']
        message=(f"已移至备份 {result['done']}/{result['total']} 个文件" if plan['kind']=='delete' else f"已完成 {result['done']}/{result['total']} 个文件")
        if result['state']=='empty':message='当前待删范围已无可处理的文件。'
        if result.get('error'):message+='　'+result['error']
        if plan.get('warnings'):message+=f"　{len(plan['warnings'])} 条提示见下方"
        self.set_file_result(key,dict(plan=plan,context=dict(context),state='finished',message=message,done=result['done']))
        self.status.setText(f"{context['album']}　{message}");self.sync_file_results()

    def delete_group(self):
        group=self.current_group()
        if not group:return
        fresh=self.asset_by_id
        ids=[aid for aid in group_members(group) if aid in fresh and fresh[aid]['present'] and fresh[aid]['role']=='ordinary_jpeg' and not fresh[aid]['protected']]
        if ids:self.safe(lambda:self.submit_decisions(dict.fromkeys(ids,'delete'),decision_contexts(group,ids)))

    def set_options_changed(self,*args):
        set_id=self.selected_set()
        if set_id and not self.set_is_busy(set_id):self.collections.save_options(set_id,self.set_count.value(),self.second_cover.isChecked())
        self.save_setting('set_size',self.set_count.value());self.save_setting('second_cover',self.second_cover.isChecked());self.refresh_set_items()

    def refresh_set_candidates(self):
        if not self.album:
            self.set_candidates.clear();self.set_candidate_assets=[];return
        self.thumbnail_loader.cancel(self.set_candidate_thumb_owner);self.set_candidates.clear()
        role={1:'finished',2:'ordinary_jpeg'}.get(self.set_candidate_filter.currentIndex())
        pool=self.collections.available_candidates(self.album,self.assets,role=role)
        self.set_candidate_assets=pool
        for asset in pool:
            label=Path(asset['path']).name+('　成片' if asset['role']=='finished' else '　精选保护' if asset['protected'] else '')
            item=QListWidgetItem(label);item.setData(Qt.ItemDataRole.UserRole,asset['id']);self.set_candidates.addItem(item)
        self.load_visible_thumbnails()

    def update_set_slot_info(self):
        item=self.set_grid.currentItem()
        if item:self.set_grid.setToolTip(f"当前操作位置：第 {item.data(Qt.ItemDataRole.UserRole+1)+1} 张；首位必须成片。")

    def generation_finished(self,result):
        context=self.completion_context or self.current_context()
        if self.context_matches(context,self.read_context):
            self.refresh_sets(result.get('set_id'))
        self.status.setText(f"{context['album']}　图集 {result.get('count',0)}/{result.get('requested',0)} 张。"+result.get('message','完成'))

    def generate_new_set(self):
        if not self.album:return
        service=self.collections;album=self.album;count=self.set_count.value();second=self.second_cover.isChecked()
        self.run_task(lambda progress,control:service.create_and_generate(album,count,second,control),self.generation_finished,kind='自动生成图集')

    def generate_set_mode(self,replace_unlocked):
        set_id=self.selected_set()
        if not set_id:return self.generate_new_set()
        if self.set_is_busy(set_id):return
        service=self.collections;count=self.set_count.value();second=self.second_cover.isChecked()
        self.run_task(lambda progress,control:service.generate(set_id,count,second,replace_unlocked=replace_unlocked,control=control),
                      self.generation_finished,kind='重做未锁定项' if replace_unlocked else '自动补齐空位',set_id=set_id)

    def use_set_candidate(self):
        item=self.set_candidates.currentItem();set_id,slot=self.set_item()
        if not item or not set_id or self.set_is_busy(set_id):return
        service=self.collections;aid=item.data(Qt.ItemDataRole.UserRole)
        self.run_task(lambda progress,control:(service.replace(set_id,slot,aid) or {'message':'已替换并锁定'}),
                      lambda result:self.refresh_sets(),kind='手动指定图集照片',set_id=set_id)

    def preview_set_candidate(self):
        item=self.set_candidates.currentItem()
        if item:self.open_set_preview([a['id'] for a in self.set_candidate_assets],item.data(Qt.ItemDataRole.UserRole))

    def preview_set_slot(self,item):
        aid=item.data(Qt.ItemDataRole.UserRole)
        if aid:self.open_set_preview([self.set_grid.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.set_grid.count()) if self.set_grid.item(i).data(Qt.ItemDataRole.UserRole)],aid)

    def open_set_preview(self,ids,aid):
        return self.open_preview(aid,ids,editable_ids=[])

    def sync_review_cards(self,rows):
        keep={self.compare.item(row).data(Qt.ItemDataRole.UserRole) for row in rows}
        for aid,card in list(self.review_cards.items()):
            if aid not in keep:
                self.release_review_card(aid)
        for aid in keep:
            if aid in self.review_cards:continue
            asset=self.asset_by_id[aid];item=self.review_items[aid]
            if self.review_card_pool:
                card=self.review_card_pool.pop();card.bind(asset,self.runtime,self.root,self.review_hints[aid])
            else:
                card=PhotoCard(asset,self.runtime,self.root,self.review_hints[aid])
                card.previewRequested.connect(self.open_review_preview);card.decisionRequested.connect(self.review_photo_decide)
                card.selectionRequested.connect(self.select_review_asset)
            self.review_cards[aid]=card;self.compare.setItemWidget(item,self.review_card_widget(card))
            card.show()
        self.highlight_review_selection()

    def release_review_card(self,aid):
        card=self.review_cards.pop(aid)
        if card.thumb_owner is not None:self.thumbnail_loader.cancel(card.thumb_owner)
        card.hide();card.setParent(self.compare);self.compare.removeItemWidget(self.review_items[aid]);self.review_card_pool.append(card)

    def review_card_widget(self,card):
        card.set_compact();card.set_card_width(self.compare.gridSize().width()-CELL_GUTTER)
        wrapper=QWidget();layout=QVBoxLayout(wrapper);layout.setContentsMargins(6,6,10,10);layout.setSpacing(0);layout.addWidget(card,0,Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignLeft)
        return wrapper

    def highlight_review_selection(self):
        if not self.compare.count():return
        for aid,card in self.review_cards.items():
            selected=self.review_items[aid].isSelected()
            if card.property('selected')!=selected:
                card.setProperty('selected',selected)
                card.image_button.setProperty('selected',selected);card.image_button.style().unpolish(card.image_button);card.image_button.style().polish(card.image_button)

    def select_review_asset(self,aid):
        item=self.review_items.get(aid)
        if item:self.compare.setCurrentItem(item)

    def relayout_thumbnail_grids(self):
        zoom=self.thumbnail_slider.value()
        for grid in (self.gallery,self.quality_grid,self.compare,self.set_grid,self.set_candidates):
            width,height,image_height=card_geometry(max(70,min(120,round(zoom*.45))) if grid is self.set_candidates else zoom)
            size=QSize(width+CELL_GUTTER,height+CELL_GUTTER)
            if grid.gridSize()==size:continue
            grid.setUpdatesEnabled(False)
            try:
                grid.setUniformItemSizes(True);grid.setWordWrap(False);grid.setGridSize(size);grid.setIconSize(QSize(width-14,image_height));grid.setSpacing(0)
                if grid is self.compare:
                    for card in self.review_cards.values():card.set_card_width(width)
                grid.doItemsLayout()
            finally:grid.setUpdatesEnabled(True)
            grid.viewport().update()

    def capture_view_position(self):
        if not self.assets or self.assets[0]['album']!=self.album:return None
        position={'context':self.current_context(),'group':self.current_group(),'grids':{}}
        for name in ('gallery','compare','quality_grid','set_grid'):
            position['grids'][name]=capture_grid_position(getattr(self,name))
        return position

    def restore_view_position(self,position):
        for name,state in position['grids'].items():
            restore_grid_position(getattr(self,name),state)
        self.update_gallery_selection()

    def synchronize_open_viewers(self,key=None):
        for dialog in self.findChildren(PhotoPreviewDialog):
            if not dialog.isVisible():continue
            if key is not None and key!=(dialog.store.path,dialog.album):continue
            if dialog.store.path!=self.store.path or Path(dialog.root)!=self.root or dialog.album!=self.album:
                dialog.synchronize(dialog.asset_ids);continue
            ids=[aid for aid in dialog.asset_ids if aid in self.asset_by_id]
            scope=getattr(dialog,'review_scope',None)
            if scope=='similar':
                group=next((g for g in self.group_data if dialog.current_id in group_members(g)),None)
                if group:ids=[aid for aid in group_members(group) if aid in self.asset_by_id];dialog.context=decision_contexts(group,ids)
            elif scope=='gallery' and getattr(dialog,'review_filter',None)==self.filter.currentText():ids=[a['id'] for a in self.gallery_assets()]
            elif scope=='quality':ids=[row['id'] for row in self.filtered_quality()]
            dialog.synchronize(ids)

    def update_native_header(self):
        task=self.last_photo_task
        names={'ordinary':'普通照片','similar':'相似复核','quality':'废片筛查','pending':'待删复核','protected':'精选与成片'}
        secondary=(self.review_screening_mode if task=='similar' else self.quality_screening_mode if task=='quality' else None)==SECONDARY
        self.photo_title.setText(names[task]);self.screening_badge.setVisible(secondary)
        self.strength_caption.setVisible(task=='similar' and not secondary);self.strength.setVisible(task=='similar' and not secondary)
        self.issue_filter.setVisible(task=='quality');self.quality_filter.setVisible(task=='quality');self.quality_sensitivity.setVisible(task=='quality' and not secondary);self.gallery_selection.setVisible(task in {'ordinary','pending','protected'})
        self.filter.setVisible(False)
        group=self.current_group()
        self.review_heading.setText((f"组{group['review_number']}的小组{group['split_number']}" if group.get('split_parent') else f"组{group['review_number']}") if group else '暂无分组')
        self.group_actions.setEnabled(group is not None)
        grid=self.compare if task=='similar' else self.quality_grid if task=='quality' else self.gallery
        name={self.compare:'review_items',self.quality_grid:'quality_items',self.gallery:'gallery_items'}[grid]
        items=getattr(self,name)
        cached=self.photo_counts
        if not cached or cached[0] is not items or cached[1] is not self.asset_by_id or cached[2]!=grid.count():
            ids={grid.item(row).data(Qt.ItemDataRole.UserRole) for row in range(grid.count())}
            counts={'保护':0,'保留':0,'待删':0,'未决定':0}
            for aid in ids & self.asset_by_id.keys():
                asset=self.asset_by_id[aid]
                counts[self.photo_bucket(asset,asset['decision'])]+=1
            cached=(items,self.asset_by_id,grid.count(),ids,counts)
            self.photo_counts=cached
        counts=cached[-1]
        scope={'similar':'当前组','quality':'筛查结果','pending':'本轮复核'}.get(task,'当前列表')
        group_info=''
        if task=='similar' and group:
            group_info=f"　第{group['split_number']}小组，共{group['split_total']}小组" if group.get('split_parent') else f"　第{group['review_number']}组，共{self.group_list.topLevelItemCount()}组"
        detail='　'.join(f'{name} {count}' for name,count in counts.items())
        self.photo_stats.setText(f'<div style="color:#EEEFF2;font-size:14px">{scope} {sum(counts.values())} 张{group_info}</div><div style="color:#9699A3;font-size:12px">{detail}</div>')

    @staticmethod
    def photo_bucket(asset, decision):
        return '保护' if asset['protected'] else {'keep':'保留','delete':'待删','pending':'未决定'}[decision]

    def split_group_at(self,row):
        self.group_list.setCurrentRow(row)
        self.split_review_group()

    def decide_native_selection(self,state):
        grid={0:self.gallery,1:self.compare,5:self.quality_grid}.get(self.tabs.currentIndex())
        if grid is None:return
        if not grid.selectedItems():
            self.status.setText('请先选中要标记的缩略图');return
        if self.tabs.currentIndex()==1:self.review_decide(state)
        elif self.tabs.currentIndex()==5:self.quality_decide(state)
        else:self.gallery_decide(state)

    def scan_menu(self,point):
        menu=QMenu(self);menu.addAction('重新分析',self.start_analysis);menu.addAction('筛查废片',self.start_quality)
        menu.addAction('高强度二次筛查',self.start_secondary_screening);menu.addSeparator();menu.addAction('取消排队任务',self.clear_queued_tasks)
        menu.exec(self.scan_button.mapToGlobal(point))

    def photo_context_menu(self,grid,point):
        item=grid.itemAt(point)
        if not item:return
        if not item.isSelected():grid.setCurrentItem(item)
        menu=QMenu(grid);menu.addAction('查看大图',self.expand_current)
        for text,state in (('保留','keep'),('标记待删','delete'),('撤销决定','pending')):menu.addAction(text,lambda state=state:self.decide_native_selection(state))
        asset=self.asset_by_id.get(item.data(Qt.ItemDataRole.UserRole))
        if asset and (asset['role']=='selected_jpeg' or (asset['role']=='ordinary_jpeg' and asset['logical_key'] in self.selected_keys)):
            action=menu.addAction('移出精选',lambda:self.change_selection(asset,remove=True))
            action.setEnabled(not self.photo_is_locked(asset))
        elif asset and asset['role']=='ordinary_jpeg':
            action=menu.addAction('加入精选',lambda:self.add_photo_to_selected(asset))
            action.setEnabled(not self.photo_is_locked(asset))
        if grid is self.gallery:menu.addSeparator();menu.addAction('加入图集…',self.add_to_set);menu.addAction('关联原片…',self.link_source)
        menu.exec(grid.viewport().mapToGlobal(point))

    def set_context_menu(self,point):
        item=self.set_grid.itemAt(point)
        if not item:return
        self.set_grid.setCurrentItem(item)
        member=self.native_set_members.get(item.data(Qt.ItemDataRole.UserRole+1))
        if member is None:return
        menu=QMenu(self.set_grid)
        menu.addAction('解锁' if member['locked'] else '锁定',self.toggle_set_lock);menu.addAction('移出图集',self.remove_set_item);menu.addAction('向前移动',lambda:self.reorder_set(-1));menu.addAction('向后移动',lambda:self.reorder_set(1));menu.exec(self.set_grid.viewport().mapToGlobal(point))

    def candidate_context_menu(self,point):
        item=self.set_candidates.itemAt(point)
        if item:self.set_candidates.setCurrentItem(item);menu=QMenu(self.set_candidates);menu.addAction('查看大图',self.preview_set_candidate);menu.exec(self.set_candidates.viewport().mapToGlobal(point))

    def resizeEvent(self,event):
        result=super().resizeEvent(event)
        if self.native_ready:
            self.content_layout.setContentsMargins(18 if self.width()<=1000 else 26,23,18 if self.width()<=1000 else 26,14)
            self.thumb_caption.setVisible(self.width()>850);self.thumbnail_slider.setVisible(self.width()>850)
        return result

    def save_layout(self):
        self.save_setting('panel_widths',[self.main_splitter.sizes()[0],self.native_review_splitter.sizes()[0]])
