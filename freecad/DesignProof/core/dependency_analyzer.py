# SPDX-License-Identifier: LGPL-2.1-or-later
# SPDX-FileNotice: Part of the DesignProof addon.
"""
Dependency Analyzer
===================
Construye el grafo de dependencias de un modelo FreeCAD
y calcula metricas de complejidad.

Nivel 1 (basicas):
  - Feature count, Edge count, Average degree (2E/N)

Nivel 2 (estructura):
  - Max depth, Cyclomatic complexity (Davis 2014), Graph density,
    Degree entropy

Geometria (Camba et al. 2016, Aranburu et al. 2022):
  - Caras, aristas y vertices de las piezas finales

Sketches (Company et al. 2025, Nerenst et al. 2023):
  - Sketches sin restringir del todo y sus grados de libertad

Aranburu et al. (2022) publican ademas "Li entropy", "average node
connectivity" y complejidad de Kolmogorov, pero no dan sus formulas. Los
valores de aqui no son comparables con los de su Tabla 2.

Uso:
    from dependency_analyzer import analyze_dependencies
    metrics = analyze_dependencies(App.ActiveDocument)
"""

import FreeCAD as App
import math
from collections import deque, defaultdict

from .recompute_tester import (
    auxiliary_objects, count_topology, find_result_objects,
)


# Ejes y planos que FreeCAD crea solo en cada Body o Part. No son
# decisiones de modelado, asi que no cuentan en las metricas.
ORIGIN_TYPES = {"App::Origin", "App::Line", "App::Plane", "App::Point"}


class DependencyGraph:
    """Grafo de dependencias entre features de un modelo FreeCAD."""

    def __init__(self):
        self.nodes = {}  # {name: {"type": str, "label": str}}
        self.edges = []  # [(from_name, to_name)]
        # Listas de adyacencia
        self._out = {}   # {name: [dependencias]}
        self._in = {}    # {name: [dependientes]}

    def add_node(self, name, type_id, label):
        self.nodes[name] = {"type": type_id, "label": label}
        if name not in self._out:
            self._out[name] = []
        if name not in self._in:
            self._in[name] = []

    def add_edge(self, from_name, to_name):
        """Anade arista: from_name depende de to_name."""
        self.edges.append((from_name, to_name))
        if from_name not in self._out:
            self._out[from_name] = []
        self._out[from_name].append(to_name)
        if to_name not in self._in:
            self._in[to_name] = []
        self._in[to_name].append(from_name)

    def dependencies_of(self, name):
        """Objetos de los que 'name' depende."""
        return self._out.get(name, [])

    def dependents_of(self, name):
        """Objetos que dependen de 'name'."""
        return self._in.get(name, [])

    @property
    def roots(self):
        """Nodos sin dependencias (raices del grafo)."""
        return [n for n in self.nodes if not self._out.get(n)]

    @property
    def leaves(self):
        """Nodos de los que nada depende (hojas)."""
        return [n for n in self.nodes if not self._in.get(n)]


def build_graph(doc=None):
    """
    Construye el grafo de dependencias desde un documento FreeCAD.
    Usa obj.OutList (dependencias). Excluye los objetos de origen y los que
    no son parte del modelo (planos, CAM y FEM).
    """
    if doc is None:
        doc = App.ActiveDocument
    if doc is None:
        raise RuntimeError("No hay documento activo")

    graph = DependencyGraph()
    auxiliary = auxiliary_objects(doc)

    for obj in doc.Objects:
        if obj.TypeId in ORIGIN_TYPES or obj.Name in auxiliary:
            continue
        graph.add_node(obj.Name, obj.TypeId, obj.Label)

    for obj in doc.Objects:
        # OutList = objetos de los que este depende
        if obj.Name in graph.nodes and hasattr(obj, 'OutList'):
            for dep in dict.fromkeys(obj.OutList):
                if dep.Document == doc and dep.Name in graph.nodes:
                    graph.add_edge(obj.Name, dep.Name)

    return graph


# ============================================================
# TRAVERSAL: Busqueda de objetos/parametros relacionados
# ============================================================

def find_related_objects(graph, start_name, depth):
    """
    BFS bidireccional desde start_name hasta depth hops.
    Recorre tanto upstream (dependencies_of) como downstream (dependents_of).

    Args:
        graph: DependencyGraph.
        start_name: Nombre del objeto de inicio.
        depth: Saltos maximos (0 = solo el propio objeto).

    Returns:
        dict {name: (distance, direction)} donde direction es
        "origin", "upstream", "downstream" o "both".
    """
    if start_name not in graph.nodes:
        return {}

    result = {start_name: (0, "origin")}
    queue = deque([(start_name, 0)])

    while queue:
        node, dist = queue.popleft()
        if dist >= depth:
            continue

        # Upstream: objetos de los que este depende
        for neighbor in graph.dependencies_of(node):
            new_dist = dist + 1
            if neighbor not in result:
                result[neighbor] = (new_dist, "upstream")
                queue.append((neighbor, new_dist))
            elif result[neighbor][0] > new_dist:
                old_dir = result[neighbor][1]
                new_dir = "both" if old_dir == "downstream" else old_dir
                result[neighbor] = (new_dist, new_dir)
                queue.append((neighbor, new_dist))

        # Downstream: objetos que dependen de este
        for neighbor in graph.dependents_of(node):
            new_dist = dist + 1
            if neighbor not in result:
                result[neighbor] = (new_dist, "downstream")
                queue.append((neighbor, new_dist))
            elif result[neighbor][0] > new_dist:
                old_dir = result[neighbor][1]
                new_dir = "both" if old_dir == "upstream" else old_dir
                result[neighbor] = (new_dist, new_dir)
                queue.append((neighbor, new_dist))

    return result


def depth_from_node(graph, start_name):
    """
    Calcula la maxima profundidad alcanzable desde un nodo
    (en ambas direcciones). Determina el max del slider de profundidad.

    Args:
        graph: DependencyGraph.
        start_name: Nombre del objeto de inicio.

    Returns:
        int: Maxima distancia a cualquier nodo alcanzable.
    """
    if start_name not in graph.nodes:
        return 0

    max_dist = 0
    visited = {start_name}
    queue = deque([(start_name, 0)])

    while queue:
        node, dist = queue.popleft()
        max_dist = max(max_dist, dist)
        for neighbor in graph.dependencies_of(node) + graph.dependents_of(node):
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, dist + 1))

    return max_dist


def find_related_parameters(graph, params, selected_param_ids, depth):
    """
    Dado parametro(s) seleccionado(s), encuentra parametros relacionados
    recorriendo el grafo de dependencias hasta depth saltos.

    Args:
        graph: DependencyGraph.
        params: Lista de Parameter detectados.
        selected_param_ids: Lista de IDs de parametros seleccionados.
        depth: Numero de saltos en el grafo.

    Returns:
        list de tuplas (Parameter, distance, direction), ordenada por
        distancia y luego por label. No incluye los parametros seleccionados.
    """
    # Mapeo: source_name -> [Parameter, ...]
    source_to_params = defaultdict(list)
    for p in params:
        source_to_params[p.source_name].append(p)

    # Encontrar source_names de los parametros seleccionados
    selected_sources = set()
    for p in params:
        if p.id in selected_param_ids:
            selected_sources.add(p.source_name)

    # BFS desde cada source de los parametros seleccionados
    merged = {}  # {obj_name: (min_distance, direction)}
    for source in selected_sources:
        related = find_related_objects(graph, source, depth)
        for name, (dist, direction) in related.items():
            if name not in merged or merged[name][0] > dist:
                merged[name] = (dist, direction)

    # Recoger parametros de los objetos encontrados, excluyendo los seleccionados
    selected_set = set(selected_param_ids)
    result = []
    for obj_name, (dist, direction) in merged.items():
        for p in source_to_params.get(obj_name, []):
            if p.id not in selected_set:
                result.append((p, dist, direction))

    result.sort(key=lambda x: (x[1], x[0].label))
    return result


# ============================================================
# METRICAS NIVEL 1: Basicas
# ============================================================

def feature_count(graph):
    """Numero total de features (nodos)."""
    return len(graph.nodes)


def edge_count(graph):
    """Numero total de dependencias (aristas)."""
    return len(graph.edges)


def average_degree(graph):
    """Grado medio del grafo: 2*E/N."""
    n = len(graph.nodes)
    if n == 0:
        return 0.0
    return 2 * len(graph.edges) / n


# ============================================================
# METRICAS NIVEL 2: Estructura
# ============================================================

def max_depth(graph):
    """
    Profundidad maxima: numero de aristas del camino mas largo desde
    cualquier raiz hasta cualquier hoja, siguiendo las dependencias.
    """
    # Orden topologico: un nodo se procesa cuando ya se conoce la
    # profundidad de todas sus dependencias. Un ciclo queda sin procesar.
    pending = {n: len(graph.dependencies_of(n)) for n in graph.nodes}
    depth = {n: 0 for n in graph.nodes}
    queue = deque(graph.roots)

    while queue:
        node = queue.popleft()
        for child in graph.dependents_of(node):
            depth[child] = max(depth[child], depth[node] + 1)
            pending[child] -= 1
            if pending[child] == 0:
                queue.append(child)

    return max(depth.values(), default=0)


def cyclomatic_complexity(graph):
    """
    Complejidad ciclomatica para modelos parametricos, segun Davis (2014):
    M = E - N + i + u, con i = entradas (features sin dependencias) y
    u = salidas (features de las que nada depende).

    Es la formula de McCabe (E - N + 2P) extendida a grafos con varias
    entradas y salidas. Una cadena lineal vale 1.
    """
    if not graph.nodes:
        return 0
    return (len(graph.edges) - len(graph.nodes)
            + len(graph.roots) + len(graph.leaves))


def graph_density(graph):
    """
    Densidad del grafo: 2E / (N*(N-1)).
    0 = sin aristas, 1 = completamente conectado.
    """
    n = len(graph.nodes)
    if n <= 1:
        return 0.0
    max_edges = n * (n - 1)  # Grafo dirigido
    return len(graph.edges) / max_edges


def degree_entropy(graph):
    """
    Entropia de Shannon de la distribucion de grados: mide la
    heterogeneidad de la estructura de dependencias, en bits.

    H = -sum( (d_i / 2m) * log2(d_i / 2m) )

    donde d_i es el grado del nodo i, m = total de aristas.
    """
    if not graph.edges:
        return 0.0

    m = len(graph.edges)
    two_m = 2 * m

    # Calcular grado de cada nodo (in + out)
    degrees = {}
    for name in graph.nodes:
        d = len(graph.dependencies_of(name)) + len(graph.dependents_of(name))
        degrees[name] = d

    entropy = 0.0
    for name, d in degrees.items():
        if d > 0:
            p = d / two_m
            entropy -= p * math.log2(p)

    return entropy


# ============================================================
# GEOMETRIA Y SKETCHES
# ============================================================

def geometry_metrics(doc):
    """Caras, aristas y vertices de las piezas finales del modelo."""
    counts = [count_topology(doc.getObject(name).Shape)
              for name in find_result_objects(doc)]
    return {
        "faces": sum(c[1] for c in counts),
        "edges": sum(c[2] for c in counts),
        "vertices": sum(c[3] for c in counts),
    }


def under_constrained_sketches(doc):
    """Dict {nombre: grados de libertad} de los sketches sin restringir."""
    loose = {}
    for obj in doc.Objects:
        if obj.TypeId != "Sketcher::SketchObject" or not obj.GeometryCount:
            continue
        if not obj.FullyConstrained and obj.DoF == 0:
            obj.solve()  # Recien abierto: FreeCAD aun no los ha calculado
        if not obj.FullyConstrained:
            loose[obj.Name] = obj.DoF
    return loose


def sketch_metrics(doc):
    """
    Un sketch con grados de libertad puede deformarse de forma imprevista al
    cambiar una cota, aunque el modelo regenere sin errores.
    """
    loose = under_constrained_sketches(doc)
    return {
        "under_constrained_sketches": len(loose),
        "sketch_free_dof": sum(loose.values()),
    }


# ============================================================
# ANALISIS COMPLETO
# ============================================================

def analyze_dependencies(doc=None):
    """
    Realiza el analisis completo de dependencias y devuelve
    todas las metricas.

    Returns:
        dict con metricas y el grafo.
    """
    graph = build_graph(doc)

    metrics = {
        # Nivel 1
        "feature_count": feature_count(graph),
        "edge_count": edge_count(graph),
        "average_degree": round(average_degree(graph), 2),
        # Nivel 2
        "max_depth": max_depth(graph),
        "cyclomatic_complexity": cyclomatic_complexity(graph),
        "graph_density": round(graph_density(graph), 4),
        "degree_entropy": round(degree_entropy(graph), 2),
    }
    metrics.update(geometry_metrics(doc or App.ActiveDocument))
    metrics.update(sketch_metrics(doc or App.ActiveDocument))

    return {"metrics": metrics, "graph": graph}


def print_metrics(metrics):
    """Imprime las metricas en formato legible."""
    print("\n=== Metricas de Complejidad del Modelo ===")
    for key, value in metrics.items():
        print(f"  {key.replace('_', ' ').capitalize():30s} {value}")


def print_dependency_tree(graph):
    """Imprime las dependencias de cada objeto."""
    print("\n=== Dependencias por objeto ===")
    for name in graph.nodes:
        deps = graph.dependencies_of(name)
        deps_str = ", ".join(deps) if deps else "(ninguna)"
        node_type = graph.nodes[name]["type"].split("::")[-1]
        print(f"  {name:25s} [{node_type:15s}] -> {deps_str}")
