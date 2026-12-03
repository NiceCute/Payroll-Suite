"""Hàm phụ trợ dựng bảng Preview, KPI và đối thoại xác nhận cho Tab 1 (Chi hộ lương)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from PySide6.QtWidgets import QMessageBox, QWidget

from gui.formatting import TablePreferences, format_number
from gui.i18n import t, t_button
from gui.widgets.accounting_table import KIND_CENTER, KIND_MONEY, KIND_STATUS, KIND_TEXT, ColumnSpec
from gui.widgets.exception_drawer import ExceptionItem as UiExceptionItem
from gui.widgets.kpi_strip import KpiSpec, KpiStrip
from workflows.bank_workflow import BankAnalysis, expected_output_amount_for_ui, preview_rows_for_ui

PREVIEW_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("stt", "report.col.no", KIND_CENTER, min_width=54, max_width=70),
    ColumnSpec("employee_id", "report.col.employee_id", KIND_TEXT, min_width=92, max_width=140),
    ColumnSpec("name", "report.col.name", KIND_TEXT, min_width=175, max_width=260),
    ColumnSpec("account", "report.col.account", KIND_TEXT, min_width=120, max_width=170),
    ColumnSpec("amount", "report.col.amount", KIND_MONEY, min_width=105, max_width=160),
    ColumnSpec("target", "report.col.target", KIND_TEXT, min_width=110, max_width=170),
    ColumnSpec("status", "report.col.status", KIND_STATUS, min_width=125, max_width=170),
    ColumnSpec("note", "bank.col.note", KIND_TEXT, min_width=140, max_width=320),
)
FILTERS: tuple[tuple[str, str], ...] = (
    ("ALL", "bank.filter.all"),
    ("WRITE", "line.WRITE"),
    ("PENDING", "line.PENDING"),
    ("SKIP", "line.SKIP"),
)
KPI_SPECS: tuple[KpiSpec, ...] = (
    KpiSpec("headcount", "bank.kpi.headcount"),
    KpiSpec("amount", "bank.kpi.total_amount"),
    KpiSpec("actual_output", "bank.kpi.actual_output_amount"),
    KpiSpec("exceptions", "bank.kpi.exceptions", show_dot=True),
)


def build_ui_exceptions(analysis: BankAnalysis | None) -> list[UiExceptionItem]:
    if analysis is None:
        return []
    empty_val = t("common.empty_value")
    return [
        UiExceptionItem(
            item.exception_id,
            item.code.value,
            item.severity.value,
            t(item.message_key, **{k: (empty_val if v is None else v) for k, v in item.message_params.items()}),
            tuple(item.allowed_actions),
            item.selected_action,
        )
        for item in analysis.session.exceptions
    ]


def build_preview_rows(
    analysis: BankAnalysis,
    prefs: TablePreferences,
    active_filter: str,
) -> tuple[list[dict[str, Any]], int, int, int]:
    """Trả về ``(filtered_rows, old_amount_warnings, written_count, total_count)``."""
    raw_rows, old_warns = preview_rows_for_ui(analysis, prefs.vni_preview)
    style = prefs.number_style
    filtered: list[dict[str, Any]] = []
    written = 0
    for row in raw_rows:
        if row["status"] == "WRITE":
            written += 1
        note_parts: list[str] = []
        if row["codes"]:
            note_parts.append(row["codes"])
        if row["warn_old_amount"]:
            old_txt = format_number(row["old_amount"], style, None)
            note_parts.append(t("bank.warn.old_amount_cell", amount=old_txt))
        enriched = dict(row)
        enriched["note"] = " · ".join(note_parts)
        if row["warn_old_amount"]:
            enriched["_tooltip"] = t("bank.warn.old_amount_cell", amount=format_number(row["old_amount"], style, None))
        if active_filter == "ALL" or row["status"] == active_filter:
            filtered.append(enriched)
    return filtered, old_warns, written, len(raw_rows)


def update_bank_kpi(kpi: KpiStrip, analysis: BankAnalysis | None, prefs: TablePreferences,
                    written: int = 0, total: int = 0) -> None:
    if analysis is None:
        kpi.set_value("headcount", t("bank.kpi.empty"))
        kpi.set_value("amount", t("bank.kpi.empty"))
        kpi.set_value("actual_output", t("bank.kpi.empty"))
        kpi.set_value("exceptions", t("bank.kpi.empty"), tone="neutral")
        return
    sess = analysis.session
    style = prefs.number_style
    kpi.set_value("headcount", t("bank.kpi.headcount_val", written=written, total=total))
    planned_txt = format_number(sess.total_planned_write_amount, style, 0)
    skip_sub = (
        t("bank.kpi.skipped_sub", amount=format_number(sess.total_skipped_exception_amount, style, 0))
        if sess.total_skipped_exception_amount > Decimal(0) else ""
    )
    kpi.set_value("amount", planned_txt, skip_sub)
    actual_out, retained_x5 = expected_output_amount_for_ui(analysis)
    retained_sub = (
        t("bank.kpi.retained_x5_sub", amount=format_number(retained_x5, style, 0))
        if retained_x5 > Decimal(0) else ""
    )
    kpi.set_value("actual_output", format_number(actual_out, style, 0), retained_sub)
    unresolved = sess.unresolved_exceptions()
    blockers = sum(1 for item in unresolved if item.is_blocker)
    if blockers:
        kpi.set_value("exceptions", t("bank.kpi.exc_blocked", count=blockers), tone="error")
    elif unresolved:
        kpi.set_value("exceptions", t("bank.kpi.exc_pending", count=len(unresolved)), tone="warning")
    else:
        kpi.set_value("exceptions", t("bank.kpi.exc_zero"), tone="success")


def analysis_status_text(analysis: BankAnalysis) -> str:
    """Chuỗi thanh trạng thái MainWindow phản ánh trực tiếp số ngoại lệ chưa xử lý hiện tại."""
    rows = len(analysis.bank_session.lines)
    pending = len(analysis.session.unresolved_exceptions())
    if pending == 0:
        return t("bank.status.ready_to_export", rows=rows)
    return t("bank.status.analyzed", rows=rows, pending=pending)


def export_confirm_text(analysis: BankAnalysis, prefs: TablePreferences) -> str:
    sess = analysis.session
    written = sum(1 for r in preview_rows_for_ui(analysis, True)[0] if r["status"] == "WRITE")
    amount_str = format_number(sess.total_planned_write_amount, prefs.number_style, 0)
    return t(
        "bank.confirm.text",
        mode=t(f"report.mode.{sess.mode.value}"),
        period=f"{sess.period_month:02d}/{sess.period_year}",
        count=written,
        amount=amount_str,
        files=sum(1 for p in sess.plans.values() if p.ops),
    )


def confirm_bank_export(parent: QWidget, analysis: BankAnalysis, prefs: TablePreferences) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(t("bank.confirm.title"))
    box.setText(export_confirm_text(analysis, prefs))
    ok = box.addButton(t_button("bank.btn.export"), QMessageBox.ButtonRole.AcceptRole)
    box.setDefaultButton(box.addButton(t_button("common.cancel"), QMessageBox.ButtonRole.RejectRole))
    box.exec()
    return box.clickedButton() is ok
