"""DAG extraction and layout computation for Metaflow flows."""
from __future__ import annotations
from typing import Any


def extract_graph(flow_or_run: Any) -> tuple[list[dict], list[dict]]:
    """
    Extract nodes and edges from a FlowSpec class or a Metaflow Run.

    Returns:
        (nodes, edges) where nodes have: id, label, type, is_foreach,
        is_join, foreach_param. Edges have: source, target.
    """
    try:
        from metaflow.flowspec import FlowSpec
        if isinstance(flow_or_run, type) and issubclass(flow_or_run, FlowSpec):
            return _extract_from_flowspec(flow_or_run)
    except ImportError:
        pass
    return _extract_from_run(flow_or_run)


def _extract_from_flowspec(flow_cls: type) -> tuple[list[dict], list[dict]]:
    """Extract graph structure directly from a FlowSpec class definition."""
    graph = flow_cls._graph
    nodes: list[dict] = []
    edges: list[dict] = []

    for name, node in graph.nodes.items():
        nodes.append({
            "id": name,
            "label": name,
            "type": node.type,
            "is_foreach": node.type == "foreach",
            "is_join": node.type == "join",
            "foreach_param": getattr(node, "foreach_param", None) or None,
        })
        for target in node.out_funcs:
            edges.append({"source": name, "target": target})

    return nodes, edges


def _extract_from_run(run: Any) -> tuple[list[dict], list[dict]]:
    """Extract graph structure from a completed or running Metaflow Run."""
    actual_run = run.run if hasattr(run, "run") else run
    nodes: list[dict] = []
    edges: list[dict] = []

    try:
        steps = list(actual_run.steps())
    except Exception:
        return nodes, edges

    for step in steps:
        nodes.append({
            "id": step.id,
            "label": step.id,
            "type": "linear",
            "is_foreach": False,
            "is_join": False,
            "foreach_param": None,
        })

    return nodes, edges


def compute_layout(nodes: list[dict], edges: list[dict]) -> list[dict]:
    """
    Assign x, y, width, height to each node using topological layer assignment.

    Nodes in the same layer are spread horizontally and centered.
    Layers increase downward (top-to-bottom layout).
    """
    if not nodes:
        return []

    NODE_W = 140
    NODE_H = 44
    H_GAP = 60
    V_GAP = 80
    PAD_TOP = 40
    PAD_LEFT = 40

    node_ids = [n["id"] for n in nodes]
    out_map: dict[str, list[str]] = {n: [] for n in node_ids}
    in_map: dict[str, list[str]] = {n: [] for n in node_ids}

    for e in edges:
        if e["source"] in out_map and e["target"] in in_map:
            out_map[e["source"]].append(e["target"])
            in_map[e["target"]].append(e["source"])

    # Kahn topological sort
    in_degree = {n: len(in_map[n]) for n in node_ids}
    queue = sorted(n for n in node_ids if in_degree[n] == 0)
    topo: list[str] = []

    while queue:
        node = queue.pop(0)
        topo.append(node)
        for neighbor in sorted(out_map[node]):
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)
                queue.sort()

    # Longest-path layer assignment
    layer: dict[str, int] = {n: 0 for n in node_ids}
    for n in topo:
        for neighbor in out_map[n]:
            layer[neighbor] = max(layer[neighbor], layer[n] + 1)

    # Group nodes by layer
    max_layer = max(layer.values()) if layer else 0
    layer_groups: dict[int, list[str]] = {i: [] for i in range(max_layer + 1)}
    for n in node_ids:
        layer_groups[layer[n]].append(n)
    for grp in layer_groups.values():
        grp.sort()

    # Canvas width from widest layer
    max_count = max(len(v) for v in layer_groups.values())
    canvas_w = max_count * NODE_W + (max_count - 1) * H_GAP

    # Assign x, y per node
    positions: dict[str, tuple[float, float]] = {}
    for layer_idx, layer_nodes in layer_groups.items():
        count = len(layer_nodes)
        layer_w = count * NODE_W + (count - 1) * H_GAP
        x_offset = (canvas_w - layer_w) / 2
        y = PAD_TOP + layer_idx * (NODE_H + V_GAP)
        for i, nid in enumerate(layer_nodes):
            x = PAD_LEFT + x_offset + i * (NODE_W + H_GAP)
            positions[nid] = (x, y)

    # Merge positions into node dicts
    node_map = {n["id"]: dict(n) for n in nodes}
    for nid, (x, y) in positions.items():
        node_map[nid].update({
            "x": round(x, 1),
            "y": round(y, 1),
            "width": NODE_W,
            "height": NODE_H,
        })

    return [node_map[nid] for nid in node_ids]
