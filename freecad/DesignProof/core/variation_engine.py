# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Variation Engine
================
Genera combinaciones de valores de parametros para testear
la robustez del modelo. Soporta cuatro modos:

- OAT (One-At-a-Time): varia cada parametro independientemente
- Factorial: todas las combinaciones posibles, mas el modelo nominal
  (Aranburu et al. 2022)
- Niveles: todos los parametros a la vez en los extremos de rangos cada vez
  mas amplios, con un diseno factorial fraccionado (Nerenst et al. 2023)
- Muestreo aleatorio: subconjunto aleatorio del espacio factorial

Uso:
    from variation_engine import generate_variations, ParameterRange
    ranges = [
        ParameterRange("Sketch.3", 10, 50, steps=5),
        ParameterRange("Extrude.LengthFwd", 20, 100, steps=5),
    ]
    variations = generate_variations(ranges, mode="oat")
"""

import itertools
import random

# Tope de variaciones por analisis. Cada una implica un recompute, y un
# factorial sin limite agota la memoria antes de empezar.
MAX_VARIATIONS = 10000

# Amplitudes (+/-%) y numero de intentos por amplitud de Nerenst et al. (2023)
LEVELS = (1, 5, 10, 30, 50, 80)
LEVEL_RUN_BITS = 7  # 2**7 = 128


def default_range(value, unit="mm", pct=30):
    """
    Rango (min, max) de +/-pct% alrededor de value, sin cambiar de signo.

    Los angulos usan un margen absoluto de pct/2 grados (30% -> +/-15 deg),
    porque un porcentaje de un angulo no es una medida comparable.
    """
    if value == 0:
        return (0.1, 1.0)

    size = abs(value)
    if unit == "deg":
        low, high = max(0.1, size - pct * 0.5), size + pct * 0.5
        if size <= 360:
            high = min(high, 360.0)
        low = min(low, size)
    else:
        low, high = size * (1 - pct / 100.0), size * (1 + pct / 100.0)

    # Cifras significativas, no decimales: hay cotas de millonesimas de mm
    low, high = float(f"{low:.6g}"), float(f"{high:.6g}")
    return (low, high) if value > 0 else (-high, -low)


class ParameterRange:
    """Define el rango de variacion de un parametro."""

    def __init__(self, param_id, min_val, max_val, steps=5, unit="mm"):
        if min_val >= max_val:
            raise ValueError(f"min ({min_val}) debe ser menor que max ({max_val})")
        if steps < 2:
            raise ValueError(f"steps ({steps}) debe ser >= 2")

        self.param_id = param_id
        self.min_val = float(min_val)
        self.max_val = float(max_val)
        self.steps = int(steps)
        self.unit = unit

    @property
    def values(self):
        """Genera la lista de valores discretos para este parametro."""
        if self.steps == 1:
            return [self.min_val]
        step_size = (self.max_val - self.min_val) / (self.steps - 1)
        return [self.min_val + i * step_size for i in range(self.steps)]

    @property
    def nominal(self):
        """Valor central del rango (punto medio)."""
        return (self.min_val + self.max_val) / 2.0

    def __repr__(self):
        return (f"ParameterRange({self.param_id}: "
                f"{self.min_val}-{self.max_val}, {self.steps} steps)")


def _generate_oat(ranges, nominal_values=None):
    """
    One-At-a-Time: varia un parametro mientras los demas quedan fijos
    en su valor nominal.

    Genera N1 + N2 + ... + Nk - k + 1 variaciones (incluyendo el nominal).
    Mucho mas rapido que factorial para espacios grandes.

    Cada variacion es un dict con los valores Y una clave especial
    "_varied_param" que indica que parametro se vario (None para el nominal).
    """
    if not ranges:
        return []

    # Valores nominales: punto medio de cada rango, o los proporcionados
    if nominal_values is None:
        nominal_values = {r.param_id: r.nominal for r in ranges}

    variations = []

    # Variacion nominal (todos en punto medio)
    nominal = dict(nominal_values)
    nominal["_varied_param"] = None
    nominal["_nominal"] = True
    variations.append(nominal)

    # Para cada parametro, variar solo ese
    for r in ranges:
        for val in r.values:
            if abs(val - nominal_values[r.param_id]) < 1e-9:
                continue  # Saltar el valor nominal (ya incluido)
            variation = dict(nominal_values)
            variation[r.param_id] = val
            variation["_varied_param"] = r.param_id
            variations.append(variation)

    return variations


def _generate_factorial(ranges):
    """
    Factorial completo: todas las combinaciones N1 x N2 x ... x Nk.
    Puede ser muy grande — usar con precaucion.
    """
    if not ranges:
        return []

    all_values = [r.values for r in ranges]
    param_ids = [r.param_id for r in ranges]

    variations = []
    for combo in itertools.product(*all_values):
        variation = {pid: val for pid, val in zip(param_ids, combo)}
        variations.append(variation)

    return variations


def _generate_random(ranges, n_samples=100, seed=42):
    """
    Muestreo aleatorio: selecciona n_samples combinaciones al azar
    del espacio factorial. Util cuando el factorial es demasiado grande.
    """
    if not ranges:
        return []

    rng = random.Random(seed)
    all_values = [r.values for r in ranges]
    param_ids = [r.param_id for r in ranges]

    # Si el factorial completo es mas pequeno que n_samples, devolver todo
    total_factorial = 1
    for r in ranges:
        total_factorial *= r.steps
    if total_factorial <= n_samples:
        return _generate_factorial(ranges)

    # Generar combinaciones unicas aleatorias
    seen = set()
    variations = []
    max_attempts = n_samples * 10
    attempts = 0

    while len(variations) < n_samples and attempts < max_attempts:
        combo = tuple(rng.choice(vals) for vals in all_values)
        if combo not in seen:
            seen.add(combo)
            variation = {pid: val for pid, val in zip(param_ids, combo)}
            variations.append(variation)
        attempts += 1

    return variations


def _with_nominal(variations, ranges, nominal_values):
    """Antepone el modelo nominal, sin repetirlo si ya es una combinacion."""
    if nominal_values is None:
        return variations
    nominal = {r.param_id: nominal_values[r.param_id] for r in ranges}
    others = [
        v for v in variations
        if any(abs(v[pid] - value) > 1e-9 for pid, value in nominal.items())
    ]
    return [dict(nominal, _nominal=True)] + others


def _two_level_design(n_factors):
    """
    Diseno factorial de dos niveles: lista de filas con True (maximo) o
    False (minimo) por factor. Completo hasta 7 factores; a partir de ahi,
    fraccionado en 128 filas (mas solo si hay mas de 127 factores).

    Cada factor es la paridad de un subconjunto distinto de bits de la fila,
    asi que todas las columnas son equilibradas y ortogonales. Se usan primero
    los subconjuntos impares: con ellos ningun efecto principal se confunde
    con una interaccion de dos factores (resolucion IV).
    """
    bits = min(n_factors, LEVEL_RUN_BITS)
    while 2 ** bits - 1 < n_factors:
        bits += 1
    masks = sorted(
        range(1, 2 ** bits),
        key=lambda m: (bin(m).count("1") != 1, bin(m).count("1") % 2 == 0, m),
    )[:n_factors]
    return [[bin(run & mask).count("1") % 2 == 1 for mask in masks]
            for run in range(2 ** bits)]


def _generate_levels(ranges, nominal_values=None):
    """
    Curva de robustez: para cada amplitud de LEVELS, combina los extremos
    +/-pct% de todos los parametros. Ignora los min/max de los rangos.
    """
    if nominal_values is None:
        nominal_values = {r.param_id: r.nominal for r in ranges}
    # Un porcentaje de cero no varia nada
    ranges = [r for r in ranges if nominal_values[r.param_id] != 0]
    if not ranges:
        return []

    design = _two_level_design(len(ranges))
    variations = [dict({r.param_id: nominal_values[r.param_id] for r in ranges},
                       _nominal=True)]
    for level in LEVELS:
        limits = [default_range(nominal_values[r.param_id], r.unit, level)
                  for r in ranges]
        for row in design:
            variation = {r.param_id: limit[high]
                         for r, limit, high in zip(ranges, limits, row)}
            variation["_level"] = level
            variations.append(variation)
    return variations


def generate_variations(ranges, mode="oat", n_samples=100, seed=42,
                        nominal_values=None):
    """
    Genera variaciones de parametros segun el modo seleccionado.

    Args:
        ranges: Lista de ParameterRange.
        mode: "oat", "factorial", "random" o "levels".
        n_samples: Numero de muestras para modo "random".
        seed: Semilla para reproducibilidad en modo "random".
        nominal_values: Dict {param_id: valor} del modelo original. Si None,
                       OAT y levels usan el punto medio de cada rango, y
                       factorial y random no incluyen el modelo nominal.

    Returns:
        Lista de dicts {param_id: valor} con cada variacion. Las claves que
        empiezan por "_" son metadatos (ver VariationResult).
    """
    if not ranges:
        return []

    size = estimate_space_size(ranges, mode, n_samples)
    if size > MAX_VARIATIONS:
        raise ValueError(
            f"{size} variations exceed the limit of {MAX_VARIATIONS}. "
            "Use fewer parameters or steps, or another mode."
        )

    if mode == "oat":
        variations = _generate_oat(ranges, nominal_values)
    elif mode == "factorial":
        variations = _with_nominal(
            _generate_factorial(ranges), ranges, nominal_values)
    elif mode == "random":
        variations = _with_nominal(
            _generate_random(ranges, n_samples, seed), ranges, nominal_values)
    elif mode == "levels":
        variations = _generate_levels(ranges, nominal_values)
    else:
        raise ValueError(f"Modo desconocido: '{mode}'. Usar 'oat', 'factorial', 'random' o 'levels'.")

    return variations


def estimate_space_size(ranges, mode="factorial", n_samples=100):
    """
    Estima el tamano del espacio de variaciones sin generarlas. En factorial
    y random no cuenta el modelo nominal, que puede anadir una mas.
    Util para advertir al usuario antes de lanzar un factorial grande.
    """
    if mode == "oat":
        return sum(r.steps for r in ranges) - len(ranges) + 1
    elif mode == "factorial":
        size = 1
        for r in ranges:
            size *= r.steps
        return size
    elif mode == "random":
        return min(n_samples, estimate_space_size(ranges, "factorial"))
    elif mode == "levels":
        return len(LEVELS) * len(_two_level_design(len(ranges))) + 1
    return 0


def print_variation_summary(ranges, mode="factorial"):
    """Imprime un resumen del espacio de variaciones."""
    size = estimate_space_size(ranges, mode)
    print(f"\nModo: {mode}")
    print(f"Parametros: {len(ranges)}")
    for r in ranges:
        print(f"  {r.param_id}: {r.min_val} -> {r.max_val} "
              f"({r.steps} pasos)")
    print(f"Total variaciones: {size}")
    if mode == "factorial" and size > 500:
        print(f"  AVISO: Espacio grande ({size}). "
              f"Considerar modo 'oat' ({estimate_space_size(ranges, 'oat')}) "
              f"o 'random'.")
