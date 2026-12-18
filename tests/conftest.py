"""
conftest.py - shared setup for all tests (pytest loads this file automatically).

THE BIG IDEA: these tests run OFFLINE.
    They never talk to Neo4j Aura or Groq. Instead we hand the code
    small FAKE objects that behave like the real driver / LLM.
    So the tests are fast, free, and run without any keys in .env.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

# Make "import src.api" work (project folder) and "import graph_qa" work (src folder)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))


class FakeRecord:
    """Looks like a Neo4j record: record.data() gives a dict, record["key"] gives a value."""
    def __init__(self, row):
        self.row = row

    def data(self):
        return self.row

    def __getitem__(self, key):      # record["name"] works, like a real record
        return self.row[key]


class FakeDriver:
    """
    Looks like a Neo4j driver. Each call to execute_query() takes the next
    planned result from `results`. A result is either:
      - a list of row dicts           -> returned as records
      - (rows, ["warning text", ...]) -> rows + Neo4j warnings
      - an Exception                  -> raised, like a real Cypher error
    Every query it receives is saved in .queries so tests can inspect them.
    """
    def __init__(self, *results):
        self.results = list(results)
        self.queries = []
        self.routing = []      # "r" = the query was sent as a READ transaction
        self.params = []       # the $parameters sent with each query

    def execute_query(self, cypher, routing_=None, **params):
        self.queries.append(cypher)
        self.routing.append(routing_)
        self.params.append(params)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        rows, warnings = result if isinstance(result, tuple) else (result, [])
        # GQL status "01..." = warning, the same check graph_qa.py does
        statuses = [SimpleNamespace(gql_status="01N50", status_description=w)
                    for w in warnings]
        summary = SimpleNamespace(gql_status_objects=statuses)
        return [FakeRecord(r) for r in rows], summary, []

    def close(self):
        pass
