# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Parameter Detector
==================
Escanea un documento FreeCAD y detecta todos los parametros
dimensionales modificables: constraints de sketches, longitudes
de extrusion, aliases de spreadsheets y propiedades de VarSets.

Uso dentro de FreeCAD:
    from parameter_detector import detect_parameters
    params = detect_parameters(App.ActiveDocument)

Los parametros controlados por una expresion no se devuelven: FreeCAD
recalcula su valor en cada recompute, asi que variarlos no tiene efecto.
Lo que se varia es la celda o la propiedad del VarSet que los controla.
"""

import math
import re

import FreeCAD as App

# Tipos de constraint que representan dimensiones modificables
DIMENSIONAL_TYPES = {
    "Distance", "DistanceX", "DistanceY",
    "Radius", "Diameter", "Angle",
}



def _is(prop, *values):
    """Condicion: la propiedad enumerada 'prop' tiene uno de los valores."""
    return lambda obj: str(getattr(obj, prop, values[0])) in values


def _second_length_active(obj):
    """Length2 solo cuenta en extrusiones a dos lados."""
    if str(getattr(obj, "Type", "")) == "TwoLengths":
        return True
    return (str(getattr(obj, "SideType", "")) == "Two sides"
            and str(getattr(obj, "Type2", "")) == "Length")


def _second_direction_active(obj):
    return getattr(obj, "Occurrences2", 1) > 1


def _partial_turn(obj):
    """Una vuelta completa es una decision de diseno, no una cota."""
    return obj.Angle.Value < 360


def _always(obj):
    return True


_LINEAR = [
    ("Length", "mm", _is("Type", "Length", "TwoLengths")),
    ("Length2", "mm", _second_length_active),
]
_ANGULAR = [
    ("Angle", "deg", _is("Type", "Angle", "TwoAngles")),
    ("Angle2", "deg", _is("Type", "TwoAngles")),
]

# Propiedades modificables por tipo de feature: (propiedad, unidad, condicion).
# La condicion descarta las que FreeCAD ignora en la configuracion actual
# (ej: Length de un Pocket ThroughAll), que siempre darian PASS.
FEATURE_PROPS = {
    "Part::Extrusion": [("LengthFwd", "mm", _always),
                        ("LengthRev", "mm", _always)],
    "PartDesign::Pad": _LINEAR,
    "PartDesign::Pocket": _LINEAR,
    "PartDesign::Revolution": _ANGULAR,
    "PartDesign::Groove": _ANGULAR,
    "PartDesign::Fillet": [("Radius", "mm", _always)],
    "PartDesign::Chamfer": [("Size", "mm", _always),
                            ("Size2", "mm", _always),
                            ("Angle", "deg", _always)],
    "PartDesign::Hole": [
        ("Diameter", "mm", _is("ThreadType", "None")),
        ("Depth", "mm", _is("DepthType", "Dimension")),
        ("HoleCutDiameter", "mm", _always),
        ("HoleCutDepth", "mm", _always),
    ],
    "PartDesign::Draft": [("Angle", "deg", _always)],
    "PartDesign::Thickness": [("Value", "mm", _always)],
    "PartDesign::LinearPattern": [
        ("Length", "mm", _always),
        ("Offset", "mm", _always),
        ("Length2", "mm", _second_direction_active),
        ("Offset2", "mm", _second_direction_active),
    ],
    "PartDesign::PolarPattern": [("Angle", "deg", _partial_turn),
                                 ("Offset", "deg", _always)],
}

# Primitivas de Part y sus equivalentes de PartDesign
for _name, _props in {
    "Box": ("Length", "Width", "Height"),
    "Cylinder": ("Radius", "Height"),
    "Cone": ("Radius1", "Radius2", "Height"),
    "Sphere": ("Radius",),
    "Ellipsoid": ("Radius1", "Radius2", "Radius3"),
    "Torus": ("Radius1", "Radius2"),
    "Prism": ("Circumradius", "Height"),
}.items():
    for _prefix in ("Part::", "PartDesign::Additive", "PartDesign::Subtractive"):
        FEATURE_PROPS[_prefix + _name] = [(p, "mm", _always) for p in _props]


# Contenedores de variables creadas por el usuario, y su unidad por tipo.
VARIABLE_SETS = ("App::VarSet", "App::PropertyBag")
VARIABLE_UNITS = {
    "App::PropertyLength": "mm", "App::PropertyDistance": "mm",
    "App::PropertyAngle": "deg",
    "App::PropertyFloat": "", "App::PropertyFloatConstraint": "",
}


class Parameter:
    """Representa un parametro dimensional modificable del modelo."""

    def __init__(self, param_id, source_name, param_type, label,
                 value, unit="mm", constraint_index=None, cell=None):
        self.id = param_id              # Identificador unico (ej: "Sketch.3")
        self.source_name = source_name  # Nombre del objeto FreeCAD
        self.param_type = param_type    # "sketch_constraint", "feature_property", "spreadsheet_alias" o "variable"
        self.label = label              # Descripcion legible
        self.value = value              # Valor actual (float)
        self.unit = unit                # Unidad ("mm", "deg" o "" sin unidad)
        self.constraint_index = constraint_index  # Indice si es constraint
        self.cell = cell                # Celda (ej: "B2") si es spreadsheet

    def __repr__(self):
        name_part = f" '{self.label}'" if self.label else ""
        return (f"Parameter({self.id}{name_part} = {self.value:.2f} {self.unit})")


CONSTRAINT_NAMES = {
    "Distance": "Distance", "DistanceX": "Horizontal distance",
    "DistanceY": "Vertical distance", "Radius": "Radius",
    "Diameter": "Diameter", "Angle": "Angle",
}
PROPERTY_NAMES = {
    "LengthFwd": "Length", "LengthRev": "Length, reverse side",
    "Length2": "Length, second side", "Angle2": "Angle, second side",
    "Size2": "Second size", "Offset": "Spacing", "Offset2": "Second spacing",
    "HoleCutDiameter": "Hole cut diameter", "HoleCutDepth": "Hole cut depth",
}


def readable_name(param, doc):
    """Nombre del parametro para el usuario, sin el objeto al que pertenece."""
    if param.param_type == "sketch_constraint":
        obj = doc.getObject(param.source_name)
        constraint = obj.Constraints[param.constraint_index]
        # Sketcher numera las restricciones sin nombre desde 1
        return constraint.Name or (f"{CONSTRAINT_NAMES[constraint.Type]} "
                                   f"({param.constraint_index + 1})")
    name = param.id.split(".")[-1]
    if param.param_type == "feature_property":
        return PROPERTY_NAMES.get(name, name)
    return name


def _bound_paths(obj):
    """Propiedades de obj controladas por una expresion."""
    return {path.lstrip(".") for path, _ in getattr(obj, "ExpressionEngine", [])}


def _detect_sketch_constraints(doc):
    """Detecta constraints dimensionales en todos los sketches."""
    params = []
    for obj in doc.Objects:
        if obj.TypeId != "Sketcher::SketchObject":
            continue

        bound = _bound_paths(obj)
        for i, c in enumerate(obj.Constraints):
            if c.Type not in DIMENSIONAL_TYPES:
                continue
            if not c.Driving:
                continue  # Solo constraints "driving" (no de referencia)
            if (f"Constraints[{i}]" in bound
                    or (c.Name and f"Constraints.{c.Name}" in bound)):
                continue

            # Construir identificador unico
            param_id = f"{obj.Name}.{i}"
            # Usar el nombre del constraint si tiene, sino tipo + indice
            if c.Name:
                label = f"{obj.Label}.{c.Name}"
            else:
                label = f"{obj.Label}.{c.Type}[{i}]"

            # FreeCAD devuelve los angulos de los constraints en radianes
            is_angle = c.Type == "Angle"
            unit = "deg" if is_angle else "mm"
            value = math.degrees(c.Value) if is_angle else c.Value

            params.append(Parameter(
                param_id=param_id,
                source_name=obj.Name,
                param_type="sketch_constraint",
                label=label,
                value=value,
                unit=unit,
                constraint_index=i,
            ))

    return params


def _detect_feature_properties(doc):
    """Detecta propiedades dimensionales en features (extrusiones, etc)."""
    params = []
    for obj in doc.Objects:
        if getattr(obj, "Suppressed", False):
            continue

        bound = _bound_paths(obj)
        for prop_name, unit, is_active in FEATURE_PROPS.get(obj.TypeId, []):
            if not hasattr(obj, prop_name) or prop_name in bound:
                continue
            if "ReadOnly" in obj.getEditorMode(prop_name) or not is_active(obj):
                continue

            raw = getattr(obj, prop_name)
            # En FreeCAD, algunas propiedades son Quantity, otras float
            value = raw.Value if hasattr(raw, 'Value') else float(raw)

            if value == 0.0:
                continue  # Ignorar propiedades en cero (no activas)

            param_id = f"{obj.Name}.{prop_name}"
            label = f"{obj.Label}.{prop_name}"

            params.append(Parameter(
                param_id=param_id,
                source_name=obj.Name,
                param_type="feature_property",
                label=label,
                value=value,
                unit=unit,
            ))

    return params


def _expression_text(doc):
    """Todas las expresiones del documento, incluidas las formulas de celdas."""
    texts = []
    for obj in doc.Objects:
        texts.extend(expr for _, expr in getattr(obj, "ExpressionEngine", []))
        if obj.TypeId == "Spreadsheet::Sheet":
            for cell in obj.getUsedCells():
                content = obj.getContents(cell)
                if content.startswith("="):
                    texts.append(content)
    return "\n".join(texts)


def _detect_spreadsheet_aliases(doc):
    """
    Detecta celdas con alias que contienen un valor constante y que alguna
    expresion utiliza. Las formulas se descartan: dependen de otras celdas.
    """
    params = []
    sheets = [o for o in doc.Objects if o.TypeId == "Spreadsheet::Sheet"]
    if not sheets:
        return params

    used_names = set(re.findall(r"\w+", _expression_text(doc)))
    units = {"Length": "mm", "Angle": "deg", "1": ""}

    for obj in sheets:
        for cell in obj.getUsedCells():
            alias = obj.getAlias(cell)
            if not alias or not ({alias, cell} & used_names):
                continue
            try:
                quantity = App.Units.Quantity(obj.getContents(cell).lstrip("="))
            except Exception:
                continue  # Texto o formula
            unit = units.get(quantity.Unit.Type)
            if unit is None:
                continue

            params.append(Parameter(
                param_id=f"{obj.Name}.{alias}",
                source_name=obj.Name,
                param_type="spreadsheet_alias",
                label=f"{obj.Label}.{alias}",
                value=quantity.Value,
                unit=unit,
                cell=cell,
            ))

    return params


def _is_variable_set(obj):
    # El PropertyBag de CAM es un objeto Python con su propio TypeId
    return (obj.TypeId in VARIABLE_SETS
            or type(getattr(obj, "Proxy", None)).__name__ == "PropertyBag")


def _detect_variables(doc):
    """Variables de VarSets y PropertyBags que alguna expresion utiliza."""
    params = []
    sets = [obj for obj in doc.Objects if _is_variable_set(obj)]
    if not sets:
        return params

    used_names = set(re.findall(r"\w+", _expression_text(doc)))
    for obj in sets:
        bound = _bound_paths(obj)
        for prop in obj.PropertiesList:
            unit = VARIABLE_UNITS.get(obj.getTypeIdOfProperty(prop))
            if (unit is None or prop in bound or prop not in used_names
                    or "ReadOnly" in obj.getEditorMode(prop)):
                continue
            raw = getattr(obj, prop)
            params.append(Parameter(
                param_id=f"{obj.Name}.{prop}",
                source_name=obj.Name,
                param_type="variable",
                label=f"{obj.Label}.{prop}",
                value=float(getattr(raw, "Value", raw)),
                unit=unit,
            ))
    return params


def detect_parameters(doc=None):
    """
    Detecta todos los parametros dimensionales modificables del modelo.

    Args:
        doc: Documento FreeCAD. Si None, usa el documento activo.

    Returns:
        Lista de objetos Parameter.
    """
    if doc is None:
        doc = App.ActiveDocument
    if doc is None:
        raise RuntimeError("No hay documento activo en FreeCAD")

    params = []
    params.extend(_detect_sketch_constraints(doc))
    params.extend(_detect_feature_properties(doc))
    params.extend(_detect_spreadsheet_aliases(doc))
    params.extend(_detect_variables(doc))

    return params


def print_parameters(params):
    """Imprime los parametros detectados en formato tabla."""
    if not params:
        print("No se detectaron parametros.")
        return

    print(f"\n{'ID':25s} | {'Label':35s} | {'Tipo':20s} | {'Valor':>10s} | Ud.")
    print("-" * 100)
    for p in params:
        print(f"{p.id:25s} | {p.label:35s} | {p.param_type:20s} | "
              f"{p.value:10.2f} | {p.unit}")
    print(f"\nTotal: {len(params)} parametros")


# Ejecucion directa en FreeCAD
if __name__ == "__main__":
    params = detect_parameters()
    print_parameters(params)
