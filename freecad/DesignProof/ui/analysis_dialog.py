# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Test run and results
====================
Runs the test with a progress dialog and shows the results: first the
conclusion, then what limits the model, and the individual tests at the end.
"""

import os
import time

import FreeCAD as App
import FreeCADGui as Gui

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.dependency_analyzer import analyze_dependencies
from ..core.diagnosis import TEXTS, find_problems
from ..core.parameter_detector import readable_name
from ..core.recompute_tester import run_on_copy
from ..core.report_generator import generate_report, summarize
from ..core.variation_engine import generate_variations
from .common import (
    COLORS, STATUS_NAMES, Bar, RangePlot, cell, centered, clear_selection,
    dot_icon, duration, heading, note, number, object_label, plural, select_object, table
)

RATING_NAMES = {
    "EXCELLENT": "Excellent", "GOOD": "Good", "MODERATE": "Moderate",
    "POOR": "Poor", "CRITICAL": "Critical",
}

SHAPE_HELP = (
    "The part regenerates, but with a different number of faces, edges or "
    "vertices.\nIt may no longer be the part you intended: check it.\n"
    "Not every loss of design intent changes these numbers."
)


def run_analysis(doc, ranges, params_map, mode, n_samples, nominal_values,
                 live_view=False):
    """
    Test the model with a progress dialog and open the results.

    Returns:
        Seconds per variation, or None if there are no results.
    """
    try:
        variations = generate_variations(
            ranges, mode=mode, n_samples=n_samples,
            nominal_values=nominal_values)
    except ValueError as exc:
        QtWidgets.QMessageBox.warning(
            Gui.getMainWindow(), "The test cannot start", str(exc))
        return None

    names = {}  # {param_id: (feature label, dimension, feature name, unit)}
    for r in ranges:
        param = params_map[r.param_id]
        names[r.param_id] = (object_label(doc, param.source_name),
                             readable_name(param, doc), param.source_name,
                             param.unit)

    progress = QtWidgets.QProgressDialog(
        "Preparing the model...", "Stop", 0, len(variations),
        Gui.getMainWindow())
    progress.setWindowTitle("Testing the model")
    progress.setWindowModality(QtCore.Qt.WindowModal)
    progress.setMinimumWidth(420)
    progress.setMinimumDuration(0)
    progress.setAutoReset(False)  # Stays open while it looks for solutions
    progress.setValue(0)

    testers, started, failures = [], [], []

    def on_prepare(step):
        progress.setLabelText(f"Preparing the model (pass {step})...")
        QtWidgets.QApplication.processEvents()
        if progress.wasCanceled():
            testers[0].cancel()

    def on_diagnose(name):
        progress.setLabelText(
            f"Looking for a solution for {object_label(doc, name)}...\n"
            "You can stop: the results of the tests are already complete.")
        QtWidgets.QApplication.processEvents()
        if progress.wasCanceled():
            testers[0].cancel()

    def on_start(tester):
        testers.append(tester)
        tester.on_prepare = on_prepare
        tester.on_diagnose = on_diagnose

    def on_result(index, total, result):
        if not started:
            started.append(time.monotonic())
        if result.status != "PASS":
            failures.append(result)
        text = f"Test {index + 1:,} of {total:,}"
        if index >= 3:
            speed = (time.monotonic() - started[0]) / index
            text += f"  \u00b7  about {duration(speed * (total - index - 1))} left"
        if failures:
            text += f"\n{plural(len(failures), 'problem')} so far"
        progress.setLabelText(text)
        progress.setValue(index + 1)
        QtWidgets.QApplication.processEvents()
        if live_view:
            Gui.updateGui()
        if progress.wasCanceled():
            testers[0].cancel()

    begin = time.monotonic()
    try:
        results = run_on_copy(doc, variations, params_map, callback=on_result,
                              hidden=not live_view, on_start=on_start)
    except Exception as exc:
        App.Console.PrintError(f"[DesignProof] Test failed: {exc}\n")
        QtWidgets.QMessageBox.critical(
            Gui.getMainWindow(), "The test could not finish", str(exc))
        return None
    finally:
        progress.close()
        progress.deleteLater()
    seconds = (time.monotonic() - begin) / max(len(results), 1)

    if not results:
        return None  # Stopped by the user before the first result

    report = _write_report(doc, results, params_map)
    ResultsDialog(doc, results, names, report, len(variations)).show()
    return seconds


def _write_report(doc, results, params_map):
    """
    Write the report next to the model or, if that folder is read-only, in
    the FreeCAD user folder.
    """
    folders = []
    name = "unsaved_document"
    if doc.FileName:
        folders.append(os.path.join(os.path.dirname(doc.FileName), "results"))
        name = os.path.splitext(os.path.basename(doc.FileName))[0]
    folders.append(os.path.join(
        App.getUserAppDataDir(), "DesignProof", "results", name))

    metrics = analyze_dependencies(doc)["metrics"]
    for folder in folders:
        try:
            return generate_report(results, params_map, folder, metrics)
        except OSError as exc:
            App.Console.PrintWarning(
                f"[DesignProof] The report could not be saved in {folder}: "
                f"{exc}\n")
    return {"summary_data": summarize(results)}


def _has_problem(result):
    return (result.status != "PASS" or result.same_topology is False
            or bool(result.lost_features))


class ResultsDialog(QtWidgets.QDialog):
    """Results window. It does not block FreeCAD, so the model can be checked."""

    def __init__(self, doc, results, names, report, planned):
        super().__init__(Gui.getMainWindow())
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Test results - {doc.Label}")
        self.resize(820, 620)
        self.doc_name = doc.Name
        self.results, self.names = results, names
        self.summary = report["summary_data"]
        self.icons = {status: dot_icon(color) for status, color in COLORS.items()}

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 12)
        self._add_header(layout, planned)

        self.tabs = QtWidgets.QTabWidget()
        self._add_main_tab()
        self._add_problems_tab(doc)
        self._add_tests_tab(doc)
        layout.addWidget(self.tabs, 1)
        self._add_buttons(layout, report.get("csv"))

    # --- Header ---

    def _add_header(self, layout, planned):
        summary = self.summary
        rating = RATING_NAMES[summary["rating"]]
        layout.addWidget(heading(
            f"{summary['success_rate']:.0f}% of the tests pass  \u00b7  {rating}", 1.7))
        counts = [(summary["passed"], "PASS"), (summary["warnings"], "WARNING"),
                  (summary["failed"], "FAIL")]
        layout.addWidget(Bar(counts))

        legend = QtWidgets.QHBoxLayout()
        legend.setSpacing(6)
        for count, status in counts:
            if count:
                dot = QtWidgets.QLabel()
                dot.setPixmap(self.icons[status].pixmap(14, 14))
                legend.addWidget(dot)
                legend.addWidget(QtWidgets.QLabel(
                    f"{count:,} {STATUS_NAMES[status].lower()}"))
                legend.addSpacing(12)
        legend.addStretch()
        layout.addLayout(legend)

        notes = []
        if len(self.results) < planned:
            notes.append(f"You stopped the test after {len(self.results):,} of "
                         f"{planned:,}, so the results are partial.")
        if summary["pre_invalid"]:
            notes.append(
                "<b>These features already failed in the original model:</b> "
                f"{', '.join(summary['pre_invalid'])}. Repair them first: the "
                "results are not reliable until then.")
        changed = sum(r.status == "PASS" and r.same_topology is False
                      for r in self.results)
        if changed:
            notes.append(f"{plural(changed, 'test')} passed with a different "
                         "shape. Check that it is still the part you want.")
        if summary["split"]:
            notes.append(f"In {plural(summary['split'], 'test')} the part has a "
                         "different number of solids: it splits into pieces, "
                         "or separate pieces join.")
        for text in notes:
            row = QtWidgets.QHBoxLayout()
            dot = QtWidgets.QLabel()
            dot.setPixmap(self.icons["WARNING"].pixmap(14, 14))
            row.addWidget(dot, 0, QtCore.Qt.AlignTop)
            row.addWidget(note(text), 1)
            layout.addLayout(row)

    # --- Tabs ---

    def _tab(self, title, text, widget):
        tab = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)
        if text:
            layout.addWidget(note(text))
        layout.addWidget(widget, 1)
        self.tabs.addTab(tab, title)
        return layout

    def _selectable(self, widget):
        """Selecting a row shows its feature in the model."""
        def show():
            row = widget.currentRow()
            item = widget.item(row, 0) if row >= 0 else None
            if item and item.data(QtCore.Qt.UserRole):
                select_object(self.doc_name, item.data(QtCore.Qt.UserRole))
                self.finished.connect(clear_selection, QtCore.Qt.UniqueConnection)
        widget.itemSelectionChanged.connect(show)
        return widget

    def _name_cells(self, pid):
        feature, name, source, _ = self.names[pid]
        return cell(name, data=source), cell(feature)

    def _add_main_tab(self):
        """What limits the model. It depends on the kind of test."""
        if self.summary["success_by_level"]:
            self._add_levels()
        if self.summary["param_effects"]:
            self._add_effects()
        if any(r.varied_param for r in self.results):
            self._add_ranges()

    def _add_ranges(self):
        safe = self.summary["robust_ranges"]
        tests = {}
        for r in self.results:
            if r.varied_param:
                tests.setdefault(r.varied_param, []).append(r)
        order = sorted(tests, key=lambda pid: -sum(
            r.status != "PASS" for r in tests[pid]) / len(tests[pid]))

        widget = table(["Dimension", "Feature", "Original", "Safe range", "Tested values"], 0)
        widget.setRowCount(len(order))
        nominal = next((r for r in self.results if r.is_nominal), None)
        for row, pid in enumerate(order):
            name, feature = self._name_cells(pid)
            widget.setItem(row, 0, name)
            widget.setItem(row, 1, feature)
            points = [(r.values[pid], r.status) for r in tests[pid]]
            original = nominal.values[pid] if nominal else points[0][0]
            widget.setItem(row, 2, cell(
                f"{number(original)} {self.names[pid][3]}".strip()))
            limits = safe.get(pid)
            if limits is None:
                text, status = "Unknown", "WARNING"
            elif limits[0] == limits[1]:
                text, status = "Only the original", "FAIL"
            else:
                text = f"{number(limits[0])} to {number(limits[1])}"
                status = "PASS" if limits[:2] == limits[2:] else "WARNING"
            widget.setItem(row, 3, cell(text, icon=self.icons[status]))
            widget.setCellWidget(row, 4, RangePlot(
                points, original, limits[:2] if limits else (0, 0)))
            widget.setRowHeight(row, 30)
        text = ("Values that can be used without breaking the model, among those "
                "tested. The dimensions that cause problems come first.")
        if not safe:
            text = ("The original model already has problems, so the safe range "
                    "of each dimension is unknown.")
        self._tab("Dimensions", text, self._selectable(widget))

    def _add_levels(self):
        levels = self.summary["success_by_level"]
        widget = table(["Change", "Tests that pass", ""], 1)
        widget.setRowCount(len(levels))
        for row, (level, rate) in enumerate(levels.items()):
            widget.setItem(row, 0, cell(f"\u00b1{level}%"))
            widget.setCellWidget(row, 1, centered(
                Bar([(rate, "PASS"), (100 - rate, "FAIL")])))
            widget.setItem(row, 2, cell(f"{rate:.0f}%"))
            widget.setRowHeight(row, 30)
        self._tab("How much it withstands",
                  "All the dimensions change at once, more in each row.", widget)

    def _add_effects(self):
        effects = sorted(self.summary["param_effects"].items(),
                         key=lambda entry: -entry[1])
        widget = table(["Dimension", "Feature", "Influence", ""], 0)
        widget.setRowCount(len(effects))
        for row, (pid, effect) in enumerate(effects):
            name, feature = self._name_cells(pid)
            widget.setItem(row, 0, name)
            widget.setItem(row, 1, feature)
            widget.setItem(row, 2, cell(f"{effect:.0f} points"))
            bar = Bar([(effect, "WARNING"), (100 - effect, None)])
            bar.setMinimumWidth(170)
            widget.setCellWidget(row, 3, centered(bar))
            widget.setRowHeight(row, 30)
        self._tab("Dimensions",
                  "How many points the percentage of tests that pass changes "
                  "between the best and the worst value of each dimension.",
                  self._selectable(widget))

    def _add_problems_tab(self, doc):
        """What fails, when, and what can be done about it."""
        problems = find_problems(self.results)
        if not problems:
            return

        def dimension(pid):
            return ": ".join(self.names[pid][:2])

        widget = table(["Feature", "Problem", "When", "Tests"], 2)
        widget.setRowCount(len(problems))
        for row, problem in enumerate(problems):
            status = problem.results[0].status
            widget.setItem(row, 0, cell(
                object_label(doc, problem.feature), data=problem.feature,
                icon=self.icons["WARNING" if status == "PASS" else status]))
            widget.setItem(row, 1, cell(
                problem.title, problem.detail))
            values = []
            for pid, (low, high) in problem.dimensions().items():
                span = number(low) if low == high else (
                    f"{number(low)} to {number(high)}")
                values.append(f"{dimension(pid)} = {span} {self.names[pid][3]}".strip())
            widget.setItem(row, 2, cell(
                ", ".join(values) or "Several dimensions change", "\n".join(values)))
            widget.setItem(row, 3, cell(f"{len(problem.results):,}"))

        title, advice = heading(""), note("")
        advice.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)

        def explain():
            problem = problems[max(widget.currentRow(), 0)]
            title.setText(f"{object_label(doc, problem.feature)}: "
                          f"{problem.title[0].lower()}{problem.title[1:]}")
            advice.setText(" ".join(
                problem.findings(dimension) + [problem.advice]).strip())

        explain()
        widget.itemSelectionChanged.connect(explain)
        layout = self._tab(
            "Problems", "Select a problem to find the feature in the model and "
            "see what you can do.", self._selectable(widget))
        layout.addWidget(title)
        layout.addWidget(advice)

    def _add_tests_tab(self, doc):
        widget = table(["Result", "Dimension", "Value", "Volume", "Details"], 4)
        widget.setRowCount(len(self.results))
        if not any(r.varied_param or r.level for r in self.results):
            widget.setColumnHidden(2, True)
        for row, r in enumerate(self.results):
            changed = r.status == "PASS" and r.same_topology is False
            widget.setItem(row, 0, cell(STATUS_NAMES[r.status],
                                        icon=self.icons[r.status]))
            if r.varied_param:
                feature, name = self.names[r.varied_param][:2]
                what, value = f"{feature}: {name}", number(r.values[r.varied_param])
            elif r.is_nominal:
                what, value = "Original model", ""
            else:
                what = "All dimensions" if len(r.values) > 4 else ", ".join(
                    f"{self.names[pid][1]} = {number(v)}"
                    for pid, v in r.values.items())
                value = f"\u00b1{r.level}%" if r.level else ""
            tip = "" if len(r.values) > 40 else "\n".join(
                f"{': '.join(self.names[pid][:2])} = {number(v)}"
                for pid, v in r.values.items() if pid in self.names)
            widget.setItem(row, 1, cell(what, tip))
            widget.setItem(row, 2, cell(value, tip))
            widget.setItem(row, 3, cell(
                f"{r.volume_change_pct:+.1f}%"
                if r.status == "PASS" and not r.is_nominal else "",
                "Change in volume"))

            details = []
            if r.success and not r.shape_valid:
                details.append("Regenerates, but its geometry has errors")
            for name, before, now in r.split:
                details.append(f"{object_label(doc, name)} has "
                               f"{plural(now, 'solid')} instead of {before}")
            if r.cause:
                details.append(f"{object_label(doc, r.cause.feature)}: "
                               f"{TEXTS[r.cause.kind][0].lower()}")
            elif r.error_message:
                details.append(r.error_message)
            if r.lost_features:
                details.append("No effect: " + ", ".join(
                    object_label(doc, name) for name in r.lost_features))
            if changed:
                details.append("Different shape")
            reasons = "\n".join(filter(None, [
                r.cause and r.cause.detail, r.error_message]))
            widget.setItem(row, 4, cell(
                ". ".join(details), reasons or (SHAPE_HELP if changed else "")))

        problems = [_has_problem(r) for r in self.results]
        only = QtWidgets.QCheckBox(
            f"Only those to review ({sum(problems):,} of {len(problems):,})")

        def apply(checked):
            for row, problem in enumerate(problems):
                widget.setRowHidden(row, checked and not problem)

        only.toggled.connect(apply)
        only.setChecked(any(problems))
        only.setEnabled(any(problems))
        layout = self._tab("All tests", "", widget)
        layout.insertWidget(0, only)

    # --- Buttons ---

    def _add_buttons(self, layout, csv_path):
        row = QtWidgets.QHBoxLayout()

        def add(text, tip, action):
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tip)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False: action())
            row.addWidget(button)
            return button

        def open_path(path):
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))

        if csv_path:
            add("Open table", csv_path, lambda: open_path(csv_path))
            add("Open folder", os.path.dirname(csv_path),
                lambda: open_path(os.path.dirname(csv_path)))
        row.addStretch()
        add("Test again", "Change the settings and repeat the test",
            self._test_again)
        close = add("Close", "", self.close)
        close.setDefault(True)
        layout.addLayout(row)

    def _test_again(self):
        if self.doc_name not in App.listDocuments() or Gui.Control.activeDialog():
            return
        App.setActiveDocument(self.doc_name)
        self.close()
        clear_selection()
        from .param_panel import show_panel
        show_panel()
