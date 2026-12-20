"""Small reusable Qt widgets. Palette and panel pattern adapted from Lite src/ui/window.py."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QLabel, QListWidget, QListWidgetItem, QLineEdit,
    QVBoxLayout, QPushButton, QScrollArea, QWidget, QMenu, QWidgetAction)

STYLE = """
QWidget { background: #14191E; color: #E3E9ED; font-family: 'Segoe UI'; font-size: 13px; }
QFrame#header, QFrame#navigation { background: #20272D; }
QFrame#panel { background: #1C2329; border: 1px solid #344149; border-radius: 7px; }
QLabel { background: transparent; }
QLabel#brand { font-size: 19px; font-weight: 700; }
QLabel#heading { font-size: 18px; font-weight: 600; }
QLabel#muted { color: #A7B5BD; }
QLabel#accent { color: #84D5AD; font-weight: 600; }
QLabel#warning { color: #E2BA65; }
QPushButton, QComboBox, QSpinBox, QLineEdit, QListWidget, QPlainTextEdit {
 background: #253038; border: 1px solid #46525B; border-radius: 4px; padding: 6px;
}
QPushButton:hover { background: #3C494F; }
QPushButton:checked { background: #287A58; color: white; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 1px solid #84D5AD; }
QPushButton:disabled, QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled { color: #849199; background: #20272D; }
QCheckBox, QRadioButton { background: transparent; spacing: 6px; }
QCheckBox::indicator, QRadioButton::indicator { width: 14px; height: 14px; border: 1px solid #72828B; background: #14191E; }
QCheckBox::indicator { border-radius: 3px; }
QRadioButton::indicator { border-radius: 8px; }
QCheckBox::indicator:checked, QRadioButton::indicator:checked { background: #287A58; border: 2px solid #84D5AD; }
QScrollArea { border: none; }
QListWidget::item:selected { background: #287A58; color: white; }
QMenu { background: #20272D; border: 1px solid #46525B; }
"""


def label(text, style=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if style:
        widget.setObjectName(style)
    return widget


def panel(title):
    widget = QFrame()
    widget.setObjectName("panel")
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(8)
    if title:
        layout.addWidget(label(title, "heading"))
    return widget, layout


def scroll_page():
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(10)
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
        self.setMenu(self.popup)
        self.popup.aboutToShow.connect(self._open)
        self.search.textChanged.connect(self._filter)
        self.list.itemClicked.connect(self._choose)
        self.list.itemActivated.connect(self._choose)
        self.search.returnPressed.connect(self._enter)

    def set_options(self, options):
        """Feed already-eligible (display name, ID) pairs from the active filters."""
        self._options = list(options)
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
        self.popup.close()
        if changed:
            self.selectionChanged.emit(data)
