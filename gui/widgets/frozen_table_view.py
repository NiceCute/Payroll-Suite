"""``QTableView`` có thể cố định N cột đầu (STT, Mã NV, Họ tên) khi cuộn ngang.

Kỹ thuật chuẩn của Qt (Frozen Column example): 1 bảng phụ chồng lên mép trái, dùng chung model
và selection model, chỉ hiện N cột đầu, đồng bộ cuộn dọc + độ rộng cột + chiều cao dòng.

Luật bảng kế toán:
- ``verticalHeader`` (số dòng Qt) ẩn mặc định; ``AccountingTable`` bật lại cho bảng chính, bảng phủ luôn ẩn.
- Bảng phủ chỉ cao đúng tới dòng dữ liệu cuối → viền phân tách mảnh không cắt qua khoảng trắng bên dưới.
- Ô đệm ``#HeaderFiller`` phía trên thanh cuộn dọc giúp nền tiêu đề cột liền mạch hết chiều rộng bảng.
- MỌI cột ``Interactive``, ``stretchLastSection=False``, cuộn ngang theo pixel.
- Dùng ``AccountingItemDelegate`` để đệm ngang và nhãn màu khớp tuyệt đối với Header.
"""

from __future__ import annotations

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt
from PySide6.QtWidgets import QAbstractItemView, QFrame, QHeaderView, QTableView, QWidget

from gui.widgets.badge_delegate import AccountingItemDelegate

MIN_SECTION_WIDTH = 44
MIN_ROW_HEADER_WIDTH = 40


def configure_accounting_view(view: QTableView) -> None:
    """Cấu hình chung cho mọi bảng kế toán (bảng chính lẫn bảng cột cố định)."""
    header = view.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setStretchLastSection(False)
    header.setMinimumSectionSize(MIN_SECTION_WIDTH)
    header.setHighlightSections(False)
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    vheader = view.verticalHeader()
    vheader.setObjectName("RowHeader")  # nền trong suốt: cột số dòng không kéo dải màu xuống nền trống
    vheader.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
    vheader.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
    vheader.setMinimumWidth(MIN_ROW_HEADER_WIDTH)
    vheader.setVisible(False)
    view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setWordWrap(False)
    view.setTextElideMode(Qt.TextElideMode.ElideRight)
    view.setSortingEnabled(False)
    view.setCornerButtonEnabled(False)
    view.setItemDelegate(AccountingItemDelegate(view))


class FrozenColumnTableView(QTableView):
    """Bảng chính + lớp phủ cột cố định."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._frozen_count = 0
        configure_accounting_view(self)
        frozen = QTableView(self)
        frozen.setObjectName("FrozenColumns")
        configure_accounting_view(frozen)
        frozen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        frozen.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        frozen.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        frozen.setFrameShape(QFrame.Shape.NoFrame)
        frozen.hide()
        self._frozen = frozen
        self.viewport().stackUnder(frozen)
        self._header_filler = QFrame(self)
        self._header_filler.setObjectName("HeaderFiller")
        self.addScrollBarWidget(self._header_filler, Qt.AlignmentFlag.AlignTop)

        self.horizontalHeader().sectionResized.connect(self._on_main_section_resized)
        frozen.horizontalHeader().sectionResized.connect(self._on_frozen_section_resized)
        frozen.verticalScrollBar().valueChanged.connect(self.verticalScrollBar().setValue)
        self.verticalScrollBar().valueChanged.connect(frozen.verticalScrollBar().setValue)

    # ------------------------------------------------------------------ API
    @property
    def frozen_view(self) -> QTableView:
        return self._frozen

    def frozen_count(self) -> int:
        """Số cột đang thực sự cố định (0 nếu tắt hoặc chưa có dữ liệu)."""
        model = self.model()
        columns = model.columnCount() if model is not None else 0
        return min(self._frozen_count, columns)

    def set_frozen_count(self, count: int) -> None:
        self._frozen_count = max(0, int(count))
        self._refresh_frozen()

    def set_row_height(self, height: int) -> None:
        self.verticalHeader().setDefaultSectionSize(height)
        self._frozen.verticalHeader().setDefaultSectionSize(height)
        self._update_frozen_geometry()

    def set_header_height(self, height: int) -> None:
        """Đồng bộ chiều cao tiêu đề cột giữa bảng chính và lớp phủ cột cố định (hỗ trợ tiêu đề nhiều dòng)."""
        header_h = max(0, int(height))
        self.horizontalHeader().setFixedHeight(header_h)
        self._frozen.horizontalHeader().setFixedHeight(header_h)
        self._update_frozen_geometry()
        self.updateGeometries()

    def set_zebra(self, enabled: bool) -> None:
        self.setAlternatingRowColors(enabled)
        self._frozen.setAlternatingRowColors(enabled)

    def setModel(self, model: QAbstractItemModel | None) -> None:  # noqa: N802 — API Qt
        super().setModel(model)
        self._frozen.setModel(model)
        if model is not None:
            self._frozen.setSelectionModel(self.selectionModel())
            model.modelReset.connect(self._refresh_frozen)
            model.layoutChanged.connect(self._refresh_frozen)
        self._refresh_frozen()

    # ------------------------------------------------------------ overrides
    def resizeEvent(self, event) -> None:  # noqa: N802 — API Qt
        super().resizeEvent(event)
        self._update_frozen_geometry()

    def updateGeometries(self) -> None:  # noqa: N802 — API Qt
        super().updateGeometries()
        self._update_frozen_geometry()

    def moveCursor(self, action, modifiers) -> QModelIndex:  # noqa: N802 — API Qt
        current = super().moveCursor(action, modifiers)
        count = self.frozen_count()
        if count and action == QAbstractItemView.CursorAction.MoveLeft and current.column() >= count:
            frozen_width = self._frozen_width()
            left = self.visualRect(current).topLeft().x()
            if left < frozen_width:
                bar = self.horizontalScrollBar()
                bar.setValue(bar.value() + left - frozen_width)
        return current

    def scrollTo(self, index: QModelIndex, hint=QAbstractItemView.ScrollHint.EnsureVisible) -> None:  # noqa: N802
        if index.column() >= self.frozen_count():
            super().scrollTo(index, hint)

    # ------------------------------------------------------------- internal
    def _frozen_width(self) -> int:
        return sum(self.columnWidth(c) for c in range(self.frozen_count()))

    def _refresh_frozen(self) -> None:
        model = self.model()
        count = self.frozen_count()
        if model is None or count == 0:
            self._frozen.hide()
            return
        for column in range(model.columnCount()):
            self._frozen.setColumnHidden(column, column >= count)
            if column < count:
                self._frozen.setColumnWidth(column, self.columnWidth(column))
        self._frozen.verticalHeader().setDefaultSectionSize(self.verticalHeader().defaultSectionSize())
        self._frozen.setAlternatingRowColors(self.alternatingRowColors())
        self._frozen.show()
        self._update_frozen_geometry()

    def frozen_body_height(self) -> int:
        """Chiều cao vùng dữ liệu của bảng phủ: không vượt quá dòng cuối (không kéo xuống nền trống)."""
        return min(self.viewport().height(), max(0, self.verticalHeader().length()))

    def _update_frozen_geometry(self) -> None:
        header_h = max(0, self.horizontalHeader().height())
        filler = getattr(self, "_header_filler", None)  # Qt có thể gọi updateGeometries trước khi __init__ xong
        if filler is not None:
            filler.setFixedHeight(header_h)
        frozen = getattr(self, "_frozen", None)
        if frozen is None or frozen.isHidden():
            return
        if header_h > 0 and frozen.horizontalHeader().height() != header_h:
            frozen.horizontalHeader().setFixedHeight(header_h)
        frame = self.frameWidth()
        vheader = self.verticalHeader()
        vwidth = 0 if vheader.isHidden() else vheader.width()
        frozen.setGeometry(
            vwidth + frame,
            frame,
            self._frozen_width(),
            self.frozen_body_height() + header_h,
        )

    def _on_main_section_resized(self, index: int, _old: int, new: int) -> None:
        if index < self.frozen_count():
            if self._frozen.columnWidth(index) != new:
                self._frozen.setColumnWidth(index, new)
            self._update_frozen_geometry()

    def _on_frozen_section_resized(self, index: int, _old: int, new: int) -> None:
        if index < self.frozen_count() and self.columnWidth(index) != new:
            self.setColumnWidth(index, new)
