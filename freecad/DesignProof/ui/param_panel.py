# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Test Panel
==========
Task panel to choose the kind of test, which dimensions to vary and how much.
The settings are stored next to the model and recovered the next time.
"""

import json
import os

import FreeCAD as App
import FreeCADGui as Gui

from PySide6 import QtCore, QtWidgets

from ..core.dependency_analyzer import build_graph, find_related_parameters
from ..core.parameter_detector import detect_parameters, readable_name
from ..core.variation_engine import (
    LEVELS, MAX_VARIATIONS, ParameterRange, default_range, estimate_space_size
)
from .common import (
    clear_selection, duration, group_label, note, number, plural,
    select_object
)

# 2: angles in degrees. Version 1 files stored radians labelled as degrees.
CONFIG_VERSION = 2

DEFAULT_PERCENT = 30
DEFAULT_STEPS = 5
DEFAULT_SAMPLES = 100

# (mode, name, what it is for)
MODES = [
    ("oat", "One dimension at a time",
     "Finds which dimensions break the model and how far each one can go. "
     "Start here."),
    ("levels", "All dimensions at once",
     "Shows how much change the whole model withstands: "
     + ", ".join(f"\u00b1{level}" for level in LEVELS) + "%."),
    ("random", "Random combinations",
     "Tries random values inside the limits of every dimension."),
    ("factorial", "Every combination",
     "The most thorough test. Only practical with 3 or 4 dimensions."),
]

NAME, VALUE, LOW, HIGH = range(4)
PARAM = QtCore.Qt.UserRole


class _ReadOnly(QtWidgets.QStyledItemDelegate):
    """Only the columns with limits can be edited."""

    def createEditor(self, parent, option, index):
        return None


class ParameterPanel:
    """FreeCAD Task Panel to configure and start a test."""

    def __init__(self):
        self.doc = App.ActiveDocument
        self.params = detect_parameters(self.doc)
        self.items = {}      # {param_id: QTreeWidgetItem}
        self.limits = {}     # {param_id: (min, max)}
        self._seconds = None  # Per variation, measured in the last test
        self._loading = True

        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("Test Model")
        self._build_ui()
        self._fill_tree()
        restored = self._load_config()
        chosen = self._check_selected_features()
        if chosen:
            self.hint.setText("Only the features you selected are checked.")
        elif restored:
            self.hint.setText("Settings recovered from the last test.")
        self.hint.setVisible(bool(chosen or restored))
        self._loading = False
        self._update()

    # --- Construction ---

    def _build_ui(self):
        layout = QtWidgets.QVBoxLayout(self.form)
        layout.setSpacing(8)

        self.mode_combo = QtWidgets.QComboBox()
        for mode, name, _ in MODES:
            self.mode_combo.addItem(name, mode)
        self.mode_combo.currentIndexChanged.connect(self._update)
        layout.addWidget(self.mode_combo)
        self.mode_note = note("")
        layout.addWidget(self.mode_note)

        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search dimensions")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Dimension", "Value", "From", "To"])
        self.tree.setMinimumHeight(260)
        self.tree.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked
                                  | QtWidgets.QAbstractItemView.EditKeyPressed)
        read_only = _ReadOnly(self.tree)
        self.tree.setItemDelegateForColumn(NAME, read_only)
        self.tree.setItemDelegateForColumn(VALUE, read_only)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(NAME, QtWidgets.QHeaderView.Stretch)
        for column in (VALUE, LOW, HIGH):
            header.setSectionResizeMode(
                column, QtWidgets.QHeaderView.ResizeToContents)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.currentItemChanged.connect(self._show_in_model)
        layout.addWidget(self.tree, 1)

        row = QtWidgets.QHBoxLayout()
        for text, tip, action in (
            ("All", "Check every dimension", lambda: self._check_all(True)),
            ("None", "Uncheck every dimension", lambda: self._check_all(False)),
            ("Add related", "Also check the dimensions of the features that "
             "use the checked ones, or that they depend on.\nPress again to reach further", self._add_related),
        ):
            button = QtWidgets.QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, act=action: act())
            row.addWidget(button)
        layout.addLayout(row)
        self.hint = note("")
        layout.addWidget(self.hint)

        form = QtWidgets.QFormLayout()
        self.percent = QtWidgets.QSpinBox()
        self.percent.setRange(1, 90)
        self.percent.setValue(DEFAULT_PERCENT)
        self.percent.setPrefix("\u00b1")
        self.percent.setSuffix(" %")
        self.percent.setToolTip(
            "Sets the limits of all the dimensions. Angles use half that "
            "figure, in degrees.\nDouble-click a limit in the list to change "
            "only that one.")
        self.percent.valueChanged.connect(self._apply_percent)
        self.percent_label = QtWidgets.QLabel("Change each one by")
        form.addRow(self.percent_label, self.percent)

        self.steps = QtWidgets.QSpinBox()
        self.steps.setRange(2, 50)
        self.steps.setValue(DEFAULT_STEPS)
        self.steps.setToolTip("Values tried between the two limits")
        self.steps.valueChanged.connect(self._update)
        self.steps_label = QtWidgets.QLabel("Values per dimension")
        form.addRow(self.steps_label, self.steps)

        self.samples = QtWidgets.QSpinBox()
        self.samples.setRange(10, MAX_VARIATIONS)
        self.samples.setValue(DEFAULT_SAMPLES)
        self.samples.valueChanged.connect(self._update)
        self.samples_label = QtWidgets.QLabel("Combinations")
        form.addRow(self.samples_label, self.samples)
        layout.addLayout(form)

        self.live_view = QtWidgets.QCheckBox("Show each variation in 3D (slower)")
        layout.addWidget(self.live_view)

        self.estimate = note("")
        layout.addWidget(self.estimate)

        self.start_button = QtWidgets.QPushButton("Start test")
        self.start_button.setMinimumHeight(32)
        # Deferred: accept() deletes the panel, and this button with it
        self.start_button.clicked.connect(
            lambda: QtCore.QTimer.singleShot(0, self.accept))
        layout.addWidget(self.start_button)

    def _fill_tree(self):
        groups = {}
        for p in self.params:
            group = groups.get(p.source_name)
            if group is None:
                group = QtWidgets.QTreeWidgetItem(
                    self.tree, [group_label(self.doc, p.source_name)])
                group.setFlags(QtCore.Qt.ItemIsEnabled
                               | QtCore.Qt.ItemIsSelectable
                               | QtCore.Qt.ItemIsUserCheckable
                               | QtCore.Qt.ItemIsAutoTristate)
                group.setFirstColumnSpanned(True)
                groups[p.source_name] = group
            item = QtWidgets.QTreeWidgetItem(group)
            item.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable
                          | QtCore.Qt.ItemIsUserCheckable
                          | QtCore.Qt.ItemIsEditable)
            item.setData(NAME, PARAM, p.id)
            item.setText(NAME, readable_name(p, self.doc))
            item.setToolTip(NAME, p.label)
            item.setText(VALUE, f"{number(p.value)} {p.unit}".strip())
            for column in (LOW, HIGH):
                item.setToolTip(column, "Double-click to change this limit")
            self.items[p.id] = item
            self._set_limits(p.id, *default_range(p.value, p.unit, DEFAULT_PERCENT))
            # A 0 is usually an alignment, not a size: only on request
            item.setCheckState(NAME, QtCore.Qt.Checked if p.value
                               else QtCore.Qt.Unchecked)
            if not p.value:
                item.setToolTip(NAME, f"{p.label}\nNot checked because it is 0")
        self.tree.expandAll()

    # --- Tree ---

    def _set_limits(self, param_id, low, high):
        self.limits[param_id] = (low, high)
        item = self.items[param_id]
        blocked = self.tree.blockSignals(True)
        item.setText(LOW, number(low))
        item.setText(HIGH, number(high))
        self.tree.blockSignals(blocked)

    def _item_changed(self, item, column):
        if self._loading:
            return
        param_id = item.data(NAME, PARAM)
        if param_id and column in (LOW, HIGH):
            low, high = self.limits[param_id]
            try:
                value = float(item.text(column).replace(",", "."))
            except ValueError:
                value = None
            if value is not None:
                new = (value, high) if column == LOW else (low, value)
                if new[0] < new[1]:
                    low, high = new
            self._set_limits(param_id, low, high)  # Also discards bad text
        self._update()

    def _show_in_model(self, item, _previous=None):
        if item is None or self._loading:
            return
        param_id = item.data(NAME, PARAM) or item.child(0).data(NAME, PARAM)
        source = next(p.source_name for p in self.params if p.id == param_id)
        select_object(self.doc.Name, source)

    def _filter(self, text):
        words = text.lower().split()
        for i in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(i)
            visible = 0
            for j in range(group.childCount()):
                item = group.child(j)
                name = f"{group.text(NAME)} {item.text(NAME)}".lower()
                match = all(word in name for word in words)
                item.setHidden(not match)
                visible += match
            group.setHidden(not visible)

    def _checked_ids(self):
        return [p.id for p in self.params
                if self.items[p.id].checkState(NAME) == QtCore.Qt.Checked]

    def _set_checked(self, param_ids):
        blocked = self.tree.blockSignals(True)
        for param_id, item in self.items.items():
            item.setCheckState(NAME, QtCore.Qt.Checked if param_id in param_ids
                               else QtCore.Qt.Unchecked)
        self.tree.blockSignals(blocked)
        self.tree.viewport().update()
        self._update()

    def _check_all(self, checked):
        """Check or uncheck the dimensions that the search leaves visible."""
        ids = set(self._checked_ids())
        for param_id, item in self.items.items():
            if not item.isHidden():
                (ids.add if checked else ids.discard)(param_id)
        self._set_checked(ids)

    def _add_related(self):
        ids = set(self._checked_ids())
        related = find_related_parameters(
            build_graph(self.doc), self.params, ids, depth=1)
        self._set_checked(ids | {p.id for p, _, _ in related if p.value})

    def _check_selected_features(self):
        """Check only the features selected in the model, if there are any."""
        names = set()
        pending = [obj for obj in Gui.Selection.getSelection(self.doc.Name)]
        while pending:
            obj = pending.pop()
            if obj.Name in names:
                continue
            names.add(obj.Name)
            pending.extend(getattr(obj, "Group", []))
            pending.extend(dep for dep in obj.OutList
                           if dep.TypeId == "Sketcher::SketchObject")
        ids = {p.id for p in self.params if p.source_name in names and p.value}
        if ids:
            self._set_checked(ids)
        return bool(ids)

    # --- Settings ---

    def _mode(self):
        return self.mode_combo.currentData()

    def _apply_percent(self, percent):
        for p in self.params:
            self._set_limits(p.id, *default_range(p.value, p.unit, percent))
        self._update()

    def _ranges(self):
        by_id = {p.id: p for p in self.params}
        return [ParameterRange(pid, *self.limits[pid], self.steps.value(),
                               by_id[pid].unit) for pid in self._checked_ids()]

    def _size(self):
        ranges = self._ranges()
        if not ranges:
            return 0
        return estimate_space_size(ranges, self._mode(), self.samples.value())

    def _update(self, *_args):
        """Show only the options of the chosen test, and its size."""
        if self._loading:
            return
        mode = self._mode()
        self.mode_note.setText(MODES[self.mode_combo.currentIndex()][2])
        limits = mode != "levels"
        self.tree.setColumnHidden(LOW, not limits)
        self.tree.setColumnHidden(HIGH, not limits)
        for widget in (self.percent, self.percent_label):
            widget.setVisible(limits)
        for widget in (self.steps, self.steps_label):
            widget.setVisible(mode in ("oat", "factorial"))
        for widget in (self.samples, self.samples_label):
            widget.setVisible(mode == "random")

        size, checked = self._size(), len(self._checked_ids())
        if not self.params:
            text = ("This model has no dimensions to vary. Imported geometry "
                    "(STEP, meshes) has none.")
        elif not checked:
            text = "Check at least one dimension."
        elif size > MAX_VARIATIONS:
            text = (f"<b>{size:,} tests are too many</b> (the limit is "
                    f"{MAX_VARIATIONS:,}). Check fewer dimensions or choose "
                    "another kind of test.")
        else:
            text = (f"<b>{plural(size, 'test')}</b> with "
                    f"{plural(checked, 'dimension')}")
            if self._seconds:
                text += f", about {duration(size * self._seconds)}"
            text += ". Your model will not be modified."
        self.estimate.setText(text)
        self.start_button.setEnabled(0 < size <= MAX_VARIATIONS)

    def _config_path(self):
        if not self.doc.FileName:
            return None
        return os.path.splitext(self.doc.FileName)[0] + "_robustness_config.json"

    def _config(self):
        checked = set(self._checked_ids())
        return {
            "version": CONFIG_VERSION,
            "mode": self._mode(),
            "percent": self.percent.value(),
            "steps": self.steps.value(),
            "n_samples": self.samples.value(),
            "seconds_per_test": self._seconds,
            "parameters": [{
                "id": p.id,
                "included": p.id in checked,
                "value": p.value,
                "min": self.limits[p.id][0],
                "max": self.limits[p.id][1],
            } for p in self.params],
        }

    def _save_config(self, config):
        path = self._config_path()
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
        except OSError as exc:
            App.Console.PrintWarning(
                f"[DesignProof] The settings could not be saved: {exc}\n")

    def _load_config(self):
        """Recover the settings of the last test. Returns True if there are."""
        path = self._config_path()
        if not path or not os.path.exists(path):
            return False
        try:
            with open(path, encoding="utf-8") as f:
                config = json.load(f)
            saved = {entry["id"]: entry for entry in config["parameters"]}
            mode = self.mode_combo.findData(config.get("mode", "oat"))
            self.mode_combo.setCurrentIndex(max(mode, 0))
            self.percent.setValue(int(config.get("percent", DEFAULT_PERCENT)))
            first = next(iter(saved.values()), {})
            self.steps.setValue(int(config.get(
                "steps", first.get("steps", DEFAULT_STEPS))))
            self.samples.setValue(int(config.get("n_samples", DEFAULT_SAMPLES)))
            self._seconds = config.get("seconds_per_test")

            old_angles = config.get("version", 1) < 2
            for p in self.params:
                entry = saved.get(p.id)
                if entry is None or (old_angles and p.unit == "deg"):
                    continue
                self.items[p.id].setCheckState(
                    NAME, QtCore.Qt.Checked if entry.get("included", True)
                    else QtCore.Qt.Unchecked)
                low, high = float(entry["min"]), float(entry["max"])
                # If the dimension has changed since, its limits are stale
                same = abs(entry.get("value", p.value) - p.value) < 1e-6
                if same and low < high:
                    self._set_limits(p.id, low, high)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            App.Console.PrintWarning(
                f"[DesignProof] The saved settings could not be read: {exc}\n")
            return False
        return True

    # --- Task panel interface ---

    def accept(self):
        """Called when the test button is pressed."""
        if not 0 < self._size() <= MAX_VARIATIONS:
            return False
        ranges = self._ranges()
        nominal = {r.param_id: p.value for r in ranges
                   for p in self.params if p.id == r.param_id}
        config, live_view = self._config(), self.live_view.isChecked()
        self._save_config(config)
        clear_selection()
        Gui.Control.closeDialog()  # Deletes the widgets of the panel

        from .analysis_dialog import run_analysis
        seconds = run_analysis(
            self.doc, ranges, {p.id: p for p in self.params}, config["mode"],
            config["n_samples"], nominal, live_view)
        if seconds:
            self._save_config(dict(config, seconds_per_test=seconds))
        return True

    def reject(self):
        clear_selection()
        Gui.Control.closeDialog()
        return True

    def getStandardButtons(self):
        # The start button is in the panel. Renaming the standard one needs a
        # reference to a widget created by FreeCAD, which PySide keeps after
        # the panel is closed and can later confuse with another widget.
        return QtWidgets.QDialogButtonBox.Cancel


def show_panel():
    panel = ParameterPanel()
    Gui.Control.showDialog(panel)
    return panel
