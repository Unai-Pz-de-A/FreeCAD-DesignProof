<!-- SPDX-License-Identifier: LGPL-2.1-or-later -->
<!-- SPDX-FileNotice: Part of the DesignProof addon. -->

# DesignProof - FreeCAD Workbench

Proof-test your parametric CAD models before they reach the shop floor.

DesignProof is a FreeCAD workbench that systematically varies the dimensional parameters of a model and checks whether FreeCAD can successfully regenerate the geometry. It identifies fragile features, quantifies model robustness, and helps you build parametric models that actually work across their intended design range.

Based on published research on the robustness of parametric models, mainly [Aranburu et al. (2022) and Nerenst et al. (2023)](#references). See [Methodology](#methodology) for what is taken from each paper and what is not.

## Installation

### From the Addon Manager (recommended)

Open FreeCAD, go to **Edit > Preferences > Addon Manager**, search for **DesignProof**, and click Install.

### Manual installation

Clone or download this repository and copy its contents into a `DesignProof` folder inside your FreeCAD Mod directory (so that `package.xml` ends up at `<Mod>/DesignProof/package.xml`):

- **Windows**: `%APPDATA%/FreeCAD/Mod/DesignProof/`
- **Linux**: `~/.FreeCAD/Mod/DesignProof/`
- **macOS**: `~/Library/Preferences/FreeCAD/Mod/DesignProof/`

Restart FreeCAD. The workbench will appear in the workbench selector.

### Requirements

- FreeCAD 1.1 or later (PySide6 / Qt6)
- Python 3.11 or later
- No external Python dependencies

## Screenshots

### Parameter Detection
Configure which parameters to vary, set custom ranges or use preset margins, and choose the variation mode.

![Parameter detection panel](Resources/screenshots/01_param_panel.jpg)

### Running Analysis
The analysis runs variation by variation, showing real-time progress over the 3D model.

![Analysis in progress](Resources/screenshots/02_analysis_running.jpg)

### Analysis Results
Results dialog with robustness rating, success rate, and detailed per-variation breakdown. Export to CSV for further analysis.

![Analysis results dialog](Resources/screenshots/03_analysis_results.jpg)

### Model Metrics
Standalone dependency analysis with complexity metrics (degree entropy, cyclomatic complexity, graph density) and full feature dependency table.

![Model metrics dialog](Resources/screenshots/04_model_metrics.jpg)

### Full Workflow
![DesignProof workflow demo](https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/releases/download/v0.1.2/05_workflow_demo.gif)

## Features

- **Automatic parameter detection** -- Sketch constraints (Distance, DistanceX, DistanceY, Radius, Diameter, Angle), feature dimensions (Extrusion, Pad, Pocket, Revolution, Groove, Fillet, Chamfer, Hole, Draft, Thickness, patterns), primitives (boxes, cylinders, cones, spheres, ellipsoids, tori and prisms), and the spreadsheet cells with an alias, VarSet and PropertyBag variables that drive the model.
- **Four variation modes** -- One-at-a-Time (OAT), Full Factorial, Random Sampling, and Robustness Curve.
- **Interactive GUI** -- Parameter table with editable ranges, preset margins (+/-10%, 20%, 30%, 50%), save/load configuration as JSON.
- **Robust ranges** -- How far each dimension can move before something fails, or how much each one affects the success rate.
- **Design intent hint** -- Flags variations that regenerate but end up with a different topology.
- **Results dialog** -- Four tabs: Variations, Robustness, Failure Analysis, and Model Metrics.
- **Model metrics** -- Features and dependencies, cyclomatic complexity, degree entropy, maximum depth, faces, edges and vertices, and under-constrained sketches.
- **CSV report generation** -- Export detailed results for further analysis.
- **Robustness rating** -- EXCELLENT (>=90%), GOOD (>=70%), MODERATE (>=50%), POOR (>=25%), CRITICAL (<25%).

## How it works

In the default **OAT (One-at-a-Time)** mode, each parameter is varied independently while all others remain at their nominal values. For each parameter, the tool generates evenly spaced values between a configured minimum and maximum (e.g., +/-30% of the original value in 5 steps). After each change, FreeCAD recomputes the model and DesignProof checks every feature for errors. The **success rate** is the percentage of variations that regenerate without errors.

The analysis runs on a temporary copy of the document, so your model is never modified. Each variation ends in one of three states:

- **PASS** -- Every feature regenerates and the resulting parts are valid.
- **WARNING** -- The model regenerates, but the final shape does not pass FreeCAD's validity check.
- **FAIL** -- A feature fails, a value is rejected, or a part disappears or collapses to zero volume.

This approach isolates the effect of each parameter, making it straightforward to pinpoint which dimensions and features are fragile. It does not find failures that only appear when several dimensions change together. For that, use one of the other modes:

- **Full Factorial** -- Every combination of the chosen values, plus the original model. Select only the functional dimensions that are likely to change, with realistic ranges.
- **Random Sampling** -- A random subset of those combinations.
- **Robustness Curve** -- Varies all the parameters at once by ±1%, 5%, 10%, 30%, 50% and 80%, and reports the success rate at each step. It uses a two-level fractional factorial design, with at most 128 variations per step for up to 127 parameters.

## Methodology

| Source | What DesignProof uses |
|--------|-----------------------|
| Aranburu et al. (2022) | Success rate = scenarios that regenerate / total scenarios. Full factorial over functional dimensions, including the original model. Regeneration time. Reporting design intent separately from regeneration. |
| Nerenst et al. (2023) | Robustness Curve mode: variation steps, two-level fractional factorial design and success rate per step. |
| Company et al. (2025) | Checking geometry validity as well as regeneration, and counting the free degrees of freedom of the sketches. |
| Davis (2014) | Cyclomatic complexity of graphs with several inputs and outputs. |

What differs from the papers, or does not come from them:

- **OAT mode, the robust ranges and the rating labels** (EXCELLENT to CRITICAL) are DesignProof's own. The rating is only a guide: the same model gets a different one depending on the mode and the ranges.
- **Design intent** was checked by hand in Aranburu et al. DesignProof only compares the number of solids, faces, edges and vertices with the original. A change is a reason to look at that variation, not proof of an error, and some losses of intent (e.g. a hole that stops being concentric) do not change the topology.
- **Invalid shapes** are reported as WARNING and do not count as a success. Aranburu et al. count system warnings as successes.
- **Angles** vary by half the percentage, in degrees (30% is ±15°). Nerenst et al. apply the percentage to every dimension.
- **Graph metrics** are not comparable with Table 2 of Aranburu et al., which does not give the formulas for Li entropy and average node connectivity.
- **Edge names** -- FreeCAD 1.1 can rename the edges of a model during its first recomputes after editing or opening it, which can break a fillet on its own. DesignProof first recomputes the copy until the names are stable, so that this is not blamed on a dimension. Long feature trees need more passes.
- **Models with errors** -- features that already fail in the original model are listed as a warning and left out of the count. Repair them before trusting the results.
- **Lost features** -- a variation that passes with a feature that no longer adds or removes material (such as a pocket that misses the part) is flagged with the name of that feature.
- **Drawings, CAM and FEM** objects use the part but are not part of the model. Their errors do not count.
- **Impossible combinations** count as failures, as in Aranburu et al. The success rate is best used to compare versions of the same model with the same parameters and ranges.

## Usage

1. Open a parametric model (`.FCStd`) in FreeCAD.
2. Switch to the **DesignProof** workbench.
3. Click **Detect Parameters** to scan the model and configure variation ranges.
4. Adjust ranges or use a preset margin, select the variation mode, then click OK.
5. The analysis runs with a progress dialog. Results are presented in four tabs:
   - **Variations** -- Every parameter combination and its result.
   - **Robustness** -- Robust range of each parameter, robustness curve or parameter effects, depending on the mode.
   - **Failure Analysis** -- Which parameters and features cause failures.
   - **Model Metrics** -- Complexity and dependency metrics.
6. Use **Model Metrics** from the toolbar for standalone dependency analysis.

### Toolbar commands

| Command | Description |
|---------|-------------|
| Detect Parameters | Scan model, configure ranges and variation mode |
| Run Analysis | Execute variation test with progress dialog |
| Model Metrics | View dependency graph and complexity metrics |

### Headless usage

DesignProof can also be used from FreeCAD's command line (`FreeCADcmd`) for batch processing:

```python
import sys
import FreeCAD as App

# Adjust this path to the root of your DesignProof install
sys.path.insert(0, "/path/to/FreeCAD-DesignProof")
doc = App.openDocument("model.FCStd")

from freecad.DesignProof.core.parameter_detector import detect_parameters
from freecad.DesignProof.core.variation_engine import (
    default_range, generate_variations, ParameterRange,
)
from freecad.DesignProof.core.recompute_tester import run_on_copy

params = detect_parameters(doc)
ranges = [ParameterRange(p.id, *default_range(p.value, p.unit, pct=30), steps=5)
          for p in params if p.value != 0]
nominal = {p.id: p.value for p in params}
variations = generate_variations(ranges, mode="oat", nominal_values=nominal)

results = run_on_copy(doc, variations, {p.id: p for p in params})

passed = sum(1 for r in results if r.status == "PASS")
print(f"Success rate: {passed}/{len(results)} ({passed/len(results)*100:.1f}%)")
```

## Validated results

Tested with FreeCAD 1.1.3 on Windows. One dimension at a time (OAT, ±30%, 5 steps):

| Model | Type | Parameters | Variations | Success rate | Warnings | Rating |
|-------|------|-----------|------------|--------------|----------|--------|
| Bracket (Rookies060) | PartDesign | 27 | 109 | 78.0% | 0 | GOOD |
| Flange (Rookies062) | PartDesign | 16 | 65 | 95.4% | 0 | EXCELLENT |
| Lever (Rookies063) | PartDesign | 22 | 89 | 77.5% | 6 | GOOD |
| Part (Rookies064) | Part WB | 23 | 93 | 95.7%* | 0 | EXCELLENT |
| TestModel | PartDesign | 8 | 33 | 93.9% | 0 | EXCELLENT |

All dimensions at once (Robustness Curve), success rate at each level:

| Model | ±1% | ±5% | ±10% | ±30% | ±50% | ±80% |
|-------|-----|-----|------|------|------|------|
| Bracket | 91.4% | 19.5% | 3.1% | 0% | 0% | 0% |
| Flange | 100% | 79.7% | 75.0% | 55.5% | 35.2% | 16.4% |
| Lever | 100% | 39.8% | 24.2% | 6.2% | 3.1% | 1.6% |
| TestModel | 100% | 100% | 100% | 31.2% | 28.1% | 10.9% |

\* One sketch of this model already fails in the original file. DesignProof reports it, and the model has no useful curve until that sketch is repaired.

Version 0.1.3 reported 100% for the first four models. Those figures were wrong, see the [changelog](CHANGELOG.md).

The Rookies models come from the FreeCAD Rookies series by Paulo Ferreira 3D (GrabCAD). Not yet tested on FreeCAD 26.3, Linux or macOS -- feedback is welcome.

## Known limitations

- Only detects dimensional parameters. Fillets and chamfers from the Part workbench, wedges and the angles of primitives are not covered. Booleans, enumerations, and placement parameters are not yet supported.
- Dimensions driven by an expression are skipped: vary the spreadsheet cell or VarSet variable that drives them instead. Parameters in external files are not detected.
- An analysis is limited to 10,000 variations, which Full Factorial mode reaches quickly (exponential growth).
- Fillet and Chamfer features are commonly the most sensitive to parameter changes -- in the test set used, they account for most regeneration failures.

## Roadmap

The goal is for DesignProof to become a comprehensive design verification toolkit. Future directions:

- Geometric validation (self-intersections, degenerate edges)
- Manufacturability checks (wall thickness, draft angles, undercuts)
- Tolerance stack-up analysis
- Assembly verification (interference, clearance)
- Design rule engine (configurable checks)
- Batch processing and HTML/PDF reports

All ideas are welcome -- open an [issue](https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/issues) or see [Contributing](#contributing) below.

## References

- Aranburu, A., Cotillas, M., Justel, D., Contero, M., & Camba, J. D. (2022). *"How Does the Modeling Strategy Influence Design Optimization and the Automatic Generation of Parametric Geometry Variations?"* Computer-Aided Design, 151, 103364. [DOI: 10.1016/j.cad.2022.103364](https://doi.org/10.1016/j.cad.2022.103364) ([open access](http://hdl.handle.net/10251/195703))

- Nerenst, T. B., Ebro, M., Nielsen, M. H., Eifler, T., & Nielsen, K. L. (2023). *"Parametric CAD Modeling: New Principles for Robust Sketch Constraints."* Computer-Aided Design & Applications, 20(1), 56-81. [PDF](https://www.cad-journal.net/files/vol_20/CAD_20(1)_2023_56-81.pdf)

- Company, P., Contero, M., Camba, J. D., Aranburu, A., & Justel, D. (2025). *"A Hierarchical Multilevel Modeling Framework for the Creation of High-Quality Solid Models in Parametric Feature-Based CAD Systems."* Computer-Aided Design & Applications, 22(2), 229-244. [DOI: 10.14733/cadaps.2025.229-244](https://doi.org/10.14733/cadaps.2025.229-244)

- Davis, D. (2014). *"Quantitatively Analysing Parametric Models."* International Journal of Architectural Computing, 12(3), 307-319. [DOI: 10.1260/1478-0771.12.3.307](https://doi.org/10.1260/1478-0771.12.3.307)

## Contributing

This workbench is maintained by [Unai Pz de A](https://github.com/Unai-Pz-de-A), a freelance mechanical design engineer. I'm not a software developer -- I built this with the help of [Claude Code](https://claude.ai/claude-code) to solve a real problem: parametric models that look solid until someone changes a dimension and everything breaks.

**This is my first open-source project.** If I could build it, you can contribute too. Every contribution matters, whether it's:

- Reporting a bug or a model that produces unexpected results
- Testing on Linux or macOS
- Suggesting a new verification feature
- Improving the code, documentation, or translations
- Sharing your test results with different models

Open an [issue](https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/issues) or submit a pull request. No contribution is too small.

## License

[LGPL 2.1](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html)
