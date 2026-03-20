"""Tests for DAG extraction and layout. No Jupyter required."""
import pytest
from metaflow.flowspec import FlowSpec
from metaflow.decorators import step

from metaflow_jupyter.dag import compute_layout, extract_graph


# ---------------------------------------------------------------------------
# Test flow definitions
# ---------------------------------------------------------------------------

class LinearFlow(FlowSpec):
    @step
    def start(self):
        self.next(self.end)
    @step
    def end(self):
        pass


class BranchFlow(FlowSpec):
    @step
    def start(self):
        self.next(self.a, self.b)
    @step
    def a(self):
        self.next(self.join)
    @step
    def b(self):
        self.next(self.join)
    @step
    def join(self, inputs):
        self.next(self.end)
    @step
    def end(self):
        pass


class ForeachFlow(FlowSpec):
    @step
    def start(self):
        self.items = [1, 2, 3]
        self.next(self.process, foreach="items")
    @step
    def process(self):
        self.next(self.join)
    @step
    def join(self, inputs):
        self.next(self.end)
    @step
    def end(self):
        pass


# ---------------------------------------------------------------------------
# extract_graph
# ---------------------------------------------------------------------------

class TestExtractGraph:
    def test_linear_node_count(self):
        nodes, edges = extract_graph(LinearFlow)
        assert len(nodes) == 2

    def test_linear_edge(self):
        nodes, edges = extract_graph(LinearFlow)
        assert {"source": "start", "target": "end"} in edges

    def test_branch_node_count(self):
        nodes, edges = extract_graph(BranchFlow)
        assert len(nodes) == 5

    def test_branch_split_edges(self):
        nodes, edges = extract_graph(BranchFlow)
        assert {"source": "start", "target": "a"} in edges
        assert {"source": "start", "target": "b"} in edges

    def test_branch_join_edges(self):
        nodes, edges = extract_graph(BranchFlow)
        assert {"source": "a", "target": "join"} in edges
        assert {"source": "b", "target": "join"} in edges

    def test_node_ids(self):
        nodes, _ = extract_graph(BranchFlow)
        assert {n["id"] for n in nodes} == {"start", "a", "b", "join", "end"}

    def test_foreach_type(self):
        nodes, _ = extract_graph(ForeachFlow)
        start = next(n for n in nodes if n["id"] == "start")
        assert start["type"] == "foreach"
        assert start["is_foreach"] is True

    def test_join_type(self):
        nodes, _ = extract_graph(BranchFlow)
        join = next(n for n in nodes if n["id"] == "join")
        assert join["type"] == "join"
        assert join["is_join"] is True

    def test_split_type(self):
        nodes, _ = extract_graph(BranchFlow)
        start = next(n for n in nodes if n["id"] == "start")
        assert start["type"] == "split"

    def test_end_has_no_outgoing_edges(self):
        _, edges = extract_graph(LinearFlow)
        assert [e for e in edges if e["source"] == "end"] == []

    def test_required_node_fields(self):
        nodes, _ = extract_graph(LinearFlow)
        required = {"id", "label", "type", "is_foreach", "is_join"}
        for node in nodes:
            assert required.issubset(node.keys())


# ---------------------------------------------------------------------------
# compute_layout
# ---------------------------------------------------------------------------

class TestComputeLayout:
    def test_preserves_node_count(self):
        nodes, edges = extract_graph(LinearFlow)
        assert len(compute_layout(nodes, edges)) == len(nodes)

    def test_all_nodes_have_coordinates(self):
        nodes, edges = extract_graph(BranchFlow)
        for node in compute_layout(nodes, edges):
            for field in ("x", "y", "width", "height"):
                assert field in node

    def test_start_above_end(self):
        nodes, edges = extract_graph(LinearFlow)
        nm = {n["id"]: n for n in compute_layout(nodes, edges)}
        assert nm["start"]["y"] < nm["end"]["y"]

    def test_branch_nodes_same_y(self):
        nodes, edges = extract_graph(BranchFlow)
        nm = {n["id"]: n for n in compute_layout(nodes, edges)}
        assert nm["a"]["y"] == nm["b"]["y"]

    def test_branch_nodes_different_x(self):
        nodes, edges = extract_graph(BranchFlow)
        nm = {n["id"]: n for n in compute_layout(nodes, edges)}
        assert nm["a"]["x"] != nm["b"]["x"]

    def test_no_negative_coordinates(self):
        nodes, edges = extract_graph(BranchFlow)
        for node in compute_layout(nodes, edges):
            assert node["x"] >= 0
            assert node["y"] >= 0

    def test_empty_input(self):
        assert compute_layout([], []) == []

    def test_single_node(self):
        nodes = [{"id": "s", "label": "s", "type": "linear",
                  "is_foreach": False, "is_join": False, "foreach_param": None}]
        result = compute_layout(nodes, [])
        assert len(result) == 1
        assert result[0]["x"] >= 0

    def test_foreach_top_to_bottom_order(self):
        nodes, edges = extract_graph(ForeachFlow)
        nm = {n["id"]: n for n in compute_layout(nodes, edges)}
        assert nm["start"]["y"] < nm["process"]["y"] < nm["join"]["y"] < nm["end"]["y"]
