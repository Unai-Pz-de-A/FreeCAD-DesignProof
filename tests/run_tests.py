# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Tests del nucleo de DesignProof. Se ejecutan dentro de FreeCAD:

    freecadcmd tests/run_tests.py
"""

import math
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import freecad  # noqa: E402

# Probar este repositorio, no la version instalada en Mod
freecad.__path__.insert(0, os.path.join(ROOT, "freecad"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402
from FreeCAD import Vector as V  # noqa: E402

from freecad.DesignProof.core import dependency_analyzer as da  # noqa: E402
from freecad.DesignProof.core.parameter_detector import detect_parameters  # noqa: E402
from freecad.DesignProof.core.recompute_tester import (  # noqa: E402
    RobustnessTester, run_on_copy,
)
from freecad.DesignProof.core.variation_engine import (  # noqa: E402
    MAX_VARIATIONS, ParameterRange, default_range, estimate_space_size,
    generate_variations,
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
        found = RobustnessTester(self.doc)._find_result_objects()
        self.assertEqual(set(found), {"Body", "CutAB"})

    def test_model_without_shape(self):
        with self.assertRaises(ValueError):
            run_on_copy(self.doc, [{}], {})

    def test_surface_model(self):
        self.doc.addObject("Part::Plane", "Plane")
        self.body.newObject("PartDesign::Plane", "Datum")
        self.doc.recompute()
        found = RobustnessTester(self.doc)._find_result_objects()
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

    # --- Metricas ---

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
