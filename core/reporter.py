"""Báo cáo đối chiếu ``.xlsx`` 3 sheet: Tổng hợp cân đối, Chi tiết từng NV, Nhật ký ngoại lệ.

Chỉ dựng dữ liệu bảng; việc tạo file giao cho ``excel_com_writer.create_report_workbook`` (module duy
nhất được ghi Excel). Mọi nhãn lấy từ ``i18n/<lang>.json``; STK luôn xuất dạng chuỗi (giữ số 0 đầu).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from core.bank_session import LINE_WRITE, BankSession, line_status
from core.excel_com_writer import create_report_workbook
from core.i18n_catalog import tr
from core.models import ExceptionCode, ExceptionItem
from core.output_reconcile import expected_actual_output_total, target_expected_output_total
from core.safety import GateResult

Table = tuple[str, list[list[Any]], list[int]]


def _money(value: Decimal | int | None) -> int | None:
    return int(value) if value is not None else None


def _actions(item: ExceptionItem, lang: str) -> str:
    return " | ".join(tr(f"action.{a}", lang) for a in item.allowed_actions)


def _summary(bs: BankSession, gate: GateResult | None, outputs: dict[str, Path], lang: str) -> Table:
    s = bs.session
    statuses = [line_status(bs, line) for line in bs.lines]
    valid_rows = sum(1 for r in s.source_records if r.amount is not None)
    written = statuses.count(LINE_WRITE)
    r9_ok = s.total_valid_source_amount == s.total_planned_write_amount + s.total_skipped_exception_amount
    rows: list[list[Any]] = [
        [tr("report.item", lang), tr("report.value", lang)],
        [tr("report.title", lang), ""],
        [tr("report.mode", lang), tr(f"report.mode.{s.mode.value}", lang)],
        [tr("report.period", lang), f"{s.period_month:02d}/{s.period_year}"],
        [tr("report.source", lang), bs.source_label],
        [tr("report.generated_at", lang), datetime.now().strftime("%d/%m/%Y %H:%M:%S")],
        [tr("report.source_rows", lang), len(s.source_records)],
        [tr("report.valid_rows", lang), valid_rows],
        [tr("report.written_rows", lang), written],
        [tr("report.skipped_rows", lang), valid_rows - written],
        [tr("report.invalid_rows", lang), len(s.source_records) - valid_rows],
        [tr("report.total_valid", lang), _money(s.total_valid_source_amount)],
        [tr("report.total_planned", lang), _money(s.total_planned_write_amount)],
        [tr("report.total_actual_output", lang), _money(expected_actual_output_total(bs))],
        [tr("report.total_skipped", lang), _money(s.total_skipped_exception_amount)],
        [tr("report.r9", lang), tr("report.ok" if r9_ok else "report.fail", lang)],
    ]
    if gate is not None:
        rows.append([tr("report.gate", lang), tr("report.ok" if gate.allowed else "report.fail", lang)])
        rows.extend(["", message] for message in gate.messages(lang))
    for target_id, target in bs.targets.items():
        plan = s.plans.get(target_id)
        amount_col = target.layout.col("amount")
        line_rows = {line.target_row.row_index for line in bs.lines
                     if line.target_id == target_id and line.target_row and line_status(bs, line) == LINE_WRITE}
        amount_ops = [op for op in (plan.ops if plan else []) if op.col == amount_col and op.row in line_rows]
        rows += [
            ["", ""],
            [tr("report.target", lang), f"{target_id} — {target.path.name} / {target.sheet_name}"],
            [tr("report.target_rows", lang), len(target.rows)],
            [tr("report.target_written", lang), len(amount_ops)],
            [tr("report.target_amount", lang), sum(int(op.new_value) for op in amount_ops)],
            [tr("report.target_actual_amount", lang), _money(target_expected_output_total(bs, target_id))],
            [tr("report.output_file", lang), str(outputs.get(target_id, plan.target_output_path if plan else ""))],
        ]
    totals = Counter(item.code for item in s.exceptions)
    resolved = Counter(item.code for item in s.exceptions if item.is_resolved())
    rows.append(["", ""])
    for code in ExceptionCode:
        if totals[code]:
            rows.append([tr("report.exceptions_by_code", lang, code=code.value), f"{resolved[code]}/{totals[code]}"])
    return tr("report.sheet.summary", lang), rows, [42, 70]


def _detail(bs: BankSession, lang: str) -> Table:
    header = ["no", "row", "employee_id", "name", "account", "account_origin", "amount", "target", "target_row",
              "status", "exceptions"]
    rows: list[list[Any]] = [[tr(f"report.col.{h}", lang) for h in header]]
    for index, line in enumerate(bs.lines, start=1):
        rec = line.record
        origin = tr(f"report.origin.{line.account_origin}", lang) if line.account_origin else ""
        rows.append([
            index, rec.row_index, rec.employee_id, rec.normalized_name_unicode, line.account, origin,
            _money(rec.amount) if rec.amount is not None else str(rec.raw_amount), line.target_id or "",
            line.target_row.row_index if line.target_row else "", tr(f"line.{line_status(bs, line)}", lang),
            ", ".join(line.exception_ids),
        ])
    return tr("report.sheet.detail", lang), rows, [6, 10, 14, 30, 18, 22, 14, 16, 9, 14, 30]


def _exceptions(bs: BankSession, lang: str) -> Table:
    header = ["exception_id", "code", "severity", "employee_id", "account", "name", "ref", "message", "allowed",
              "selected", "resolved"]
    rows: list[list[Any]] = [[tr(f"report.col.{h}", lang) for h in header]]
    empty_label = tr("common.empty_value", lang)
    for item in bs.session.exceptions:
        params = {k: (empty_label if v is None else v) for k, v in item.message_params.items()}
        selected = tr(f"action.{item.selected_action}", lang) if item.selected_action else tr("action.NONE", lang)
        rows.append([
            item.exception_id, item.code.value, tr(f"severity.{item.severity.value}", lang), item.employee_id,
            item.bank_account, item.display_name, item.source_ref, tr(item.message_key, lang, **params),
            _actions(item, lang), selected, tr("report.yes" if item.is_resolved() else "report.no", lang),
        ])
    return tr("report.sheet.exceptions", lang), rows, [12, 7, 11, 14, 18, 28, 30, 80, 40, 22, 9]


def build_report_tables(bs: BankSession, gate: GateResult | None = None, outputs: dict[str, Path] | None = None,
                        lang: str = "vi") -> list[Table]:
    return [_summary(bs, gate, outputs or {}, lang), _detail(bs, lang), _exceptions(bs, lang)]


def export_reconciliation_report(bs: BankSession, output_path: Path, gate: GateResult | None = None,
                                 outputs: dict[str, Path] | None = None, lang: str = "vi") -> Path:
    """Xuất báo cáo đối chiếu (file MỚI). Trả về đường dẫn file."""
    return create_report_workbook(output_path, build_report_tables(bs, gate, outputs, lang))
