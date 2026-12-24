# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Dimension Map
=============
Shows which dimensions hold the design together. The features go from top to
bottom in the order in which they depend on each other, and each dimension is
a circle: the bigger it is, the more of the part it moves.
"""

import FreeCAD as App
import FreeCADGui as Gui

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.dependency_analyzer import build_graph
from ..core.influence import CONTAINER_TYPES, measure_influence
from ..core.parameter_detector import detect_parameters, readable_name
from .common import (
    COLORS, Bar, cell, centered, clear_selection, dot_icon, heading, note,
    number, object_label, plural, select_object, table
)
from .highlight import Highlighter

# From the least to the most important dimension
LOW, HIGH = QtGui.QColor("#6F8FB5"), QtGui.QColor("#F28C00")
GREY = QtGui.QColor(128, 128, 128)

SLOT, SLOT_HEIGHT = 104, 104    # Space for each dimension
SMALLEST, BIGGEST = 12, 58      # Diameter of the circles
PER_ROW = 7                     # Dimensions in a row of a feature
GAP_X, GAP_Y = 36, 34
TITLE = 28

_measured = {}  # {document: (state of the model, InfluenceMap)}


def show_map():
    """Measure the active model, if it has changed, and open its map."""
    doc = App.ActiveDocument
    if doc is None:
        return None
    params = detect_parameters(doc)
    if not params:
        QtWidgets.QMessageBox.information(
            Gui.getMainWindow(), "Dimension Map",
            "This model has no dimensions to show. Imported geometry "
            "(STEP, meshes) has none.")
        return None
    result = _measure(doc, params)
    if result is None or not result.influences:
        return None
    for other in Gui.getMainWindow().findChildren(MapDialog):
        other.close()
    dialog = MapDialog(doc, params, result)
    dialog.show()
    return dialog


def _state(doc, params):
    """Changes whenever the model does."""
    shapes = [obj.Shape for obj in doc.Objects if hasattr(obj, "Shape")
              and hasattr(obj.Shape, "isNull") and not obj.Shape.isNull()]
    return (doc.FileName, tuple((p.id, p.value) for p in params),
            tuple((len(shape.Faces), f"{shape.Length:.6g}", f"{shape.Area:.6g}",
                   str(shape.BoundBox)) for shape in shapes))


def _measure(doc, params):
    state = _state(doc, params)
    if doc.Name in _measured and _measured[doc.Name][0] == state:
        return _measured[doc.Name][1]

    progress = QtWidgets.QProgressDialog(
        "Preparing the model...", "Stop", 0, len(params), Gui.getMainWindow())
    progress.setWindowTitle("Dimension Map")
    progress.setWindowModality(QtCore.Qt.WindowModal)
    progress.setMinimumWidth(420)
    progress.setMinimumDuration(0)
    progress.setValue(0)

    def on_start(tester):
        def on_prepare(step):
            progress.setLabelText(f"Preparing the model (pass {step})...")
            QtWidgets.QApplication.processEvents()
            if progress.wasCanceled():
                tester.cancel()
        tester.on_prepare = on_prepare

    def on_dimension(index, total):
        progress.setLabelText(
            f"Changing each dimension a little: {index + 1:,} of {total:,}")
        progress.setValue(index + 1)
        QtWidgets.QApplication.processEvents()
        return not progress.wasCanceled()

    try:
        result = measure_influence(doc, params, on_dimension, on_start)
    except Exception as exc:
        App.Console.PrintError(f"[DesignProof] Dimension map failed: {exc}\n")
        QtWidgets.QMessageBox.critical(
            Gui.getMainWindow(), "The model could not be measured", str(exc))
        return None
    finally:
        progress.close()
        progress.deleteLater()
    if len(result.influences) == len(params):
        _measured[doc.Name] = (state, result)
    return result


# ============================================================
# Layout
# ============================================================

class _Box:
    """A step of the design: a feature with the sketch that only it uses."""

    def __init__(self, name):
        self.name = name
        self.members = {name}
        self.params = []
        self.level = 0
        self.rect = QtCore.QRectF()


def _build_boxes(doc, params):
    """
    Returns:
        ({name: _Box}, {name: names of the boxes it depends on}), without the
        links that can be deduced from others.
    """
    graph = build_graph(doc)
    names = [name for name in graph.nodes if not any(
        doc.getObject(name).isDerivedFrom(kind) for kind in CONTAINER_TYPES)]
    owners = {}
    for name in names:
        users = [user for user in dict.fromkeys(graph.dependents_of(name))
                 if user in names]
        is_sketch = graph.nodes[name]["type"] == "Sketcher::SketchObject"
        owners[name] = users[0] if is_sketch and len(users) == 1 else name
    for name in names:  # A sketch used by a sketch that has joined a feature
        while owners[owners[name]] != owners[name]:
            owners[name] = owners[owners[name]]

    boxes = {}
    for name in names:
        boxes.setdefault(owners[name], _Box(owners[name])).members.add(name)
    for param in params:
        if param.source_name in owners:
            boxes[owners[param.source_name]].params.append(param)

    links = {name: set() for name in boxes}
    for name in names:
        for dep in graph.dependencies_of(name):
            if dep in owners and owners[dep] != owners[name]:
                links[owners[name]].add(owners[dep])

    # Boxes without dimensions or solids say nothing: spare sketches, datums
    for name in list(boxes):
        shape = getattr(doc.getObject(name), "Shape", None)
        if not boxes[name].params and not getattr(shape, "Solids", None):
            for other in links.values():
                if name in other:
                    other.discard(name)
                    other |= links[name] - {name}
            del boxes[name], links[name]

    above = {}  # {name: everything it depends on}

    def ancestors(name, path=()):
        if name not in above:
            found = set()
            for dep in links[name]:
                if dep not in path:
                    found |= {dep} | ancestors(dep, (*path, name))
            above[name] = found
        return above[name]

    for name in boxes:
        ancestors(name)
    direct = {name: {dep for dep in deps if not any(
                  dep in above[other] for other in deps if other != dep)}
              for name, deps in links.items()}
    for name in sorted(boxes, key=lambda n: len(above[n])):
        boxes[name].level = max(
            (boxes[dep].level + 1 for dep in direct[name]), default=0)
    # Then each box goes down until it is right above the first that uses it
    for name in sorted(boxes, key=lambda n: -len(above[n])):
        users = [boxes[user].level for user in boxes if name in direct[user]]
        if users:
            boxes[name].level = min(users) - 1
    return boxes, direct


def _place_boxes(boxes, links):
    """Put each level in a row, close to the boxes it comes from."""
    levels = {}
    for box in boxes.values():
        levels.setdefault(box.level, []).append(box)
    y = 0.0
    for level in sorted(levels):
        row = levels[level]

        def parents_center(box):
            """Below the boxes it comes from. Those that start a branch, last."""
            centers = [boxes[dep].rect.center().x() for dep in links[box.name]]
            return sum(centers) / len(centers) if centers else 1e6

        row.sort(key=parents_center)
        sizes = []
        for box in row:
            columns = min(max(len(box.params), 1), PER_ROW)
            lines = -(-len(box.params) // PER_ROW)
            sizes.append((max(columns * SLOT, 170) + 16,
                          TITLE + lines * SLOT_HEIGHT + 6))
        width = sum(w for w, _ in sizes) + GAP_X * (len(row) - 1)
        centers = [c for c in map(parents_center, row) if c < 1e6]
        if len(row) > 1 and len(centers) == 1:  # The main branch goes straight
            x = centers[0] - sizes[0][0] / 2
        else:
            x = (sum(centers) / len(centers) if centers else 0) - width / 2
        for box, (w, h) in zip(row, sizes):
            box.rect = QtCore.QRectF(x, y, w, h)
            x += w + GAP_X
        y += max(h for _, h in sizes) + GAP_Y


# ============================================================
# Drawing
# ============================================================

def _mix(weight):
    return QtGui.QColor(*(
        round(a + (b - a) * weight)
        for a, b in zip(LOW.getRgb()[:3], HIGH.getRgb()[:3])))


class _BoxItem(QtWidgets.QGraphicsItem):
    """Frame of a feature."""

    def __init__(self, box, title, ink):
        super().__init__()
        self.box, self.title, self.ink = box, title, ink
        self.state = ""  # "", "moved" or "faded"

    def boundingRect(self):
        return self.box.rect.adjusted(-2, -2, 2, 2)

    def paint(self, painter, option, widget=None):
        painter.setOpacity(0.35 if self.state == "faded" else 1.0)
        fill = QtGui.QColor(GREY)
        fill.setAlpha(28)
        pen = QtGui.QPen(QtGui.QColor(128, 128, 128, 110), 1)
        if self.state == "moved":
            fill = QtGui.QColor(HIGH)
            fill.setAlpha(38)
            pen = QtGui.QPen(HIGH, 2)
        painter.setPen(pen)
        painter.setBrush(fill)
        painter.drawRoundedRect(self.box.rect, 8, 8)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(self.ink)
        area = self.box.rect.adjusted(12, 6, -12, 0)
        area.setHeight(TITLE - 6)
        painter.drawText(area, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                         QtGui.QFontMetrics(font).elidedText(
                             self.title, QtCore.Qt.ElideRight, int(area.width())))


class _Bubble(QtWidgets.QGraphicsItem):
    """A dimension."""

    def __init__(self, param, name, weight, influence, amount, ink):
        super().__init__()
        self.amount = amount
        self.param, self.name, self.ink = param, name, ink
        self.influence = influence
        self.state = ""  # "", "active", "source" or "faded"
        # The area of the circle, not its diameter, shows the weight
        self.size = SMALLEST + (BIGGEST - SMALLEST) * weight ** 0.5
        self.color = _mix(weight)
        if influence is None or influence.breaks:
            self.size = 26
            self.color = QtGui.QColor(COLORS["FAIL"]) if influence else GREY
        self.setAcceptHoverEvents(True)
        self.setCursor(QtCore.Qt.PointingHandCursor)

    def boundingRect(self):
        return QtCore.QRectF(0, 0, SLOT, SLOT_HEIGHT)

    def paint(self, painter, option, widget=None):
        painter.setOpacity(0.25 if self.state == "faded" else 1.0)
        center = QtCore.QPointF(SLOT / 2, BIGGEST / 2 + 4)
        radius = self.size / 2
        if self.influence is None:  # Not measured
            painter.setPen(QtGui.QPen(GREY, 1.5, QtCore.Qt.DashLine))
            painter.setBrush(QtCore.Qt.NoBrush)
        else:
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(self.color)
        painter.drawEllipse(center, radius, radius)
        if self.state in ("active", "source"):
            painter.setBrush(QtCore.Qt.NoBrush)
            painter.setPen(QtGui.QPen(
                self.ink, 2, QtCore.Qt.SolidLine if self.state == "active"
                else QtCore.Qt.DotLine))
            painter.drawEllipse(center, radius + 3, radius + 3)

        font = painter.font()
        if self.influence is not None:
            text = "!" if self.influence.breaks else (
                self.amount if self.size > 30 else "")
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QtGui.QColor("white") if self.influence.breaks
                           else QtGui.QColor("#1B1B1B"))
            painter.drawText(QtCore.QRectF(0, center.y() - 12, SLOT, 24),
                             QtCore.Qt.AlignCenter, text)

        font.setBold(self.state == "active")
        painter.setFont(font)
        painter.setPen(self.ink)
        metrics = QtGui.QFontMetrics(font)
        value = f"{number(self.param.value)} {self.param.unit}".strip()
        for row, text in enumerate((self.name, value)):
            painter.drawText(
                QtCore.QRectF(2, BIGGEST + 8 + row * metrics.height(),
                              SLOT - 4, metrics.height()),
                QtCore.Qt.AlignCenter,
                metrics.elidedText(text, QtCore.Qt.ElideRight, SLOT - 4))


class _MapView(QtWidgets.QGraphicsView):
    """The map. Emits the dimension under the mouse and the one clicked."""

    hovered = QtCore.Signal(str)
    clicked = QtCore.Signal(str)

    def __init__(self, scene):
        super().__init__(scene)
        self.setRenderHint(QtGui.QPainter.Antialiasing)
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setDragMode(QtWidgets.QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QtWidgets.QGraphicsView.AnchorUnderMouse)
        self.setMouseTracking(True)
        self.setStyleSheet("background: transparent;")
        self._current = ""
        self._pressed = None

    def _param_at(self, position):
        item = self.itemAt(position)
        return item.param.id if isinstance(item, _Bubble) else ""

    def _hover(self, param_id):
        if param_id != self._current:
            self._current = param_id
            self.hovered.emit(param_id)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if not event.buttons():
            self._hover(self._param_at(event.position().toPoint()))

    def viewportEvent(self, event):
        # The scroll area does not pass this one on to leaveEvent
        if event.type() == QtCore.QEvent.Leave:
            self._hover("")
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        self._pressed = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        position = event.position().toPoint()
        if (self._pressed is not None and event.button() == QtCore.Qt.LeftButton
                and (position - self._pressed).manhattanLength() < 6):
            self.clicked.emit(self._param_at(position))

    def wheelEvent(self, event):
        if event.modifiers() & QtCore.Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            if 0.2 < self.transform().m11() * factor < 3:
                self.scale(factor, factor)
        else:
            super().wheelEvent(event)


# ============================================================
# Window
# ============================================================

class MapDialog(QtWidgets.QDialog):
    """Map window. It does not block FreeCAD."""

    def __init__(self, doc, params, result):
        super().__init__(Gui.getMainWindow())
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Dimension map - {doc.Label}")
        self.resize(1080, 720)
        self.doc_name = doc.Name
        self.result = result
        self.params = {p.id: p for p in params}
        # "Horizontal (5)": the number tells them apart and must fit
        self.names = {p.id: readable_name(p, doc).replace(" distance", "")
                      for p in params}
        self.labels = {p.source_name: object_label(doc, p.source_name)
                       for p in params}
        self.highlighter = Highlighter(doc)
        self.pinned = ""
        self.finished.connect(self._finish)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.addWidget(heading(self._title(), 1.7))
        layout.addWidget(note(
            "Each circle is a dimension: the bigger it is, the more surface of "
            "the part moves when it changes. Point at one to see it in the "
            "model, and click it to keep it selected."))
        self._add_warnings(layout, doc)

        split = QtWidgets.QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_map(doc))
        split.addWidget(self._build_ranking())
        split.setStretchFactor(0, 1)
        split.setSizes([700, 340])
        layout.addWidget(split, 1)

        self.details = note("")
        self.details.setMinimumHeight(self.fontMetrics().lineSpacing() * 4)
        self.details.setAlignment(QtCore.Qt.AlignTop)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.details, 1)
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close, 0, QtCore.Qt.AlignBottom)
        layout.addLayout(row)
        self._show("")

    # --- Texts ---

    def _title(self):
        first = next((i for i in self.result.ranking() if i.share), None)
        if first is None:
            return "Dimension map"
        return (f"{self._full_name(first.param.id)} moves the most: "
                f"{first.share * 100:.0f}% of the part")

    def _full_name(self, param_id):
        source = self.params[param_id].source_name
        return f"{self.labels[source]}: {self.names[param_id]}"

    def _amount(self, influence, short=False):
        """What the size of a circle means."""
        if influence is None:
            return ""
        if self.result.moves_part:
            return f"{influence.share * 100:.0f}%"
        others = len(influence.features) - 1
        return str(others) if short else plural(others, "feature")

    def _add_warnings(self, layout, doc):
        texts = []
        if self.result.pre_invalid:
            texts.append(
                "<b>These features already fail in the original model:</b> "
                + ", ".join(object_label(doc, name)
                            for name in self.result.pre_invalid)
                + ". What comes after them is not updated, so the map is "
                "incomplete until they are repaired."
                + ("" if self.result.moves_part else
                   " Meanwhile, the circles show how many features change."))
        missing = len(self.params) - len(self.result.influences)
        if missing:
            texts.append(f"You stopped before measuring {plural(missing, 'dimension')}. "
                         "They have a dashed outline.")
        for text in texts:
            row = QtWidgets.QHBoxLayout()
            dot = QtWidgets.QLabel()
            dot.setPixmap(dot_icon(COLORS["WARNING"]).pixmap(14, 14))
            row.addWidget(dot, 0, QtCore.Qt.AlignTop)
            row.addWidget(note(text), 1)
            layout.addLayout(row)

    def _describe(self, param_id):
        param = self.params[param_id]
        value = f"{number(param.value)} {param.unit}".strip()
        text = f"<b>{self._full_name(param_id)} = {value}</b><br>"
        influence = self.result.influences.get(param_id)
        if influence is None:
            return text + "Not measured."
        if influence.breaks:
            return text + ("The model breaks with a change of only 0.1% in "
                           "either direction. Review it first.")
        others = influence.features - {param.source_name}
        resting = sum(p.source_name in others for p in self.params.values())
        if influence.shifts:
            text += "Moves the whole part without changing its shape."
        elif influence.share:
            text += f"Moves {influence.share * 100:.0f}% of the surface of the part."
        else:
            text += ("A small change does not move any face of the final part."
                     if self.result.moves_part else
                     "The final part is not updated.")
        dimensions = f" ({plural(resting, 'dimension')})" if resting else ""
        text += (f" Changes {plural(len(others), 'other feature')}{dimensions}."
                 if others else
                 " No other feature changes with it.")
        sources = sorted(
            self.result.depends_on(param_id),
            key=lambda pid: -self.result.influences[pid].share)
        if sources:
            text += "<br>Depends on " + ", ".join(
                self._full_name(pid) for pid in sources[:3])
            if len(sources) > 3:
                text += f" and {len(sources) - 3} more"
            text += " (dotted outline)."
        return text

    # --- Map ---

    def _ink(self):
        """Text color that can be read on the background of the theme."""
        self.ensurePolished()
        sample = QtWidgets.QWidget.grab(self, QtCore.QRect(0, 0, 4, 4))
        dark = sample.toImage().pixelColor(1, 1).lightness() < 128
        return QtGui.QColor("#F0F0F0" if dark else "#202020")

    def _build_map(self, doc):
        ink = self._ink()
        params = list(self.params.values())
        boxes, self.links = _build_boxes(doc, params)
        _place_boxes(boxes, self.links)
        self.scene = QtWidgets.QGraphicsScene(self)
        self.scene.setFont(self.font())
        self.boxes, self.bubbles = {}, {}

        pen = QtGui.QPen(QtGui.QColor(128, 128, 128, 150), 2)
        for name, deps in self.links.items():
            for dep in deps:
                start = boxes[dep].rect.center()
                start.setY(boxes[dep].rect.bottom())
                end = boxes[name].rect.center()
                end.setY(boxes[name].rect.top())
                path = QtGui.QPainterPath(start)
                middle = (end.y() - start.y()) / 2
                path.cubicTo(start + QtCore.QPointF(0, middle),
                             end - QtCore.QPointF(0, middle), end)
                line = self.scene.addPath(path, pen)
                line.setZValue(-1)

        for name, box in boxes.items():
            extra = [object_label(doc, member) for member in sorted(box.members - {name})]
            title = object_label(doc, name)
            if extra:
                title += f"  ({', '.join(extra)})"
            item = _BoxItem(box, title, ink)
            self.scene.addItem(item)
            self.boxes[name] = item
            for i, param in enumerate(box.params):
                influence = self.result.influences.get(param.id)
                weight = self.result.weight(param.id) if influence else 0
                bubble = _Bubble(param, self.names[param.id], weight, influence,
                                 self._amount(influence, short=True), ink)
                bubble.setPos(box.rect.x() + 8 + (i % PER_ROW) * SLOT,
                              box.rect.y() + TITLE + (i // PER_ROW) * SLOT_HEIGHT)
                bubble.setZValue(1)
                self.scene.addItem(bubble)
                self.bubbles[param.id] = bubble

        self.view = _MapView(self.scene)
        self.view.setMinimumWidth(380)
        self.view.hovered.connect(self._hover)
        self.view.clicked.connect(self._pin)
        area = self.scene.itemsBoundingRect().adjusted(-12, -12, 12, 12)
        self.scene.setSceneRect(area)
        return self.view

    def showEvent(self, event):
        super().showEvent(event)
        # Fit the width, and start from the first feature
        area = self.scene.sceneRect()
        scale = min(1.0, max(0.55, self.view.viewport().width() / area.width()))
        self.view.resetTransform()
        self.view.scale(scale, scale)
        self.view.centerOn(area.center().x(), area.top())

    # --- Ranking ---

    def _build_ranking(self):
        ranking = self.result.ranking()
        widget = table(["Dimension", "Moves", ""], 0)
        widget.setMinimumWidth(300)
        widget.setMouseTracking(True)
        widget.setRowCount(len(ranking))
        for row, influence in enumerate(ranking):
            param_id = influence.param.id
            widget.setItem(row, 0, cell(
                self._full_name(param_id), self._full_name(param_id),
                icon=dot_icon(self.bubbles[param_id].color)
                if param_id in self.bubbles else None, data=param_id))
            widget.setItem(row, 1, cell(
                "Breaks" if influence.breaks else self._amount(influence)))
            if not influence.breaks:
                share = (influence.share if self.result.moves_part
                         else self.result.weight(param_id))
                bar = Bar([(share, HIGH.name()), (1 - share, None)], 8)
                widget.setCellWidget(row, 2, centered(bar))

        def enter(row, _column):
            param_id = widget.item(row, 0).data(QtCore.Qt.UserRole)
            if param_id in self.bubbles:
                self.view.ensureVisible(self.bubbles[param_id], 10, 40)
            self._hover(param_id)

        def click(row, _column):
            param_id = widget.item(row, 0).data(QtCore.Qt.UserRole)
            self._pin(param_id)
            if param_id in self.bubbles:
                self.view.centerOn(self.bubbles[param_id])

        widget.cellEntered.connect(enter)
        widget.cellClicked.connect(click)
        widget.installEventFilter(self)
        self.ranking = widget
        return widget

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Leave and watched is self.ranking:
            self._hover("")
        return super().eventFilter(watched, event)

    # --- Interaction ---

    def _hover(self, param_id):
        """Show the dimension under the mouse or, if there is none, the pinned one."""
        self._show(param_id or self.pinned)

    def _pin(self, param_id):
        """Keep a dimension selected. Clicking it again, or outside, frees it."""
        self.pinned = "" if param_id == self.pinned else param_id
        if self.pinned:
            select_object(self.doc_name, self.params[param_id].source_name)
        else:
            clear_selection()
        self._show(self.pinned)

    def _show(self, param_id):
        influence = self.result.influences.get(param_id)
        sources = self.result.depends_on(param_id) if influence else set()
        moved = influence.features if influence else set()
        for pid, bubble in self.bubbles.items():
            if not param_id:
                bubble.state = ""
            elif pid == param_id:
                bubble.state = "active"
            elif pid in sources:
                bubble.state = "source"
            else:
                bubble.state = "" if self.params[pid].source_name in moved else "faded"
            bubble.update()
        for item in self.boxes.values():
            item.state = "" if not param_id else (
                "moved" if item.box.members & moved else "faded")
            item.update()

        if not param_id:
            self.details.setText("")
            self.highlighter.clear()
            return
        self.details.setText(self._describe(param_id))
        param = self.params[param_id]
        self.highlighter.show(
            param, influence.faces if influence else (),
            self.result.own_faces.get(param.source_name, ()))

    def _finish(self, *_args):
        self.highlighter.clear()
        if self.pinned:
            clear_selection()
