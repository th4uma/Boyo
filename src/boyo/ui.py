"""Create the final native layout once, with the existing controller fields."""
from PySide6.QtCore import Qt,QSize,QTimer
from PySide6.QtGui import QAction,QKeySequence,QShortcut,QPalette,QColor
from PySide6.QtWidgets import (QAbstractItemView,QCheckBox,QComboBox,QDialog,QDialogButtonBox,
    QHBoxLayout,QHeaderView,QLabel,QListWidget,QListWidgetItem,QMenu,QProgressBar,QPushButton,QSizePolicy,
    QSlider,QSpinBox,QSplitter,QStackedWidget,QTabBar,QTableWidget,QTabWidget,QTextEdit,QToolButton,QVBoxLayout,QWidget)
from .branding import APP_NAME,app_icon
from .file_panel import FilePlanPanel
from .group_navigation import GroupNavigation
from .learning_panel import LearningPanel


def label(text='',name=None):
    value=QLabel(text)
    if name:value.setObjectName(name)
    return value


def grid(multiple=False):
    value=QListWidget();value.setViewMode(QListWidget.ViewMode.IconMode)
    value.setResizeMode(QListWidget.ResizeMode.Adjust);value.setMovement(QListWidget.Movement.Static)
    value.setUniformItemSizes(True);value.setWordWrap(False);value.setSpacing(0)
    if multiple:value.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    return value


def build_ui(self):
    palette=QPalette()
    for role,color in ((QPalette.ColorRole.Window,'#101114'),(QPalette.ColorRole.Base,'#191B20'),
                       (QPalette.ColorRole.AlternateBase,'#15161A'),(QPalette.ColorRole.Button,'#1C1F24'),
                       (QPalette.ColorRole.WindowText,'#EEEFF2'),(QPalette.ColorRole.Text,'#EEEFF2'),
                       (QPalette.ColorRole.ButtonText,'#EEEFF2'),(QPalette.ColorRole.Highlight,'#1E2B25')):palette.setColor(role,QColor(color))
    self.setPalette(palette)
    self.workspace_button=QPushButton('切换工作区');self.workspace_button.clicked.connect(self.choose_workspace)
    self.album_picker=QComboBox()
    self.scan_button=QPushButton('扫描并分析');self.scan_button.setObjectName('primary');self.scan_button.clicked.connect(self.scan)
    self.analyze_button=QPushButton('重新分析',self);self.analyze_button.hide();self.analyze_button.clicked.connect(self.start_analysis)
    self.quality_button=QPushButton('筛查废片',self);self.quality_button.hide();self.quality_button.clicked.connect(self.start_quality)
    self.strength=QComboBox();self.strength.addItems(['保守','标准','较强']);self.strength.setCurrentText(self.settings['strength'])
    self.strength.setToolTip('保守：非常接近的构图；标准：允许轻微取景变化；较强：合并重合较多的同场景构图。这里只生成复核建议。')
    self.strength.currentTextChanged.connect(lambda value:self.save_setting('strength',value))
    self.pause_button=QPushButton('暂停');self.pause_button.clicked.connect(self.pause);self.pause_button.hide()
    self.cancel_button=QPushButton('取消全部任务');self.cancel_button.clicked.connect(self.cancel);self.cancel_button.hide()
    self.progress=QProgressBar();self.progress.setRange(0,100);self.progress.setValue(0);self.progress.hide()
    self.status=QLabel();self.summary=QLabel('',self);self.summary.hide()
    self.settings_notice=QPushButton('设置未保存，重试');self.settings_notice.setObjectName('quiet');self.settings_notice.hide()
    self.settings_notice.clicked.connect(self.settings_writer.retry);self.settings_writer.finished.connect(self.settings_saved)
    self.new_results_button=QPushButton('应用新分析结果',self);self.new_results_button.hide();self.new_results_button.clicked.connect(self.apply_new_results)
    self.learning_status=QPushButton('偏好学习');self.learning_status.setObjectName('quiet');self.learning_status.clicked.connect(self.open_learning_details)
    self.queue_label=QLabel()
    self.tabs=QTabWidget();self.tabs.tabBar().hide()
    for name in ('图库','精简复核','文件整理','图集','设置','废片筛查'):
        page=QWidget();layout=QVBoxLayout(page);layout.setContentsMargins(0,0,0,0);self.tabs.addTab(page,name)
    self.quality_pane=self.tabs.widget(5)
    self.filter=QComboBox(self);self.filter.addItems(['普通 JPG','待删 JPG','受保护图片','精选','成片','全部图片']);self.filter.hide()
    self.filter.currentTextChanged.connect(self.refresh_gallery);self.filter.currentTextChanged.connect(self.gallery_filter_changed)
    self.gallery=grid(True);self.compare=grid(True);self.quality_grid=grid(True);self.set_grid=grid();self.set_candidates=grid()
    self.issue_filter=QComboBox();self.issue_filter.addItems(['全部问题','模糊或虚焦','细节偏软','曝光异常','运动模糊']);self.issue_filter.currentIndexChanged.connect(self.refresh_quality_grid)
    self.quality_filter=QComboBox();self.quality_filter.addItems(['全部候选','仅明显问题','仅可疑问题']);self.quality_filter.currentTextChanged.connect(self.refresh_quality_grid)
    self.quality_sensitivity=QComboBox();self.quality_sensitivity.addItems(['仅明显问题','标准','多找可疑']);self.quality_sensitivity.setCurrentText(self.settings.get('quality_sensitivity','标准'))
    self.quality_sensitivity.currentTextChanged.connect(lambda value:self.save_setting('quality_sensitivity',value))
    self.gallery_selection=QLabel()
    self.group_list=GroupNavigation();self.group_list.currentRowChanged.connect(self.select_group);self.review_cards={}
    self.adopt_button=QPushButton('采纳建议');self.adopt_button.clicked.connect(self.accept_group)
    self.gallery.currentItemChanged.connect(lambda *args:self.update_gallery_selection());self.gallery.itemSelectionChanged.connect(self.update_gallery_selection)
    self.gallery.itemDoubleClicked.connect(self.expand_gallery);self.compare.itemDoubleClicked.connect(lambda item:self.expand_review_asset(item.data(Qt.ItemDataRole.UserRole)))
    self.compare.itemSelectionChanged.connect(self.highlight_review_selection)
    self.quality_grid.itemDoubleClicked.connect(self.expand_quality)
    self.delete_report=QTextEdit();self.delete_report.setReadOnly(True);self.delete_report.setMaximumHeight(90);self.delete_report.hide()
    self.delete_bar=QWidget();delete_layout=QHBoxLayout(self.delete_bar);delete_layout.setContentsMargins(0,0,0,0);delete_layout.addStretch()
    self.delete_entry=QPushButton('执行删除');self.delete_entry.setObjectName('danger');self.delete_entry.clicked.connect(self.execute_delete);delete_layout.addWidget(self.delete_entry);self.delete_bar.hide()
    self.delete_entry.setToolTip('JPG移入可恢复的待删备份；唯一配对的RAW和XMP移入deleteraw，保留冲突校验与恢复记录。')
    self.file_panels={}
    build_set_controls(self);build_settings(self)
    self.workspaces=QTabBar();self.workspaces.setDrawBase(False);self.workspaces.setExpanding(False);self.workspaces.setFocusPolicy(Qt.FocusPolicy.StrongFocus);self.workspaces.setAccessibleName('工作区')
    for name in ('照片精简','文件工具','自动图集'):self.workspaces.addTab(name)
    self.side_stack=QStackedWidget();self.photo_navigation=QListWidget();self.file_navigation=QListWidget();self.set_list=QListWidget()
    for key,title in (('ordinary','普通照片'),('similar','相似复核'),('quality','废片筛查'),('pending','待删复核'),('protected','精选与成片')):
        item=QListWidgetItem(title);item.setSizeHint(QSize(132,48));item.setData(Qt.ItemDataRole.UserRole,key);self.photo_navigation.addItem(item)
    self.photo_navigation.setAccessibleName('照片精简功能');self.file_navigation.setAccessibleName('文件工具');self.set_list.setAccessibleName('图集')
    self.photo_navigation.currentRowChanged.connect(self.photo_task_changed);self.file_navigation.addItems(['补齐精选RAW','孤立RAW','操作记录与恢复'])
    self.file_navigation.currentRowChanged.connect(self.file_task_changed);self.set_list.currentRowChanged.connect(self.refresh_set_items)
    for navigation in (self.photo_navigation,self.file_navigation,self.set_list):
        navigation.setWordWrap(False);navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        navigation.viewport().setAutoFillBackground(False);self.side_stack.addWidget(navigation)
    self.position_timer=QTimer(self);self.position_timer.setSingleShot(True);self.position_timer.setInterval(600);self.position_timer.timeout.connect(self.flush_work_position)
    self.shortcuts=[]
    for key,fn in {'K':lambda:self.decide_current('keep'),'D':lambda:self.decide_current('delete'),'U':lambda:self.decide_current('pending'),
                   'Ctrl+Z':lambda:self.decide_current('pending'),'Return':self.expand_current,'Ctrl+A':self.select_current_page}.items():
        shortcut=QShortcut(QKeySequence(key),self);shortcut.setAutoRepeat(False);shortcut.activated.connect(lambda fn=fn:self.shortcut_action(fn));self.shortcuts.append(shortcut)
    assemble_workspaces(self)
    if self.asynchronous:self.ready.connect(lambda:QTimer.singleShot(0,self,self.ensure_files))
    else:build_files(self)
    self.workspaces.currentChanged.connect(self.workspace_changed);self.tabs.currentChanged.connect(self.tab_changed)


def build_files(self):
    self.file_stack=QStackedWidget();self.tabs.widget(2).layout().addWidget(self.file_stack)
    for kind,title,note,execute_text in (('fill_raw','补齐精选RAW','补齐精选照片对应的RAW和XMP，移出失去配对的副本。','执行补齐与清理'),
                                         ('orphan','孤立RAW','没有对应JPG的RAW移入本组deleteraw。','移入deleteraw')):
        panel=FilePlanPanel(self,kind,title,note,execute_text);self.file_panels[kind]=panel;self.file_stack.addWidget(panel)
    page=QWidget();QVBoxLayout(page).setContentsMargins(0,0,0,0);self.file_stack.addWidget(page)
    self.journal=QTableWidget(0,5);self.journal.setHorizontalHeaderLabels(['记录号','状态','操作','原位置','备份位置'])
    self.journal.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);self.journal.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    build_native_history(self)
    self.export_panel=FilePlanPanel(self,'export','图集导出','将当前图集按顺序复制到本组的图集目录，不修改原片。','执行导出');self.export_panel.setMaximumHeight(250);self.export_panel.hide()
    self.tabs.widget(3).layout().addWidget(self.export_panel)


def build_set_controls(self):
    self.set_count=QSpinBox();self.set_count.setRange(1,30);self.set_count.setValue(self.settings['set_size']);self.set_count.setMinimumWidth(65)
    self.second_cover=QCheckBox('第2张可用成片');self.second_cover.setChecked(self.settings['second_cover'])
    self.generate_button=QPushButton('自动生成图集');self.generate_button.setObjectName('primary');self.generate_button.clicked.connect(self.generate_new_set)
    self.fill_set_action=QAction('补齐空位',self);self.fill_set_action.triggered.connect(lambda:self.generate_set_mode(False))
    self.redo_set_action=QAction('重做未锁定项',self);self.redo_set_action.triggered.connect(lambda:self.generate_set_mode(True))
    self.set_summary=QLabel();self.set_candidate_filter=QComboBox();self.set_candidate_filter.addItems(['可用照片','成片封面','普通照片'])
    self.set_candidate_filter.currentIndexChanged.connect(self.refresh_set_candidates)
    self.set_candidates.itemDoubleClicked.connect(lambda item:self.preview_set_candidate())
    self.set_grid.currentItemChanged.connect(lambda *args:self.update_set_slot_info());self.set_grid.itemDoubleClicked.connect(self.preview_set_slot)
    self.current_set_view=None
    self.set_count.valueChanged.connect(self.set_options_changed);self.second_cover.toggled.connect(self.set_options_changed)


def build_settings(self):
    self.settings_dialog=QDialog(self);self.settings_dialog.setWindowTitle(f'{APP_NAME} 设置');self.settings_dialog.resize(850,700)
    layout=QVBoxLayout(self.settings_dialog);layout.addWidget(self.workspace_button)
    relocate=QPushButton("重新定位原图库");relocate.clicked.connect(self.relocate_workspace);layout.addWidget(relocate)
    self.learning_page=QWidget();inner=QVBoxLayout(self.learning_page);self.learning_panel=LearningPanel(self);self.learning=self.learning_panel.details;inner.addWidget(self.learning_panel,1)
    bar=QHBoxLayout();bar.addWidget(QLabel('同时分析照片数'));self.analysis_workers=QSpinBox();self.analysis_workers.setRange(0,8);self.analysis_workers.setSpecialValueText('自动')
    self.analysis_workers.setValue(self.settings.get('analysis_workers',0));self.analysis_workers.valueChanged.connect(lambda v:self.save_setting('analysis_workers',v));bar.addWidget(self.analysis_workers)
    bar.addWidget(QLabel('额外间隔'));self.delay=QSpinBox();self.delay.setRange(0,2000);self.delay.setSuffix(' ms');self.delay.setValue(self.settings['delay_ms'])
    self.delay.valueChanged.connect(lambda v:self.save_setting('delay_ms',v));bar.addWidget(self.delay);bar.addStretch();inner.addLayout(bar);layout.addWidget(self.learning_page,1)
    self.learning_refresh_timer=QTimer(self);self.learning_refresh_timer.setSingleShot(True);self.learning_refresh_timer.setInterval(250);self.learning_refresh_timer.timeout.connect(self.refresh_learning)
    self.workspace_button.setToolTip('选择照片所在的工作区')
    prune=QPushButton('清理过期缓存');prune.setToolTip('仅清理各图库均不再引用的生成缩略图与构图缓存，不删除原照片。');prune.clicked.connect(self.prune_cache);layout.addWidget(prune)
    buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Close);buttons.rejected.connect(self.settings_dialog.hide);layout.addWidget(buttons)


def assemble_workspaces(self):
    body=QWidget();self.setCentralWidget(body)
    root=QVBoxLayout(body);root.setContentsMargins(0,0,0,0);root.setSpacing(0)
    top=QWidget();top.setObjectName('topbar');top.setFixedHeight(66);row=QHBoxLayout(top);row.setContentsMargins(24,0,24,0);row.setSpacing(22)
    monogram=label('','brandMark');monogram.setFixedSize(36,36);monogram.setAlignment(Qt.AlignmentFlag.AlignCenter)
    monogram.setPixmap(app_icon().pixmap(QSize(36,36),self.devicePixelRatioF()));row.addWidget(monogram)
    row.addWidget(label(APP_NAME,'brand'));self.workspaces.setObjectName('mainNavigation');row.addWidget(self.workspaces);row.addStretch()
    settings=QPushButton('设置');settings.setObjectName('quiet');settings.clicked.connect(self.open_settings);row.addWidget(settings);root.addWidget(top)
    toolbar=QWidget();toolbar.setObjectName('albumBar');toolbar.setFixedHeight(64);bar=QHBoxLayout(toolbar);bar.setContentsMargins(24,12,24,12);bar.setSpacing(14)
    bar.addWidget(label('当前照片组','subtle'));self.album_picker.setMinimumWidth(210);self.album_picker.setMaximumWidth(290);bar.addWidget(self.album_picker)
    bar.addWidget(self.scan_button)
    self.scan_button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.scan_button.customContextMenuRequested.connect(self.scan_menu)
    self.task_action=QPushButton('更多');self.task_action.setObjectName('quiet');self.task_action.clicked.connect(lambda:self.scan_menu(self.scan_button.rect().bottomLeft()));bar.addWidget(self.task_action)
    bar.addWidget(self.pause_button);bar.addWidget(self.cancel_button);bar.addStretch();bar.addWidget(self.learning_status);root.addWidget(toolbar)
    middle=QSplitter();middle.setHandleWidth(1);middle.setChildrenCollapsible(False);self.main_splitter=middle
    self.native_sidebar=QWidget();self.native_sidebar.setObjectName('sidebar');self.native_sidebar.setMinimumWidth(144);self.native_sidebar.setMaximumWidth(320);side=QVBoxLayout(self.native_sidebar);side.setContentsMargins(0,20,0,12);side.setSpacing(12)
    self.side_caption=label('照片精简','subtle');self.side_caption.setContentsMargins(14,0,12,0);side.addWidget(self.side_caption)
    self.side_stack.setMinimumWidth(0);self.side_stack.setMaximumWidth(16777215);side.addWidget(self.side_stack,1)
    for nav in (self.photo_navigation,self.file_navigation,self.set_list):
        nav.setObjectName('sideNavigation');nav.setSpacing(0);nav.setFocusPolicy(Qt.FocusPolicy.StrongFocus);nav.setWordWrap(False)
    self.new_set_native=QPushButton('＋ 手动新建');self.new_set_native.setObjectName('quiet');self.new_set_native.clicked.connect(self.new_set);self.new_set_native.hide();side.addWidget(self.new_set_native)
    middle.addWidget(self.native_sidebar)
    content=QWidget();self.native_content=content;self.content_layout=QVBoxLayout(content);self.content_layout.setContentsMargins(26,23,26,14);self.content_layout.setSpacing(12)
    build_photo_header(self);build_native_photo_pages(self)
    self.tabs.setDocumentMode(True)
    for index in range(self.tabs.count()):self.tabs.widget(index).layout().setContentsMargins(0,0,0,0) if self.tabs.widget(index).layout() else None
    self.content_layout.addWidget(self.tabs,1);middle.addWidget(content);middle.setStretchFactor(0,0);middle.setStretchFactor(1,1)
    width=self.settings.get('panel_widths',[156,250])[0];middle.setSizes([width,self.width()-width-1]);root.addWidget(middle,1)
    middle.splitterMoved.connect(self.save_layout);self.native_review_splitter.splitterMoved.connect(self.save_layout)
    footer=QWidget();footer.setObjectName('statusBar');footer.setFixedHeight(34);line=QHBoxLayout(footer);line.setContentsMargins(24,0,24,0);line.setSpacing(12)
    self.status.clear();self.status.setObjectName('statusText');self.status.setWordWrap(False);self.status.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred);line.addWidget(self.status,1)
    line.addWidget(self.settings_notice);line.addWidget(self.queue_label);self.progress.setFixedWidth(120);line.addWidget(self.progress);root.addWidget(footer)
    self.new_results_button.hide();self.summary.hide()
    build_native_sets(self)
    self.native_ready=True

def build_photo_header(self):
    self.photo_heading=QWidget();row=QHBoxLayout(self.photo_heading);row.setContentsMargins(0,0,0,0);row.setSpacing(24)
    self.photo_title=label('普通照片','photoTitle');row.addWidget(self.photo_title)
    self.screening_badge=label('二次筛查','screeningBadge');self.screening_badge.hide();row.addWidget(self.screening_badge);row.addStretch()
    self.photo_stats=label();self.photo_stats.setTextFormat(Qt.TextFormat.RichText);row.addWidget(self.photo_stats);self.content_layout.addWidget(self.photo_heading)
    self.photo_tools=QWidget();tools=QHBoxLayout(self.photo_tools);tools.setContentsMargins(0,0,0,0);tools.setSpacing(12)
    self.strength_caption=label('精简强度','muted');tools.addWidget(self.strength_caption);tools.addWidget(self.strength)
    tools.addWidget(self.issue_filter);tools.addWidget(self.quality_filter);tools.addWidget(self.quality_sensitivity);self.quality_sensitivity.setToolTip('废片筛查敏感度；修改后从更多菜单重新筛查。');tools.addWidget(self.gallery_selection);tools.addStretch()
    self.clear_marks_button=QPushButton('清除标记');self.clear_marks_button.clicked.connect(lambda:self.safe(self.clear_marks));tools.addWidget(self.clear_marks_button)
    self.thumb_caption=label('缩略图','muted');tools.addWidget(self.thumb_caption);self.thumbnail_slider=QSlider(Qt.Orientation.Horizontal);self.thumbnail_slider.setRange(170,350);self.thumbnail_slider.setValue(int(self.settings.get('thumbnail_width',230)));self.thumbnail_slider.setFixedWidth(96);tools.addWidget(self.thumbnail_slider)
    self.thumbnail_slider.valueChanged.connect(lambda _:self.scroll_updates.schedule())
    self.thumbnail_slider.sliderReleased.connect(lambda:self.save_setting('thumbnail_width',self.thumbnail_slider.value()))
    self.content_layout.addWidget(self.photo_tools)

def build_native_photo_pages(self):
    for index,stack in ((0,self.gallery),(1,self.compare),(5,self.quality_grid)):
        page=self.tabs.widget(index);layout=page.layout();layout.setContentsMargins(0,0,0,0);layout.setSpacing(10)
        if index==1:
            self.native_review_splitter=QSplitter();self.native_review_splitter.setHandleWidth(1);self.native_review_splitter.setChildrenCollapsible(False)
            self.group_list.setObjectName('groupNavigation');self.group_list.setMinimumWidth(190);self.group_list.setMaximumWidth(400)
            self.group_list.splitRequested.connect(self.split_group_at)
            right=QWidget();inner=QVBoxLayout(right);inner.setContentsMargins(16,0,0,0);inner.setSpacing(10)
            heading=QHBoxLayout();self.review_heading=label('','photoMeta');heading.addWidget(self.review_heading,1)
            self.group_actions=QWidget();actions=QHBoxLayout(self.group_actions);actions.setContentsMargins(0,0,0,0);actions.setSpacing(8)
            self.group_keep_action=QPushButton('整组保留');self.group_keep_action.clicked.connect(self.keep_group)
            self.group_delete_action=QPushButton('整组待删');self.group_delete_action.clicked.connect(self.delete_group)
            for button in (self.adopt_button,self.group_keep_action,self.group_delete_action):actions.addWidget(button)
            inner.addLayout(heading);inner.addWidget(stack,1)
            self.native_review_splitter.addWidget(self.group_list);self.native_review_splitter.addWidget(right)
            self.native_review_splitter.setStretchFactor(0,0);self.native_review_splitter.setStretchFactor(1,1)
            width=self.settings.get('panel_widths',[156,250])[1];self.native_review_splitter.setSizes([width,self.width()-width-210])
            layout.addWidget(self.native_review_splitter,1);self.group_list.show()
        else:layout.addWidget(stack,1)
        stack.show()
        footer=QWidget();row=QHBoxLayout(footer);row.setContentsMargins(0,4,0,0);row.setSpacing(8)
        if index==1:row.addWidget(self.group_actions)
        row.addStretch()
        if index==1:
            self.native_review_footer=footer
            self.review_keep_selection=QPushButton('保留所选');self.review_keep_selection.setProperty('photoDecision','keep');self.review_keep_selection.clicked.connect(lambda:self.decide_native_selection('keep'));row.addWidget(self.review_keep_selection)
            self.review_delete_selection=QPushButton('所选待删');self.review_delete_selection.setProperty('photoDecision','delete');self.review_delete_selection.clicked.connect(lambda:self.decide_native_selection('delete'));row.addWidget(self.review_delete_selection)
        else:
            for text,state in (('保留','keep'),('标记待删','delete'),('撤销决定','pending')):
                button=QPushButton(text);button.setProperty('photoDecision',state);button.clicked.connect(lambda checked=False,state=state:self.decide_native_selection(state));row.addWidget(button)
        if index==0:
            self.native_gallery_footer=footer;layout.addWidget(self.delete_report);layout.addWidget(footer);layout.addWidget(self.delete_bar)
        elif index==1:inner.addWidget(footer)
        else:layout.addWidget(footer)
        grid={0:self.gallery,1:self.compare,5:self.quality_grid}[index]
        grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);grid.customContextMenuRequested.connect(lambda point,grid=grid:self.photo_context_menu(grid,point))
    self.gallery_selection.show();self.strength.hide();self.strength_caption.hide();self.issue_filter.hide();self.quality_filter.hide();self.quality_sensitivity.hide()

def build_native_sets(self):
    page=self.tabs.widget(3);layout=page.layout();layout.setSpacing(18)
    header=QHBoxLayout();header.addWidget(label('自动图集','title'),1);header.addWidget(self.generate_button);self.generate_button.show();layout.addLayout(header)
    options=QHBoxLayout();options.setSpacing(12);options.addWidget(label('每集','muted'));options.addWidget(self.set_count);self.set_count.show();options.addWidget(label('张','muted'));options.addSpacing(8);options.addWidget(self.second_cover);self.second_cover.show();options.addStretch();layout.addLayout(options)
    split=QSplitter();split.setHandleWidth(1);split.setChildrenCollapsible(False)
    left=QWidget();inner=QVBoxLayout(left);inner.setContentsMargins(0,0,20,0);inner.setSpacing(12)
    title=QHBoxLayout();self.native_set_title=label('图集','photoMeta');title.addWidget(self.native_set_title,1);title.addWidget(self.set_summary);self.set_summary.setObjectName('muted');self.set_summary.show();inner.addLayout(title)
    inner.addWidget(self.set_grid,1);self.set_grid.show()
    actions=QHBoxLayout();actions.setSpacing(8)
    more=QToolButton();more.setText('图集操作');more.setObjectName('quiet');more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    menu=QMenu(more);menu.addAction(self.fill_set_action);menu.addAction(self.redo_set_action);menu.addSeparator();menu.addAction('删除图集',self.drop_set);more.setMenu(menu);actions.addWidget(more);actions.addStretch()
    export=QPushButton('导出图集');export.clicked.connect(self.export_set);actions.addWidget(export);inner.addLayout(actions);split.addWidget(left)
    self.style_set_button=QPushButton('一键修图');self.style_set_button.setObjectName('primary');self.style_set_button.setToolTip('参考封面调色，导出修图副本');self.style_set_button.clicked.connect(self.style_current_set);actions.addWidget(self.style_set_button)
    right=QWidget();right.setMinimumWidth(190);right.setMaximumWidth(300);candidate=QVBoxLayout(right);candidate.setContentsMargins(20,0,0,0);candidate.setSpacing(12)
    candidate.addWidget(label('可用照片','photoMeta'));self.set_candidates.setToolTip('先选图集中的位置，再点候选替换。手选自动锁定。')
    candidate.addWidget(self.set_candidate_filter);self.set_candidate_filter.show();candidate.addWidget(self.set_candidates,1);self.set_candidates.show()
    self.set_candidates.setViewMode(QListWidget.ViewMode.IconMode);self.set_candidates.setResizeMode(QListWidget.ResizeMode.Adjust);self.set_candidates.setMovement(QListWidget.Movement.Static)
    self.set_candidates.itemClicked.connect(lambda _:self.use_set_candidate());self.set_candidates.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.set_candidates.customContextMenuRequested.connect(self.candidate_context_menu)
    split.addWidget(right);split.setSizes([900,240]);split.setStretchFactor(0,1);layout.addWidget(split,1)
    self.set_grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.set_grid.customContextMenuRequested.connect(self.set_context_menu)

def build_native_history(self):
    page=self.file_stack.widget(2);layout=page.layout();layout.setSpacing(16)
    layout.addWidget(label('操作记录与恢复','title'))
    line=QHBoxLayout();self.history_summary=label('','muted');line.addWidget(self.history_summary,1)
    self.history_more=QPushButton('加载更早记录');self.history_more.clicked.connect(self.load_older_history);line.addWidget(self.history_more);layout.addLayout(line)
    self.history_stack=QStackedWidget();self.history_stack.addWidget(self.journal)
    empty=label('当前拍摄组还没有文件操作记录','muted');empty.setAlignment(Qt.AlignmentFlag.AlignCenter);self.history_stack.addWidget(empty);layout.addWidget(self.history_stack,1)
    self.journal.show();self.journal.viewport().show();self.journal.horizontalHeader().show()
    self.journal.setWordWrap(False);self.journal.verticalHeader().hide();self.journal.verticalHeader().setDefaultSectionSize(46)
    header=self.journal.horizontalHeader();header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    for col,width in ((0,65),(1,95),(2,70)):header.setSectionResizeMode(col,QHeaderView.ResizeMode.Fixed);self.journal.setColumnWidth(col,width)
    bar=QHBoxLayout();bar.addStretch()
    self.history_reconcile=QPushButton('核对中断记录');self.history_reconcile.clicked.connect(self.reconcile_interrupted);self.history_reconcile.hide();bar.addWidget(self.history_reconcile)
    self.history_restore=QPushButton('恢复所选文件');self.history_restore.clicked.connect(self.restore_item);bar.addWidget(self.history_restore);layout.addLayout(bar)
    self.journal.currentCellChanged.connect(lambda *args:self.update_history_controls())
