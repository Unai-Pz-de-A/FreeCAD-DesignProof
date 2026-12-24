# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Highlight
=========
Draws a dimension over the 3D view: its dimension line with the value and the
faces of the part that it moves. It only adds nodes to the scene, so neither
the document nor its undo history change.
"""

import math
import re

import FreeCAD as App
import FreeCADGui as Gui

from ..core.parameter_detector import DIMENSIONAL_TYPES
from .common import number

ORIGIN = -1        # Geometry index of the horizontal axis; its point 1 is the origin
UNDEFINED = -2000  # Sketcher value for "no geometry"

LINE_COLOR = (0.90, 0.10, 0.45)
FACE_COLOR = (1.00, 0.55, 0.00)


class Highlighter:
    """Shows one dimension at a time in the 3D view of a document."""

    def __init__(self, doc):
        self.doc_name = doc.Name
        self._root = None
        self._scene = None

    def show(self, param, faces=(), own_faces=()):
        """
        Args:
            param: Parameter to show.
            faces: Faces that it moves, in global coordinates.
            own_faces: Faces created by its feature, to place the text of the
                       dimensions that have no line of their own.
        """
        self.clear()
        view = self._view()
        doc = App.listDocuments().get(self.doc_name)
        if view is None or doc is None:
            return
        from pivy import coin

        root = coin.SoSeparator()
        style = coin.SoPickStyle()
        style.style = coin.SoPickStyle.UNPICKABLE
        root.addChild(style)
        for face in faces:
            _add_face(coin, root, face)

        front = coin.SoAnnotation()  # Visible through the part
        size = _diagonal(doc)
        for figure in _figures(doc, param, own_faces):
            _add_figure(coin, front, figure, size)
        root.addChild(front)

        self._scene = view.getSceneGraph()
        self._scene.addChild(root)
        self._root = root

    def clear(self):
        if self._root is not None and self._view() is not None:
            self._scene.removeChild(self._root)
        self._root = self._scene = None

    def _view(self):
        """3D view of the document, or None if it has been closed."""
        if self.doc_name not in App.listDocuments():
            return None
        document = Gui.getDocument(self.doc_name)
        views = document.mdiViewsOfType("Gui::View3DInventor") if document else []
        return views[0] if views else None


class _Figure:
    """What to draw for a dimension, in global coordinates."""

    def __init__(self, text, anchor, lines=(), arrows=(), helpers=()):
        self.text, self.anchor = text, anchor
        self.lines = lines      # [[point, ...]]
        self.arrows = arrows    # [(tip, direction)]
        self.helpers = helpers  # [[point, ...]] thinner


def _diagonal(doc):
    box = App.BoundBox()
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if hasattr(shape, "BoundBox") and shape.BoundBox.isValid():
            if shape.BoundBox.DiagonalLength < 1e9:  # Not datum planes
                box.add(shape.BoundBox)
    return box.DiagonalLength if box.isValid() else 100.0


# --- What to draw ---

def _figures(doc, param, own_faces):
    obj = doc.getObject(param.source_name)
    if obj is None:
        return []
    text = f"{number(param.value)} {param.unit}".strip()
    figure = None
    if param.param_type == "sketch_constraint":
        figure = _constraint(obj, param.constraint_index)
    elif param.param_type == "feature_property":
        figure = _extrusion(obj, param)
    else:
        return _driven(doc, param)
    if figure is None and own_faces:
        # Next to a corner of the feature, where a radius can be seen
        anchor = own_faces[0].CenterOfMass
        figure = _Figure(text, anchor)
    return [figure] if figure else []


def _driven(doc, param):
    """Dimensions driven by a spreadsheet cell or a variable."""
    name = re.compile(rf"\b{re.escape(param.id.split('.')[-1])}\b")
    figures = []
    for obj in doc.Objects:
        for path, expression in getattr(obj, "ExpressionEngine", []):
            if not name.search(expression):
                continue
            path = path.lstrip(".")
            if obj.TypeId == "Sketcher::SketchObject":
                for i, constraint in enumerate(obj.Constraints):
                    if constraint.Type in DIMENSIONAL_TYPES and path in (
                            f"Constraints[{i}]", f"Constraints.{constraint.Name}"):
                        figures.append(_constraint(obj, i))
            elif path in ("Length", "LengthFwd"):
                figures.append(_extrusion(obj, None, path))
    return [figure for figure in figures if figure]


def _constraint(sketch, index):
    """Dimension line of a sketch constraint."""
    constraint = sketch.Constraints[index]
    try:
        if constraint.Type in ("Radius", "Diameter"):
            figure = _round(sketch, constraint)
        elif constraint.Type == "Angle":
            figure = _angle(sketch, constraint)
        else:
            figure = _distance(sketch, constraint)
    except (ValueError, IndexError, AttributeError, TypeError, RuntimeError):
        return None  # Geometry without a simple dimension line
    if figure is None:
        return None

    place = sketch.getGlobalPlacement()

    def out(points):
        return [place.multVec(point) for point in points]

    return _Figure(
        figure.text, place.multVec(figure.anchor),
        [out(line) for line in figure.lines],
        [(place.multVec(tip), place.Rotation.multVec(direction))
         for tip, direction in figure.arrows],
        [out(line) for line in figure.helpers])


def _line_ends(sketch, geometry):
    return sketch.getPoint(geometry, 1), sketch.getPoint(geometry, 2)


def _distance(sketch, constraint):
    first, second = constraint.First, constraint.Second
    if second == UNDEFINED:
        if constraint.FirstPos == 0:
            start, end = _line_ends(sketch, first)
        else:
            start = sketch.getPoint(ORIGIN, 1)
            end = sketch.getPoint(first, constraint.FirstPos)
    elif constraint.FirstPos and constraint.SecondPos:
        start = sketch.getPoint(first, constraint.FirstPos)
        end = sketch.getPoint(second, constraint.SecondPos)
    elif constraint.FirstPos:  # From a point to a line
        start = sketch.getPoint(first, constraint.FirstPos)
        base, tip = _line_ends(sketch, second)
        axis = (tip - base).normalize()
        end = base + axis * (start - base).dot(axis)
    else:
        return None

    helpers = []
    if constraint.Type in ("DistanceX", "DistanceY"):
        corner = (App.Vector(end.x, start.y, 0) if constraint.Type == "DistanceX"
                  else App.Vector(start.x, end.y, 0))
        if (corner - end).Length > 1e-7:
            helpers.append([corner, end])
        end = corner
    if (end - start).Length < 1e-9:
        return None
    direction = (end - start).normalize()
    return _Figure(f"{number(abs(constraint.Value))} mm", (start + end) * 0.5,
                   [[start, end]], [(end, direction), (start, direction * -1)],
                   helpers)


def _round(sketch, constraint):
    curve = sketch.Geometry[constraint.First]
    center, radius = curve.Center, curve.Radius
    angle = math.radians(45)
    if hasattr(curve, "FirstParameter") and not curve.isClosed():
        angle = None
        edge = curve.value((curve.FirstParameter + curve.LastParameter) / 2)
        direction = (edge - center).normalize()
    if angle is not None:
        direction = App.Vector(math.cos(angle), math.sin(angle), 0)
    tip = center + direction * radius
    if constraint.Type == "Radius":
        return _Figure(f"R {number(constraint.Value)} mm", center + direction * radius * 0.6,
                       [[center, tip]], [(tip, direction)])
    other = center - direction * radius
    return _Figure(f"\u00d8 {number(constraint.Value)} mm", center, [[other, tip]],
                   [(tip, direction), (other, direction * -1)])


def _angle(sketch, constraint):
    text = f"{number(abs(math.degrees(constraint.Value)))}\u00b0"
    if constraint.Second == UNDEFINED:
        vertex, tip = _line_ends(sketch, constraint.First)
        one, two = App.Vector(1, 0, 0), (tip - vertex)
        length = two.Length
    else:
        a, b = (_line_ends(sketch, geometry)
                for geometry in (constraint.First, constraint.Second))
        if constraint.FirstPos == 2:
            a = a[::-1]
        if constraint.SecondPos == 2:
            b = b[::-1]
        one, two = a[1] - a[0], b[1] - b[0]
        cross = one.x * two.y - one.y * two.x
        if abs(cross) < 1e-9 * one.Length * two.Length:
            return None
        gap = b[0] - a[0]
        vertex = a[0] + one * ((gap.x * two.y - gap.y * two.x) / cross)
        length = min(one.Length, two.Length)
    start = math.atan2(one.y, one.x)
    sweep = math.atan2(two.y, two.x) - start
    sweep = (sweep + math.pi) % (2 * math.pi) - math.pi
    radius = length * 0.5

    def at(angle, distance=radius):
        return vertex + App.Vector(math.cos(angle), math.sin(angle), 0) * distance

    arc = [at(start + sweep * i / 24) for i in range(25)]
    return _Figure(text, arc[12], [arc], [],
                   [[vertex, at(start, length)], [vertex, at(start + sweep, length)]])


def _extrusion(obj, param, name=None):
    """Length of a pad, pocket or extrusion, from the center of its profile."""
    name = name or param.id.split(".")[-1]
    if name not in ("Length", "Length2", "LengthFwd", "LengthRev"):
        return None
    profile = getattr(obj, "Profile", None)
    sketch = profile[0] if isinstance(profile, tuple) else getattr(obj, "Base", None)
    if (getattr(sketch, "TypeId", "") != "Sketcher::SketchObject"
            or sketch.Shape.isNull()):
        return None
    place = sketch.getGlobalPlacement() * sketch.Placement.inverse()
    start = place.multVec(sketch.Shape.BoundBox.Center)
    if obj.TypeId == "Part::Extrusion":
        direction = place.Rotation.multVec(App.Vector(obj.Dir)).normalize()
    else:
        direction = sketch.getGlobalPlacement().Rotation.multVec(App.Vector(0, 0, 1))
        if obj.TypeId == "PartDesign::Pocket":
            direction = direction * -1
    if getattr(obj, "Reversed", False):
        direction = direction * -1
    if name in ("Length2", "LengthRev"):
        direction = direction * -1
    length = getattr(obj, name).Value
    middle = (getattr(obj, "Midplane", False) or getattr(obj, "Symmetric", False)
              or getattr(obj, "SideType", "") == "Symmetric")
    if middle:
        start = start - direction * (length / 2)
    end = start + direction * length
    return _Figure(f"{number(length)} mm", (start + end) * 0.5, [[start, end]],
                   [(end, direction), (start, direction * -1)])


# --- How to draw it ---

def _add_face(coin, root, face):
    deflection = max(face.BoundBox.DiagonalLength / 100, 1e-6)
    points, triangles = face.tessellate(deflection)
    if not triangles:
        return
    node = coin.SoSeparator()
    hints = coin.SoShapeHints()  # Light both sides
    hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
    hints.shapeType = coin.SoShapeHints.UNKNOWN_SHAPE_TYPE
    # Opaque: a translucent part would be drawn over a translucent highlight
    material = coin.SoMaterial()
    material.diffuseColor = FACE_COLOR
    material.emissiveColor = tuple(0.35 * c for c in FACE_COLOR)
    offset = coin.SoPolygonOffset()  # In front of the face it covers
    offset.factor, offset.units = -1.0, -1.0
    coordinates = coin.SoCoordinate3()
    coordinates.point.setValues(0, len(points), [tuple(p) for p in points])
    faces = coin.SoIndexedFaceSet()
    indices = [i for triangle in triangles for i in (*triangle, -1)]
    faces.coordIndex.setValues(0, len(indices), indices)
    for child in (hints, material, offset, coordinates, faces):
        node.addChild(child)
    root.addChild(node)


def _add_figure(coin, root, figure, size):
    light = coin.SoLightModel()
    light.model = coin.SoLightModel.BASE_COLOR
    color = coin.SoBaseColor()
    color.rgb = LINE_COLOR
    root.addChild(light)
    root.addChild(color)
    for lines, width in ((figure.helpers, 1), (figure.lines, 3)):
        for points in lines:
            _add_line(coin, root, points, width)

    for tip, direction in figure.arrows:
        longest = max((figure.lines[0][0] - figure.lines[0][-1]).Length, 1e-6)
        height = min(size * 0.03, longest * 0.25)
        node = coin.SoSeparator()
        move = coin.SoTranslation()
        move.translation = tuple(tip - direction * (height / 2))
        turn = coin.SoRotation()
        turn.rotation = coin.SbRotation(coin.SbVec3f(0, 1, 0),
                                        coin.SbVec3f(*direction))
        cone = coin.SoCone()
        cone.height, cone.bottomRadius = height, height * 0.3
        for child in (move, turn, cone):
            node.addChild(child)
        root.addChild(node)

    node = coin.SoSeparator()
    move = coin.SoTranslation()
    move.translation = tuple(figure.anchor)
    font = coin.SoFont()
    font.name, font.size = "Arial:Bold", 22
    text = coin.SoText2()
    text.string = f"  {figure.text}"
    for child in (move, font, text):
        node.addChild(child)
    root.addChild(node)


def _add_line(coin, root, points, width):
    node = coin.SoSeparator()
    style = coin.SoDrawStyle()
    style.lineWidth = width
    coordinates = coin.SoCoordinate3()
    coordinates.point.setValues(0, len(points), [tuple(p) for p in points])
    line = coin.SoLineSet()
    line.numVertices = len(points)
    for child in (style, coordinates, line):
        node.addChild(child)
    root.addChild(node)
