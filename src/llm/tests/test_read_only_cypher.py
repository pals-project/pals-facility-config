"""Checks that the chat page and its language model tool can only read the graph.

Run from the repository root:
    uv run --project src/llm --with pytest python -m pytest src/llm/tests
"""
import sys
from pathlib import Path

import gradio as gr
import neo4j
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import kg_agent  # noqa: E402

WRITE_QUERIES = [
    "CREATE (n:X)",
    "create (n:X)",
    "MERGE (n:X {id: 1})",
    "MATCH (n) SET n.x = 1",
    "MATCH (n) REMOVE n.x",
    "MATCH (n) DELETE n",
    "MATCH (n) DETACH DELETE n",
    "MATCH (n)\nDETACH\nDELETE n",
    "DROP INDEX my_index",
    "LOAD CSV FROM 'file:///x.csv' AS row RETURN row",
    "CALL dbms.listConfig()",
]

READ_QUERIES = [
    "MATCH (n) RETURN n LIMIT 25",
    "MATCH (c)-[:has_setpoint_signal]->(s) RETURN c.id, s.id",
    "MATCH (s) WHERE s.canonical_signal_type = 'MagnetCurrentSetpoint' RETURN s.id",
    "CALL db.labels() YIELD label RETURN label ORDER BY label",
]


@pytest.mark.parametrize("query", WRITE_QUERIES)
def test_write_queries_are_rejected(query):
    with pytest.raises(gr.Error):
        kg_agent.validate_read_only_cypher(query)


@pytest.mark.parametrize("query", READ_QUERIES)
def test_read_queries_are_allowed(query):
    assert kg_agent.validate_read_only_cypher(f"  {query}\n") == query


def test_session_is_opened_in_read_mode(monkeypatch):
    """The session must be read-only even if a write gets past the pattern."""
    opened = {}

    class StopHere(Exception):
        pass

    class FakeDriver:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def session(self, **kwargs):
            opened.update(kwargs)
            raise StopHere

    monkeypatch.setattr(kg_agent.GraphDatabase, "driver", lambda *args, **kwargs: FakeDriver())
    with pytest.raises(StopHere):
        kg_agent.run_neo4j_query("bolt://unused", "user", "password", "neo4j", "RETURN 1")
    assert opened["default_access_mode"] == neo4j.READ_ACCESS
