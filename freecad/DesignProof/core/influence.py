# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Influence
=========
Mide cuanta pieza arrastra cada cota: la cambia un poco en una copia del
modelo, regenera y mira que caras y que features se han movido.

El arbol de dependencias no basta para esto: todas las cotas de un sketch
tienen las mismas dependencias, aunque una mueva media pieza y otra nada.

La medida es de DesignProof, no procede de los papers. Es local: vale para
cambios pequenos alrededor de los valores actuales.
"""

import math

import FreeCAD as App

from .dependency_analyzer import build_graph
from .recompute_tester import RobustnessTester, VariationResult, working_copy
from .variation_engine import default_range

# Cambios que se prueban, en %. El segundo solo si el primero falla.
PERCENTS = (1, 0.1)

# Contienen o repiten a los demas: no son pasos del diseno.
CONTAINER_TYPES = ("PartDesign::Body", "App::Part", "App::DocumentObjectGroup")


class Influence:
    """Efecto de una cota."""

    def __init__(self, param):
        self.param = param
        self.share = 0.0       # Fraccion de la superficie de la pieza que se mueve
        self.faces = []        # Las caras que se mueven, en globales
        self.features = set()  # Features cuya geometria cambia
        self.breaks = False    # Cualquier cambio pequeno rompe el modelo
        self.shifts = False    # Desplaza la pieza entera sin deformarla


class InfluenceMap:
    """Resultado de measure_influence."""

    def __init__(self):
        self.influences = {}   # {param_id: Influence}
        self.own_faces = {}    # {feature: caras que crea, en globales}
        self.pre_invalid = []  # Features que ya fallaban en el original

    def ranking(self):
        """Influencias, primero las que rompen y despues de mayor a menor."""
        return sorted(self.influences.values(), key=lambda i: (
            not i.breaks, -i.share, -len(i.features), i.param.label))

    def weight(self, param_id):
        """
        Importancia de 0 a 1, relativa a la cota que mas mueve. Si ninguna
        mueve la pieza final (pasa cuando el original tiene errores), cuenta
        las features que cambian.
        """
        def measure(influence):
            return (influence.share if self.moves_part
                    else len(influence.features) - 1)

        highest = max(map(measure, self.influences.values()), default=0)
        return measure(self.influences[param_id]) / highest if highest else 0.0

    @property
    def moves_part(self):
        """False si ninguna cota mueve la pieza final."""
        return any(i.share for i in self.influences.values())

    def depends_on(self, param_id):
        """Cotas de otras features que mueven la feature de esta."""
        source = self.influences[param_id].param.source_name
        return {pid for pid, other in self.influences.items()
                if source in other.features and other.param.source_name != source}


def _signature(face):
    """
    (tipo, medidas, eje) de la superficie de una cara, sin sus limites.
    Asi una cara que solo se recorta o se alarga no cuenta como movida.
    """
    surface = face.Surface
    kind = type(surface).__name__
    if kind == "Plane":
        axis = surface.Axis
        nearest = axis * surface.Position.dot(axis)
        return kind, tuple(nearest), axis
    if kind == "Cylinder":
        axis = surface.Axis
        nearest = surface.Center - axis * surface.Center.dot(axis)
        return kind, (*nearest, surface.Radius), axis
    if kind == "Cone":
        return kind, (*surface.Apex, surface.SemiAngle), surface.Axis
    if kind == "Sphere":
        return kind, (*surface.Center, surface.Radius), None
    if kind == "Toroid":
        return (kind, (*surface.Center, surface.MajorRadius, surface.MinorRadius),
                surface.Axis)
    return kind, (*face.CenterOfMass, math.sqrt(abs(face.Area))), None


class _Surfaces:
    """Superficies de un Shape, para buscar en ellas con tolerancia."""

    def __init__(self, shape, tolerance):
        self.tolerance = tolerance
        self.signatures = [_signature(face) for face in shape.Faces]
        self._cells = {}
        for signature in self.signatures:
            self._cells.setdefault(self._cell(signature), []).append(signature)

    def _cell(self, signature):
        kind, measures, _ = signature
        return kind, len(measures), math.floor(
            sum(measures) / (10 * self.tolerance))

    def __contains__(self, signature):
        kind, size, cell = self._cell(signature)
        return any(self._equal(signature, other)
                   for near in (cell - 1, cell, cell + 1)
                   for other in self._cells.get((kind, size, near), ()))

    def _equal(self, a, b):
        return (all(abs(x - y) < self.tolerance for x, y in zip(a[1], b[1]))
                and (a[2] is None or abs(a[2].dot(b[2])) > 1 - 1e-9))


def _shape(obj):
    shape = getattr(obj, "Shape", None)
    if shape is None or not hasattr(shape, "isNull") or shape.isNull():
        return None
    return shape


def _global_faces(obj, faces):
    """Copia de las caras en coordenadas globales."""
    container = App.Placement()
    if hasattr(obj, "getGlobalPlacement"):  # Algunos objetos Python no lo tienen
        container = obj.getGlobalPlacement() * obj.Placement.inverse()
    moved = []
    for face in faces:
        face = face.copy()
        face.Placement = container * face.Placement
        moved.append(face)
    return moved


def _sketch_points(sketch):
    """Posicion y tamano de cada arista de un sketch."""
    return [(*edge.CenterOfMass, edge.Length) for edge in sketch.Shape.Edges]


class _Reference:
    """Geometria del modelo sin variar."""

    def __init__(self, doc, parts):
        graph = build_graph(doc)
        shapes = {}
        for name in graph.nodes:
            obj = doc.getObject(name)
            if _shape(obj) is not None and not any(
                    obj.isDerivedFrom(kind) for kind in CONTAINER_TYPES):
                shapes[name] = obj.Shape
        diagonal = max((doc.getObject(name).Shape.BoundBox.DiagonalLength
                        for name in parts), default=1.0)
        self.tolerance = 1e-6 * diagonal
        self.parts = {name: self.surfaces(doc.getObject(name).Shape)
                      for name in parts}
        self.sketches = {}  # {nombre: aristas}
        self.own = {}       # {nombre: superficies que crea la feature}
        self.own_faces = {}
        surfaces = {name: self.surfaces(shape) for name, shape in shapes.items()
                    if shape.Faces}
        for name, shape in shapes.items():
            obj = doc.getObject(name)
            if obj.TypeId == "Sketcher::SketchObject":
                self.sketches[name] = _sketch_points(obj)
            elif shape.Faces:
                before = [surfaces[dep] for dep in graph.dependencies_of(name)
                          if dep in surfaces]
                new = [(sig, face) for sig, face in zip(
                           surfaces[name].signatures, shape.Faces)
                       if not any(sig in other for other in before)]
                self.own[name] = [sig for sig, _ in new]
                self.own_faces[name] = _global_faces(obj, [f for _, f in new])

    def surfaces(self, shape):
        return _Surfaces(shape, self.tolerance)

    def changed_features(self, doc):
        """Features cuya geometria propia ya no esta donde estaba."""
        names = set()
        for name, points in self.sketches.items():
            shape = _shape(doc.getObject(name))
            now = _sketch_points(doc.getObject(name)) if shape else []
            if len(now) != len(points) or any(
                    abs(x - y) > self.tolerance
                    for a, b in zip(points, now) for x, y in zip(a, b)):
                names.add(name)
        for name, own in self.own.items():
            shape = _shape(doc.getObject(name))
            if own and shape is not None:
                now = self.surfaces(shape)
                if any(signature not in now for signature in own):
                    names.add(name)
        return names

    def moved_faces(self, name, shape):
        """Indices de las caras de una pieza final que se han movido."""
        now = self.surfaces(shape)
        return [i for i, signature in enumerate(self.parts[name].signatures)
                if signature not in now]

    def is_shifted(self, name, nominal, shape):
        """True si la pieza es la misma, desplazada."""
        if not math.isclose(nominal.Area, shape.Area, rel_tol=1e-7):
            return False
        back = shape.copy()
        back.translate(_center(nominal) - _center(shape))
        return not self.moved_faces(name, back)


def _center(shape):
    """Centro de las caras, ponderado por su area."""
    total = App.Vector()
    for face in shape.Faces:
        total += face.CenterOfMass * face.Area
    return total * (1 / shape.Area)


def _measure(tester, reference, nominal, param):
    """Cambia una cota lo minimo que el modelo admita y mira que se mueve."""
    doc = tester.doc
    influence = Influence(param)
    influence.features.add(param.source_name)
    values = [value for percent in PERCENTS
              for value in reversed(default_range(param.value, param.unit, percent))]
    for value in values:
        result = VariationResult(0, {param.id: value})
        doc.openTransaction("DesignProof")
        try:
            tester._test_variation(result, {param.id: param})
            if result.success:
                shapes = {name: doc.getObject(name).Shape for name in nominal}
                influence.shifts = all(
                    reference.is_shifted(name, shape, shapes[name])
                    for name, shape in nominal.items())
                moved = {name: reference.moved_faces(name, shape)
                         for name, shape in shapes.items()}
                influence.features |= reference.changed_features(doc)
        finally:
            doc.abortTransaction()
            if result.status != "PASS":
                doc.recompute()
        if result.success:
            if not any(moved.values()):
                influence.shifts = False
            elif influence.shifts:
                moved = {}
            # Por superficie y no por numero: un redondeo pequeno crea muchas
            # caras, y pareceria mas importante que el largo de la pieza.
            area = 0.0
            for name, indices in moved.items():
                faces = [nominal[name].Faces[i] for i in indices]
                area += sum(face.Area for face in faces)
                influence.faces += _global_faces(doc.getObject(name), faces)
            influence.share = area / sum(s.Area for s in nominal.values())
            return influence
    influence.breaks = True
    return influence


def measure_influence(doc, params, callback=None, on_start=None):
    """
    Mide la influencia de cada cota sobre una copia temporal del modelo.

    Args:
        doc: Documento a analizar. No se modifica.
        params: Lista de Parameter.
        callback: Funcion(index, total) llamada tras cada cota. Si devuelve
                  False, la medicion se detiene.
        on_start: Funcion(tester) llamada antes de empezar.

    Returns:
        InfluenceMap, solo con las cotas medidas.
    """
    result = InfluenceMap()
    with working_copy(doc) as copy:
        tester = RobustnessTester(copy)
        if on_start:
            on_start(tester)
        tester.prepare()
        if tester._cancelled:
            return result
        nominal = {name: copy.getObject(name).Shape.copy()
                   for name in tester._results}
        reference = _Reference(copy, nominal)
        result.own_faces = reference.own_faces
        result.pre_invalid = sorted(tester._pre_invalid)

        undo_mode, copy.UndoMode = copy.UndoMode, 1
        try:
            for i, param in enumerate(params):
                result.influences[param.id] = _measure(
                    tester, reference, nominal, param)
                if callback and callback(i, len(params)) is False:
                    break
        finally:
            copy.UndoMode = undo_mode
    return result
