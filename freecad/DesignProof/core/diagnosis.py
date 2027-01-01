# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Diagnosis
=========
Por que falla cada variacion y que se puede hacer.

La causa sale de la primera operacion que falla (las demas fallan por
arrastre) y del mensaje que da FreeCAD. Cuando un redondeo o un chaflan no
cabe, RobustnessTester busca ademas el mayor tamano que si funciona.

Uso:
    from diagnosis import find_problems
    for problem in find_problems(results):
        print(problem.feature, problem.title, problem.advice)
"""

import math
from collections import namedtuple

# Propiedad que da el tamano de las operaciones sobre aristas y caras
SIZE_PROPERTIES = {
    "PartDesign::Fillet": "Radius",
    "PartDesign::Chamfer": "Size",
    "PartDesign::Thickness": "Value",
}
DRESS_UP = tuple(SIZE_PROPERTIES) + (
    "PartDesign::Draft", "Part::Fillet", "Part::Chamfer", "Part::Thickness")

# kind: una clave de TEXTS. detail: mensaje de FreeCAD, si aporta algo.
Cause = namedtuple("Cause", "kind feature detail")

# {kind: (que pasa, que hacer)}. {detail} es el detalle de la causa.
TEXTS = {
    "size": (
        "It does not fit",
        "It is probably too large for the faces next to it. Make it smaller, "
        "or make its size depend on the dimension with an expression."),
    "edges": (
        "Its edges change too much",
        "With the furthest value, a smaller size does not work either: the "
        "size is not the problem. Select its edges again with the part at that "
        "size, or draw the rounding or chamfer in the sketch."),
    "no_target": (
        "It does not reach its end face",
        "The feature ends at a face that is no longer in its way. Give it a "
        "length, or make it go through everything."),
    "lost_edge": (
        "It loses its edge",
        "The edge or face that it uses disappears or is replaced when the part "
        "changes. Select its edges again with the part at that size, move the "
        "feature to the end of the tree or draw the rounding in the sketch."),
    "support": (
        "It loses its support",
        "The sketch is attached to a face that disappears or is no longer "
        "flat. Attach it to a plane of the origin or to a datum plane, with an "
        "offset if it needs one."),
    "crossing": (
        "Lines of its sketch cross",
        "One dimension changes and the others of the sketch do not follow. "
        "Link them with expressions, or measure from the same reference, so "
        "that the lines keep their order."),
    "open": (
        "Its sketch is not closed",
        "Check that the ends of the lines are joined with coincident "
        "constraints and not just touching."),
    "unsolvable": (
        "The sketch has no solution",
        "Its other dimensions do not allow this value. Remove or make "
        "reference the one that should adapt, or link both with an "
        "expression."),
    "redundant": (
        "The sketch has redundant constraints",
        "Until you delete them, FreeCAD ignores any change in the dimensions "
        "of this sketch: {detail}."),
    "malformed": (
        "The sketch has broken constraints",
        "They refer to geometry that is no longer valid. Delete them, or "
        "delete them and add them again: {detail}."),
    "external": (
        "It loses its external geometry",
        "The sketch uses an edge of another feature that disappears or is "
        "replaced: {detail} no longer has it. Use an edge of a sketch or a "
        "datum instead, or give the sketch its own dimensions."),
    "not_allowed": (
        "FreeCAD does not accept the value",
        "The dimension cannot be zero or negative here. If the design needs "
        "it, measure it from another reference."),
    "not_applied": (
        "The value does not reach the model",
        "An expression or another object fixes it. Test the dimension that "
        "drives it instead."),
    "empty": (
        "Nothing is left of the part",
        "Limit the dimension: with this value the part disappears."),
    "invalid": (
        "Its geometry has errors",
        "FreeCAD does not say so, but the solid is not valid. It may make later "
        "features, the export or the machining fail. Look for faces, or lines of its sketch, "
        "that touch or cross at that value."),
    "split": (
        "The part has a different number of solids",
        "A cut goes through the part, or separate bodies join. Limit the "
        "dimension, or make the cut depend on the size of the part."),
    "no_effect": (
        "It no longer has any effect",
        "It misses the part, or the part no longer reaches it. Position it "
        "from the faces or dimensions that move."),
    "other": (
        "It cannot be calculated",
        "FreeCAD says: {detail}"),
}


def find_cause(doc, failures, errors, params_map, values, wrong=(),
               broken=()):
    """
    Causa de una variacion fallida, con el modelo aun en ese estado.

    Args:
        failures: [(nombre, detalle)] de las features que fallan.
        errors: {param_id: mensaje} de los valores que no se han aplicado.
        values: {param_id: valor} de la variacion.
        wrong: Features cuya geometria es erronea, aunque no den error.
        broken: Features que ya fallaban en el modelo original.
    """
    # Un croquis con restricciones de mas o rotas no admite ningun cambio
    for param_id in errors:
        fault = _sketch_fault(
            doc.getObject(params_map[param_id].source_name), broken)
        if fault:
            return fault
    invalid = [obj for obj in map(doc.getObject, dict(failures))
               if obj is not None and "Invalid" in obj.State]
    names = {obj.Name for obj in invalid}
    for obj in invalid:
        if not any(other.Name in names for other in obj.OutListRecursive):
            for name in wrong:
                if doc.getObject(name) in obj.OutListRecursive:
                    return Cause("invalid", name, "")
            return _sketch_fault(obj, broken) or _classify(obj, obj.getStatusString())
    for param_id, message in errors.items():
        return Cause(_rejected(message, values[param_id]),
                     params_map[param_id].source_name, message)
    for name, _ in failures:
        return Cause("empty", name, "")
    return None


def _sketch_fault(obj, broken):
    """Restricciones que sobran o que estan rotas, segun FreeCAD."""
    for kind, prop in (("malformed", "MalformedConstraints"),
                       ("redundant", "RedundantConstraints")):
        numbers = getattr(obj, prop, None)
        if numbers:
            if kind == "malformed" and obj.Name not in broken:
                kind = "external"  # Solo se rompen con esta variacion
            return Cause(kind, obj.Name, ", ".join(
                constraint_name(obj, number) for number in numbers))
    return None


def constraint_name(sketch, number):
    """Nombre en la lista de restricciones de FreeCAD, que empieza en 1."""
    constraint = sketch.Constraints[number - 1]
    name = constraint.Name or f"Constraint{number}"
    return f"{name} ({constraint.Type})"


def _rejected(message, value):
    if "not applied" in message:
        return "not_applied"
    if "no solution" in message or "datum" in message.lower():
        # FreeCAD habla de cotas nulas o negativas aunque el valor no lo sea
        return "unsolvable" if value > 0 else "not_allowed"
    return "other"


def _classify(obj, message):
    text = message.lower()
    if obj.isDerivedFrom("Sketcher::SketchObject"):
        if "attach" in text or "planar face" in text:
            kind = "support"
        else:
            kind = "unsolvable" if "solv" in text else "other"
    elif "intersecting" in text or "broken face" in text:
        kind = "crossing"
    elif "not closed" in text or "open wire" in text:
        kind = "open"
    elif "no faces found" in text or "extract face" in text:
        kind = "no_target"
    elif obj.TypeId in DRESS_UP:
        lost = "edge link" in text or "missing" in text or "no edges" in text
        kind = "lost_edge" if lost else "size"
    else:
        kind = "other"
    return Cause(kind, obj.Name, message.strip())


class Problem:
    """Un fallo que se repite: la misma operacion por el mismo motivo."""

    def __init__(self, kind, feature):
        self.kind = kind
        self.feature = feature
        self.results = []
        self.detail = ""
        self.fits = []  # [Fit], solo en "size"
        self.blocker = None  # Blocker, solo en "unsolvable"

    @property
    def title(self):
        return TEXTS[self.kind][0]

    @property
    def advice(self):
        if self.blocker:
            return ""  # findings() ya dice que hacer
        return TEXTS[self.kind][1].format(detail=self.detail)

    def findings(self, name=str):
        """
        Soluciones probadas en el modelo: que tamano admite la operacion o que
        restriccion del croquis sobra.

        Args:
            name: Funcion(param_id) que da el nombre de la cota.
        """
        texts = []
        if self.blocker:
            b = self.blocker
            texts.append(f"{b.solved} of these {b.tried} tests pass if you "
                         f"{'make reference or ' if b.is_dimension else ''}"
                         f"delete {b.constraint}."
                         + (" The sketch stays fully constrained without it."
                            if b.spare else " The sketch is then free to "
                            "adapt: check that it does so as you want."))
        others = []
        for fit in self.fits:
            if fit.param_id == f"{fit.feature}.{fit.prop}":
                texts.append(f"It works up to {_floor(fit.largest):g}.")
            else:
                others.append(fit)
        if others:
            fit = min(others, key=lambda f: f.largest)
            case = f"with {name(fit.param_id)} = {fit.value:.5g}"
            limit = f"{_floor(fit.largest):g} (now {fit.size:.5g})"
            texts.append(
                f"{case[0].upper()}{case[1:]}, it works up to {limit}."
                if len(others) == 1 else
                f"The lowest limit found is {limit}, {case}.")
        return texts

    def dimensions(self):
        """{param_id: (menor, mayor)} de los valores que lo provocan."""
        values = {}
        for r in self.results:
            if r.varied_param:
                values.setdefault(r.varied_param, []).append(
                    r.values[r.varied_param])
        return {pid: (float(f"{min(v):.6g}"), float(f"{max(v):.6g}")) for pid, v in values.items()}


def _floor(value):
    """Redondea hacia abajo a dos cifras, para no prometer de mas."""
    step = 10 ** (math.floor(math.log10(value)) - 1)
    return float(f"{math.floor(value / step + 1e-9) * step:.2g}")


def find_problems(results):
    """Problems, del que afecta a mas variaciones al que menos."""
    problems = {}

    def add(kind, feature, result, detail=""):
        problem = problems.setdefault((kind, feature), Problem(kind, feature))
        problem.results.append(result)
        problem.detail = problem.detail or detail

    for r in results:
        if r.cause:
            add(r.cause.kind, r.cause.feature, r, r.cause.detail)
        for name, _, _ in r.split:
            add("split", name, r)
        for name in r.invalid_shapes:
            add("invalid", name, r)
        for name in r.lost_features:
            add("no_effect", name, r)
    for blocker in getattr(results, "blockers", ()):
        if ("unsolvable", blocker.feature) in problems:
            problems["unsolvable", blocker.feature].blocker = blocker
    for fit in getattr(results, "fits", ()):
        if ("size", fit.feature) in problems:
            problems["size", fit.feature].fits.append(fit)
    # Los que impiden regenerar van antes que los avisos
    return sorted(problems.values(), key=lambda p: (
        p.results[0].status == "PASS", -len(p.results), p.feature))
