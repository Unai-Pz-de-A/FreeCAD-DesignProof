# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Recompute Tester
================
Modulo critico: aplica variaciones parametricas al modelo,
regenera, detecta fallos, y restaura el estado original.

Usa run_on_copy(), que trabaja sobre una copia temporal y no toca el
documento del usuario. RobustnessTester modifica el documento que recibe
(y lo restaura al terminar): usalo directamente solo sobre una copia.

Uso:
    from recompute_tester import run_on_copy
    results = run_on_copy(doc, variations, params_map)
"""

import FreeCAD as App
import math
import os
import shutil
import tempfile
import time
from collections import namedtuple
from contextlib import contextmanager

from .diagnosis import SIZE_PROPERTIES, constraint_name, find_cause

# Una pieza que conserva menos de esta fraccion de su volumen (o area)
# nominal se considera degenerada.
DEGENERATE_RATIO = 1e-6

# Regeneraciones seguidas sin progreso antes de dejar de esperar.
SETTLE_PATIENCE = 3  # Ver RobustnessTester._settle_names

# Intentos para encontrar el mayor tamano que cabe (error de 1/32)
FIT_STEPS = 5

# Con param_id = value, feature.prop (ahora size) funciona hasta largest
Fit = namedtuple("Fit", "feature param_id value prop size largest")

# Busqueda de la restriccion que impide adaptarse a un croquis: casos con los
# que se compara y restricciones a partir de las cuales no se busca.
BLOCKER_CASES = 4
BLOCKER_LIMIT = 80

# Sin esa restriccion, el croquis se resuelve y el modelo regenera en `solved`
# de los `tried` casos que fallaban. spare: el croquis sigue completo sin ella.
Blocker = namedtuple("Blocker", "feature constraint is_dimension spare solved tried")

# No son piezas: ejes y planos de referencia, y grupos (que repiten en su
# Shape las piezas que contienen).
REFERENCE_TYPES = ("App::DatumElement", "Part::Datum",
                   "App::DocumentObjectGroup", "App::Part")

DIMENSIONS = ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle")

# Planos, mecanizado y calculo: usan la pieza, pero no son el modelo.
AUXILIARY_PREFIXES = ("TechDraw::", "Path::", "Fem::")


class Results(list):
    """Lista de VariationResult, con los errores previos al analisis."""

    pre_invalid = ()  # Features que ya fallaban en el modelo original
    blockers = ()     # [Blocker] de los croquis sin solucion
    fits = ()         # [Fit] de los redondeos y chaflanes que no caben


class VariationResult:
    """Resultado de una variacion individual."""

    def __init__(self, index, values):
        self.index = index
        self.varied_param = values.pop("_varied_param", None)  # OAT: que parametro se vario
        self.is_nominal = values.pop("_nominal", False)  # Modelo sin variar
        self.level = values.pop("_level", None)  # Curva de robustez: +/-%
        self.values = values            # {param_id: valor}
        self.success = False            # Regenero sin errores ni degenerar
        self.shape_valid = False        # Pasa la comprobacion BRep
        self.volume = 0.0
        self.failed_features = []       # [(name, error_detail)]
        self.recompute_time = 0.0       # Segundos
        self.error_message = ""
        self.volume_change_pct = 0.0    # Cambio de volumen vs nominal
        self.same_topology = None       # Solo en PASS: mismas caras, aristas...
        self.lost_features = []         # Solo en PASS: dejan de cambiar la pieza
        self.cause = None               # Solo en FAIL: diagnosis.Cause
        self.invalid_shapes = []        # Primeras features con geometria erronea
        self.split = []                 # [(pieza, solidos antes, solidos ahora)]

    @property
    def label(self):
        """Que se vario, para mostrarlo al usuario."""
        if self.varied_param:
            return self.varied_param
        if self.is_nominal:
            return "(nominal)"
        return f"+/-{self.level}%" if self.level else "(combination)"

    @property
    def status(self):
        if self.success and self.shape_valid and not self.split:
            return "PASS"
        elif self.success:
            return "WARNING"  # Regenero, pero shape invalida o partida
        else:
            return "FAIL"

    def __repr__(self):
        return f"VariationResult(#{self.index} {self.status})"


class RobustnessTester:
    """
    Motor principal de test de robustez.

    Aplica variaciones parametricas, regenera el modelo,
    y registra exitos/fallos.
    """

    def __init__(self, doc=None):
        if doc is None:
            doc = App.ActiveDocument
        if doc is None:
            raise RuntimeError("No hay documento activo")
        self.doc = doc
        self.on_prepare = None     # Funcion(pasada) llamada al preparar el modelo
        self.on_diagnose = None    # Funcion(feature) al buscar soluciones
        self._cancelled = False
        self._pre_invalid = set()  # Features ya invalidos antes de empezar
        self._results = {}         # {nombre: (medida, valor nominal)}
        self._nominal_volume = 0.0
        self._topology = None      # Topologia nominal
        self._auxiliary = auxiliary_objects(doc)
        self._wrong_before = set()  # Con geometria erronea en el original
        self._effective = set()    # Features que cambian la pieza nominal

    def _record_pre_existing_errors(self):
        """
        Registra features que ya estan en estado Invalid ANTES
        de aplicar cualquier variacion. Estos se excluyen del
        analisis de robustez.
        """
        self._pre_invalid = set()
        for obj in self.doc.Objects:
            if 'Invalid' in obj.State and obj.Name not in self._auxiliary:
                self._pre_invalid.add(obj.Name)
        if self._pre_invalid:
            print(f"  AVISO: {len(self._pre_invalid)} feature(s) ya invalido(s) "
                  f"antes del test: {', '.join(self._pre_invalid)}")
            print(f"  Estos se excluiran del analisis de fallos.")

    def _read_topology(self):
        """
        Numero de solidos, caras, aristas y vertices de cada pieza. Si cambia
        respecto al nominal, ha podido desaparecer o romperse algun elemento
        (un taladro, un redondeo...) aunque el modelo regenere sin errores.
        """
        return {name: count_topology(_shape(self.doc.getObject(name)))
                for name in self._results}

    def _effective_features(self):
        """Features de PartDesign que anaden o quitan material."""
        return {
            obj.Name for obj in self.doc.Objects
            if _shape(obj) is not None
            and _shape(getattr(obj, "BaseFeature", None)) is not None
            and not (_same(obj.Shape.Volume, obj.BaseFeature.Shape.Volume)
                     and _same(obj.Shape.Area, obj.BaseFeature.Shape.Area))
        }

    def _first_invalid_shapes(self):
        """Features con geometria erronea que no parten de otra que la tenga."""
        wrong = {obj.Name: obj for obj in self.doc.Objects
                 if _shape(obj) is not None and not obj.Shape.isValid()
                 and obj.Name not in self._auxiliary
                 and obj.Name not in self._wrong_before}
        return [name for name, obj in wrong.items()
                if not any(other.Name in wrong for other in obj.OutListRecursive)]

    def _settle_names(self):
        """
        Regenera el modelo sin cambios hasta que los nombres internos de
        caras y aristas se estabilizan.

        En un modelo recien editado o abierto, FreeCAD 1.1 los cambia en las
        primeras regeneraciones, mas cuanto mas largo es el arbol. Un redondeo podria perder su arista por
        ese motivo, y el fallo se atribuiria a la cota variada.

        En algunos modelos hay nombres que cambian siempre: se deja de
        esperar cuando el numero de objetos afectados ya no baja.
        """
        def names():
            return {obj.Name: _shape(obj).ElementReverseMap
                    for obj in objects if _shape(obj) is not None}

        objects = [obj for obj in self.doc.Objects
                   if hasattr(obj, "Shape") and obj.Name not in self._auxiliary]
        previous = names()
        fewest = len(previous) + 1
        step = stalled = 0
        while stalled < SETTLE_PATIENCE:
            step += 1
            if self.on_prepare:
                self.on_prepare(step)
            if self._cancelled:
                break
            for obj in objects:
                obj.touch()
            self.doc.recompute()
            current = names()
            changed = sum(current[n] != previous.get(n) for n in current)
            if not changed:
                break
            stalled = 0 if changed < fewest else stalled + 1
            fewest = min(fewest, changed)
            previous = current

    def _read_value(self, param):
        """Valor actual del parametro en el modelo, en param.unit."""
        obj = self.doc.getObject(param.source_name)
        if param.param_type == "sketch_constraint":
            value = obj.Constraints[param.constraint_index].Value
            return math.degrees(value) if param.unit == "deg" else value
        if param.param_type == "spreadsheet_alias":
            raw = obj.get(param.cell)
        else:
            raw = getattr(obj, param.id.split(".")[-1])
        return float(getattr(raw, "Value", raw))

    def _is_set(self, param, value):
        """True si el modelo ya tiene ese valor y no hace falta escribirlo."""
        if param.param_type == "spreadsheet_alias":
            # get() devuelve el valor del ultimo recompute, que puede ser el
            # de la variacion anterior: mirar el contenido de la celda.
            content = self.doc.getObject(param.source_name).getContents(param.cell)
            return _same(App.Units.Quantity(content.lstrip("=")).Value, value)
        return _same(self._read_value(param), value)

    def _write_value(self, param, value):
        """Escribe el valor en el modelo. Lanza una excepcion si se rechaza."""
        obj = self.doc.getObject(param.source_name)
        if obj is None:
            raise ValueError("object not found")
        if param.param_type == "sketch_constraint":
            obj.setDatum(param.constraint_index,
                         App.Units.Quantity(value, param.unit))
        elif param.param_type == "spreadsheet_alias":
            obj.set(param.cell, f"={value:.10f} {param.unit}".rstrip())
        else:
            setattr(obj, param.id.split(".")[-1],
                    App.Units.Quantity(value, param.unit) if param.unit else value)

    def _apply_values(self, values, params_map):
        """
        Aplica los valores que difieren del modelo actual.

        Returns:
            errores {param_id: mensaje}
        """
        errors = {}
        pending = {}
        for param_id, value in values.items():
            param = params_map[param_id]
            if not self._is_set(param, value):
                pending[param_id] = value

        # Al cambiar varias cotas, un estado intermedio puede no tener
        # solucion aunque el final si: reintentar mientras haya progreso.
        while pending:
            errors = {}
            for param_id, value in pending.items():
                param = params_map[param_id]
                try:
                    self._write_value(param, value)
                except Exception as e:
                    # FreeCAD da este mensaje cuando el solver no converge
                    errors[param_id] = (
                        "the sketch has no solution for this value"
                        if "Invalid constraint index" in str(e)
                        else f"{type(e).__name__}: {e}")
            if len(errors) == len(pending):
                break
            pending = {pid: pending[pid] for pid in errors}

        return errors

    def _check_recompute(self):
        """
        Regenera el modelo y verifica el resultado.
        Solo reporta features que se vuelven Invalid DESPUES de la
        variacion (excluye los que ya estaban rotos antes).

        Returns:
            (fallos [(nombre, detalle)], shape_valid, volumen, segundos)
        """
        t0 = time.time()
        self.doc.recompute()
        recompute_time = time.time() - t0

        failures = []
        for obj in self.doc.Objects:
            if ('Invalid' not in obj.State or obj.Name in self._pre_invalid
                    or obj.Name in self._auxiliary):
                continue
            failures.append((obj.Name, f"State={obj.State}"))

        shape_valid = True
        volume = 0.0
        for name, (measure, nominal) in self._results.items():
            shape = _shape(self.doc.getObject(name))
            if shape is None:
                failures.append((name, "Empty shape"))
                shape_valid = False
                continue
            if getattr(shape, measure) <= nominal * DEGENERATE_RATIO:
                failures.append((name, f"Degenerate shape ({measure} ~ 0)"))
            shape_valid = shape_valid and shape.isValid()
            if measure == "Volume":
                volume += shape.Volume

        return failures, shape_valid, volume, recompute_time

    def _test_variation(self, result, params_map):
        """Aplica una variacion y rellena su VariationResult."""
        errors = self._apply_values(result.values, params_map)
        (failures, result.shape_valid,
         result.volume, result.recompute_time) = self._check_recompute()

        # Un valor que no ha llegado al modelo no se ha probado: no es PASS.
        for param_id, value in result.values.items():
            if param_id in errors:
                continue
            actual = self._read_value(params_map[param_id])
            if not _same(actual, value):
                errors[param_id] = f"value not applied (model has {actual:g})"

        for param_id in errors:
            failures.append((params_map[param_id].source_name,
                             f"{param_id} rejected"))

        result.failed_features = failures
        result.error_message = "; ".join(
            f"{pid}: {msg}" for pid, msg in errors.items())
        result.success = not failures
        if failures:
            result.cause = find_cause(
                self.doc, failures, errors, params_map, result.values,
                self._first_invalid_shapes(), self._pre_invalid)
        if result.success:
            if not result.shape_valid:
                result.invalid_shapes = self._first_invalid_shapes()
            topology = self._read_topology()
            result.split = [(name, self._topology[name][0], counts[0])
                            for name, counts in topology.items()
                            if counts[0] != self._topology[name][0]]
        if result.status == "PASS":
            result.same_topology = topology == self._topology
            if not result.same_topology:
                result.lost_features = sorted(
                    self._effective - self._effective_features())
        if failures:
            # La feature que falla conserva el Shape de una variacion anterior
            result.volume = 0.0
        elif self._nominal_volume > 0:
            result.volume_change_pct = (
                (result.volume - self._nominal_volume)
                / self._nominal_volume * 100
            )

    def _find_fits(self, results, params_map):
        """
        Busca el mayor tamano que admite cada redondeo o chaflan que no cabe,
        con el valor mas alejado del original que lo hace fallar por cada
        lado. Solo cuando se varia una cota cada vez.

        Si tampoco cabe uno menor, la causa pasa de "size" a "edges".
        """
        nominal = {r.varied_param: None for r in results if r.varied_param}
        for param_id in nominal:
            nominal[param_id] = self._read_value(params_map[param_id])
        groups = {}
        for r in results:
            if r.varied_param and r.cause and r.cause.kind == "size":
                original = nominal[r.varied_param]
                value = r.values[r.varied_param]
                groups.setdefault(
                    (r.cause.feature, r.varied_param, value > original),
                    []).append(r)

        fits = []
        for (name, param_id, _), group in groups.items():
            if not self._go_on(name):
                break
            obj = self.doc.getObject(name)
            prop = SIZE_PROPERTIES.get(obj.TypeId)
            if prop is None or any(
                    path.lstrip(".") == prop for path, _ in obj.ExpressionEngine):
                continue
            r = max(group, key=lambda r: abs(
                r.values[param_id] - nominal[param_id]))
            own = params_map[param_id].id == f"{name}.{prop}"
            size = float(getattr(obj, prop).Value)
            low, high = 0.0, r.values[param_id] if own else size
            for _ in range(FIT_STEPS):
                middle = (low + high) / 2
                values = {pid: value for pid, value in r.values.items()
                          if pid != f"{name}.{prop}"}
                if self._works(values, params_map,
                               lambda: setattr(obj, prop, middle)):
                    low = middle
                else:
                    high = middle
            if low:
                fits.append(Fit(name, param_id, r.values[param_id], prop, size, low))
            else:
                for r in group:
                    r.cause = r.cause._replace(kind="edges")
        return fits

    def _find_blockers(self, results, params_map):
        """
        Busca, en cada croquis que se queda sin solucion, una restriccion que
        baste con quitar para que el modelo regenere en mas casos. A igualdad,
        prefiere las que dejan el croquis completo, y luego las cotas.
        """
        groups = {}
        for r in results:
            if r.varied_param and r.cause and r.cause.kind == "unsolvable":
                groups.setdefault(r.cause.feature, []).append(r)

        blockers = []
        for name, group in groups.items():
            sketch = self.doc.getObject(name)
            if sketch.ConstraintCount > BLOCKER_LIMIT:
                continue
            # Casos repartidos entre todos los que fallan
            cases = group[::max(1, len(group) // BLOCKER_CASES)][:BLOCKER_CASES]
            own = {params_map[r.varied_param].constraint_index for r in group
                   if params_map[r.varied_param].source_name == name}

            # Primero solo el croquis, que es rapido
            candidates = [i for i, c in enumerate(sketch.Constraints)
                          if c.Driving and c.IsActive and i not in own]
            for r in cases:
                candidates = [i for i in candidates if self._go_on(name) and
                              self._solves(sketch, i, r.values, params_map)]
            spare = {i: self._solves(sketch, i, {}, params_map, complete=True)
                     for i in candidates}
            candidates.sort(key=lambda i: (
                not spare[i], sketch.Constraints[i].Type not in DIMENSIONS))

            # Despues, el modelo completo
            def passing(index, tests, to_beat=0):
                """Cuantos pasan. Para en cuanto no puede superar to_beat."""
                count = 0
                for done, r in enumerate(tests):
                    if count + len(tests) - done <= to_beat or not self._go_on(name):
                        break
                    count += self._works(
                        r.values, params_map,
                        lambda: sketch.setActive(index, False))
                return count

            best, most = None, 0
            for i in candidates:
                count = passing(i, cases, most)
                if count > most:
                    best, most = i, count
                if most == len(cases):
                    break
            solved = passing(best, group) if best is not None else 0
            if solved and not self._cancelled:
                blockers.append(Blocker(
                    name, constraint_name(sketch, best + 1),
                    sketch.Constraints[best].Type in DIMENSIONS,
                    spare[best], solved, len(group)))
        return blockers

    def _go_on(self, name):
        """Avisa de que la busqueda sigue. False si se ha cancelado."""
        if self.on_diagnose:
            self.on_diagnose(name)
        return not self._cancelled

    def _solves(self, sketch, index, values, params_map, complete=False):
        """
        True si el croquis tiene solucion sin una restriccion y, con complete,
        si ademas no le queda nada suelto. Solo calcula lo necesario.
        """
        needed = [obj for obj in self.doc.Objects if obj in sketch.OutListRecursive]
        needed.append(sketch)
        self.doc.openTransaction("DesignProof")
        try:
            sketch.setActive(index, False)
            errors = self._apply_values(values, params_map)
            self.doc.recompute(needed)
            return (not errors and "Invalid" not in sketch.State
                    and (not complete or sketch.solve() == 0
                         and sketch.FullyConstrained))
        except Exception:
            return False
        finally:
            self.doc.abortTransaction()
            self.doc.recompute(needed)

    def _works(self, values, params_map, change):
        """True si la variacion regenera despues de hacer un cambio."""
        self.doc.openTransaction("DesignProof")
        try:
            change()
            errors = self._apply_values(values, params_map)
            failures, valid = self._check_recompute()[:2]
            return not errors and not failures and valid
        except Exception:
            return False
        finally:
            self.doc.abortTransaction()
            self.doc.recompute()

    def cancel(self):
        """Permite cancelar el test desde otro hilo (ej: GUI)."""
        self._cancelled = True

    def prepare(self):
        """Estabiliza el modelo y toma como referencia su estado actual."""
        # Recompute inicial para revelar errores latentes (ej: Origin
        # no cargado en headless que hace que Sketches attached fallen)
        self.doc.recompute()
        self._settle_names()

        # Registrar features ya invalidos antes de empezar
        self._record_pre_existing_errors()

        self._results = find_result_objects(self.doc, self._pre_invalid)
        self._topology = self._read_topology()
        self._effective = self._effective_features()
        self._wrong_before = {
            obj.Name for obj in self.doc.Objects
            if _shape(obj) is not None and not obj.Shape.isValid()}
        if not self._results:
            raise ValueError("The model has no solid or surface to check.")
        self._nominal_volume = sum(
            nominal for measure, nominal in self._results.values()
            if measure == "Volume"
        )

    def run(self, variations, params_map, callback=None):
        """
        Ejecuta el test de robustez completo.

        Args:
            variations: Lista de dicts {param_id: valor} generadas
                       por variation_engine.
            params_map: Dict {param_id: Parameter} de parameter_detector.
            callback: Funcion(index, total, result) llamada tras cada
                     variacion. Util para barras de progreso.

        Returns:
            Results (lista de VariationResult).
        """
        self._cancelled = False
        results = Results()
        total = len(variations)

        self.prepare()
        results.pre_invalid = sorted(self._pre_invalid)

        # Cada variacion es una transaccion que se deshace al terminar. Asi
        # todas parten del modelo original, incluidas la forma de los sketches
        # y las referencias a aristas que FreeCAD pierde en un fallo.
        undo_mode = self.doc.UndoMode
        self.doc.UndoMode = 1
        try:
            for i, variation in enumerate(variations):
                if self._cancelled:
                    break

                result = VariationResult(index=i, values=dict(variation))
                self.doc.openTransaction("DesignProof")
                try:
                    self._test_variation(result, params_map)
                except Exception as e:
                    result.success = False
                    result.error_message = f"Fatal: {type(e).__name__}: {e}"

                results.append(result)
                if callback:
                    callback(i, total, result)

                self.doc.abortTransaction()
                if result.status != "PASS":
                    self.doc.recompute()  # Limpia los estados de error
            self.doc.recompute()  # Las hojas de calculo lo necesitan
            results.fits = self._find_fits(results, params_map)
            results.blockers = self._find_blockers(results, params_map)
        finally:
            self.doc.abortTransaction()
            self.doc.UndoMode = undo_mode
            self.doc.recompute()

        return results


def _shape(obj):
    """Shape del objeto, o None si no tiene o esta vacio."""
    shape = getattr(obj, "Shape", None)
    if shape is None or not hasattr(shape, "isNull") or shape.isNull():
        return None
    return shape


def auxiliary_objects(doc):
    """
    Nombres de los objetos que usan el modelo sin formar parte de el: planos,
    analisis FEM y trabajos CAM con su bloque, sus copias y sus herramientas.
    """
    names = set()
    for obj in doc.Objects:
        module = type(getattr(obj, "Proxy", None)).__module__
        if obj.TypeId.startswith(AUXILIARY_PREFIXES) or (
                module.startswith("Path.") and hasattr(obj, "Shape")):
            names.add(obj.Name)
        model = getattr(obj, "Model", None)
        if obj.TypeId.startswith("Path::") and hasattr(model, "Group"):
            names.update([model.Name] + [clone.Name for clone in model.Group])
    return names


def find_result_objects(doc, exclude=()):
    """
    Localiza las piezas finales del modelo: objetos con solidos que
    ningun otro solido consume. Un sketch o un plano suelto no cuenta.
    Si no hay solidos, usa las superficies y mide su area.

    Returns:
        dict {nombre: (medida, valor)}, con medida "Volume" o "Area".
    """
    exclude = auxiliary_objects(doc) | set(exclude)
    for elements, measure in (("Solids", "Volume"), ("Faces", "Area")):
        names = {
            obj.Name for obj in doc.Objects
            if _shape(obj) is not None and getattr(_shape(obj), elements)
            and obj.Name not in exclude
            and not any(obj.isDerivedFrom(t) for t in REFERENCE_TYPES)
        }
        finals = [
            name for name in names
            if not any(user.Name in names and user.Document == doc
                       for user in doc.getObject(name).InList)
        ]
        if finals:
            return {name: (measure, getattr(_shape(doc.getObject(name)), measure))
                    for name in finals}
    return {}


def count_topology(shape):
    """(solidos, caras, aristas, vertices) de un Shape."""
    return (len(shape.Solids), len(shape.Faces),
            len(shape.Edges), len(shape.Vertexes))


def _same(a, b):
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def _has_external_links(doc):
    return any(dep.Document != doc for obj in doc.Objects for dep in obj.OutList)


@contextmanager
def working_copy(doc, hidden=True):
    """
    Abre una copia temporal del documento, con sus cambios sin guardar, y la
    cierra y borra al salir. El documento original no se modifica.
    """
    # Los enlaces a otros archivos son relativos: la copia debe ir al lado.
    parent = None
    if doc.FileName and _has_external_links(doc):
        parent = os.path.dirname(doc.FileName)
    folder = None if parent else tempfile.mkdtemp(prefix="DesignProof_")
    fd, path = tempfile.mkstemp(
        prefix="DesignProof_", suffix=".FCStd", dir=parent or folder)
    os.close(fd)

    previous = App.ActiveDocument.Name if App.ActiveDocument else None
    copy = None
    try:
        doc.saveCopy(path)
        copy = App.openDocument(path, hidden=hidden, temporary=True)
        App.setActiveDocument(copy.Name)
        yield copy
    finally:
        if copy is not None:
            App.closeDocument(copy.Name)
        if previous in App.listDocuments():
            App.setActiveDocument(previous)
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
        elif os.path.exists(path):
            os.remove(path)


def run_on_copy(doc, variations, params_map, callback=None, hidden=True,
                on_start=None):
    """
    Ejecuta el test sobre una copia temporal, sin tocar el original.

    Args:
        doc: Documento a analizar.
        variations: Lista de variaciones.
        params_map: Dict {param_id: Parameter}.
        callback: Funcion de progreso, ver RobustnessTester.run.
        hidden: Si False, la copia se muestra en la interfaz.
        on_start: Funcion(tester) llamada antes de empezar; permite
                  guardar el tester para cancelarlo.

    Returns:
        Results (lista de VariationResult).
    """
    with working_copy(doc, hidden) as copy:
        tester = RobustnessTester(copy)
        if on_start:
            on_start(tester)
        return tester.run(variations, params_map, callback=callback)
