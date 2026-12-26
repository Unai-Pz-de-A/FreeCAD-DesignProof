# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Test a model without the interface and write the results as JSON, to use in
scripts, continuous integration or batches of models:

    DESIGNPROOF_MODEL=part.FCStd DESIGNPROOF_OUT=part.json \\
        freecadcmd scripts/designproof_score.py

FreeCAD takes any argument as a file to open, so the options are environment
variables:

    DESIGNPROOF_MODEL   Model to test (required). It is not modified.
    DESIGNPROOF_OUT     File for the results. By default they are printed
                        after a line that says SCORE_JSON.
    DESIGNPROOF_MODE    oat (default), levels, random or factorial.
    DESIGNPROOF_CHANGE  Change of each dimension, in % (default: 30).
    DESIGNPROOF_STEPS   Values of each dimension (default: 5).

The last line is SCORE_OK, or SCORE_ERROR with the reason. Do not use the exit
code: FreeCAD always returns 0.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def score(path, mode="oat", change=30.0, steps=5):
    """Test a model and return its results as a dictionary."""
    import FreeCAD as App
    from freecad.DesignProof import __version__
    from freecad.DesignProof.core.dependency_analyzer import analyze_dependencies
    from freecad.DesignProof.core.parameter_detector import detect_parameters
    from freecad.DesignProof.core.recompute_tester import run_on_copy
    from freecad.DesignProof.core.report_generator import summarize
    from freecad.DesignProof.core.variation_engine import (
        ParameterRange, default_range, generate_variations)

    doc = App.openDocument(path, hidden=True)
    try:
        params = {p.id: p for p in detect_parameters(doc)}
        if not params:
            raise ValueError("the model has no dimensions")
        ranges = [ParameterRange(p.id, *default_range(p.value, p.unit, change),
                                 steps=steps, unit=p.unit)
                  for p in params.values()]
        variations = generate_variations(
            ranges, mode, nominal_values={p.id: p.value for p in params.values()})
        summary = summarize(run_on_copy(doc, variations, params))
        metrics = analyze_dependencies(doc)["metrics"]
    finally:
        App.closeDocument(doc.Name)

    summary["tests"] = summary.pop("total")
    return {
        "designproof": __version__,
        "freecad": ".".join(App.Version()[:3]),
        "model": os.path.basename(path),
        "mode": mode, "change_pct": change, "steps": steps,
        "dimensions": len(params),
        **summary,
        "metrics": metrics,
    }


def main():
    env = os.environ.get
    # Use the code next to this script, not another version installed in Mod,
    # which FreeCAD imports when it starts
    import freecad
    freecad.__path__.insert(0, os.path.join(ROOT, "freecad"))
    for name in [m for m in sys.modules if m.startswith("freecad.DesignProof")]:
        del sys.modules[name]
    try:
        path = env("DESIGNPROOF_MODEL", "")
        if not os.path.isfile(path):
            raise ValueError(f"DESIGNPROOF_MODEL is not a file: '{path}'")
        text = json.dumps(score(
            os.path.abspath(path), env("DESIGNPROOF_MODE", "oat"),
            float(env("DESIGNPROOF_CHANGE", 30)),
            int(env("DESIGNPROOF_STEPS", 5))), indent=2, ensure_ascii=False)
        if env("DESIGNPROOF_OUT"):
            with open(env("DESIGNPROOF_OUT"), "w", encoding="utf-8") as f:
                f.write(text)
        else:
            print(f"\nSCORE_JSON\n{text}")
        print("\nSCORE_OK")
    except Exception as exc:
        print(f"\nSCORE_ERROR: {type(exc).__name__}: {exc}")
    sys.stdout.flush()


main()
