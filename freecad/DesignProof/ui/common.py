# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Common UI helpers
=================
Colors, small widgets and texts shared by the panel and the dialogs.

FreeCAD themes are style sheets, so the palette does not tell whether the
background is light or dark. Text keeps the color of the theme, and color is
only used in dots and bars, with tones that can be seen on both.
"""

import FreeCAD as App
import FreeCADGui as Gui

from PySide6 import QtCore, QtGui, QtWidgets

COLORS = {"PASS": "#3FA34D", "WARNING": "#E0A100", "FAIL": "#DB4B3F"}
STATUS_NAMES = {"PASS": "Passed", "WARNING": "Invalid shape", "FAIL": "Failed"}
TRACK = QtGui.QColor(128, 128, 128, 90)


def number(value):
    return f"{value:.5g}"


def plural(count, word):
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def duration(seconds):
    if seconds < 60:
        return f"{max(1, round(seconds))} s"
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def dot_icon(color):
    """Round icon of the given color."""
    pixmap = QtGui.QPixmap(24, 24)
    pixmap.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtCore.Qt.NoPen)
    painter.setBrush(QtGui.QColor(color))
    painter.drawEllipse(4, 4, 16, 16)
    painter.end()
    return QtGui.QIcon(pixmap)


def object_label(doc, name):
    """Label that the user sees in the tree for an object name."""
    obj = doc.getObject(name) if doc else None
    return obj.Label if obj else name


def group_label(doc, name):
    """Label of an object. Sketches include the feature that uses them."""
    obj = doc.getObject(name)
    if obj is None:
        return name
    if obj.TypeId == "Sketcher::SketchObject":
        users = [user.Label for user in dict.fromkeys(obj.InList)
                 if user.isDerivedFrom("PartDesign::Feature")
                 or user.isDerivedFrom("Part::Extrusion")
                 or user.isDerivedFrom("Part::Revolution")]
        if users:
            return f"{obj.Label}  \u2192  {users[0]}"
    return obj.Label


def select_object(doc_name, name):
    """Select an object in the tree and the 3D view, if it still exists."""
    doc = App.listDocuments().get(doc_name)
    obj = doc.getObject(name) if doc else None
    if obj is not None:
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(obj)


def clear_selection(*_args):
    """
    Undo the selection made to show a feature. Otherwise the test panel would
    take it as "test only this feature" the next time it opens.
    """
    Gui.Selection.clearSelection()


def note(text):
    """Label with secondary text that wraps."""
    label = QtWidgets.QLabel(text)
    label.setWordWrap(True)
    return label


def heading(text, factor=1.0):
    """Bold label, optionally bigger than the normal text."""
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setWordWrap(True)
    size = label.font().pointSizeF()
    size = size if size > 0 else 9
    # A style sheet, because those of FreeCAD override setFont
    label.setStyleSheet(f"font-weight: bold; font-size: {size * factor:.1f}pt;")
    return label


def table(headers, stretch=0):
    """Read-only table without grid or row numbers."""
    widget = QtWidgets.QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    widget.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    widget.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
    widget.setShowGrid(False)
    widget.verticalHeader().hide()
    header = widget.horizontalHeader()
    header.setDefaultAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
    header.setHighlightSections(False)
    for column in range(len(headers)):
        header.setSectionResizeMode(
            column, QtWidgets.QHeaderView.Stretch if column == stretch
            else QtWidgets.QHeaderView.ResizeToContents)
    return widget


def cell(text, tip="", icon=None, data=None):
    item = QtWidgets.QTableWidgetItem(str(text))
    item.setToolTip(tip)
    if icon is not None:
        item.setIcon(icon)
    item.setData(QtCore.Qt.UserRole, data)
    return item


def centered(widget):
    """Center a thin widget vertically inside a table cell."""
    holder = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(holder)
    layout.setContentsMargins(4, 0, 12, 0)
    layout.addWidget(widget, 0, QtCore.Qt.AlignVCenter)
    return holder


class Bar(QtWidgets.QWidget):
    """Horizontal bar split in colored parts: [(amount, status or color), ...].
    Without status, the part stays empty."""

    def __init__(self, parts, height=10):
        super().__init__()
        self.parts = [(amount, status) for amount, status in parts if amount > 0]
        self.setFixedHeight(height)
        self.setMinimumWidth(80)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        path = QtGui.QPainterPath()
        radius = self.height() / 2
        path.addRoundedRect(QtCore.QRectF(self.rect()), radius, radius)
        painter.setClipPath(path)
        painter.fillRect(self.rect(), TRACK)
        total = sum(amount for amount, _ in self.parts)
        x = 0.0
        for amount, status in self.parts:
            width = self.width() * amount / total
            if status:
                painter.fillRect(QtCore.QRectF(x, 0, width, self.height()),
                                 QtGui.QColor(COLORS.get(status, status)))
            x += width


class RangePlot(QtWidgets.QWidget):
    """
    Tested values of a dimension on a line. The thick stretch is the safe
    range, and the vertical mark is the original value.
    """

    def __init__(self, points, original, safe):
        super().__init__()
        self.points, self.original, self.safe = points, original, safe
        self.setMinimumSize(170, 24)

    def paintEvent(self, event):
        values = [value for value, _ in self.points] + [self.original]
        low, high = min(values), max(values)
        margin = 8

        def x(value):
            return margin + (value - low) / ((high - low) or 1) * (
                self.width() - 2 * margin)

        middle = self.height() / 2
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QPen(TRACK, 2))
        painter.drawLine(QtCore.QPointF(x(low), middle),
                         QtCore.QPointF(x(high), middle))
        if self.safe[0] < self.safe[1]:
            painter.setPen(QtGui.QPen(QtGui.QColor(COLORS["PASS"]), 4))
            painter.drawLine(QtCore.QPointF(x(self.safe[0]), middle),
                             QtCore.QPointF(x(self.safe[1]), middle))
        painter.setPen(QtGui.QPen(QtGui.QColor(128, 128, 128), 2))
        painter.drawLine(QtCore.QPointF(x(self.original), middle - 8),
                         QtCore.QPointF(x(self.original), middle + 8))
        painter.setPen(QtCore.Qt.NoPen)
        for value, status in self.points:
            painter.setBrush(QtGui.QColor(COLORS[status]))
            painter.drawEllipse(QtCore.QPointF(x(value), middle), 4.5, 4.5)
