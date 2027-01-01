# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Report Generator
================
Genera reportes CSV y resumenes de los resultados del test
de robustez.

Uso:
    from report_generator import generate_report
    generate_report(results, params_map, metrics, output_dir)
"""

import csv
import os
import textwrap
from datetime import datetime

from .diagnosis import find_problems


def rate_robustness(success_rate):
    """
    Etiqueta orientativa para la tasa de exito. Los umbrales son propios de
    DesignProof: no proceden de los papers.
    """
    for limit, rating in ((90, "EXCELLENT"), (70, "GOOD"),
                          (50, "MODERATE"), (25, "POOR")):
        if success_rate >= limit:
            return rating
    return "CRITICAL"


def _rate(results):
    return sum(r.status == "PASS" for r in results) / len(results) * 100


def success_by_level(results):
    """Curva de robustez: {amplitud: % de exito}. Vacio en otros modos."""
    levels = {}
    for r in results:
        if r.level is not None:
            levels.setdefault(r.level, []).append(r)
    return {level: round(_rate(group), 1) for level, group in levels.items()}


def robust_ranges(results):
    """
    Modo OAT: tramo alrededor del valor nominal en que todas las variaciones
    probadas de cada parametro dan PASS.

    Returns:
        dict {param_id: (min robusto, max robusto, min probado, max probado)}
    """
    nominal = next((r for r in results if r.is_nominal), None)
    if nominal is None or nominal.status != "PASS":
        return {}

    tested = {}
    for r in results:
        if r.varied_param:
            tested.setdefault(r.varied_param, []).append(
                (r.values[r.varied_param], r.status == "PASS"))

    ranges = {}
    for pid, points in tested.items():
        start = nominal.values[pid]
        ends = []
        for side in (sorted((p for p in points if p[0] < start), reverse=True),
                     sorted(p for p in points if p[0] > start)):
            end = start
            for value, ok in side:
                if not ok:
                    break
                end = value
            ends.append(end)
        values = [value for value, _ in points] + [start]
        ranges[pid] = (ends[0], ends[1], min(values), max(values))
    return ranges


def parameter_effects(results):
    """
    Modos con combinaciones: cuanto cambia la tasa de exito, en puntos, entre
    el mejor y el peor valor de cada parametro. En la curva de robustez se
    calcula en cada amplitud y se promedia.
    """
    groups = {}
    for r in results:
        if not r.varied_param and not r.is_nominal:
            groups.setdefault(r.level, []).append(r)

    effects = {}
    for group in groups.values():
        for pid in group[0].values:
            by_value = {}
            for r in group:
                by_value.setdefault(r.values[pid], []).append(r)
            rates = [_rate(same) for same in by_value.values()]
            effects.setdefault(pid, []).append(max(rates) - min(rates))
    return {pid: round(sum(v) / len(v), 1) for pid, v in effects.items()}


def summarize(results):
    """Calcula estadisticas resumen de los resultados."""
    total = len(results)
    if total == 0:
        return {"total": 0}

    passed = sum(1 for r in results if r.status == "PASS")
    warnings = sum(1 for r in results if r.status == "WARNING")
    failed = sum(1 for r in results if r.status == "FAIL")
    success_rate = passed / total * 100

    times = [r.recompute_time for r in results if r.recompute_time > 0]
    avg_time = sum(times) / len(times) if times else 0

    # Identificar parametros mas problematicos
    # Solo en OAT; con combinaciones se usa parameter_effects
    param_fail_count = {}
    for r in results:
        if r.status != "FAIL":
            continue
        if r.varied_param is not None:
            param_fail_count[r.varied_param] = param_fail_count.get(r.varied_param, 0) + 1

    # Features que mas fallan
    feature_fail_count = {}
    for r in results:
        for feat_name, _ in r.failed_features:
            if feat_name not in feature_fail_count:
                feature_fail_count[feat_name] = 0
            feature_fail_count[feat_name] += 1

    lost_features = {}
    for r in results:
        for name in r.lost_features:
            lost_features[name] = lost_features.get(name, 0) + 1

    return {
        "total": total,
        "pre_invalid": list(getattr(results, "pre_invalid", ())),
        "lost_features": lost_features,
        "passed": passed,
        "warnings": warnings,
        "failed": failed,
        "success_rate": round(success_rate, 2),
        "rating": rate_robustness(success_rate),
        "problems": [
            {"feature": p.feature, "kind": p.kind, "problem": p.title,
             "advice": p.advice, "tests": len(p.results),
             "dimensions": {pid: list(v) for pid, v in p.dimensions().items()},
             "findings": p.findings()}
            for p in find_problems(results)],
        "split": sum(1 for r in results if r.split),
        "same_topology": sum(1 for r in results if r.same_topology),
        "success_by_level": success_by_level(results),
        "robust_ranges": robust_ranges(results),
        "param_effects": parameter_effects(results),
        "avg_recompute_time": round(avg_time, 4),
        "param_fail_count": param_fail_count,
        "feature_fail_count": feature_fail_count,
    }


def generate_csv(results, params_map, output_path):
    """
    Genera un archivo CSV con los resultados detallados.

    Una fila por variacion, con una columna por parametro al final.
    """
    if not results:
        return

    # Obtener lista ordenada de param_ids
    param_ids = sorted(results[0].values.keys())

    with open(output_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)

        # Cabecera
        header = ["Index", "Status", "VariedParam", "SameTopology", "Volume_mm3",
                  "VolumeChange_pct", "RecomputeTime_s",
                  "LostFeatures", "FailedFeatures", "ErrorMessage"]
        # Anadir nombres de parametros como columnas
        for pid in param_ids:
            label = params_map[pid].label if pid in params_map else pid
            header.append(label)
        writer.writerow(header)

        # Datos
        for r in results:
            failed_str = "; ".join(
                [f"{name}: {detail}" for name, detail in r.failed_features]
                + ([f"{r.cause.feature}: {r.cause.detail}"]
                   if r.cause and r.cause.detail else [])
                + [f"{name}: {before} -> {now} solids"
                   for name, before, now in r.split])

            row = [
                r.index,
                r.status,
                r.label,
                "" if r.same_topology is None else r.same_topology,
                "" if r.status == "FAIL" else round(r.volume, 2),
                "" if r.status == "FAIL" else round(r.volume_change_pct, 2),
                round(r.recompute_time, 4),
                "; ".join(r.lost_features),
                failed_str,
                r.error_message,
            ]
            for pid in param_ids:
                row.append(round(r.values.get(pid, 0), 4))
            writer.writerow(row)


def generate_summary_text(summary, metrics=None):
    """Genera un texto resumen legible."""
    lines = []
    lines.append("=" * 55)
    lines.append("  ROBUSTNESS ANALYSIS REPORT")
    lines.append("=" * 55)
    lines.append(f"  Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append("")

    if summary["total"] == 0:
        lines.append("  No variations were tested.")
        return "\n".join(lines)

    if summary["pre_invalid"]:
        lines.append("  WARNING: these features already failed in the original")
        lines.append("  model. Repair them first, the results are not reliable:")
        lines.append(f"    {', '.join(summary['pre_invalid'])}")
        lines.append("")

    # Tasa de exito
    rate = summary["success_rate"]
    lines.append(f"  Total variations:    {summary['total']}")
    lines.append(f"  Passed:              {summary['passed']}")
    lines.append(f"  Warnings:            {summary['warnings']}")
    lines.append(f"  Failed:              {summary['failed']}")
    lines.append(f"  Success rate:        {rate:.1f}%")
    lines.append(f"  Same topology:       {summary['same_topology']} "
                 f"of {summary['passed']} passed")
    if summary["split"]:
        lines.append(f"  Part in pieces:      {summary['split']} "
                     "(the number of solids changes)")
    lines.append(f"  Avg recompute time:  {summary['avg_recompute_time']:.4f} s")
    lines.append("")

    lines.append(f"  Robustness rating:   {summary['rating']}")
    lines.append("")

    if summary["success_by_level"]:
        lines.append("  Robustness curve (all parameters at once):")
        for level, level_rate in summary["success_by_level"].items():
            lines.append(f"    +/-{level:<3d}% {level_rate:6.1f}%")
        lines.append("")

    limited = {pid: r for pid, r in summary["robust_ranges"].items()
               if r[:2] != r[2:]}
    if limited:
        lines.append("  Robust range of the parameters that fail (tested range):")
        for pid, (low, high, tested_low, tested_high) in limited.items():
            lines.append(f"    {pid:25s} {low:g} to {high:g} "
                         f"({tested_low:g} to {tested_high:g})")
        lines.append("")

    effects = [e for e in sorted(summary["param_effects"].items(),
                                 key=lambda x: x[1], reverse=True) if e[1] > 0]
    if effects:
        lines.append("  Parameters with most effect on the success rate:")
        for pid, effect in effects[:5]:
            lines.append(f"    {pid:25s} {effect:.1f} points")
        lines.append("")

    if summary["problems"]:
        lines.append("  What fails and what to do:")
        for problem in summary["problems"]:
            lines.append(f"    {problem['feature']}: {problem['problem'].lower()} "
                         f"({problem['tests']} variations)")
            for pid, (low, high) in problem["dimensions"].items():
                lines.append(f"      when {pid} = {low:g}"
                             + (f" to {high:g}" if high != low else ""))
            for text in problem["findings"] + [problem["advice"]]:
                lines.extend(textwrap.wrap(text, 72, initial_indent=" " * 6,
                                           subsequent_indent=" " * 6))
        lines.append("")

    # Parametros mas asociados a fallos
    if summary["param_fail_count"]:
        lines.append("  Parameters most associated with failures:")
        sorted_params = sorted(summary["param_fail_count"].items(),
                             key=lambda x: x[1], reverse=True)
        for pid, count in sorted_params[:5]:
            pct = count / summary["failed"] * 100
            lines.append(f"    {pid:25s} {count:4d} fails ({pct:.0f}%)")
        lines.append("")

    # Metricas del modelo
    if metrics:
        lines.append("-" * 55)
        lines.append("  MODEL COMPLEXITY METRICS")
        lines.append("-" * 55)
        for key, val in metrics.items():
            label = key.replace("_", " ").title()
            lines.append(f"  {label:30s} {val}")
        lines.append("")

    lines.append("=" * 55)
    return "\n".join(lines)


def generate_report(results, params_map, output_dir, metrics=None):
    """
    Genera el reporte completo: CSV + resumen texto.

    Args:
        results: Lista de VariationResult.
        params_map: Dict {param_id: Parameter}.
        output_dir: Directorio donde guardar los archivos.
        metrics: Dict de metricas del dependency_analyzer (opcional).

    Returns:
        Dict con rutas a los archivos generados.
    """
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    # CSV detallado
    csv_path = os.path.join(output_dir, f"robustness_{timestamp}.csv")
    generate_csv(results, params_map, csv_path)

    # Resumen
    summary = summarize(results)
    summary_text = generate_summary_text(summary, metrics)

    summary_path = os.path.join(output_dir, f"robustness_{timestamp}_summary.txt")
    with open(summary_path, 'w', encoding='utf-8') as f:
        f.write(summary_text)

    # Imprimir resumen en consola
    print(summary_text)

    return {
        "csv": csv_path,
        "summary": summary_path,
        "summary_data": summary,
    }
