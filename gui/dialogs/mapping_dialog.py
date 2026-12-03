"""Hộp thoại Ghép cột 3 tầng (Tầng 1 Mẫu đã lưu · Tầng 2 Tự động/Gợi ý · Tầng 3 Thủ công).

- Cột nhãn trái cố định độ rộng thẳng 1 trục dọc giống ``SettingsDialog`` (M5.1).
- Dropdown rõ ràng, chấm độ tin cậy tiết chế, xem trước trực tiếp 3 dòng dữ liệu mẫu kế bên.
- Lưu mẫu cấu hình vào ``TemplateStore`` thông qua tầng ``workflows/bank_workflow.py``.
"""

from __future__ import annotations

from typing import Any, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from gui.dialogs.mapping_rows import (
    DOT_SIZE,
    LABEL_ALIGN,
    FieldRowWidgets,
    MappingTargetSpec,
    build_manual_overrides,
    extract_column_map,
    populate_mapping_grid,
    set_dot_tone,
    update_row_visual,
    validate_mapping_selection,
)
from gui.i18n import i18n, t, t_button
from gui.theme import BASE_POINT_SIZE
from gui.widgets.toast import show_error_dialog, show_toast
from gui.widgets.wheel_guard import guard_wheel_tree
from workflows.bank_mapping import KIND_SOURCE, MappingInspection
from workflows.bank_workflow import inspect_file_mapping, save_mapping_profile

__all__ = ["MappingDialog", "MappingTargetSpec"]

LABEL_BASE_WIDTH = 210


class MappingDialog(QDialog):
    """Hộp thoại ghép cột dữ liệu cho file nguồn và các file ngân hàng đích."""

    def __init__(
        self,
        targets: Sequence[MappingTargetSpec],
        parent: QWidget | None = None,
        store: Any = None,
    ) -> None:
        super().__init__(parent)
        assert targets, "Cần ít nhất 1 tệp để mở hộp thoại ghép cột"
        self._targets = list(targets)
        self._store = store
        self._state: dict[str, tuple[str | None, dict[str, int]]] = {
            spec.key: (spec.sheet_name, dict(spec.overrides)) for spec in self._targets
        }
        self._inspections: dict[str, MappingInspection] = {}
        self._rows: list[FieldRowWidgets] = []
        self._top_labels: list[tuple[QLabel, str]] = []
        self._form_labels: list[QLabel] = []
        self._current_key = self._targets[0].key
        self._loading = False

        self.setMinimumSize(940, 640)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 12)
        root.setSpacing(10)

        self.subtitle_label = QLabel(self)
        self.subtitle_label.setProperty("role", "hint")
        self.subtitle_label.setWordWrap(True)
        root.addWidget(self.subtitle_label)
        root.addWidget(self._build_top_card())
        root.addWidget(self._build_mapping_card(), 1)

        self.warn_banner = QFrame(self)
        self.warn_banner.setObjectName("WarnBanner")
        wb = QHBoxLayout(self.warn_banner)
        wb.setContentsMargins(10, 6, 10, 6)
        self.warn_label = QLabel(self.warn_banner)
        self.warn_label.setWordWrap(True)
        wb.addWidget(self.warn_label, 1)
        self.warn_banner.hide()
        root.addWidget(self.warn_banner)
        root.addLayout(self._build_buttons())

        self._populate_target_combo()
        self.retranslate_ui()
        self._load_target(self._current_key)
        guard_wheel_tree(self)
        i18n.language_changed.connect(self.retranslate_ui)

    # ------------------------------------------------------------------ build
    def _make_left_label(self, parent: QWidget, key: str | None = None) -> QLabel:
        label = QLabel(parent)
        label.setAlignment(LABEL_ALIGN)
        self._form_labels.append(label)
        if key is not None:
            self._top_labels.append((label, key))
        return label

    def _build_top_card(self) -> QGroupBox:
        self.source_group = QGroupBox(self)
        form = QFormLayout(self.source_group)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(LABEL_ALIGN)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        self.target_combo = QComboBox(self.source_group)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        self.sheet_combo = QComboBox(self.source_group)
        self.sheet_combo.currentIndexChanged.connect(self._on_sheet_changed)

        conf_box = QWidget(self.source_group)
        conf_row = QHBoxLayout(conf_box)
        conf_row.setContentsMargins(0, 0, 0, 0)
        conf_row.setSpacing(8)
        self.summary_dot = QFrame(conf_box)
        self.summary_dot.setObjectName("KpiDot")
        self.summary_dot.setFixedSize(DOT_SIZE, DOT_SIZE)
        self.summary_label = QLabel(conf_box)
        conf_row.addWidget(self.summary_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        conf_row.addWidget(self.summary_label, 1)

        form.addRow(self._make_left_label(self.source_group, "mapping.file_label"), self.target_combo)
        form.addRow(self._make_left_label(self.source_group, "mapping.sheet_label"), self.sheet_combo)
        form.addRow(self._make_left_label(self.source_group, "mapping.confidence_label"), conf_box)
        return self.source_group

    def _build_mapping_card(self) -> QGroupBox:
        self.fields_group = QGroupBox(self)
        outer = QVBoxLayout(self.fields_group)
        outer.setContentsMargins(10, 12, 10, 10)
        scroll = QScrollArea(self.fields_group)
        scroll.setObjectName("MappingScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        self._grid_host = QWidget(scroll)
        self._grid_host.setAutoFillBackground(False)
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(2, 2, 2, 2)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(10)
        self._grid.setColumnStretch(1, 0)
        self._grid.setColumnStretch(3, 1)
        scroll.setWidget(self._grid_host)
        outer.addWidget(scroll, 1)
        return self.fields_group

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.save_profile_btn = QPushButton(self)
        self.save_profile_btn.clicked.connect(self._on_save_profile)
        self.reset_auto_btn = QPushButton(self)
        self.reset_auto_btn.clicked.connect(self._on_reset_auto)
        self.apply_btn = QPushButton(self)
        self.apply_btn.setProperty("primary", True)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self._on_apply)
        self.cancel_btn = QPushButton(self)
        self.cancel_btn.clicked.connect(self.reject)
        row.addWidget(self.save_profile_btn)
        row.addWidget(self.reset_auto_btn)
        row.addStretch(1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.apply_btn)
        return row

    # ------------------------------------------------------------------ data
    def _populate_target_combo(self) -> None:
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        for spec in self._targets:
            self.target_combo.addItem(spec.label, spec.key)
        self.target_combo.setEnabled(len(self._targets) > 1)
        self.target_combo.blockSignals(False)

    def _load_target(self, key: str, sheet_override: str | None = None,
                     overrides: dict[str, int] | None = None) -> None:
        self._loading = True
        try:
            self._current_key = key
            spec = next(s for s in self._targets if s.key == key)
            saved_sheet, saved_ovr = self._state[key]
            sheet = sheet_override if sheet_override is not None else saved_sheet
            ovr = dict(overrides) if overrides is not None else dict(saved_ovr)
            try:
                inspection = inspect_file_mapping(
                    spec.path, spec.kind, mode=spec.mode, sheet_name=sheet,
                    overrides=ovr or None, bank_type=spec.bank_type, store=self._store,
                )
            except Exception as exc:  # noqa: BLE001
                show_error_dialog(self, str(exc), t("worker.err.layout_guidance"))
                return
            self._inspections[key] = inspection
            self._state[key] = (inspection.sheet_name, ovr)
            self._fill_sheets(inspection)
            self._rebuild_rows(inspection)
            self._refresh_validation()
        finally:
            self._loading = False

    def _fill_sheets(self, inspection: MappingInspection) -> None:
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        for cand in inspection.sheet_candidates:
            self.sheet_combo.addItem(t("mapping.sheet_option", name=cand.sheet_name, score=round(cand.score)), cand.sheet_name)
        idx = self.sheet_combo.findData(inspection.sheet_name)
        if idx < 0:
            self.sheet_combo.addItem(inspection.sheet_name, inspection.sheet_name)
            idx = self.sheet_combo.count() - 1
        self.sheet_combo.setCurrentIndex(idx)
        self.sheet_combo.blockSignals(False)

    def _rebuild_rows(self, inspection: MappingInspection) -> None:
        self._rows.clear()
        self._form_labels = [lbl for lbl, _ in self._top_labels]
        while self._grid.count():
            widget = self._grid.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self._rows = populate_mapping_grid(
            self._grid, self._grid_host, inspection, self._make_left_label, self._on_field_changed,
        )
        self._sync_label_width()

    def _current_column_map(self) -> dict[str, int]:
        return extract_column_map(self._rows)

    def _persist_current_state(self) -> None:
        _, prev_ovr = self._state.get(self._current_key, (None, {}))
        self._state[self._current_key] = (self.sheet_combo.currentData(), build_manual_overrides(self._rows, prev_ovr))

    def _refresh_validation(self) -> None:
        inspection = self._inspections.get(self._current_key)
        error_text = validate_mapping_selection(inspection, self._rows)
        self.warn_label.setText(error_text)
        self.warn_banner.setVisible(bool(error_text))
        valid = not error_text
        self.apply_btn.setEnabled(valid)
        self.save_profile_btn.setEnabled(valid and bool(inspection and inspection.fingerprint))

        if not valid:
            set_dot_tone(self.summary_dot, "error")
            self.summary_label.setText(t("mapping.summary.incomplete"))
        elif inspection and inspection.saved_profile_label:
            set_dot_tone(self.summary_dot, "success")
            self.summary_label.setText(t("mapping.summary.profile", label=inspection.saved_profile_label))
        elif inspection and inspection.overall_confidence >= 0.9:
            set_dot_tone(self.summary_dot, "success")
            self.summary_label.setText(t("mapping.summary.high", percent=round(inspection.overall_confidence * 100)))
        else:
            pct = round(inspection.overall_confidence * 100) if inspection else 0
            set_dot_tone(self.summary_dot, "warning")
            self.summary_label.setText(t("mapping.summary.review", percent=pct))

    # ----------------------------------------------------------------- events
    def _on_target_changed(self, _index: int) -> None:
        if not self._loading and isinstance(new_key := self.target_combo.currentData(), str):
            self._persist_current_state()
            self._load_target(new_key)

    def _on_sheet_changed(self, _index: int) -> None:
        if not self._loading and isinstance(sheet := self.sheet_combo.currentData(), str):
            self._load_target(self._current_key, sheet_override=sheet, overrides={})

    def _on_field_changed(self, row_index: int) -> None:
        if self._loading or not 0 <= row_index < len(self._rows):
            return
        inspection = self._inspections.get(self._current_key)
        if inspection is None:
            return
        update_row_visual(self._rows[row_index], {c.col_index: c for c in inspection.columns}, manual=True)
        self._persist_current_state()
        self._refresh_validation()

    def _on_reset_auto(self) -> None:
        sheet = self.sheet_combo.currentData()
        self._state[self._current_key] = (sheet, {})
        self._load_target(self._current_key, sheet_override=sheet, overrides={})

    def _on_save_profile(self) -> None:
        inspection = self._inspections.get(self._current_key)
        if inspection is None:
            return
        self._persist_current_state()
        _, ovr = self._state.get(self._current_key, (None, {}))
        col_map = dict(self._current_column_map())
        if inspection.kind == KIND_SOURCE:
            for fname, val in ovr.items():
                if val <= 0 and fname not in col_map:
                    col_map[fname] = 0
        try:
            profile = save_mapping_profile(inspection, col_map, store=self._store)
        except Exception as exc:  # noqa: BLE001
            show_error_dialog(self, str(exc), t("worker.err.layout_guidance"))
            return
        inspection.saved_profile_label = profile.label
        self._refresh_validation()
        show_toast(self, t("mapping.profile_saved", label=profile.label), "success")

    def _on_apply(self) -> None:
        self._persist_current_state()
        self.accept()

    def result_mappings(self) -> dict[str, tuple[str | None, dict[str, int]]]:
        return {k: (sheet, dict(ovr)) for k, (sheet, ovr) in self._state.items()}

    def label_column_width(self) -> int:
        return self._form_labels[0].width() if self._form_labels else 0

    def _sync_label_width(self) -> None:
        scale = max(0.5, self.font().pointSizeF() / BASE_POINT_SIZE) if self.font().pointSizeF() > 0 else 1.0
        metrics = QFontMetrics(self.font())
        widest = max((metrics.horizontalAdvance(lbl.text()) for lbl in self._form_labels), default=0)
        width = max(int(LABEL_BASE_WIDTH * scale), widest + 8)
        for lbl in self._form_labels:
            lbl.setFixedWidth(width)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(t("mapping.title"))
        self.subtitle_label.setText(t("mapping.subtitle"))
        self.source_group.setTitle(t_button("mapping.group.file"))
        self.fields_group.setTitle(t_button("mapping.group.fields"))
        for lbl, key in self._top_labels:
            lbl.setText(t(key))
        self.save_profile_btn.setText(t_button("mapping.save_profile"))
        self.reset_auto_btn.setText(t_button("mapping.reset_auto"))
        self.apply_btn.setText(t_button("mapping.apply"))
        self.cancel_btn.setText(t_button("common.cancel"))
        if self._current_key in self._inspections and not self._loading:
            self._load_target(self._current_key)
        self._sync_label_width()
