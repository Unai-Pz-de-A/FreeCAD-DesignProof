<!-- SPDX-License-Identifier: LGPL-2.1-or-later -->

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- Sketch angles were read in radians but written back as degrees, which deformed the model and left it deformed after the analysis.
- The analysis now runs on a temporary copy. The open document is no longer modified.
- Values that FreeCAD rejects or that an expression overrides are reported as FAIL. They used to count as PASS.
- Revolution angles were applied in mm and always rejected.
- Spreadsheet aliases are now detected and varied, as the README stated.
- A loose sketch or plane at the end of the tree no longer makes every variation fail. All final parts are checked, not just the last object.
- Parts that collapse to zero volume are reported as FAIL.
- Each variation starts from the original geometry, so a failure no longer affects the following ones. Each variation is undone as a FreeCAD transaction, which also restores edge references lost in a failure.
- Fillets and chamfers could fail because FreeCAD 1.1 renames edges in the first recomputes of a model, not because of the dimension being tested.
- In files with a CAM job or groups, the stock or the group was measured instead of the part.
- Drawing, CAM and FEM errors no longer count as failures of the model.
- Dimensions of less than 0.0001 mm could stop the analysis with an error.
- Failed variations no longer show the volume of a previous shape.
- The WARNING status (invalid final shape) could never be reported.
- Max Depth now measures the longest dependency chain.
- The button that opens the CSV file works on Linux and macOS.
- The Random Sampling estimate was capped at 100 variations.
- Combinations of several parameters were labelled "(nominal)", and all their parameters were blamed equally for every failure.
- README: wrong DOI for Aranburu et al. (2022). The reference to Otto & Mandorli (2024) was removed because no paper with that title is listed in the CAD'24 proceedings.
- Errors in the task panels with recent PySide6 versions.

### Added

- Results: the **Problems** tab replaces Features. For each problem it shows the first feature that fails, the cause, the values that trigger it and what to do.
- Solutions tried on a copy of the model: the largest fillet or chamfer that works, and the sketch constraint that has to be removed when a sketch has no solution.
- Sketches with redundant or broken constraints, which make FreeCAD ignore changes in their dimensions, are explained with the constraints to delete.
- The text and JSON reports include the same problems, and the CSV file the message from FreeCAD.
- Parts that split into pieces when a dimension changes are reported as Invalid shape, although FreeCAD gives no error.
- `scripts/designproof_score.py`: test a model without the interface, with the results in JSON.
- The version is shown in the tooltip of the workbench.
- **Dimension Map**: how much of the part each dimension moves, measured on a copy of the model, and which features and dimensions depend on it. Pointing at a dimension shows it in the 3D view, with the faces that it moves.
- Parameters from Groove, Fillet, Chamfer, Hole, Draft and Thickness, the second length of Pad and Pocket, and `LengthRev` of Part extrusions.
- Parameters from VarSets, PropertyBags, patterns and primitives of the Part and PartDesign workbenches.
- Warning when the original model already contains features with errors.
- Features that stop adding or removing material without any error are named in the results.
- Limit of 10,000 variations per analysis.
- Robustness Curve mode, after Nerenst et al. (2023): all parameters at once, from ±1% to ±80%.
- Robust range of each parameter (OAT) and effect of each parameter on the success rate (other modes).
- Variations that pass with a different topology from the original are flagged, as a hint that design intent may be lost.
- Metrics: faces, edges and vertices, and under-constrained sketches with their degrees of freedom.
- README: Methodology section, with what comes from each paper and what does not.
- Automated tests: `freecadcmd tests/run_tests.py`.

### Changed

- New interface. **Test Model** replaces Detect Parameters, Run Analysis and Focused Analysis (commands `DesignProof_DetectParameters`, `DesignProof_RunAnalysis` and `DesignProof_FocusedAnalysis`, now `DesignProof_TestModel`):
  - Dimensions are grouped by feature, with readable names and a search box. Wrong limits are rejected instead of being left out of the test without notice.
  - Selecting features before opening the panel tests only those. **Add related** replaces the depth slider of Focused Analysis.
  - Settings are saved and recovered automatically. Files from previous versions still work.
  - Kinds of test described by what they are for, and a time estimate measured on the model itself.
  - Results open with the conclusion and the safe range of each dimension, stay open while you work and select the affected feature in the model.
  - Colors that can be read in light and dark themes.
- Dimensions with a value of 0 are not tested unless you check them.
- Default ranges are now exactly the chosen percentage. The previous minimum margin of 1 mm distorted small dimensions. Angles use a margin in degrees equal to half the percentage everywhere.
- Dimensions that FreeCAD ignores (e.g. the length of a Through All pocket) or that are driven by an expression are no longer listed.
- Full Factorial and Random Sampling also test the original model, as in Aranburu et al. (2022).
- Cyclomatic complexity uses the formula of Davis (2014) for graphs with several inputs and outputs.
- "Li entropy" is now called "Degree entropy", which is what it calculates.
- Metrics no longer count origin axes and planes, so their values differ from previous versions.
- Angle ranges in configuration files saved by previous versions are ignored.

## [0.1.3] - 2026-04-22

### Fixed

- `package.xml`: `<subdirectory>` set to `.` (the addon root). The previous value `freecad/DesignProof` mistakenly pointed to the Python namespace package instead of the addon root.

### Changed

- `package.xml`: `<author>` and `<maintainer>` emails switched to the GitHub noreply address.
- README: clarified manual installation instructions (paths now include the final `DesignProof/` directory).
- README: validation row mentions FreeCAD 1.1 instead of 1.0.2, matching the current `freecadmin` requirement.

## [0.1.2] - 2026-04-22

### Changed

- **Breaking**: Minimum FreeCAD raised to 1.1.0 (Qt6) and minimum Python to 3.11. FreeCAD 1.0.x is no longer supported.
- Migrated GUI from `PySide` to `PySide6`. Qt widgets now live under `QtWidgets` (e.g. `QtWidgets.QDialog` instead of `QtGui.QDialog`).
- Commands renamed to match the addon prefix convention: `DP_*` -> `DesignProof_*` (`DesignProof_DetectParameters`, `DesignProof_RunAnalysis`, `DesignProof_FocusedAnalysis`, `DesignProof_ModelMetrics`).
- Icons and other runtime assets are now loaded via `importlib.resources`, replacing `os.path.join(__file__, ...)` lookups.
- `pyproject.toml` reduced to the upstream Addon Academy stub; PySide6 declared as a dev dependency, `freecad-stubs` version pin removed.
- Screenshots used only in documentation moved from `freecad/DesignProof/Resources/screenshots/` to a top-level `Resources/screenshots/` directory; runtime icons stay under `freecad/DesignProof/Resources/icons/`.
- `CONTRIBUTING.md` moved to `.github/CONTRIBUTING.md`.

### Removed

- Unused `freecad/DesignProof/init.py` stub.
- Workflow demo GIF is no longer committed to the repository; it is distributed as an asset of the v0.1.2 GitHub release.

## [0.1.1] - 2026-04-04

### Changed

- Updated package.xml to comply with Addon Academy requirements (pythonmin, author, freecadmin placement, tags, URLs).
- Updated README: FreeCAD 0.21 requirement changed to FreeCAD 1.0.
- Verified compatibility with FreeCAD 1.1.0.

### Added

- CHANGELOG.md, CONTRIBUTING.md, pyproject.toml, .editorconfig.

## [0.1.0] - 2026-03-30

### Added

- Automatic parameter detection: sketch constraints (Distance, DistanceX, DistanceY, Radius, Diameter, Angle), extrusion properties (LengthFwd, LengthRev), and spreadsheet-driven parameters.
- Three variation modes: One-at-a-Time (OAT), Full Factorial, and Random Sampling.
- Robustness testing engine with pre-existing error filtering.
- Model complexity metrics: feature count, dependency graph density, cyclomatic complexity, Li entropy, maximum depth.
- Interactive GUI: parameter table with editable ranges, preset margins, save/load configuration as JSON.
- Results dialog with three tabs: Variations, Failure Analysis, and Model Metrics.
- CSV report generation with robustness rating (EXCELLENT/GOOD/MODERATE/POOR/CRITICAL).
- Headless mode support via FreeCADcmd for batch processing.
- Validated on 5 models (PartDesign and Part workbench) with FreeCAD 1.0.2.

[0.1.3]: https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/releases/tag/v0.1.3
[0.1.2]: https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/releases/tag/v0.1.2
[0.1.1]: https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/releases/tag/v0.1.1
[0.1.0]: https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/releases/tag/v0.1.0
