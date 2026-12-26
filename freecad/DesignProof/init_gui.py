# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.

import FreeCADGui as Gui

from . import __version__
from .resources import asIcon


class DesignProofWorkbench(Gui.Workbench):
    MenuText = "DesignProof"
    ToolTip = f"Proof-test your parametric CAD models (v{__version__})"
    Icon = asIcon("workbench")

    def Initialize(self):
        try:
            from .ui.commands import (
                CmdDimensionMap, CmdModelMetrics, CmdTestModel
            )

            Gui.addCommand("DesignProof_TestModel", CmdTestModel())
            Gui.addCommand("DesignProof_DimensionMap", CmdDimensionMap())
            Gui.addCommand("DesignProof_ModelMetrics", CmdModelMetrics())

            commands = ["DesignProof_TestModel", "DesignProof_DimensionMap",
                        "DesignProof_ModelMetrics"]
            self.appendToolbar("DesignProof", commands)
            self.appendMenu("DesignProof", commands)
        except Exception as exc:
            import FreeCAD as App

            App.Console.PrintError(
                f"[DesignProof] Initialize error: {exc}\n"
            )

    def Activated(self):
        pass

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"


Gui.addWorkbench(DesignProofWorkbench())
