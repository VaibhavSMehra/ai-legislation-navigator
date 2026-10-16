"""Tests for companion scoring and graph schema validation."""

from __future__ import annotations

from pathlib import Path

import networkx as nx

from navigator.graph import companions as comp
from navigator.graph import schema as gschema

SCHEMA = gschema.load(Path(__file__).resolve().parents[1] / "config" / "graph_schema.yaml")


def test_shingles_are_stable_and_similarity_scores_near_duplicates():
    text = "The Secretary shall establish a program to test artificial intelligence systems for safety."
    assert comp.shingles(text) == comp.shingles(text.upper() + "!")  # case and punctuation ignored
    jac, con = comp.similarity(comp.shingles(text), comp.shingles(text + " This Act takes effect now."))
    assert 0.6 < jac < 1 and con == 1.0


def test_candidate_pairs_respect_allowed_and_min_shared():
    base = " ".join(f"w{i}" for i in range(60))
    sets = {"H.R. 1": comp.shingles(base), "S. 1": comp.shingles(base), "H.R. 2": comp.shingles(base)}
    house_senate = lambda a, b: a[0] != b[0]  # noqa: E731
    pairs = comp.candidate_pairs(sets, house_senate, rare_max_bills=5, min_shared=20)
    assert pairs == [("H.R. 1", "S. 1"), ("H.R. 2", "S. 1")]


def _graph():
    g = nx.MultiDiGraph()
    g.add_node("bill:h", type="Bill", label="H.R. 1", congress=119, bill_type="house-bill", number=1, title="t",
               relevant=True, type_code="hr")
    g.add_node("bill:s", type="Bill", label="S. 1", congress=119, bill_type="senate-bill", number=1, title="t",
               relevant=True, type_code="s")
    g.add_node("version:v", type="Version", package_id="v", version_code="ih", content_hash="x", source_url="u",
               retrieved_at="t")
    g.add_node("section:v#0", type="Section", label="Sec. 1", section_index=0, chars=10, text_sha256="x",
               assigned_clusters=["B"])
    g.add_node("cluster:A", type="Cluster", code="A", title="a")
    g.add_node("cluster:B", type="Cluster", code="B", title="b")
    g.add_node("topic:A01", type="Topic", code="A01", title="t", cluster="A")
    for u, v, t in [("bill:h", "version:v", "hasVersion"), ("version:v", "section:v#0", "hasSection"),
                    ("topic:A01", "cluster:A", "topicInCluster"), ("bill:h", "bill:s", "companionOf")]:
        g.add_edge(u, v, key=t, type=t)
    return g


def _violations(g):
    return {r["id"]: r["violations"] for r in gschema.validate(g, SCHEMA) if r["id"] != "one_parent"} | {
        "one_parent": sum(r["violations"] for r in gschema.validate(g, SCHEMA) if r["id"] == "one_parent")}


def test_valid_graph_passes():
    assert set(_violations(_graph()).values()) == {0}


def test_topic_outside_assigned_cluster_and_bad_endpoints_are_caught():
    g = _graph()
    g.add_edge("section:v#0", "topic:A01", key="hasTopic", type="hasTopic")  # section assigned B, topic in A
    g.add_edge("bill:h", "cluster:A", key="hasVersion", type="hasVersion")  # wrong endpoint type
    v = _violations(g)
    assert v["topic_in_assigned_cluster"] == 1 and v["endpoint_types"] == 1
