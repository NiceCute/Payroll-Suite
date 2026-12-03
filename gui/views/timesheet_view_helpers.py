"""Hàm phụ trợ dựng bảng Đối chiếu chênh lệch & thẻ KPI cho Tab 2 (Chấm công ``B_CC+OT``)."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from gui.i18n import t, t_button
from gui.widgets.accounting_table import KIND_CENTER, KIND_MONEY, KIND_NUMBER, KIND_TEXT, AccountingTable, ColumnSpec
from gui.widgets.kpi_strip import KpiSpec, KpiStrip
from gui.widgets.timesheet_grid import TimesheetGridView
from workflows.timesheet_workflow import WARN_YEAR_NOT_CONFIGURED, BccotSession

RECONCILE_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "timesheet.col.stt", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("employee_id", "timesheet.col.employee_id", KIND_TEXT, min_width=92, max_width=130),
    ColumnSpec("name", "timesheet.col.name", KIND_TEXT, min_width=170, max_width=240),
    ColumnSpec("ca", "timesheet.col.ca", KIND_TEXT, min_width=138, max_width=180),
    ColumnSpec("target", "timesheet.col.target", KIND_NUMBER, min_width=112, max_width=185),
    ColumnSpec("planned", "timesheet.col.planned", KIND_NUMBER, min_width=92, max_width=145),
    ColumnSpec("diff", "timesheet.col.diff", KIND_NUMBER, min_width=92, max_width=130),
    ColumnSpec("money", "timesheet.col.money", KIND_MONEY, min_width=120, max_width=200),
    ColumnSpec("flags", "timesheet.col.flags", KIND_TEXT, min_width=170, max_width=360),
)
KPI_SPECS: tuple[KpiSpec, ...] = (
    KpiSpec("employees", "timesheet_ui.kpi.employees"),
    KpiSpec("cells", "timesheet_ui.kpi.cells"),
    KpiSpec("holidays", "timesheet_ui.kpi.holidays"),
    KpiSpec("diffs", "timesheet_ui.kpi.diffs", show_dot=True),
)


def build_reconcile_rows(
    session: BccotSession | None,
    only_diff: bool,
    vni_preview: bool = True,
) -> tuple[list[dict[str, Any]], list[int]]:
    if session is None:
        return [], []
    rows: list[dict[str, Any]] = []
    indices: list[int] = []
    for idx, item in enumerate(session.preview):
        if only_diff and not item.highlight:
            continue
        indices.append(idx)
        flags_text = "; ".join(t(f"timesheet.flag.{flag}") for flag in item.flags)
        shown_name = item.name if vni_preview else (item.raw_name or item.name)
        rows.append({
            "stt": item.emp_index + 1 if item.ca == 1 else "",
            "employee_id": item.employee_id if item.ca == 1 else "",
            "name": shown_name if item.ca == 1 else "",
            "ca": t(f"timesheet.ca.{item.ca}"),
            "target": item.target,
            "planned": item.planned,
            "diff": item.diff,
            "money": item.money_reference,
            "flags": flags_text,
            "_row_tone": "warning" if item.highlight else "",
            "_tooltip": flags_text,
        })
    return rows, indices


def update_timesheet_kpi(kpi: KpiStrip, session: BccotSession | None) -> tuple[str, str]:
    """Cập nhật 4 thẻ KPI và trả về ``(warning_banner_text, footer_summary_text)``."""
    if session is None:
        for key in ("employees", "cells", "holidays", "diffs"):
            kpi.set_value(key, t("bank.kpi.empty"))
        return "", t("timesheet_ui.summary.empty")
    cal = session.calendar
    summary = session.change_summary()
    period = f"{session.target_month:02d}/{session.target_year}"
    kpi.set_value("employees", str(len(session.state.employees)),
                  t("timesheet_ui.kpi.period_sub", period=period, days=cal.days_in_month))
    kpi.set_value("cells", str(summary["total_ops"]),
                  t("timesheet_ui.kpi.cells_sub", ca1=summary["ca1_cells"], ot=summary["ot_cells"]))
    ov_sub = t("timesheet_ui.kpi.overrides_sub", count=len(cal.workday_overrides)) if cal.workday_overrides else ""
    kpi.set_value("holidays", t("timesheet_ui.kpi.holidays_val", count=len(cal.paid_holidays())), ov_sub)
    diffs = summary["highlighted_rows"]
    kpi.set_value("diffs", t("timesheet_ui.kpi.diffs_val", count=diffs), tone="warning" if diffs else "success")
    warn = t("timesheet_ui.warn.year_unconfigured", year=cal.year) if WARN_YEAR_NOT_CONFIGURED in cal.warnings else ""
    pending_missing = len(session.unresolved_missing_ref())
    if pending_missing:
        footer = t("timesheet_ui.summary.missing_ref_pending", count=pending_missing)
    else:
        footer = t("timesheet_ui.summary.loaded", period=period, cells=summary["total_ops"], diffs=diffs)
    return warn, footer


def update_confirm_text(session: BccotSession) -> str:
    summary = session.change_summary()
    return t(
        "timesheet_ui.confirm.text",
        file=session.state.path.name,
        period=f"{session.target_month:02d}/{session.target_year}",
        employees=len(session.state.employees),
        cells=summary["total_ops"],
        diffs=summary["highlighted_rows"],
    )


def build_reconcile_page(
    parent: QWidget, prefs: Any, on_filter: Any, on_double_click: Any,
) -> tuple[QWidget, QButtonGroup, QToolButton, QToolButton, QLabel, AccountingTable]:
    page = QWidget(parent)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    bar, fbox = QHBoxLayout(), QWidget(page)
    bar.setSpacing(8)
    fbox.setObjectName("FilterBar")
    frow = QHBoxLayout(fbox)
    frow.setContentsMargins(0, 0, 0, 0)
    frow.setSpacing(6)
    group = QButtonGroup(parent)
    all_btn, diff_btn = QToolButton(fbox), QToolButton(fbox)
    for btn, only_diff in ((all_btn, False), (diff_btn, True)):
        btn.setCheckable(True)
        btn.clicked.connect(lambda _c=False, flag=only_diff: on_filter(flag))
        group.addButton(btn)
        frow.addWidget(btn)
    all_btn.setChecked(True)
    hint = QLabel(page)
    hint.setProperty("role", "hint")
    bar.addWidget(fbox)
    bar.addStretch(1)
    bar.addWidget(hint)
    layout.addLayout(bar)
    table = AccountingTable(page, identity_columns=3)
    table.apply_preferences(prefs)
    table.doubleClicked.connect(on_double_click)
    layout.addWidget(table, 1)
    return page, group, all_btn, diff_btn, hint, table


def build_grid_page(parent: QWidget, prefs: Any, on_edit: Any) -> tuple[QWidget, QLabel, TimesheetGridView]:
    page = QWidget(parent)
    layout = QVBoxLayout(page)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    hint = QLabel(page)
    hint.setProperty("role", "hint")
    grid = TimesheetGridView(on_edit, page)
    grid.apply_preferences(prefs)
    layout.addWidget(hint)
    layout.addWidget(grid, 1)
    return page, hint, grid


def build_action_footer(parent: QWidget, on_analyze: Any, on_execute: Any) -> tuple[QFrame, QLabel, QPushButton, QPushButton]:
    footer = QFrame(parent)
    footer.setObjectName("ActionFooter")
    row = QHBoxLayout(footer)
    row.setContentsMargins(12, 8, 12, 8)
    row.setSpacing(10)
    summary = QLabel(footer)
    summary.setProperty("role", "muted")
    summary.setWordWrap(True)
    analyze_btn, execute_btn = QPushButton(footer), QPushButton(footer)
    analyze_btn.clicked.connect(on_analyze)
    execute_btn.setProperty("primary", True)
    execute_btn.setEnabled(False)
    execute_btn.clicked.connect(on_execute)
    row.addWidget(summary, 1)
    row.addWidget(analyze_btn)
    row.addWidget(execute_btn)
    return footer, summary, analyze_btn, execute_btn


def confirm_timesheet_update(parent: QWidget, session: BccotSession) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(t("timesheet_ui.confirm.title"))
    box.setText(update_confirm_text(session))
    ok = box.addButton(t_button("timesheet_ui.btn.update"), QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton(t("common.cancel"), QMessageBox.ButtonRole.RejectRole))
    box.exec()
    return box.clickedButton() is ok
