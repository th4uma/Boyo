"""Native Boyo palette and spacing, matching the HTML layout reference."""
BOYO_STYLE='''
QWidget#topbar,QWidget#sidebar {background:#15161A;}
QLabel#screeningBadge {background:#263D33;color:#CAD9D0;padding:4px 8px;}
QTreeWidget#groupNavigation {background:transparent;border:0;outline:0;}
QTreeWidget#groupNavigation::item {padding:0;margin:0;border:0;}
QTreeWidget#groupNavigation::item:selected {background:transparent;}
QTreeWidget::branch {background:transparent;}
QGraphicsView {background:#101114;border:0;}
QPushButton:focus,QToolButton:focus {background:#202127;}
QMainWindow,QDialog {background:#101114;}
QWidget {color:#EEEFF2;font-family:'Microsoft YaHei';font-size:14px;}
QWidget#topbar {border-bottom:1px solid #24262C;}
QWidget#albumBar {background:#121317;border-bottom:1px solid #24262C;}
QWidget#sidebar {border:0;}
QWidget#statusBar {background:#121317;border-top:1px solid #24262C;}
QLabel {background:transparent;}
QLabel#brand {font-family:'Segoe UI';font-size:24px;font-weight:600;color:#E4E7E4;}
QLabel#brandMark {background:transparent;border:0;}
QLabel#title,QLabel#photoTitle {font-size:24px;font-weight:600;color:#E4E7E4;}
QLabel#drawerTitle {font-size:18px;font-weight:600;color:#E4E7E4;}
QLabel#learningBadge {background:#263D33;color:#CAD9D0;border:2px solid #456352;border-radius:0px;padding:7px 12px;}
QLabel#learningMetric {background:#242424;border:2px solid #3A403C;border-radius:0px;padding:12px;}
QLabel#learningReason {background:#242B26;border:2px solid #3A403C;border-radius:0px;padding:12px;color:#CAD2CC;}
QLabel#eyebrow {font-size:10px;color:#A9B0AA;}
QLabel#muted,QLabel#description {color:#9699A3;font-size:12px;}
QLabel#subtle,QLabel#statusText {color:#9699A3;font-size:11px;}
QLabel#photoStat {color:#E4E7E4;font-size:18px;}
QLabel#photoMeta {font-size:12px;}
QPushButton,QToolButton {background:#1C1F24;border:0;border-radius:4px;padding:8px 13px;outline:0;}
QPushButton:hover,QToolButton:hover {background:#292D34;}
QPushButton:pressed,QToolButton:pressed {background:#131519;}
QPushButton:disabled,QToolButton:disabled {color:#737781;background:#191B20;}
QPushButton#primary {background:#254D3C;color:#E6F5EC;}
QPushButton#primary:hover {background:#30634C;}
QPushButton#primary:disabled {background:#1C1F24;color:#737781;}
QPushButton#danger {background:#382A2C;color:#E7B0B5;}
QPushButton#quiet,QToolButton#quiet {background:#1C1F24;border-color:transparent;color:#C1C4CC;}
QPushButton#quiet:hover,QToolButton#quiet:hover {background:#2D2D2D;color:#E4E7E4;}
QPushButton[photoDecision="keep"] {color:#A5C9AF;}
QPushButton[photoDecision="delete"] {color:#DEAAAF;}
QPushButton[photoDecision]:disabled {color:#737B75;}
QComboBox,QSpinBox,QLineEdit {background:#1B1D22;border:1px solid #292C33;border-radius:4px;padding:7px 10px;selection-background-color:#1E2B25;}
QComboBox::drop-down {border:0;width:22px;}
QComboBox QAbstractItemView {background:#222623;selection-background-color:#263D33;outline:0;}
QTabWidget::pane {border:0;}
QTabBar::tab {background:transparent;color:#A9B0AA;padding:14px 16px;border:0;border-bottom:2px solid transparent;outline:0;}
QTabBar::tab:selected {color:#E4E7E4;border-bottom-color:#7DA58E;}
QTabBar::tab:selected:focus {background:#263D33;border-bottom-color:#A5C9AF;}
QTabBar::tab:hover {color:#E4E7E4;}
QTabBar#mainNavigation::tab {min-height:34px;}
QListWidget {background:transparent;border:0;outline:0;}
QListWidget#sideNavigation {font-size:13px;}
QWidget#sidebar QStackedWidget,QListWidget#sideNavigation,QListWidget#sideNavigation QWidget {background:transparent;}
QListWidget::item {padding:0;border:0;}
QListWidget::item:selected {background:transparent;}
QTableWidget,QTextEdit {background:#242424;border:2px solid #3A403C;border-radius:0px;outline:0;selection-background-color:#263D33;}
QHeaderView::section {background:#202622;color:#B9C2BB;padding:12px 15px;border:0;font-size:12px;}
QTableWidget {font-size:12px;gridline-color:#3A403C;}
QTableWidget::item {padding:9px 12px;border-bottom:2px solid #3A403C;}
QTextEdit {padding:8px 10px;color:#C5CFC7;font-size:12px;}
QCheckBox {spacing:8px;font-size:12px;}
QCheckBox::indicator {width:14px;height:14px;border:2px solid #596B5E;background:#222623;border-radius:0px;}
QCheckBox::indicator:checked {background:#285442;border-color:#7DA58E;}
QSlider::groove:horizontal {height:4px;border-radius:0px;background:#3A403C;}
QSlider::sub-page:horizontal {background:#7DA58E;border-radius:0px;}
QSlider::handle:horizontal {background:#7DA58E;width:13px;margin:-5px 0;border-radius:0px;}
QProgressBar {border:0;background:#2D2D2D;border-radius:0px;max-height:5px;min-height:5px;color:transparent;}
QProgressBar::chunk {background:#7DA58E;border-radius:0px;}
QFrame#photoCard {background:transparent;border:0;}
QPushButton#thumbnailImage {background:#191B20;border:2px solid transparent;border-radius:0px;padding:0;color:#9699A3;font-size:11px;}
QPushButton#thumbnailImage[selected="true"] {border-color:#73B596;}
QMenu {background:#2D2D2D;border:2px solid #3A403C;}
QMenu::item {padding:9px 20px;}
QMenu::item:selected {background:#263D33;}
QScrollBar:vertical {background:transparent;width:10px;margin:0;}
QScrollBar::handle:vertical {background:#58675D;min-height:28px;border-radius:0px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
QScrollBar:horizontal {background:transparent;height:9px;}
QScrollBar::handle:horizontal {background:#58675D;min-width:28px;border-radius:0px;}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {width:0;}
QSplitter::handle {background:#24262C;}
QSplitter::handle:hover {background:#73B596;}
QToolTip {background:#2D2D2D;color:#E4E7E4;border:2px solid #7DA58E;padding:6px;}
'''
