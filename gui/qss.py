"""Mẫu QSS duy nhất cho toàn bộ PayrollSuite — tách riêng khỏi ``gui/theme.py`` để giữ mỗi file gọn < 350 dòng.

Mọi màu đi qua biến ``$token`` của ``Palette`` (Light Slate / Dark Charcoal), không đặt cứng mã màu trong widget.
"""

from __future__ import annotations

from string import Template

QSS_TEMPLATE = Template("""
QWidget { color: $text; }
QMainWindow, QDialog, #AppRoot { background: $bg; }
QToolTip { background: $surface; color: $text; border: 1px solid $border; padding: 5px 8px; }
QLabel[role="muted"] { color: $text_muted; }
QLabel[role="hint"] { color: $text_muted; font-size: ${small_pt}pt; }
QLabel[role="section"] { color: $text_muted; font-weight: 600; }
#TopBar { background: $surface; border-bottom: 1px solid $border; }
#AppName { font-weight: 700; color: $accent_text; }
#ToolbarTitle { font-size: ${title_pt}pt; font-weight: 600; }
#TopBarDivider { background: $border; }
QToolButton { background: transparent; border: none; border-radius: 6px; padding: 4px 8px; }
QToolButton:hover { background: $hover; }
QToolButton:checked { background: $accent_soft; color: $accent_text; }
#LangSwitch { border: 1px solid $border; border-radius: 7px; background: $surface_alt; }
#LangSwitch QToolButton { padding: 2px 9px; border-radius: 5px; font-weight: 600; color: $text_muted; }
#LangSwitch QToolButton:checked { background: $surface; color: $accent_text; }
#Sidebar { background: $sidebar; border-right: 1px solid $border; }
#Sidebar QPushButton { text-align: left; background: transparent; border: none;
    border-left: 3px solid transparent; border-radius: 6px; padding: 0 10px; color: $text_muted; }
#Sidebar QPushButton:hover { background: $hover; color: $text; }
#Sidebar QPushButton:checked { background: $nav_active_bg; color: $nav_active_fg; font-weight: 600;
    border-left: 3px solid $nav_active_bar; }
#Footer { background: $surface; border-top: 1px solid $border; }
#Footer QLabel { color: $text_muted; }
#StatusBadge { background: transparent; color: $text_muted; padding: 0; }
#StatusDot { background: $success; border: none; border-radius: 3px; }
#StatusDot[state="info"] { background: $text_disabled; }
QProgressBar { border: none; background: $surface_alt; border-radius: 3px; max-height: 6px; }
QProgressBar::chunk { background: $accent; border-radius: 3px; }
QPushButton { background: $surface; border: 1px solid $border; border-radius: 6px; padding: 5px 14px; }
QPushButton:hover { border-color: $accent; }
QPushButton:pressed { background: $hover; }
QPushButton:default, QPushButton[primary="true"] { background: $accent; color: $on_accent;
    border-color: $accent; font-weight: 600; }
QPushButton:disabled { color: $text_disabled; background: $surface_alt; border-color: $grid; font-weight: 400; }
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit { background: $surface; border: 1px solid $border;
    border-radius: 6px; padding: 3px 8px; selection-background-color: $selection; selection-color: $text; }
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover, QLineEdit:hover { border-color: $scroll_hover; }
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus { border-color: $accent; }
QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {
    color: $text_disabled; background: $surface_alt; }
QComboBox QAbstractItemView { background: $surface; border: 1px solid $border; outline: 0;
    selection-background-color: $selection; selection-color: $text; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid $scroll_hover; border-radius: 4px;
    background: $surface; }
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; image: url($asset_check); }
QCheckBox::indicator:disabled { background: $surface_alt; border-color: $grid; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox::down-arrow { image: url($asset_down); width: 12px; height: 12px; }
QSpinBox, QDoubleSpinBox { padding-right: 22px; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    border: none; width: 20px; background: transparent; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-position: top right; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-position: bottom right; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url($asset_up); width: 10px; height: 10px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url($asset_down); width: 10px; height: 10px; }
QTableView, QTableWidget { background: $surface; alternate-background-color: $surface_alt; gridline-color: $grid;
    border: 1px solid $border; selection-background-color: $selection; selection-color: $text; outline: 0; }
#FrozenColumns { border: none; border-right: 1px solid $border; }
QHeaderView { background: $header; border: none; border-bottom: 1px solid $border; }
QHeaderView#RowHeader { background: transparent; border: none; }
QHeaderView::section:horizontal { background: $header; color: $header_text; border: none;
    border-right: 1px solid $grid; padding: 6px 14px; font-weight: 600; }
QHeaderView::section:horizontal:last, QHeaderView::section:horizontal:only-one { border-right: none; }
QHeaderView::section:vertical { background: $surface; color: $text_muted; border: none;
    border-right: 1px solid $grid; border-bottom: 1px solid $grid; padding: 0 8px; font-weight: 400; }
QTableCornerButton::section { background: $header; border: none; border-right: 1px solid $grid;
    border-bottom: 1px solid $border; }
#HeaderFiller { background: $header; border: none; border-bottom: 1px solid $border; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; }
QScrollBar::handle:vertical { background: $scroll; border-radius: 4px; min-height: 28px; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll; border-radius: 4px; min-width: 28px; margin: 2px; }
QScrollBar::handle:hover { background: $scroll_hover; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QSplitter::handle { background: $border; }
QSplitter::handle:horizontal { width: 1px; }
QTabWidget::pane { border: 1px solid $border; border-radius: 8px; background: $surface; top: -1px; }
QTabBar::tab { padding: 7px 16px; color: $text_muted; background: transparent; border: none;
    border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: $accent_text; border-bottom-color: $accent; font-weight: 600; }
QTabBar::tab:hover { color: $text; }
QGroupBox { border: 1px solid $border; border-radius: 8px; margin-top: 1.1em; padding: 12px 10px 10px 10px;
    background: $surface; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: $text_muted; font-weight: 600; }
#Drawer { background: $surface; border-left: 1px solid $border; }
#DrawerTitle { font-weight: 600; }
#DrawerPending[state="pending"] { background: $warn_bg; color: $warning; border-radius: 9px;
    padding: 2px 9px; font-weight: 600; }
#DrawerPending[state="resolved"] { background: $success_bg; color: $success; border-radius: 9px;
    padding: 2px 9px; font-weight: 600; }
#DrawerPending[state="empty"] { background: transparent; color: $text_muted; padding: 2px 4px; }
#DrawerGuideBtn { background: $surface_alt; color: $accent_text; border: 1px solid $border; border-radius: 6px;
    padding: 3px 8px; font-weight: 600; }
#DrawerGuideBtn:hover { background: $accent_soft; border-color: $accent; }
#DrawerBadge { background: $warn_bg; color: $warning; border-radius: 8px; font-weight: 700; padding: 8px 4px; }
#DrawerBadge[state="resolved"] { background: $success_bg; color: $success; }
#DrawerHint { background: $warn_bg; color: $warning; border-top: 1px solid $border; padding: 6px 12px;
    font-size: ${small_pt}pt; }
#DrawerBulk { background: $surface_alt; border-top: 1px solid $border; }
#GuideTitle { font-size: ${title_pt}pt; font-weight: 700; }
#GuideEmpty { color: $text_muted; padding: 18px 4px; }
#Toast { background: $surface; border: 1px solid $border; border-radius: 8px; }
#Toast[kind="success"] { border-left: 4px solid $success; }
#Toast[kind="info"] { border-left: 4px solid $accent; }
#Toast[kind="warning"] { border-left: 4px solid $warning; }
#Toast[kind="error"] { border-left: 4px solid $error; }
#ErrorCard { background: $surface; border: 1px solid $border; border-radius: 8px; }
#PlaceholderTitle { font-size: ${h1_pt}pt; font-weight: 600; }
#ConfigCard { background: $surface; border: 1px solid $border; border-radius: 8px; }
#ConfigHeaderBtn { background: transparent; border: none; text-align: left; font-weight: 600; padding: 2px 4px; }
#ConfigHeaderBtn:hover { color: $accent_text; }
#ModeSwitch { border: 1px solid $border; border-radius: 7px; background: $surface_alt; }
#ModeSwitch QToolButton { padding: 4px 12px; border-radius: 5px; color: $text_muted; font-weight: 600; }
#ModeSwitch QToolButton:checked { background: $surface; color: $accent_text; }
#KpiCard { background: $surface; border: 1px solid $border; border-radius: 8px; }
#KpiLabel { color: $text_muted; font-size: ${small_pt}pt; }
#KpiValue { font-size: ${title_pt}pt; font-weight: 700; color: $text; }
#KpiSub { color: $text_muted; font-size: ${small_pt}pt; }
#KpiDot { border: none; border-radius: 4px; background: $text_muted; }
#KpiDot[tone="success"] { background: $success; }
#KpiDot[tone="warning"] { background: $warning; }
#KpiDot[tone="error"] { background: $error; }
#KpiDot[tone="accent"] { background: $accent; }
#WarnBanner { background: $warn_bg; border: 1px solid $border; border-left: 3px solid $warning;
    border-radius: 6px; padding: 6px 10px; }
#WarnBanner QLabel { color: $warning; font-size: ${small_pt}pt; }
#FilterBar QToolButton { border: 1px solid $border; border-radius: 6px; padding: 3px 10px;
    color: $text_muted; background: $surface; }
#FilterBar QToolButton:hover { color: $text; border-color: $scroll_hover; }
#FilterBar QToolButton:checked { background: $accent_soft; color: $accent_text; border-color: $accent;
    font-weight: 600; }
#ActionFooter { background: $surface; border-top: 1px solid $border; }
#InlineSample { color: $text_muted; font-size: ${small_pt}pt; }
#MappingScroll, #MappingScroll > QWidget > QWidget { background: transparent; border: none; }
#BankFileList { background: $surface_alt; border: 1px solid $border; border-radius: 6px; }
""")
