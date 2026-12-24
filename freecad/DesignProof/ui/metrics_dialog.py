# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Metrics Dialog
==============
Complexity of the model, sketches that are not fully constrained and
dependencies between features.
"""

import FreeCAD as App
import FreeCADGui as Gui

from PySide6 import QtCore, QtWidgets

from ..core.dependency_analyzer import (
    analyze_dependencies, under_constrained_sketches
)
from .common import (
    COLORS, cell, dot_icon, heading, note, object_label, plural, select_object,
    table
)

# {key: (name, what it means)}
METRICS = {
    "feature_count": ("Features", "Objects in the dependency graph"),
    "edge_count": ("Dependencies", "Links between those features"),
    "max_depth": ("Longest chain",
                  "Features in a row where each one depends on the previous one"),
    "average_degree": ("Links per feature", "Average number of connections"),
    "cyclomatic_complexity": ("Cyclomatic complexity",
                              "Independent paths in the graph. A simple chain is 1"),
    "graph_density": ("Graph density", "From 0 (few links) to 1 (all linked)"),
    "degree_entropy": ("Degree entropy",
                       "How uneven the links between features are, in bits"),
    "faces": ("Faces", "In the final parts"),
    "edges": ("Edges", "In the final parts"),
    "vertices": ("Vertices", "In the final parts"),
    "under_constrained_sketches": (
        "Loose sketches", "Sketches that are not fully constrained"),
    "sketch_free_dof": ("Free degrees of freedom", "Left in those sketches"),
}


def show_metrics_dialog():
    """Show the complexity metrics of the active model."""
    doc = App.ActiveDocument
    if doc is None:
        return None
    dialog = MetricsDialog(doc)
    dialog.show()
    return dialog


class MetricsDialog(QtWidgets.QDialog):
    """Metrics window. It does not block FreeCAD."""

    def __init__(self, doc):
        super().__init__(Gui.getMainWindow())
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"Model metrics - {doc.Label}")
        self.resize(700, 560)
        self.doc_name = doc.Name
        analysis = analyze_dependencies(doc)
        metrics, graph = analysis["metrics"], analysis["graph"]
        loose = under_constrained_sketches(doc)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.addWidget(heading(
            f"{plural(metrics['feature_count'], 'feature')}, "
            f"{metrics['max_depth']} in the longest chain", 1.7))

        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs, 1)

        if loose:
            icon = dot_icon(COLORS["WARNING"])
            widget = table(["Sketch", "Free degrees of freedom"])
            widget.setRowCount(len(loose))
            for row, (name, dof) in enumerate(loose.items()):
                widget.setItem(row, 0, cell(object_label(doc, name), icon=icon, data=name))
                widget.setItem(row, 1, cell(dof))
            self._add_tab(tabs, f"To review ({len(loose)})",
                          "These sketches are not fully constrained. They can "
                          "deform unexpectedly when a dimension changes.", widget)

        widget = table(["Metric", "Value", "What it means"], 2)
        widget.setRowCount(len(metrics))
        for row, (key, value) in enumerate(metrics.items()):
            name, meaning = METRICS.get(key, (key.replace("_", " "), ""))
            widget.setItem(row, 0, cell(name))
            widget.setItem(row, 1, cell(
                f"{value:.4g}" if isinstance(value, float) else value))
            widget.setItem(row, 2, cell(meaning, meaning))
        self._add_tab(tabs, "Metrics", "", widget)

        def labels(names):
            return ", ".join(object_label(doc, name) for name in names) or "\u2013"

        widget = table(["Feature", "Depends on", "Used by"], 1)
        widget.horizontalHeader().setSectionResizeMode(
            2, QtWidgets.QHeaderView.Stretch)
        widget.setRowCount(len(graph.nodes))
        for row, name in enumerate(graph.nodes):
            widget.setItem(row, 0, cell(
                object_label(doc, name), graph.nodes[name]["type"], data=name))
            for column, names in ((1, graph.dependencies_of(name)),
                                  (2, graph.dependents_of(name))):
                widget.setItem(row, column, cell(labels(names), labels(names)))
        self._add_tab(tabs, "Dependencies", "", widget)

        row = QtWidgets.QHBoxLayout()
        row.addStretch()
        close = QtWidgets.QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)

    def _add_tab(self, tabs, title, text, widget):
        def show():
            item = widget.item(widget.currentRow(), 0)
            if item and item.data(QtCore.Qt.UserRole):
                select_object(self.doc_name, item.data(QtCore.Qt.UserRole))
        widget.itemSelectionChanged.connect(show)

        tab = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(tab)
        layout.setContentsMargins(10, 10, 10, 10)
        if text:
            layout.addWidget(note(text))
        layout.addWidget(widget, 1)
        tabs.addTab(tab, title)
