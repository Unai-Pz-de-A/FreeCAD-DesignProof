# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Tests del nucleo de DesignProof. Se ejecutan dentro de FreeCAD:

    freecadcmd tests/run_tests.py
"""

import json
import math
import os
import runpy
import sys
import tempfile
import unittest
from unittest import mock
from xml.etree import ElementTree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import freecad  # noqa: E402

# Probar este repositorio, no la version instalada en Mod, que FreeCAD ya ha
# importado al arrancar
freecad.__path__.insert(0, os.path.join(ROOT, "freecad"))
for name in [m for m in sys.modules if m.startswith("freecad.DesignProof")]:
    del sys.modules[name]

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402
from FreeCAD import Vector as V  # noqa: E402

from freecad.DesignProof import __version__  # noqa: E402
from freecad.DesignProof.core import dependency_analyzer as da  # noqa: E402
from freecad.DesignProof.core.diagnosis import (  # noqa: E402
    _classify, _rejected, _sketch_fault, find_cause, find_problems)
from freecad.DesignProof.core.influence import measure_influence  # noqa: E402
from freecad.DesignProof.core.parameter_detector import (  # noqa: E402
    detect_parameters, readable_name)
from freecad.DesignProof.core.recompute_tester import (  # noqa: E402
    RobustnessTester, VariationResult, find_result_objects, run_on_copy,
)
from freecad.DesignProof.core import report_generator as rg  # noqa: E402
from freecad.DesignProof.core.variation_engine import (  # noqa: E402
    LEVELS, MAX_VARIATIONS, ParameterRange, default_range, estimate_space_size,
    _two_level_design, generate_variations,
)

C = Sketcher.Constraint


def polygon(sketch, points):
    n = len(points)
    for i in range(n):
        sketch.addGeometry(
            Part.LineSegment(V(*points[i], 0), V(*points[(i + 1) % n], 0)), False)
    for i in range(n):
        sketch.addConstraint(C('Coincident', i, 2, (i + 1) % n, 1))
    sketch.addConstraint(C('Coincident', 0, 1, -1, 1))
    sketch.addConstraint(C('Horizontal', 0))


def rectangle(sketch, w=20, h=10):
    """Devuelve los indices de las cotas de ancho y alto."""
    polygon(sketch, [(0, 0), (w, 0), (w, h), (0, h)])
    sketch.addConstraint([C('Vertical', 1), C('Horizontal', 2), C('Vertical', 3)])
    return (sketch.addConstraint(C('DistanceX', 0, 1, 0, 2, w)),
            sketch.addConstraint(C('DistanceY', 1, 1, 1, 2, h)))


class ModelTest(unittest.TestCase):

    def setUp(self):
        self.doc = App.newDocument("Test")
        self.body = self.doc.addObject("PartDesign::Body", "Body")
        self.sketch = self.body.newObject("Sketcher::SketchObject", "Sketch")

    def tearDown(self):
        for name in list(App.listDocuments()):
            App.closeDocument(name)

    def feature(self, kind, **props):
        obj = self.body.newObject(f"PartDesign::{kind}", kind)
        for key, value in props.items():
            setattr(obj, key, value)
        return obj

    def box(self):
        self.width, self.height = rectangle(self.sketch)
        pad = self.feature("Pad", Profile=self.sketch, Length=5)
        self.doc.recompute()
        return pad

    def params(self):
        return {p.id: p for p in detect_parameters(self.doc)}

    def run_values(self, param_id, *values):
        params = self.params()
        nominal = {pid: p.value for pid, p in params.items()}
        variations = [dict(nominal, **{param_id: v}, _varied_param=param_id)
                      for v in values]
        return run_on_copy(self.doc, variations, params)

    # --- Parametros ---

    def test_sketch_angles_are_degrees_and_model_is_untouched(self):
        polygon(self.sketch, [(0, 0), (20, 0), (10, 20 * math.sin(math.pi / 3))])
        self.sketch.addConstraint(C('DistanceX', 0, 1, 0, 2, 20))
        angle = self.sketch.addConstraint(C('Angle', 0, 1, 2, 2, math.radians(60)))
        self.sketch.addConstraint(C('Angle', 1, 1, 0, 2, math.radians(60)))
        self.feature("Pad", Profile=self.sketch, Length=5)
        self.doc.recompute()
        before = self.body.Shape.Volume

        param_id = f"Sketch.{angle}"
        self.assertAlmostEqual(self.params()[param_id].value, 60)
        nominal, wide = self.run_values(param_id, 60, 75)
        self.assertAlmostEqual(nominal.volume, before, 3)
        self.assertGreater(wide.volume, before)
        self.assertEqual(wide.status, "PASS")
        self.assertAlmostEqual(self.body.Shape.Volume, before)
        self.assertAlmostEqual(
            math.degrees(self.sketch.Constraints[angle].Value), 60)

    def test_direct_tester_restores_document(self):
        self.box()
        params = self.params()
        pid = f"Sketch.{self.width}"
        RobustnessTester(self.doc).run([{pid: 0}, {pid: 35}], params)
        self.assertAlmostEqual(self.body.Shape.Volume, 1000)
        self.assertAlmostEqual(self.params()[pid].value, 20)

    def test_spreadsheet_drives_model(self):
        self.box()
        sheet = self.doc.addObject("Spreadsheet::Sheet", "Sheet")
        for cell, content, alias in (("A1", "20", "ancho"), ("A2", "=10 mm", "alto"),
                                     ("A3", "=ancho * 2", "doble"),
                                     ("A4", "7", "sin_uso"), ("A5", "texto", "nota")):
            sheet.set(cell, content)
            sheet.setAlias(cell, alias)
        self.doc.recompute()
        self.sketch.setExpression(f"Constraints[{self.width}]", "Sheet.ancho")
        self.sketch.setExpression(f"Constraints[{self.height}]", "Sheet.alto")
        self.doc.recompute()

        self.assertEqual(set(self.params()),
                         {"Sheet.ancho", "Sheet.alto", "Pad.Length"})
        for pid, value in (("Sheet.ancho", 26), ("Sheet.alto", 13)):
            bad, good, nominal = self.run_values(
                pid, 0, value, self.params()[pid].value)
            self.assertEqual(bad.status, "FAIL")
            self.assertEqual(good.status, "PASS", good.error_message)
            self.assertAlmostEqual(good.volume, 1300)
            self.assertAlmostEqual(nominal.volume, 1000)
        self.assertEqual(sheet.getContents("A2"), "=10 mm")

    def test_named_constraint_expression_is_skipped(self):
        self.box()
        self.sketch.renameConstraint(self.width, "ancho")
        self.sketch.setExpression("Constraints.ancho", "10 mm + 10 mm")
        self.doc.recompute()
        self.assertNotIn(f"Sketch.{self.width}", self.params())

    def test_revolution_angle_is_applied(self):
        rectangle(self.sketch)
        self.feature("Revolution", Profile=self.sketch, Angle=180,
                     ReferenceAxis=(self.sketch, ["V_Axis"]))
        self.doc.recompute()
        full = math.pi * 400 * 10
        result, = self.run_values("Revolution.Angle", 90)
        self.assertEqual(result.status, "PASS", result.error_message)
        self.assertAlmostEqual(result.volume, full / 4, 3)

    def test_readable_names(self):
        pad = self.box()
        pad.SideType = "Two sides"
        self.sketch.renameConstraint(self.height, "Alto")
        sheet = self.doc.addObject("Spreadsheet::Sheet", "Sheet")
        sheet.set("A1", "5")
        sheet.setAlias("A1", "grosor")
        self.doc.recompute()
        pad.setExpression("Length", "Sheet.grosor")
        self.doc.recompute()
        names = {pid: readable_name(p, self.doc) for pid, p in self.params().items()}
        self.assertEqual(names, {
            f"Sketch.{self.width}": f"Horizontal distance ({self.width + 1})",
            f"Sketch.{self.height}": "Alto",
            "Pad.Length2": "Length, second side",
            "Sheet.grosor": "grosor",
        })

    def test_only_active_properties(self):
        pad = self.box()
        self.assertNotIn("Pad.Length2", self.params())
        pad.SideType = "Two sides"
        self.doc.recompute()
        self.assertIn("Pad.Length2", self.params())
        cut = self.body.newObject("Sketcher::SketchObject", "Cut")
        rectangle(cut, 5, 5)
        self.feature("Pocket", Profile=cut, Type="ThroughAll", Length=5)
        self.assertNotIn("Pocket.Length", self.params())

    def test_dress_up_features(self):
        pad = self.box()
        fillet = self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=2)
        self.doc.recompute()
        good, bad = self.run_values("Fillet.Radius", 3, 50)
        self.assertEqual(good.status, "PASS", good.error_message)
        self.assertEqual(bad.status, "FAIL")
        self.assertIn("Fillet", [name for name, _ in bad.failed_features])
        self.body.removeObject(fillet)
        self.doc.removeObject("Fillet")
        self.feature("Chamfer", Base=(pad, ["Edge1"]), Size=1)
        self.doc.recompute()
        self.assertIn("Chamfer.Size", self.params())
        self.assertNotIn("Chamfer.Size2", self.params())

    def test_hole_diameter(self):
        self.box()
        points = self.body.newObject("Sketcher::SketchObject", "Points")
        points.AttachmentSupport = [(self.doc.getObject("Pad"), "Face6")]
        points.MapMode = "FlatFace"
        points.addGeometry(Part.Circle(V(10, 5, 0), V(0, 0, 1), 1), False)
        self.feature("Hole", Profile=points, Diameter=3, DepthType="ThroughAll")
        self.doc.recompute()
        self.assertIn("Hole.Diameter", self.params())
        self.assertNotIn("Hole.Depth", self.params())

    # --- Resultado de cada variacion ---

    def test_loose_objects_do_not_change_result(self):
        self.box()
        rectangle(self.doc.addObject("Sketcher::SketchObject", "Loose"))
        self.doc.addObject("Part::Plane", "Plane")
        self.doc.recompute()
        result, = self.run_values("Pad.Length", 6)
        self.assertEqual(result.status, "PASS")
        self.assertAlmostEqual(result.volume, 1200)

    def test_degenerate_does_not_pass_nor_contaminate(self):
        self.box()
        zero, good = self.run_values(f"Sketch.{self.width}", 0, 25)
        self.assertEqual(zero.status, "FAIL")
        self.assertEqual(good.status, "PASS", good.error_message)
        self.assertAlmostEqual(good.volume, 1250)

    def test_value_that_does_not_reach_model_fails(self):
        pad = self.box()
        params = self.params()
        pad.setExpression("Length", "5 mm")
        result, = run_on_copy(self.doc, [{"Pad.Length": 8.0}], params)
        self.assertEqual(result.status, "FAIL")
        self.assertIn("not applied", result.error_message)

    def test_invalid_shape_is_warning(self):
        self.box()
        tester = RobustnessTester(self.doc)
        tester._check_recompute = lambda: ([], False, 1000.0, 0.0)
        result, = tester.run([{"Pad.Length": 5.0}], self.params())
        self.assertEqual(result.status, "WARNING")

    def test_several_bodies_and_booleans(self):
        a = self.doc.addObject("Part::Box", "A")
        b = self.doc.addObject("Part::Box", "B")
        cut = self.doc.addObject("Part::Cut", "CutAB")
        cut.Base, cut.Tool = a, b
        b.Length = 5
        self.box()
        found = find_result_objects(self.doc)
        self.assertEqual(set(found), {"Body", "CutAB"})

    def test_model_without_shape(self):
        with self.assertRaises(ValueError):
            run_on_copy(self.doc, [{}], {})

    def test_surface_model(self):
        self.doc.addObject("Part::Plane", "Plane")
        self.body.newObject("PartDesign::Plane", "Datum")
        self.doc.recompute()
        found = find_result_objects(self.doc)
        self.assertEqual(set(found), {"Plane"})
        result, = run_on_copy(self.doc, [{}], {})
        self.assertEqual(result.status, "PASS")

    def test_copy_keeps_unsaved_changes_and_cleans_up(self):
        pad = self.box()
        with tempfile.TemporaryDirectory() as folder:
            self.doc.saveAs(os.path.join(folder, "model.FCStd"))
            pad.Length = 7
            self.doc.recompute()
            result, = self.run_values("Pad.Length", 7)
            self.assertAlmostEqual(result.volume, 1400)
            self.assertEqual(os.listdir(folder), ["model.FCStd"])
            self.assertEqual(App.ActiveDocument.Name, self.doc.Name)
            self.assertEqual(list(App.listDocuments()), [self.doc.Name])

    def test_cancel(self):
        self.box()
        testers = []
        results = run_on_copy(
            self.doc, [{"Pad.Length": v} for v in (4, 5, 6)], self.params(),
            callback=lambda *a: testers[0].cancel(), on_start=testers.append)
        self.assertEqual(len(results), 1)

    def test_topology_change_is_reported(self):
        self.box()
        cut = self.body.newObject("Sketcher::SketchObject", "Cut")
        cut.addGeometry(Part.Circle(V(15, 5, 0), V(0, 0, 1), 2), False)
        self.feature("Pocket", Profile=cut, Type="ThroughAll", Midplane=True)
        self.doc.recompute()
        # Con 16 mm de ancho el taladro se sale de la pieza y queda abierto
        same, broken = self.run_values(f"Sketch.{self.width}", 22, 16)
        self.assertEqual((same.status, broken.status), ("PASS", "PASS"))
        self.assertTrue(same.same_topology)
        self.assertFalse(broken.same_topology)

    def test_part_in_pieces_is_not_a_pass(self):
        self.box()  # 20 x 10 x 5
        cut = self.body.newObject("Sketcher::SketchObject", "Cut")
        cut.addGeometry(Part.Circle(V(10, 5, 0), V(0, 0, 1), 3), False)
        diameter = cut.addConstraint(C('Diameter', 0, 6))
        self.feature("Pocket", Profile=cut, Type="ThroughAll", Reversed=True)
        self.doc.recompute()
        self.assertLess(self.body.Shape.Volume, 990)
        hole, split = self.run_values(f"Cut.{diameter}", 8, 12)
        self.assertEqual((hole.status, hole.split), ("PASS", []))
        self.assertEqual(split.status, "WARNING")
        self.assertEqual(split.split, [("Body", 1, 2)])
        self.assertEqual(rg.summarize([hole, split])["split"], 1)

    def problems(self, results):
        return {(p.kind, p.feature): p for p in find_problems(results)}

    def test_fillet_that_does_not_fit(self):
        pad = self.box()  # 20 x 10 x 5
        self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=4)
        self.doc.recompute()
        params = self.params()
        nominal = {pid: p.value for pid, p in params.items()}
        ranges = [ParameterRange("Pad.Length", 2, 8, 3, "mm"),
                  ParameterRange(f"Sketch.{self.height}", 2, 18, 3, "mm"),
                  ParameterRange("Fillet.Radius", 2, 40, 3, "mm")]
        results = run_on_copy(self.doc, generate_variations(
            ranges, "oat", nominal_values=nominal), params)
        problem = self.problems(results)["size", "Fillet"]
        fits = {fit.param_id: fit for fit in problem.fits}
        self.assertIn("Fillet.Radius", fits)
        self.assertEqual(len(problem.findings()), len(fits))
        # El consejo funciona: con ese tamano, la variacion pasa
        for pid, fit in fits.items():
            self.assertGreater(fit.largest, 0)
            values = dict(nominal, **{pid: fit.value})
            values["Fillet.Radius"] = fit.largest
            self.assertEqual(
                run_on_copy(self.doc, [values], params)[0].status, "PASS")
        self.assertAlmostEqual(self.doc.Fillet.Radius.Value, 4)

    def test_first_cause_is_the_wrong_solid(self):
        """Si el redondeo falla sobre un solido erroneo, la causa es el solido."""
        pad = self.box()
        self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=50)
        self.doc.recompute()
        for wrong, expected in (([], ("size", "Fillet")),
                                (["Pad"], ("invalid", "Pad"))):
            cause = find_cause(self.doc, [("Fillet", "")], {}, {}, {}, wrong)
            self.assertEqual((cause.kind, cause.feature), expected)

    def test_redundant_constraints(self):
        self.box()
        extra = self.sketch.addConstraint(C('Parallel', 0, 2))
        self.doc.recompute()
        result, = self.run_values(f"Sketch.{self.width}", 25)
        self.assertEqual(result.status, "FAIL")
        problem = self.problems([result])["redundant", "Sketch"]
        number = self.sketch.RedundantConstraints[0]
        self.assertIn(f"Constraint{number} (", problem.advice)
        self.assertLessEqual(number, extra + 1)
        self.sketch.delConstraint(number - 1)
        self.doc.recompute()
        pid = next(pid for pid, p in self.params().items() if p.value == 20)
        self.assertEqual(self.run_values(pid, 25)[0].status, "PASS")

    def test_constraint_that_blocks_the_sketch(self):
        """Un triangulo tan alto como la caja y con la hipotenusa fija."""
        self.box()
        other = self.body.newObject("Sketcher::SketchObject", "Other")
        other.addExternal(self.sketch.Name, "Edge3")  # Lado de arriba, y = 10
        polygon(other, [(0, 0), (7, 0), (7, 10)])
        other.addConstraint([C('Vertical', 1), C('PointOnObject', 1, 2, -3)])
        fixed = other.addConstraint(C('Distance', 2, 12.5))
        self.feature("Pad", Profile=other, Length=8)
        self.doc.recompute()
        self.assertNotIn("Invalid", other.State)
        params = self.params()
        nominal = {pid: p.value for pid, p in params.items()}
        results = run_on_copy(self.doc, generate_variations(
            [ParameterRange(f"Sketch.{self.height}", 14, 18, 3, "mm")], "oat",
            nominal_values=nominal), params)
        failed = [r for r in results if r.status == "FAIL"]
        self.assertEqual({(r.cause.kind, r.cause.feature) for r in failed},
                         {("unsolvable", "Other")})
        blocker, = results.blockers
        self.assertEqual(blocker.constraint, f"Constraint{fixed + 1} (Distance)")
        self.assertEqual((blocker.solved, blocker.tried), (len(failed),) * 2)
        self.assertIn("make reference or delete", self.problems(results)[
            "unsolvable", "Other"].findings()[0])

    def test_sketch_loses_its_support(self):
        pad = self.box()
        sketch = self.body.newObject("Sketcher::SketchObject", "Top")
        sketch.AttachmentSupport = (pad, ["Face99"])
        self.doc.recompute()
        sketch.MapMode = "FlatFace"
        self.doc.recompute()
        self.assertIn("Invalid", sketch.State)
        cause = find_cause(self.doc, [("Top", "")], {}, {}, {})
        self.assertEqual((cause.kind, cause.feature), ("support", "Top"))

    def test_messages_of_freecad(self):
        for type_id, message, kind in (
                ("PartDesign::Revolution", "Could not create face from sketch.\n"
                 "Intersecting sketch entities in a sketch are not allowed.", "crossing"),
                ("PartDesign::Pad", "Failed to validate broken face", "crossing"),
                ("PartDesign::Pad", "SketchBased: No faces found in this direction",
                 "no_target"),
                ("PartDesign::Pocket", "SketchBased: Up to face: Failed to extract "
                 "face", "no_target"),
                ("PartDesign::Fillet", "Invalid edge link: ;#1:1.Edge1", "lost_edge"),
                ("PartDesign::Chamfer", "BRep_API: command not done", "size"),
                ("PartDesign::Loft", "Whatever", "other")):
            obj = mock.Mock(TypeId=type_id, Name="F")
            obj.isDerivedFrom.return_value = False
            self.assertEqual(_classify(obj, message).kind, kind)

    def test_broken_constraints(self):
        """De origen hay que borrarlas; si no, falta la arista que usan."""
        self.box()
        sketch = mock.Mock(Name="Sketch", MalformedConstraints=[2],
                           Constraints=self.sketch.Constraints)
        for broken, kind in (({"Sketch"}, "malformed"), ((), "external")):
            cause = _sketch_fault(sketch, broken)
            self.assertEqual(cause.kind, kind)
            self.assertEqual(cause.detail, "Constraint2 (Coincident)")

    def test_rejected_values(self):
        for value, message, kind in (
                (14, "ValueError: Zero is not a valid datum", "unsolvable"),
                (0, "ValueError: Zero is not a valid datum", "not_allowed"),
                (5, "value not applied (model has 3)", "not_applied")):
            self.assertEqual(_rejected(message, value), kind)

    def test_score_script(self):
        self.box()
        folder = tempfile.mkdtemp()
        model, out = os.path.join(folder, "m.FCStd"), os.path.join(folder, "r.json")
        self.doc.saveAs(model)
        with mock.patch.dict(os.environ, DESIGNPROOF_MODEL=model, DESIGNPROOF_OUT=out):
            with mock.patch.dict(sys.modules):  # El script los vuelve a cargar
                runpy.run_path(os.path.join(
                    ROOT, "scripts", "designproof_score.py"))
        with open(out, encoding="utf-8") as f:
            report = json.load(f)
        self.assertEqual(report["success_rate"], 100)
        self.assertEqual(report["tests"], 13)
        self.assertEqual(report["dimensions"], 3)

    def test_version_matches_the_package(self):
        root = ElementTree.parse(os.path.join(ROOT, "package.xml")).getroot()
        self.assertEqual(root.findtext("{*}version"), __version__)

    def test_edge_references_survive_and_recover(self):
        pad = self.box()
        self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=4)
        self.doc.recompute()
        # Recien creado, sin plugin, este cambio rompe el Fillet en FreeCAD 1.1
        first, = self.run_values("Pad.Length", 5.05)
        self.assertEqual(first.status, "PASS", first.failed_features)
        # La arista desaparece con ancho 0 y debe volver en la siguiente
        pid = f"Sketch.{self.width}"
        gone, back, wide = self.run_values(pid, 0, 20, 26)
        self.assertEqual([r.status for r in (gone, back, wide)],
                         ["FAIL", "PASS", "PASS"])
        self.assertAlmostEqual(back.volume, self.body.Shape.Volume, 4)
        self.assertAlmostEqual(wide.volume - back.volume, 6 * 10 * 5, 4)

    def test_external_geometry_recovers(self):
        pad = self.box()
        self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=4)
        self.doc.recompute()
        hole = self.body.newObject("Sketcher::SketchObject", "Hole")
        hole.addExternal("Fillet", "Edge1")
        hole.addGeometry(Part.Circle(V(15, 5, 0), V(0, 0, 1), 2), False)
        self.feature("Pocket", Profile=hole, Type="ThroughAll", Midplane=True)
        self.doc.recompute()
        pid = f"Sketch.{self.width}"
        results = self.run_values(pid, 26, 3, 0, 26)
        self.assertNotEqual(results[2].status, "PASS")
        self.assertEqual(results[0].status, "PASS", results[0].failed_features)
        self.assertEqual((results[3].status, round(results[3].volume, 3)),
                         (results[0].status, round(results[0].volume, 3)))

    def test_order_does_not_change_results(self):
        pad = self.box()
        self.feature("Fillet", Base=(pad, ["Edge1", "Edge5"]), Radius=4)
        self.doc.recompute()
        params = self.params()
        nominal = {pid: p.value for pid, p in params.items()}
        ranges = [ParameterRange(p.id, 1, 2, 5, p.unit) for p in params.values()]
        variations = generate_variations(ranges, "levels", nominal_values=nominal)
        forward = run_on_copy(self.doc, variations, params)
        backward = run_on_copy(self.doc, variations[::-1], params)[::-1]
        self.assertEqual([(r.status, round(r.volume, 3)) for r in forward],
                         [(r.status, round(r.volume, 3)) for r in backward])

    def test_repeated_spreadsheet_values_are_applied(self):
        self.box()
        sheet = self.doc.addObject("Spreadsheet::Sheet", "Sheet")
        sheet.set("A1", "=5 mm")
        sheet.setAlias("A1", "thickness")
        self.doc.recompute()
        self.doc.Pad.setExpression("Length", "Sheet.thickness")
        self.doc.recompute()
        results = self.run_values("Sheet.thickness", 6, 6, 7, 5)
        self.assertEqual([r.status for r in results], ["PASS"] * 4)
        self.assertEqual([round(r.volume) for r in results], [1200, 1200, 1400, 1000])

    def test_varset(self):
        self.box()
        variables = self.doc.addObject("App::VarSet", "VarSet")
        variables.addProperty("App::PropertyLength", "wall")
        variables.addProperty("App::PropertyLength", "unused")
        variables.addProperty("App::PropertyFloat", "ratio")
        variables.wall, variables.unused, variables.ratio = 5, 3, 1
        self.doc.Pad.setExpression("Length", "VarSet.wall * VarSet.ratio")
        self.doc.recompute()
        self.assertIn("VarSet.wall", self.params())
        self.assertNotIn("VarSet.unused", self.params())
        self.assertNotIn("Pad.Length", self.params())
        for pid, value in (("VarSet.wall", 10), ("VarSet.ratio", 2)):
            result, = self.run_values(pid, value)
            self.assertEqual((result.status, round(result.volume)), ("PASS", 2000))

    def test_primitives_and_tiny_values(self):
        box = self.doc.addObject("Part::Box", "Box")
        box.Length = 4
        self.doc.recompute()
        self.assertEqual({p for p in self.params() if p.startswith("Box")},
                         {"Box.Length", "Box.Width", "Box.Height"})
        result, = self.run_values("Box.Length", 8)
        self.assertEqual((result.status, round(result.volume)), ("PASS", 800))
        low, high = default_range(-3.6e-05)
        self.assertLess(low, -3.6e-05)
        self.assertGreater(high, -3.6e-05)

    def test_cancel_while_preparing(self):
        self.box()
        testers = []

        def on_start(tester):
            testers.append(tester)
            tester.on_prepare = lambda step: tester.cancel()

        params = self.params()
        nominal = {pid: p.value for pid, p in params.items()}
        self.assertEqual(run_on_copy(self.doc, [nominal], params,
                                     on_start=on_start), [])

    def test_lost_feature(self):
        self.box()
        hole = self.body.newObject("Sketcher::SketchObject", "Hole")
        hole.addGeometry(Part.Circle(V(15, 5, 0), V(0, 0, 1), 2), False)
        hole.addConstraint(C('Radius', 0, 2))
        x = hole.addConstraint(C('DistanceX', -1, 1, 0, 3, 15))
        hole.addConstraint(C('DistanceY', -1, 1, 0, 3, 5))
        self.feature("Pocket", Profile=hole, Type="ThroughAll", Midplane=True)
        self.doc.recompute()
        moved, lost = self.run_values(f"Hole.{x}", 10, 40)
        self.assertEqual((moved.status, moved.lost_features), ("PASS", []))
        self.assertEqual((lost.status, lost.lost_features), ("PASS", ["Pocket"]))
        self.assertEqual(rg.summarize([moved, lost])["lost_features"],
                         {"Pocket": 1})

    def test_groups_and_drawings_are_not_the_part(self):
        self.box()
        self.doc.addObject("App::DocumentObjectGroup", "Group").addObject(self.body)
        self.doc.addObject("TechDraw::DrawPage", "Page")
        self.doc.recompute()
        self.assertEqual(list(find_result_objects(self.doc)), ["Body"])
        self.assertNotIn("Page", da.build_graph(self.doc).nodes)

    def test_errors_in_the_original_are_reported(self):
        pad = self.box()
        self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=50)
        loose = self.doc.addObject("Part::Box", "Box")
        self.doc.recompute()
        results = self.run_values("Pad.Length", 6)
        self.assertEqual(results.pre_invalid, ["Fillet"])
        summary = rg.summarize(results)
        self.assertIn("already failed", rg.generate_summary_text(summary))
        self.assertIsNotNone(loose)

    # --- Influencia ---

    def influence(self):
        return measure_influence(self.doc, list(self.params().values()))

    def test_influence_measures_moved_surface(self):
        self.box()  # 20 x 10 x 5: area 700
        result = self.influence()
        # Cada cota mueve la cara opuesta al origen
        for pid, area in ((f"Sketch.{self.width}", 50),
                          (f"Sketch.{self.height}", 100), ("Pad.Length", 200)):
            self.assertAlmostEqual(result.influences[pid].share, area / 700)
            self.assertEqual(len(result.influences[pid].faces), 1)
        self.assertEqual(result.ranking()[0].param.id, "Pad.Length")
        self.assertEqual(result.weight("Pad.Length"), 1)
        self.assertAlmostEqual(self.body.Shape.Volume, 1000)
        self.assertEqual(len(App.listDocuments()), 1)

    def test_influence_follows_dependencies(self):
        pad = self.box()
        top = next(i for i, face in enumerate(pad.Shape.Faces, 1)
                   if face.CenterOfMass.z > 4.99)
        cut = self.body.newObject("Sketcher::SketchObject", "Cut")
        cut.AttachmentSupport = [(pad, f"Face{top}")]
        cut.MapMode = "FlatFace"
        self.doc.recompute()
        cut.addGeometry(Part.Circle(V(5, 5, 0), V(0, 0, 1), 2), False)
        diameter = cut.addConstraint(C('Diameter', 0, 4))
        self.feature("Pocket", Profile=cut, Type="ThroughAll")
        self.doc.recompute()
        result = self.influence()
        hole = f"Cut.{diameter}"
        # El grosor sube el sketch del taladro, pero el ancho no lo toca
        self.assertIn("Cut", result.influences["Pad.Length"].features)
        self.assertEqual(result.influences[f"Sketch.{self.width}"].features,
                         {"Sketch", "Pad"})
        self.assertEqual(result.influences[hole].features, {"Cut", "Pocket"})
        self.assertEqual(result.depends_on(hole), {"Pad.Length"})

    def test_influence_of_a_shift(self):
        points = [(5, 0), (25, 0), (25, 10), (5, 10)]
        for i in range(4):
            self.sketch.addGeometry(Part.LineSegment(
                V(*points[i], 0), V(*points[(i + 1) % 4], 0)), False)
        for i in range(4):
            self.sketch.addConstraint(C('Coincident', i, 2, (i + 1) % 4, 1))
        self.sketch.addConstraint([
            C('Horizontal', 0), C('Vertical', 1), C('Horizontal', 2),
            C('Vertical', 3), C('PointOnObject', 0, 1, -1),
            C('DistanceX', 0, 1, 0, 2, 20), C('DistanceY', 1, 1, 1, 2, 10)])
        place = self.sketch.addConstraint(C('DistanceX', -1, 1, 0, 1, 5))
        self.feature("Pad", Profile=self.sketch, Length=5)
        self.doc.recompute()
        moved = self.influence().influences[f"Sketch.{place}"]
        self.assertTrue(moved.shifts)
        self.assertEqual(moved.share, 0)

    def test_influence_of_a_fragile_dimension(self):
        self.box()
        with mock.patch.object(RobustnessTester, "_check_recompute",
                               return_value=([("Pad", "x")], False, 0.0, 0.0)):
            result = self.influence()
        self.assertTrue(all(i.breaks for i in result.influences.values()))

    def test_robustness_curve(self):
        pad = self.box()
        self.feature("Fillet", Base=(pad, ["Edge1"]), Radius=4)
        self.doc.recompute()
        params = self.params()
        nominal = {pid: p.value for pid, p in params.items()}
        ranges = [ParameterRange(p.id, 1, 2, 5, p.unit) for p in params.values()]
        variations = generate_variations(ranges, "levels", nominal_values=nominal)
        results = run_on_copy(self.doc, variations, params)
        curve = rg.success_by_level(results)
        self.assertEqual(list(curve), list(LEVELS))
        self.assertEqual(curve[1], 100)
        self.assertLess(curve[80], 100)
        self.assertGreater(rg.parameter_effects(results)["Fillet.Radius"], 0)
        with tempfile.TemporaryDirectory() as folder:
            report = rg.generate_report(results, params, folder)
            with open(report["summary"], encoding="utf-8") as f:
                self.assertIn("Robustness curve", f.read())

    # --- Metricas ---

    def test_geometry_and_sketch_metrics(self):
        self.box()
        metrics = da.analyze_dependencies(self.doc)["metrics"]
        self.assertEqual(
            (metrics["faces"], metrics["edges"], metrics["vertices"]), (6, 12, 8))
        self.assertEqual(metrics["under_constrained_sketches"], 0)
        self.sketch.delConstraint(self.height)
        self.doc.recompute()
        self.assertEqual(da.under_constrained_sketches(self.doc), {"Sketch": 1})

    def test_metrics_ignore_origin(self):
        self.box()
        metrics = da.analyze_dependencies(self.doc)["metrics"]
        self.assertEqual(metrics["feature_count"], 3)


class PureTest(unittest.TestCase):

    def test_max_depth_is_longest_path(self):
        graph = da.DependencyGraph()
        for name in "ABCD":
            graph.add_node(name, "x", name)
        for user, dep in ("BA", "CB", "DC", "DA"):
            graph.add_edge(user, dep)
        self.assertEqual(da.max_depth(graph), 3)

    def test_cyclomatic_complexity(self):
        chain = da.DependencyGraph()
        for name in "ABC":
            chain.add_node(name, "x", name)
        chain.add_edge("B", "A")
        chain.add_edge("C", "B")
        self.assertEqual(da.cyclomatic_complexity(chain), 1)
        chain.add_edge("C", "A")
        self.assertEqual(da.cyclomatic_complexity(chain), 2)
        chain.add_node("D", "x", "D")  # Segunda salida
        chain.add_edge("D", "A")
        self.assertEqual(da.cyclomatic_complexity(chain), 3)

    def test_combinations_include_nominal_once(self):
        ranges = [ParameterRange("a", 5, 15, 3), ParameterRange("b", 1, 2, 2)]
        inside = generate_variations(
            ranges, "factorial", nominal_values={"a": 10, "b": 1, "c": 3})
        outside = generate_variations(
            ranges, "factorial", nominal_values={"a": 10, "b": 1.5})
        self.assertEqual((len(inside), len(outside)), (6, 7))
        self.assertEqual(sum("_nominal" in v for v in inside), 1)

    def test_two_level_design(self):
        self.assertEqual([len(_two_level_design(n)) for n in (1, 3, 7, 16, 127, 128)],
                         [2, 8, 128, 128, 128, 256])
        for factors in (3, 16, 40):
            rows = [[1 if x else -1 for x in row] for row in _two_level_design(factors)]
            columns = list(zip(*rows))
            for i, a in enumerate(columns):
                self.assertEqual(sum(a), 0)
                for b in columns[:i]:
                    self.assertEqual(sum(x * y for x, y in zip(a, b)), 0)
        # Resolucion IV con 16 factores: ningun producto de dos es otro factor
        for i, a in enumerate(columns[:16]):
            for b in columns[:i]:
                self.assertNotIn(tuple(x * y for x, y in zip(a, b)), columns[:16])

    def test_level_variations(self):
        ranges = [ParameterRange(p, 1, 2, 5) for p in "abc"]
        variations = generate_variations(
            ranges, "levels", nominal_values={"a": 10, "b": -4, "c": 0})
        self.assertEqual(len(variations), 1 + len(LEVELS) * 4)
        at_30 = [(v["a"], v["b"]) for v in variations if v.get("_level") == 30]
        self.assertEqual(set(at_30), {(7, -5.2), (7, -2.8), (13, -5.2), (13, -2.8)})

    def test_robust_range_stops_at_first_failure(self):
        def result(value, ok, nominal=False):
            values = {"a": value, "_nominal": nominal}
            if not nominal:
                values["_varied_param"] = "a"
            r = VariationResult(0, values)
            r.success = r.shape_valid = ok
            return r
        results = [result(10, True, nominal=True), result(6, True), result(8, False),
                   result(12, True), result(14, False)]
        self.assertEqual(rg.robust_ranges(results), {"a": (10, 12, 6, 14)})

    def test_default_range(self):
        self.assertEqual(default_range(10), (7, 13))
        self.assertEqual(default_range(-10), (-13, -7))
        self.assertEqual(default_range(60, "deg"), (45, 75))
        self.assertEqual(default_range(360, "deg"), (345, 360))
        self.assertEqual(default_range(0.05), (0.035, 0.065))
        for value in (0, 0.05, 1.5, -3, 360, 400):
            for unit in ("mm", "deg"):
                low, high = default_range(value, unit, 50)
                self.assertLess(low, high)

    def test_factorial_limit(self):
        ranges = [ParameterRange(str(i), 1, 2, 5) for i in range(26)]
        with self.assertRaises(ValueError):
            generate_variations(ranges, "factorial")
        self.assertGreater(estimate_space_size(ranges), MAX_VARIATIONS)
        self.assertEqual(len(generate_variations(ranges, "random", 500)), 500)
        self.assertEqual(estimate_space_size(ranges, "random", 500), 500)


# FreeCAD ejecuta el archivo como modulo, no como __main__
_result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(
    unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
)
sys.stdout.flush()
os._exit(0 if _result.wasSuccessful() else 1)
