# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Analysis Dialog
===============
Progress dialog during robustness analysis,
followed by a results display.
"""

import os
import FreeCAD as App
import FreeCADGui as Gui

from PySide6 import QtCore, QtGui, QtWidgets

from ..core.parameter_detector import detect_parameters
from ..core.variation_engine import (
    ParameterRange, default_range, generate_variations
)
from ..core.recompute_tester import run_on_copy
from ..core.dependency_analyzer import analyze_dependencies
from ..core.report_generator import generate_report


def run_analysis_dialog(ranges=None, params_map=None, mode="oat",
                        n_samples=100, nominal_values=None,
                        live_view=False):
    """
    Main entry point: runs analysis with a progress dialog,
    then shows results.

    Args:
        live_view: If True, update 3D view after each variation (slower).
    """
    doc = App.ActiveDocument
    if doc is None:
        QtWidgets.QMessageBox.warning(None, "Error", "No active document.")
        return

    # If called directly (not from param_panel), auto-detect everything
    if ranges is None:
        params = detect_parameters(doc)
        if not params:
            QtWidgets.QMessageBox.warning(None, "Error", "No parameters found.")
            return
        params_map = {p.id: p for p in params}
        ranges = []
        for p in params:
            if p.unit == "deg" and p.value == 0:
                continue
            mn, mx = default_range(p.value, p.unit)
            ranges.append(ParameterRange(p.id, mn, mx, steps=5, unit=p.unit))
        nominal_values = {p.id: p.value for p in params
                         if p.id in {r.param_id for r in ranges}}

    # Generate variations
    try:
        variations = generate_variations(ranges, mode=mode,
                                         n_samples=n_samples,
                                         nominal_values=nominal_values)
    except ValueError as exc:
        QtWidgets.QMessageBox.warning(None, "Too many variations", str(exc))
        return

    # Progress dialog
    progress = QtWidgets.QProgressDialog(
        "Running robustness analysis...", "Cancel", 0, len(variations)
    )
    progress.setWindowTitle("Robustness Analysis")
    progress.setWindowModality(QtCore.Qt.WindowModal)
    progress.setMinimumDuration(0)
    progress.setValue(0)

    # Run the test on a temporary copy: the user's document is not modified
    testers = []

    def callback(index, total, result):
        progress.setValue(index + 1)
        status = result.status
        label = f"[{index+1}/{total}] {status}"
        label += f" ({result.label.strip('()')})"
        progress.setLabelText(label)
        QtWidgets.QApplication.processEvents()
        if live_view:
            Gui.updateGui()
            try:
                Gui.ActiveDocument.ActiveView.redraw()
            except Exception:
                pass
        if progress.wasCanceled():
            testers[0].cancel()

    def on_prepare(step):
        progress.setLabelText(f"Preparing the model (pass {step})...")
        QtWidgets.QApplication.processEvents()
        if progress.wasCanceled():
            testers[0].cancel()

    def on_start(tester):
        testers.append(tester)
        tester.on_prepare = on_prepare

    try:
        results = run_on_copy(doc, variations, params_map, callback=callback,
                              hidden=not live_view, on_start=on_start)
    except Exception as exc:
        App.Console.PrintError(f"[DesignProof] Analysis failed: {exc}\n")
        QtWidgets.QMessageBox.critical(None, "Analysis failed", str(exc))
        return
    finally:
        progress.close()

    if not results:
        QtWidgets.QMessageBox.information(None, "Cancelled", "Analysis was cancelled.")
        return

    # Compute metrics
    dep = analyze_dependencies(doc)
    metrics = dep["metrics"]

    # Generate report files. Prefer the model directory, but fall back to
    # the user's FreeCAD data dir for read-only example files or protected
    # locations such as Program Files.
    model_dir = os.path.dirname(doc.FileName) if doc.FileName else ""
    preferred_output_dir = os.path.join(model_dir, "results") if model_dir else ""

    report = None
    output_error = None

    if preferred_output_dir:
        try:
            report = generate_report(
                results, params_map, preferred_output_dir, metrics
            )
        except (PermissionError, OSError) as exc:
            output_error = exc

    if report is None:
        model_name = (
            os.path.splitext(os.path.basename(doc.FileName))[0]
            if doc.FileName else "unsaved_document"
        )
        fallback_output_dir = os.path.join(
            App.getUserAppDataDir(), "DesignProof", "results", model_name
        )
        report = generate_report(results, params_map, fallback_output_dir, metrics)

        if output_error is not None:
            App.Console.PrintWarning(
                "[DesignProof] Could not write results to model directory: "
                f"{output_error}\n"
                f"[DesignProof] Results saved to: {fallback_output_dir}\n"
            )

    # Show results dialog
    _show_results(results, params_map, metrics, report)


TOPOLOGY_HELP = (
    "A variation can regenerate without errors and still lose the design intent.\n"
    "A different number of faces, edges or vertices is a hint, not a proof:\n"
    "review those variations, and keep in mind that not every loss of design\n"
    "intent changes the topology.\n"
    "'No effect' lists the features that no longer add or remove material, such\n"
    "as a pocket that misses the part."
)


def _table(headers, rows):
    """Read-only table from a list of rows of text."""
    table = QtWidgets.QTableWidget(len(rows), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
    table.horizontalHeader().setStretchLastSection(True)
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            table.setItem(i, j, QtWidgets.QTableWidgetItem(str(text)))
    table.resizeColumnsToContents()
    return table


def _robustness_tab(summary, params_map):
    """Tab with the results that depend on the variation mode."""
    tab = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(tab)

    def label(pid):
        return params_map[pid].label if pid in params_map else pid

    if summary["success_by_level"]:
        layout.addWidget(QtWidgets.QLabel(
            "<b>Robustness curve:</b> all parameters varied at once"))
        layout.addWidget(_table(
            ["Variation", "Success rate"],
            [(f"+/-{level}%", f"{rate:.1f}%")
             for level, rate in summary["success_by_level"].items()]))

    if summary["robust_ranges"]:
        layout.addWidget(QtWidgets.QLabel(
            "<b>Robust range:</b> values around the original that all pass"))
        layout.addWidget(_table(
            ["Parameter", "Robust from", "Robust to", "Tested range"],
            [(label(pid), f"{low:g}", f"{high:g}", f"{t_low:g} to {t_high:g}")
             for pid, (low, high, t_low, t_high)
             in summary["robust_ranges"].items()]))

    if summary["param_effects"]:
        layout.addWidget(QtWidgets.QLabel(
            "<b>Parameter effect:</b> change in success rate between the best "
            "and worst value"))
        layout.addWidget(_table(
            ["Parameter", "Effect (points)"],
            [(label(pid), f"{effect:.1f}") for pid, effect in sorted(
                summary["param_effects"].items(), key=lambda x: -x[1])]))
    return tab


def _show_results(results, params_map, metrics, report):
    """Display results in a dialog."""
    summary = report["summary_data"]
    total, passed = summary["total"], summary["passed"]
    failed, warnings = summary["failed"], summary["warnings"]
    rate, rating = summary["success_rate"], summary["rating"]
    color = {"EXCELLENT": "#2E7D32", "GOOD": "#558B2F", "MODERATE": "#E65100",
             "POOR": "#BF360C", "CRITICAL": "#B71C1C"}[rating]

    dlg = QtWidgets.QDialog(Gui.getMainWindow())
    dlg.setWindowTitle("Robustness Analysis Results")
    dlg.setMinimumSize(800, 600)
    layout = QtWidgets.QVBoxLayout(dlg)

    # Summary header
    summary_html = f"""
    <div style="text-align:center; padding:10px;">
        <h2>Robustness: <span style="color:{color}">{rating}</span></h2>
        <h3 style="color:{color}">{rate:.1f}%</h3>
        <p>Passed: {passed} | Failed: {failed} | Warnings: {warnings} | Total: {total}</p>
        <p>Same topology as the original: {summary['same_topology']} of {passed} passed</p>
    </div>
    """
    summary_label = QtWidgets.QLabel(summary_html)
    summary_label.setAlignment(QtCore.Qt.AlignCenter)
    summary_label.setToolTip(TOPOLOGY_HELP)
    layout.addWidget(summary_label)

    if summary["pre_invalid"]:
        warning = QtWidgets.QLabel(
            "<b>These features already failed in the original model:</b> "
            f"{', '.join(summary['pre_invalid'])}.<br>"
            "Repair them first: the results are not reliable until then.")
        warning.setWordWrap(True)
        warning.setStyleSheet(
            "background:#FFF3CD; color:#664D03; padding:6px;")
        layout.addWidget(warning)

    # Tabs for details
    tabs = QtWidgets.QTabWidget()
    layout.addWidget(tabs)

    # Tab 1: Results table
    results_tab = QtWidgets.QWidget()
    results_layout = QtWidgets.QVBoxLayout(results_tab)

    results_table = QtWidgets.QTableWidget()
    results_table.setRowCount(len(results))
    results_table.setColumnCount(6)
    results_table.setHorizontalHeaderLabels([
        "Index", "Status", "Varied Param", "Volume", "Topology", "Failed Features"
    ])
    results_table.setAlternatingRowColors(True)
    results_table.horizontalHeader().setStretchLastSection(True)

    for i, r in enumerate(results):
        results_table.setItem(i, 0, QtWidgets.QTableWidgetItem(str(r.index)))

        status_item = QtWidgets.QTableWidgetItem(r.status)
        if r.status == "PASS":
            status_item.setBackground(QtGui.QColor(200, 255, 200))
        elif r.status == "FAIL":
            status_item.setBackground(QtGui.QColor(255, 200, 200))
        else:
            status_item.setBackground(QtGui.QColor(255, 255, 200))
        results_table.setItem(i, 1, status_item)

        results_table.setItem(i, 2, QtWidgets.QTableWidgetItem(r.label))
        volume = "" if r.status == "FAIL" else f"{r.volume:.0f}"
        results_table.setItem(i, 3, QtWidgets.QTableWidgetItem(volume))

        feats = ", ".join(dict.fromkeys(n for n, _ in r.failed_features))
        if r.error_message:
            feats = f"{feats} ({r.error_message})" if feats else r.error_message
        results_table.setItem(i, 5, QtWidgets.QTableWidgetItem(feats))

        topology = {True: "same", False: "changed", None: ""}[r.same_topology]
        if r.lost_features:
            topology += f" (no effect: {', '.join(r.lost_features)})"
        topology_item = QtWidgets.QTableWidgetItem(topology)
        if r.same_topology is False:
            topology_item.setBackground(QtGui.QColor(255, 255, 200))
            topology_item.setToolTip(TOPOLOGY_HELP)
        results_table.setItem(i, 4, topology_item)

    results_table.resizeColumnsToContents()
    results_layout.addWidget(results_table)
    tabs.addTab(results_tab, "Variations")

    tabs.addTab(_robustness_tab(summary, params_map), "Robustness")

    # Tab 3: Failure analysis
    fail_tab = QtWidgets.QWidget()
    fail_layout = QtWidgets.QVBoxLayout(fail_tab)

    # Parameters causing failures
    param_fails = {}
    feature_fails = {}
    for r in results:
        if r.status != "FAIL":
            continue
        if r.varied_param:
            param_fails[r.varied_param] = param_fails.get(r.varied_param, 0) + 1
        for feat, _ in r.failed_features:
            feature_fails[feat] = feature_fails.get(feat, 0) + 1

    if param_fails:
        fail_layout.addWidget(QtWidgets.QLabel("<b>Parameters causing failures:</b>"))
        pf_table = QtWidgets.QTableWidget()
        pf_table.setRowCount(len(param_fails))
        pf_table.setColumnCount(3)
        pf_table.setHorizontalHeaderLabels(["Parameter", "Failures", "% of fails"])
        pf_table.horizontalHeader().setStretchLastSection(True)
        for i, (pid, count) in enumerate(
            sorted(param_fails.items(), key=lambda x: x[1], reverse=True)
        ):
            label = params_map[pid].label if pid in params_map else pid
            pf_table.setItem(i, 0, QtWidgets.QTableWidgetItem(label))
            pf_table.setItem(i, 1, QtWidgets.QTableWidgetItem(str(count)))
            pf_table.setItem(i, 2, QtWidgets.QTableWidgetItem(
                f"{count/failed*100:.0f}%" if failed > 0 else "0%"
            ))
        pf_table.resizeColumnsToContents()
        fail_layout.addWidget(pf_table)

    if feature_fails:
        fail_layout.addWidget(QtWidgets.QLabel("<b>Features that fail:</b>"))
        ff_table = QtWidgets.QTableWidget()
        ff_table.setRowCount(len(feature_fails))
        ff_table.setColumnCount(2)
        ff_table.setHorizontalHeaderLabels(["Feature", "Failure count"])
        ff_table.horizontalHeader().setStretchLastSection(True)
        for i, (feat, count) in enumerate(
            sorted(feature_fails.items(), key=lambda x: x[1], reverse=True)
        ):
            ff_table.setItem(i, 0, QtWidgets.QTableWidgetItem(feat))
            ff_table.setItem(i, 1, QtWidgets.QTableWidgetItem(str(count)))
        ff_table.resizeColumnsToContents()
        fail_layout.addWidget(ff_table)

    if not param_fails and not feature_fails:
        fail_layout.addWidget(QtWidgets.QLabel("No failures detected."))

    tabs.addTab(fail_tab, "Failure Analysis")

    # Tab 4: Metrics
    metrics_tab = QtWidgets.QWidget()
    metrics_layout = QtWidgets.QVBoxLayout(metrics_tab)
    metrics_table = QtWidgets.QTableWidget()
    metrics_table.setRowCount(len(metrics))
    metrics_table.setColumnCount(2)
    metrics_table.setHorizontalHeaderLabels(["Metric", "Value"])
    metrics_table.horizontalHeader().setStretchLastSection(True)
    for i, (key, val) in enumerate(metrics.items()):
        label = key.replace("_", " ").title()
        metrics_table.setItem(i, 0, QtWidgets.QTableWidgetItem(label))
        metrics_table.setItem(i, 1, QtWidgets.QTableWidgetItem(str(val)))
    metrics_table.resizeColumnsToContents()
    metrics_layout.addWidget(metrics_table)
    tabs.addTab(metrics_tab, "Model Metrics")

    # Bottom buttons
    btn_layout = QtWidgets.QHBoxLayout()
    csv_path = report.get("csv", "")
    open_csv_btn = QtWidgets.QPushButton(f"Open CSV ({os.path.basename(csv_path)})")
    open_csv_btn.clicked.connect(
        lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(csv_path))
    )
    btn_layout.addWidget(open_csv_btn)

    close_btn = QtWidgets.QPushButton("Close")
    close_btn.clicked.connect(dlg.close)
    btn_layout.addWidget(close_btn)
    layout.addLayout(btn_layout)

    dlg.exec()
