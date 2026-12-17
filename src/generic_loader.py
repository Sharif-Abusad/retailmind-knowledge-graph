"""
generic_loader.py - STEP 10: load ANY set of CSV files into Neo4j from a mapping file.

Run (from the project folder):
    python -m src.generic_loader mappings/retail.yaml --dry-run   # only SHOW the Cypher
    python -m src.generic_loader mappings/retail.yaml --reset     # wipe the graph, then load
    python -m src.generic_loader mappings/hr.yaml --dry-run       # a different dataset, same code

THE BIG IDEA
    Step 3 (load_graph.py) is HAND-WRITTEN: one Cypher block per CSV.
    New CSVs there mean writing new Cypher.

    This file is CONFIG-DRIVEN. The decisions ("this CSV is a node", "this
    column points at that node") live in a small YAML mapping file, and the
    script WRITES the Cypher itself from just 3 templates:

        1. constraint     CREATE CONSTRAINT ... FOR (n:Label) REQUIRE n.key IS UNIQUE
        2. node           UNWIND $rows AS row  MERGE (n:Label {key: row.key})  SET n += row.props
        3. relationship   UNWIND $rows AS row  MATCH (a ...) MATCH (b ...)  MERGE (a)-[:TYPE]->(b)

    New CSVs only need a new mapping file, and no new code.
    The mapping is still DESIGNED BY A HUMAN: that's the ontology work.

THE ORDER IT LOADS IN
    constraints -> all nodes -> all relationships
    (an arrow can only be drawn once the nodes at both ends exist)

SAFETY
    Cypher can't take a label or relationship type as a $parameter, so those
    names are pasted into the query text. We only allow plain names
    (letters, digits, _) so a mapping can't inject extra Cypher.
    All CSV VALUES travel as parameters, never as query text.
"""

import argparse
import csv
import re
from datetime import date
from pathlib import Path

import yaml

from src.config import PROJECT_ROOT, get_neo4j_driver

BATCH_SIZE = 1000                                   # rows sent to Neo4j per call
SAFE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")  # allowed label / type / key names

# CSV values are always text. These turn text into the right type.
CONVERTERS = {"text": str, "int": int, "float": float, "date": date.fromisoformat}


class MappingError(Exception):
    """The mapping file has mistakes (we list all of them at once)."""


# ----------------------------------------------------------------------
# 1. Read the mapping and the CSVs
# ----------------------------------------------------------------------

def read_mapping(path):
    """Load the YAML mapping file into a Python dict."""
    with open(path, encoding="utf-8") as f:
        mapping = yaml.safe_load(f)
    mapping.setdefault("nodes", [])
    mapping.setdefault("relationships", [])
    return mapping


def read_csv(path):
    """Return (column names, list of row dicts) for one CSV file."""
    with open(path, encoding="utf-8-sig") as f:   # -sig: ignore Excel's hidden BOM mark
        reader = csv.DictReader(f)
        return reader.fieldnames or [], list(reader)


def convert(value, type_name):
    """Turn one CSV text value into int / float / date. Empty cell -> None."""
    if value is None or value.strip() == "":
        return None
    return CONVERTERS[type_name](value.strip())


# ----------------------------------------------------------------------
# 2. Check the mapping BEFORE touching the database
# ----------------------------------------------------------------------

def check_mapping(mapping, folder):
    """
    Find every mistake in the mapping and raise ONE error listing them all.
    Returns {label: key property}, which the relationship step needs
    (to find a Customer we must know its key is customerId).
    """
    problems = []
    headers = {}       # file name -> its column names (each file read once)
    keys = {}          # label -> key property

    def columns_of(file):
        if file not in headers:
            path = folder / file
            headers[file] = read_csv(path)[0] if path.exists() else None
            if headers[file] is None:
                problems.append(f"file not found: {path}")
        return headers[file]

    def need_columns(where, file, columns):
        found = columns_of(file)
        for col in columns:
            if found is not None and col not in found:
                problems.append(f"{where}: column '{col}' is not in {file} (it has: {', '.join(found)})")

    def need_safe(where, *names):
        for name in names:
            if not isinstance(name, str) or not SAFE_NAME.match(name):
                problems.append(f"{where}: '{name}' must use only letters, digits and _")

    def need_types(where, entry):
        for col, type_name in (entry.get("types") or {}).items():
            if type_name not in CONVERTERS:
                problems.append(f"{where}: type '{type_name}' for '{col}' must be one of {list(CONVERTERS)}")

    for i, node in enumerate(mapping["nodes"], 1):
        where = f"nodes #{i} ({node.get('label')})"
        need_safe(where, node.get("label"), node.get("key"))
        if node.get("label") in keys:
            problems.append(f"{where}: label '{node['label']}' is defined twice")
        keys[node.get("label")] = node.get("key")
        need_columns(where, node.get("file"), [node.get("key_column", node.get("key"))]
                     + (node.get("properties") or []) + list(node.get("types") or {}))
        need_types(where, node)

    for i, rel in enumerate(mapping["relationships"], 1):
        where = f"relationships #{i} ({rel.get('type')})"
        need_safe(where, rel.get("type"))
        for side in ("from", "to"):
            if rel.get(side) not in keys:
                problems.append(f"{where}: '{side}: {rel.get(side)}' is not a label in the nodes list")
        need_columns(where, rel.get("file"), [rel.get("from_column"), rel.get("to_column")]
                     + (rel.get("properties") or []) + list(rel.get("types") or {}))
        need_types(where, rel)

    if problems:
        raise MappingError("The mapping has problems:\n  - " + "\n  - ".join(problems))
    return keys


# ----------------------------------------------------------------------
# 3. The 3 Cypher templates (this is where the code is "written for us")
# ----------------------------------------------------------------------

def constraint_cypher(label, key):
    return (f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE")


def node_cypher(label, key):
    return (f"UNWIND $rows AS row\n"
            f"MERGE (n:{label} {{{key}: row.key}})\n"      # find-or-create by key
            f"SET n += row.props\n"                         # copy all the other columns
            f"RETURN count(*) AS done")


def relationship_cypher(from_label, from_key, rel_type, to_label, to_key):
    return (f"UNWIND $rows AS row\n"
            f"MATCH (a:{from_label} {{{from_key}: row.from}})\n"   # node at the start
            f"MATCH (b:{to_label} {{{to_key}: row.to}})\n"         # node the foreign key points to
            f"MERGE (a)-[r:{rel_type}]->(b)\n"                     # find-or-create the arrow
            f"SET r += row.props\n"
            f"RETURN count(*) AS done")


# ----------------------------------------------------------------------
# 4. Turn CSV rows into small, uniform rows for the templates
#    Every row becomes {"key": ..., "props": {...}}  (nodes)
#                  or  {"from": ..., "to": ..., "props": {...}}  (relationships)
#    so the Cypher never needs to know the CSV's column names.
# ----------------------------------------------------------------------

def props_of(entry, row):
    """The extra columns for a node or arrow, converted to the right types."""
    types = entry.get("types") or {}
    return {col: convert(row[col], types.get(col, "text")) for col in entry.get("properties") or []}


def node_rows(node, rows):
    types = node.get("types") or {}
    column = node.get("key_column", node["key"])
    out = [{"key": convert(r[column], types.get(column, "text")), "props": props_of(node, r)}
           for r in rows]
    return [r for r in out if r["key"] is not None]          # a node needs a key


def relationship_rows(rel, rows):
    types = rel.get("types") or {}
    out = [{"from": convert(r[rel["from_column"]], types.get(rel["from_column"], "text")),
            "to": convert(r[rel["to_column"]], types.get(rel["to_column"], "text")),
            "props": props_of(rel, r)}
           for r in rows]
    return [r for r in out if r["from"] is not None and r["to"] is not None]   # empty cell = no arrow


# ----------------------------------------------------------------------
# 5. Build the full plan: a list of steps (title, cypher, rows)
# ----------------------------------------------------------------------

def build_plan(mapping, folder):
    """Check the mapping, then return every step in load order."""
    keys = check_mapping(mapping, folder)
    data = {}                                               # each CSV read once

    def rows_of(file):
        if file not in data:
            data[file] = read_csv(folder / file)[1]
        return data[file]

    steps = []
    for label, key in keys.items():
        steps.append((f"constraint {label}.{key}", constraint_cypher(label, key), None))
    for node in mapping["nodes"]:
        steps.append((f"(:{node['label']}) nodes from {node['file']}",
                      node_cypher(node["label"], node["key"]),
                      node_rows(node, rows_of(node["file"]))))
    for rel in mapping["relationships"]:
        steps.append((f"(:{rel['from']})-[:{rel['type']}]->(:{rel['to']}) from {rel['file']}",
                      relationship_cypher(rel["from"], keys[rel["from"]], rel["type"],
                                          rel["to"], keys[rel["to"]]),
                      relationship_rows(rel, rows_of(rel["file"]))))
    return steps


# ----------------------------------------------------------------------
# 6. Show it (dry run) or run it
# ----------------------------------------------------------------------

def show(steps):
    """Dry run: print the generated Cypher and one example row. Touches nothing."""
    for title, cypher, rows in steps:
        print(f"\n--- {title}" + ("" if rows is None else f"  ({len(rows)} rows)"))
        print(cypher)
        if rows:
            print(f"example row: {rows[0]}")


def load(driver, steps):
    """Run every step in batches. Report rows whose target node wasn't found."""
    for title, cypher, rows in steps:
        if rows is None:                                    # a constraint: no rows
            driver.execute_query(cypher)
            continue
        done = 0
        for start in range(0, len(rows), BATCH_SIZE):
            records, _, _ = driver.execute_query(cypher, rows=rows[start:start + BATCH_SIZE])
            done += records[0]["done"] if records else 0
        missing = f"   <- {len(rows) - done} skipped: node not found" if done < len(rows) else ""
        print(f"  {title:<68} {done:>5} rows{missing}")


def print_summary(driver):
    """Count what is in the graph now, by label and by relationship type."""
    nodes, _, _ = driver.execute_query(
        "MATCH (n) RETURN labels(n)[0] AS name, count(*) AS n ORDER BY n DESC", routing_="r")
    rels, _, _ = driver.execute_query(
        "MATCH ()-[r]->() RETURN type(r) AS name, count(*) AS n ORDER BY n DESC", routing_="r")
    print("\nWhat's in the graph now:")
    for r in nodes:
        print(f"  (:{r['name']:<13}) {r['n']:>5}")
    for r in rels:
        print(f"  -[:{r['name']:<15}]-> {r['n']:>5}")


def main():
    parser = argparse.ArgumentParser(description="Load CSV files into Neo4j from a mapping file.")
    parser.add_argument("mapping", help="path to the YAML mapping, e.g. mappings/retail.yaml")
    parser.add_argument("--dry-run", action="store_true", help="only print the Cypher, change nothing")
    parser.add_argument("--reset", action="store_true", help="delete the WHOLE graph before loading")
    args = parser.parse_args()

    mapping = read_mapping(args.mapping)
    folder = PROJECT_ROOT / mapping.get("folder", "data")
    try:
        steps = build_plan(mapping, folder)
    except MappingError as e:
        raise SystemExit(str(e))      # print the list of problems, load nothing

    if args.dry_run:
        show(steps)
        print(f"\nDry run: {len(steps)} steps generated, nothing was changed.")
        return

    driver = get_neo4j_driver()
    if args.reset:
        print("Reset: deleting ALL nodes and relationships...")
        driver.execute_query("MATCH (n) DETACH DELETE n")
        print("  (re-run src.aidlc_layer and src.vector_search afterwards to restore those layers)")
    print(f"Loading {Path(args.mapping).name}:")
    load(driver, steps)
    print_summary(driver)
    driver.close()


if __name__ == "__main__":
    main()
