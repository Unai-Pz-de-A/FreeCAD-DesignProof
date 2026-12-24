# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
FreeCAD Commands
================
Defines the GUI commands for the DesignProof workbench.
Each command is registered in init_gui.py.
"""

import FreeCAD as App
import FreeCADGui as Gui

from ..resources import asIcon


class CmdTestModel:
    """Command: Choose what to vary and test the model."""

    def GetResources(self):
        return {
            "Pixmap": asIcon("run_analysis"),
            "MenuText": "Test Model",
            "ToolTip": "Change the dimensions of the model and find out which "
                       "ones break it.\nSelect some features first to test only those.",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        from .param_panel import show_panel
        show_panel()


class CmdDimensionMap:
    """Command: Show which dimensions the design depends on."""

    def GetResources(self):
        return {
            "Pixmap": asIcon("dimension_map"),
            "MenuText": "Dimension Map",
            "ToolTip": "See which dimensions the design depends on, and find "
                       "them in the model",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        from .map_dialog import show_map
        show_map()


class CmdModelMetrics:
    """Command: Show model complexity metrics."""

    def GetResources(self):
        return {
            "Pixmap": asIcon("metrics"),
            "MenuText": "Model Metrics",
            "ToolTip": "See how complex the model is and which sketches are "
                       "not fully constrained",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        from .metrics_dialog import show_metrics_dialog
        show_metrics_dialog()
