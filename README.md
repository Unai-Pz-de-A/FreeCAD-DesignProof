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

### Choose what to test
Every dimension of the model, grouped by feature. The default settings are enough to start.

![Test Model panel](Resources/screenshots/01_test_panel.png)

### See what breaks it
The dimensions that cause problems come first, with the range of values that can be used safely.

![Results of a test](Resources/screenshots/02_results.png)

### Know what to repair
What fails first, for which values, and what you can do about it.

![Problems found in a test](Resources/screenshots/07_problems.png)

### See how much change it withstands
With all the dimensions changing at once.

![Results with all dimensions at once](Resources/screenshots/03_all_at_once.png)

### Find the dimensions that hold the design
Each circle is a dimension, and its size is how much of the part it moves.

![Dimension map](Resources/screenshots/05_dimension_map.png)

Point at one to see it in the model, with the faces that it moves in orange.

![A dimension highlighted in the 3D view](Resources/screenshots/06_dimension_in_3d.png)

### Model metrics
![Model metrics window](Resources/screenshots/04_model_metrics.png)

## Features

- **Automatic parameter detection** -- Sketch constraints (Distance, DistanceX, DistanceY, Radius, Diameter, Angle), feature dimensions (Extrusion, Pad, Pocket, Revolution, Groove, Fillet, Chamfer, Hole, Draft, Thickness, patterns), primitives (boxes, cylinders, cones, spheres, ellipsoids, tori and prisms), and the spreadsheet cells with an alias, VarSet and PropertyBag variables that drive the model.
- **Four kinds of test** -- One dimension at a time, all at once, random combinations, and every combination.
- **Dimension map** -- Which dimensions the design depends on, how they relate to each other and where they are in the model.
- **One panel** -- Search the dimensions, change them all by the same percentage or set the limits of each one. The settings are saved next to the model and recovered the next time.
- **Safe ranges** -- How far each dimension can move before something fails, or how much each one affects the success rate.
- **Causes and advice** -- The first feature that fails, why it fails and how to repair it: fillets that do not fit, lost edges and faces, sketches without a solution, redundant or broken constraints...
- **Solutions tried on the model** -- The largest fillet or chamfer that works, and the constraint that keeps a sketch from adapting.
- **Design intent hint** -- Flags variations that regenerate but end up with a different topology.
- **Results linked to the model** -- Select a dimension or a feature in the results to find it in the 3D view.
- **Model metrics** -- Features and dependencies, cyclomatic complexity, degree entropy, maximum depth, faces, edges and vertices, and under-constrained sketches.
- **CSV report generation** -- Export detailed results for further analysis.
- **Robustness rating** -- EXCELLENT (>=90%), GOOD (>=70%), MODERATE (>=50%), POOR (>=25%), CRITICAL (<25%).

## How it works

In the default test, **One dimension at a time** (OAT), each parameter is varied independently while all others remain at their nominal values. For each parameter, the tool generates evenly spaced values between a configured minimum and maximum (e.g., +/-30% of the original value in 5 steps). After each change, FreeCAD recomputes the model and DesignProof checks every feature for errors. The **success rate** is the percentage of variations that regenerate without errors.

The analysis runs on a temporary copy of the document, so your model is never modified. Each variation ends in one of three states. The window and the CSV file use different words for them:

- **Passed** (`PASS`) -- Every feature regenerates and the resulting parts are valid.
- **Invalid shape** (`WARNING`) -- The model regenerates, but the final shape does not pass FreeCAD's validity check, or the part has a different number of solids because it split into pieces.
- **Failed** (`FAIL`) -- A feature fails, a value is rejected, or a part disappears or collapses to zero volume.

This approach isolates the effect of each parameter, making it straightforward to pinpoint which dimensions and features are fragile. It does not find failures that only appear when several dimensions change together. For that, use one of the other tests:

- **Every combination** (full factorial) -- Every combination of the chosen values, plus the original model. Select only the functional dimensions that are likely to change, with realistic ranges.
- **Random combinations** (random sampling) -- A random subset of those combinations.
- **All dimensions at once** (robustness curve) -- Varies all the parameters at once by ±1%, 5%, 10%, 30%, 50% and 80%, and reports the success rate at each step. It uses a two-level fractional factorial design, with at most 128 variations per step for up to 127 parameters.

### Dimension map

The dependency tree alone does not tell which dimensions matter: all the dimensions of a sketch have the same dependencies, although one may move half the part and another nothing. So the map measures it. It changes each dimension by 1% (0.5° for angles) on a temporary copy, recomputes, and compares every face and sketch with the original.

- **Size of the circle** -- Percentage of the surface of the part whose faces move. A face that only gets longer or shorter does not count.
- **Features** -- Those whose own geometry changes, not all the ones that come later in the tree.
- **Breaks** -- The model does not survive a change of 1% or 0.1% in either direction.

It describes small changes around the current values. For big ones, use **Test Model**.

## Methodology

| Source | What DesignProof uses |
|--------|-----------------------|
| Aranburu et al. (2022) | Success rate = scenarios that regenerate / total scenarios. Full factorial over functional dimensions, including the original model. Regeneration time. Reporting design intent separately from regeneration. |
| Nerenst et al. (2023) | All dimensions at once: variation steps, two-level fractional factorial design and success rate per step. |
| Company et al. (2025) | Checking geometry validity as well as regeneration, and counting the free degrees of freedom of the sketches. |
| Davis (2014) | Cyclomatic complexity of graphs with several inputs and outputs. |

What differs from the papers, or does not come from them:

- **One dimension at a time, the safe ranges and the rating labels** (Excellent to Critical) are DesignProof's own. The rating is only a guide: the same model gets a different one depending on the kind of test and the ranges.
- **Design intent** was checked by hand in Aranburu et al. DesignProof only compares the number of solids, faces, edges and vertices with the original. A change is a reason to look at that variation, not proof of an error, and some losses of intent (e.g. a hole that stops being concentric) do not change the topology.
- **Silent failures**, in which nothing fails but the geometry is wrong, are what Otto and Mandorli (2024) call type II dormant deficiencies. DesignProof detects some of them: invalid shapes, parts in pieces, features that stop having an effect and changes in the number of faces or edges. Whether the result is still the part you want is for you to judge.
- **Invalid shapes** are reported as WARNING and do not count as a success. Aranburu et al. count system warnings as successes.
- **Angles** vary by half the percentage, in degrees (30% is ±15°). Nerenst et al. apply the percentage to every dimension.
- **The dimension map** is DesignProof's own.
- **Graph metrics** are not comparable with Table 2 of Aranburu et al., which does not give the formulas for Li entropy and average node connectivity.
- **Edge names** -- FreeCAD 1.1 can rename the edges of a model during its first recomputes after editing or opening it, which can break a fillet on its own. DesignProof first recomputes the copy until the names are stable, so that this is not blamed on a dimension. Long feature trees need more passes.
- **Models with errors** -- features that already fail in the original model are listed as a warning and left out of the count. Repair them before trusting the results.
- **The cause of a failure** is the first feature that fails, not the ones that fail because of it. The advice is a place to start, and a repair can uncover the next problem. In a model that already had errors, the success rate can even go down at first, because FreeCAD did not recompute what came after the error.
- **Solutions** are looked for when the tests finish, only in *One dimension at a time*. In a large model with many failures they can take almost as long as the tests, and you can stop them without losing the results. They are tried on the copy, never applied to your model, and only tell whether it regenerates: check that the part is still the one you want.
- **Lost features** -- a variation that passes with a feature that no longer adds or removes material (such as a pocket that misses the part) is flagged with the name of that feature.
- **Drawings, CAM and FEM** objects use the part but are not part of the model. Their errors do not count.
- **Impossible combinations** count as failures, as in Aranburu et al. The success rate is best used to compare versions of the same model with the same parameters and ranges.

## Usage

1. Open a parametric model (`.FCStd`) and switch to the **DesignProof** workbench.
2. Click **Test Model**. To test only part of the model, select those features first.
3. Click **Start test**. The default settings change each dimension by ±30%, one at a time.
4. Read the results:
   - **Dimensions** -- The safe range of each dimension or how much it influences the result, depending on the kind of test.
   - **How much it withstands** -- Tests that pass at each level of change (only in *All dimensions at once*).
   - **Problems** -- What fails, when, and what you can do. Select a row to find the feature in the model.
   - **All tests** -- Each test with its values. By default, only those to review.
5. Repair the model and click **Test again**.

You can keep working in FreeCAD with the results open. The full table is saved as a CSV file in a `results` folder next to the model.

In the panel:

- **Double-click a limit** in the From and To columns to change only that one. **Change each one by** sets all of them again.
- **Add related** also checks the dimensions of the features connected to the checked ones. Press it again to reach further.
- Dimensions with a value of 0 are not checked at first.
- Sketch dimensions without a name show the number they have in the Sketcher, such as *Radius (4)*. Give them a name in the sketch to recognize them more easily.

To see which dimensions matter most, click **Dimension Map**. It measures them one by one, which takes about as long as recomputing the model once per dimension.

- **Point at a circle**, or at a row of the list, to see that dimension in the model. The features that change with it are framed in orange, and the dimensions it depends on have a dotted outline.
- **Click it** to keep it selected while you turn the model.
- **Ctrl + mouse wheel** zooms the map, and dragging moves it.

### Toolbar commands

| Command | Description |
|---------|-------------|
| Test Model | Choose what to vary and test the model |
| Dimension Map | Which dimensions the design depends on, and where they are |
| Model Metrics | Complexity, loose sketches and dependencies between features |

### Headless usage

`scripts/designproof_score.py` tests a model without the interface and writes the results as JSON, for batches of models or continuous integration:

```bash
DESIGNPROOF_MODEL=part.FCStd DESIGNPROOF_OUT=part.json freecadcmd scripts/designproof_score.py
```

The options are described at the top of the script. To build your own analysis, use the modules directly:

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
| Bracket (Rookies060) | PartDesign | 27 | 109 | 76.1% | 2 | GOOD |
| Flange (Rookies062) | PartDesign | 16 | 65 | 95.4% | 0 | EXCELLENT |
| Lever (Rookies063) | PartDesign | 22 | 89 | 77.5% | 6 | GOOD |
| Part (Rookies064) | Part WB | 23 | 93 | 95.7%* | 0 | EXCELLENT |
| TestModel | PartDesign | 8 | 33 | 93.9% | 0 | EXCELLENT |

All dimensions at once (robustness curve), success rate at each level:

| Model | ±1% | ±5% | ±10% | ±30% | ±50% | ±80% |
|-------|-----|-----|------|------|------|------|
| Bracket | 91.4% | 18.8% | 3.1% | 0% | 0% | 0% |
| Flange | 100% | 79.7% | 75.0% | 55.5% | 35.2% | 16.4% |
| Lever | 100% | 39.8% | 24.2% | 6.2% | 3.1% | 1.6% |
| TestModel | 100% | 100% | 100% | 31.2% | 28.1% | 10.9% |

\* One sketch of this model already fails in the original file. DesignProof reports it, and the model has no useful curve until that sketch is repaired.

Version 0.1.3 reported 100% for the first four models. Those figures were wrong, see the [changelog](CHANGELOG.md).

The Rookies models come from the FreeCAD Rookies series by Paulo Ferreira 3D (GrabCAD). The table was measured on FreeCAD 1.1.3; on 26.3 the success rates of the first table are the same and those of the second differ by up to 6 points. The automated tests pass on both versions, on Windows. Not yet tested on Linux or macOS -- feedback is welcome.

## Known limitations

- Only detects dimensional parameters. Fillets and chamfers from the Part workbench, wedges and the angles of primitives are not covered. Booleans, enumerations, and placement parameters are not yet supported.
- Dimensions driven by an expression are skipped: vary the spreadsheet cell or VarSet variable that drives them instead. Parameters in external files are not detected.
- An analysis is limited to 10,000 variations, which **Every combination** reaches quickly (exponential growth).
- Fillet and Chamfer features are commonly the most sensitive to parameter changes -- in the test set used, they account for most regeneration failures.
- A variation that breaks a fillet can be reported as Failed in one run and as Invalid shape in the next. Neither counts as a success, so the success rate does not change.

## Roadmap

DesignProof answers one question: **does this design survive a change?** Next steps:

- **Why it breaks and how to fix it** -- Fragile references, redundant constraints and weak sketches, with a suggestion for each one
- **Your own requirements** -- Limits that must hold in every variation, such as a clearance, a wall or a mass
- **Beyond regenerating** -- Whether the part can still be manufactured, and the assembly still fits, when a dimension changes
- **Reports and batches** -- A report to share, and many models at once

Checks of a single state of the model are already covered by other addons, such as [DFM](https://github.com/ryankembrey/FreeCAD-DFM-Workbench) for manufacturability and [ClashCheck](https://github.com/MoheyElbaz/FreeCAD-ClashCheck) for interferences. DesignProof aims to work with them, not to repeat them.

All ideas are welcome -- open an [issue](https://github.com/Unai-Pz-de-A/FreeCAD-DesignProof/issues) or see [Contributing](#contributing) below.

## References

- Aranburu, A., Cotillas, M., Justel, D., Contero, M., & Camba, J. D. (2022). *"How Does the Modeling Strategy Influence Design Optimization and the Automatic Generation of Parametric Geometry Variations?"* Computer-Aided Design, 151, 103364. [DOI: 10.1016/j.cad.2022.103364](https://doi.org/10.1016/j.cad.2022.103364) ([open access](http://hdl.handle.net/10251/195703))

- Nerenst, T. B., Ebro, M., Nielsen, M. H., Eifler, T., & Nielsen, K. L. (2023). *"Parametric CAD Modeling: New Principles for Robust Sketch Constraints."* Computer-Aided Design & Applications, 20(1), 56-81. [PDF](https://www.cad-journal.net/files/vol_20/CAD_20(1)_2023_56-81.pdf)

- Company, P., Contero, M., Camba, J. D., Aranburu, A., & Justel, D. (2025). *"A Hierarchical Multilevel Modeling Framework for the Creation of High-Quality Solid Models in Parametric Feature-Based CAD Systems."* Computer-Aided Design & Applications, 22(2), 229-244. [DOI: 10.14733/cadaps.2025.229-244](https://doi.org/10.14733/cadaps.2025.229-244)

- Otto, H. E., & Mandorli, F. (2024). *"Dormant deficiency: a novel concept to direct cause-effect CAD model analysis."* Research in Engineering Design, 35, 43-71. [DOI: 10.1007/s00163-023-00423-5](https://doi.org/10.1007/s00163-023-00423-5)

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
