"""Small reusable Qt widgets. Palette and panel pattern adapted from Lite src/ui/window.py."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (QFrame, QLabel, QListWidget, QListWidgetItem, QLineEdit,
    QVBoxLayout, QPushButton, QScrollArea, QWidget, QMenu, QWidgetAction,
    QGridLayout, QHBoxLayout, QToolButton, QSizePolicy, QLayout, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QAbstractScrollArea)

STYLE = """
QWidget { background: #161a1c; color: #e5ece9; font-family: 'Segoe UI', sans-serif; font-size: 13px; }
QFrame#header { background: #202726; border-bottom: 1px solid #34443e; }
QFrame#navigation { background: #1c2321; border-bottom: 1px solid #34443e; }
QFrame#panel { background: #222927; border: 1px solid #394640; border-radius: 10px; }
QFrame#subpanel { background: #1c2321; border: 1px solid #35423d; border-radius: 7px; }
QLabel { background: transparent; }
QLabel#brand { font-size: 20px; font-weight: 700; color: #ecf9f2; }
QLabel#heading { font-size: 16px; font-weight: 650; color: #e9f2ed; }
QLabel#metric { font-size: 20px; font-weight: 700; color: #a0e6c2; }
QLabel#muted { color: #a9b9b1; }
QLabel#accent { color: #8ee1b6; font-weight: 600; }
QLabel#warning, QLabel#accent[tone="warning"], QLabel[tone="warning"] { color: #f0c879; }
QLabel#muted[tone="error"], QLabel[tone="error"] { color: #ff9b9b; }
QLabel#muted[tone="success"], QLabel[tone="success"] { color: #8ee1b6; }
QLabel#muted[tone="cached"], QLabel#accent[tone="cached"], QLabel[tone="cached"] { color: #a5c9ea; }
QLabel#badge { padding: 4px 8px; border-radius: 5px; background: #2d3b35; font-weight: 600; }
QPushButton, QComboBox, QSpinBox, QLineEdit, QListWidget, QPlainTextEdit {
 background: #2a3530; border: 1px solid #48574f; border-radius: 6px; padding: 7px;
}
QPushButton:hover, QToolButton:hover { background: #394b42; }
QPushButton:pressed { background: #245d48; }
QPushButton:checked, QPushButton[primary="true"] { background: #08734c; border: 1px solid #23ac77; color: white; font-weight: 600; }
QPushButton[primary="true"]:hover { background: #09885a; }
QPushButton:focus, QToolButton:focus, QTableWidget:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 2px solid #8ee1b6; }
QPushButton:disabled, QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled { color: #85948c; background: #252e2a; border: 1px solid #39463f; }
QPushButton[nav="true"] { min-height: 22px; border-radius: 6px; font-weight: 600; }
QToolButton { background: #2a3530; border: 1px solid #46564e; padding: 6px; border-radius: 5px; }
QCheckBox, QRadioButton { background: transparent; spacing: 6px; }
QCheckBox::indicator, QRadioButton::indicator { width: 15px; height: 15px; border: 1px solid #87988e; background: #17221c; }
QCheckBox::indicator { border-radius: 3px; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { background: #159b66; border: 2px solid #b2f3d1; }
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled { border-color: #52635a; background: #242b27; }
QCheckBox:focus, QRadioButton:focus { outline: 1px solid #8ee1b6; }
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: #1b211f; width: 12px; margin: 0; }
QScrollBar:horizontal { background: #1b211f; height: 12px; margin: 0; }
QScrollBar::handle { background: #53685e; border-radius: 5px; min-height: 22px; min-width: 22px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QListWidget::item:selected, QTableWidget::item:selected { background: #146745; color: white; }
QTableWidget { background: #1b2320; alternate-background-color: #25312b; border: 1px solid #3a4b41; border-radius: 5px; gridline-color: #34443b; }
QTableWidget::item { padding: 5px; }
QHeaderView::section { background: #304139; color: #d8e8df; border: 0; border-right: 1px solid #415249; padding: 7px; font-weight: 600; }
QProgressBar { background: #111a15; border: 1px solid #42554b; border-radius: 6px; min-height: 20px; text-align: center; color: white; }
QProgressBar::chunk { background: #13885c; border-radius: 5px; }
QMenu { background: #202a24; border: 1px solid #46574e; }
QStatusBar { background: #202726; color: #b8c9bf; }
"""


def label(text, style=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setMinimumHeight(widget.fontMetrics().height()+3)
    widget.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Minimum)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if style:
        widget.setObjectName(style)
    return widget


def panel(title):
    widget = QFrame()
    widget.setObjectName("panel")
    widget.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Minimum)
    layout = QVBoxLayout(widget)
    layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    if title:
        layout.addWidget(label(title, "heading"))
    return widget, layout


def scroll_page():
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(12)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(page)
    return area, layout


class SearchDropdown(QPushButton):
    """A dropdown with a first-row search field and stable IDs, not a free-text selection."""
    selectionChanged = Signal(object)

    def __init__(self, placeholder="Select…"):
        super().__init__(placeholder)
        self.placeholder = placeholder
        self._options = []
        self._selected = None
        self.popup = QMenu(self)
        self.popup.setMinimumWidth(280)
        contents = QWidget()
        layout = QVBoxLayout(contents)
        layout.setContentsMargins(6, 6, 6, 6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search…")
        self.search.setAccessibleName("Search options")
        self.list = QListWidget()
        self.list.setMinimumHeight(150)
        self.list.setMaximumHeight(250)
        layout.addWidget(self.search)
        layout.addWidget(self.list)
        action = QWidgetAction(self.popup)
        action.setDefaultWidget(contents)
        self.popup.addAction(action)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(120)
        self.setMenu(self.popup)
        self.popup.aboutToShow.connect(self._open)
        self.search.textChanged.connect(self._filter)
        self.list.itemClicked.connect(self._choose)
        self.list.itemActivated.connect(self._choose)
        self.search.returnPressed.connect(self._enter)

    def set_options(self, options):
        """Feed already-eligible (display name, ID) pairs from the active filters."""
        options=list(options)
        # Stable catalogue/garage lists need no Qt item destruction or rebuild.
        if options==self._options:
            if self._selected is None:self.setText(self.placeholder)
            return
        self._options = options
        if self._selected is not None and not any(data == self._selected for _, data in self._options):
            self._selected = None
            self.setText(self.placeholder)
            self.selectionChanged.emit(None)
        elif self._selected is not None:
            self.setText(next(name for name, data in self._options if data == self._selected))
        self._filter(self.search.text())

    def set_current_data(self, data, *, notify=False):
        match = next(((name, value) for name, value in self._options if value == data), None)
        if match is None and data is not None:
            raise ValueError("Unknown dropdown option")
        changed = self._selected != data
        self._selected = data
        self.setText(match[0] if match else self.placeholder)
        self.setToolTip(self.text())
        if changed and notify:
            self.selectionChanged.emit(data)

    def current_data(self):
        return self._selected

    def _open(self):
        self.search.clear()
        self._filter("")
        self.search.setFocus()

    def _filter(self, query):
        self.list.clear()
        query = query.casefold().strip()
        for name, data in self._options:
            if query in name.casefold():
                item = QListWidgetItem(name)
                item.setData(Qt.ItemDataRole.UserRole, data)
                self.list.addItem(item)

    def _enter(self):
        item = self.list.currentItem() or (self.list.item(0) if self.list.count() == 1 else None)
        if item is not None:
            self._choose(item)

    def _choose(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)
        changed = self._selected != data
        self._selected = data
        self.setText(item.text())
        self.setToolTip(item.text())
        self.popup.close()
        if changed:
            self.selectionChanged.emit(data)


def tone(widget, value):
    """Status styling is independent of the text (no colour-only meaning)."""
    if widget.property("tone") != value:
        widget.setProperty("tone", value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def primary(button):
    button.setProperty("primary", True)
    return button


def table_style(table):
    table.setAlternatingRowColors(True)
    table.setWordWrap(True)
    table.setShowGrid(False)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(38)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.horizontalHeader().setMinimumSectionSize(65)
    # The header can be wider than the viewport. Scroll the table itself,
    # not the surrounding tab; native Windows style hints may be very wide.
    table.setSizeAdjustPolicy(QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setMinimumWidth(0)
    table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return table


class DetailView(QWidget):
    """A compact, structured read-only view with persistent fold choices.

    Plain text is retained for status consumers and regression assertions;
    the visible content is composed of native cards and wrapped row grids.
    """
    def __init__(self, initial=""):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Minimum)
        self.body=QVBoxLayout(self)
        self.body.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.body.setContentsMargins(0,0,0,0)
        self.body.setSpacing(8)
        self.expanded={}
        self.cards={}
        self._text=""
        self._content=None
        self.setText(initial)

    def text(self):
        return self._text

    def clear_folds(self):
        self.expanded.clear()

    def scroll_anchor(self,area):
        # Preserve the visible section and offset, not just numeric scroll.
        for k,w in self.cards.items():
            y=w.mapTo(area.viewport(),w.rect().topLeft()).y()
            if y+w.height()>0:return (k,y)
        return None

    def restore_anchor(self,area,anchor,position):
        self.body.activate()
        area.widget().layout().activate()
        bar=area.verticalScrollBar()
        if anchor and anchor[0] in self.cards:
            w=self.cards[anchor[0]]
            bar.setValue(bar.value()+w.mapTo(area.viewport(),w.rect().topLeft()).y()-anchor[1])
        else:bar.setValue(position)

    def _clear(self):
        self.cards={}
        while self.body.count():
            item=self.body.takeAt(0)
            widget=item.widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def setText(self, text):
        self.render(text, [], message=text)

    def render(self, text, sections, *, message=""):
        # Rows: (left, description, right); a short header is optional.
        content=(text,sections,message)
        if content==self._content:return
        self._content=content
        self._text=text
        self._clear()
        if message:
            msg=label(message,"muted")
            lower=message.lower()
            tone(msg,"error" if "failed" in lower else "warning" if "unavailable" in lower or "waiting" in lower else "cached" if "cached" in lower else "success" if "complete" in lower or "no changes" in lower else "")
            self.body.addWidget(msg)
        for section in sections:
            key,title,rows,opened=section
            outer=QFrame(objectName="subpanel")
            self.cards[key]=outer
            outer.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Minimum)
            v=QVBoxLayout(outer);v.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize);v.setContentsMargins(9,8,9,8);v.setSpacing(5)
            toggle=QToolButton();toggle.setText(title)
            toggle.setMinimumHeight(32);toggle.setCheckable(True);toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            toggle.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
            toggle.setAccessibleName(title)
            toggle.setToolTip(title)
            v.addWidget(toggle)
            details=QWidget();details.setStyleSheet("background: transparent;")
            grid=QGridLayout(details);grid.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize);grid.setContentsMargins(4,4,4,4);grid.setHorizontalSpacing(12);grid.setVerticalSpacing(9)
            grid.setColumnStretch(0,1);grid.setColumnStretch(1,4);grid.setColumnStretch(2,2)
            for idx,row in enumerate(rows):
                for col,value in enumerate(row):
                    if not value:continue
                    w=label(str(value),"accent" if col==0 else "muted" if col==2 else None)
                    if col==0:
                        lower=str(value).lower()
                        tone(w,"warning" if any(x in lower for x in ("optional","deferred","unknown","forecast","verify")) else "cached" if "cached" in lower else "success" if any(x in lower for x in ("mounted","current","complete","ready")) else "")
                    span=3 if col==1 and not row[0] and not row[2] else 2 if col==1 and not row[2] else 1
                    grid.addWidget(w,idx,0 if span==3 else col,1,span,Qt.AlignmentFlag.AlignTop)
            v.addWidget(details)
            def change(checked, *, k=key, area=details, b=toggle):
                self.expanded[k]=checked
                area.setVisible(checked)
                b.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
            toggle.toggled.connect(change)
            checked=self.expanded.get(key,opened)
            toggle.setChecked(checked);change(checked)
            self.body.addWidget(outer)
