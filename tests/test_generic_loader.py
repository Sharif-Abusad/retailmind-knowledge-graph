"""
test_generic_loader.py - tests for the config-driven loader (Step 10).

Offline: tiny CSVs are written into a temporary folder (pytest's tmp_path),
and a FakeDriver stands in for Neo4j.
"""

from datetime import date

import pytest

from conftest import FakeDriver
from src import generic_loader as gl


def make_csvs(folder):
    """Two small CSVs: departments and employees (one has no manager)."""
    (folder / "departments.csv").write_text("deptId,name\nD1,Engineering\n", encoding="utf-8")
    (folder / "employees.csv").write_text(
        "empId,name,deptId,managerId,salary,hiredDate\n"
        "E1,Asha,D1,,250000,2019-04-01\n"
        "E2,Vikram,D1,E1,120000,2021-07-15\n", encoding="utf-8")


def mapping():
    return {
        "nodes": [
            {"file": "departments.csv", "label": "Department", "key": "deptId", "properties": ["name"]},
            {"file": "employees.csv", "label": "Employee", "key": "empId",
             "properties": ["name", "salary", "hiredDate"],
             "types": {"salary": "int", "hiredDate": "date"}},
        ],
        "relationships": [
            {"file": "employees.csv", "from": "Employee", "from_column": "empId",
             "type": "REPORTS_TO", "to": "Employee", "to_column": "managerId"},
        ],
    }


def test_plan_generates_cypher_in_the_right_order(tmp_path):
    make_csvs(tmp_path)
    steps = gl.build_plan(mapping(), tmp_path)
    titles = [t for t, _, _ in steps]
    # constraints first, then nodes, then relationships
    assert titles[0].startswith("constraint") and titles[1].startswith("constraint")
    assert "REPORTS_TO" in titles[-1]
    _, cypher, rows = steps[3]                    # Employee nodes
    assert "MERGE (n:Employee {empId: row.key})" in cypher
    # text was converted to real types
    assert rows[0] == {"key": "E1", "props": {"name": "Asha", "salary": 250000,
                                              "hiredDate": date(2019, 4, 1)}}


def test_empty_foreign_key_gives_no_arrow(tmp_path):
    make_csvs(tmp_path)
    _, cypher, rows = gl.build_plan(mapping(), tmp_path)[-1]
    assert "MATCH (b:Employee {empId: row.to})" in cypher
    assert rows == [{"from": "E2", "to": "E1", "props": {}}]   # E1 has no manager


def test_bad_mapping_lists_every_problem(tmp_path):
    make_csvs(tmp_path)
    bad = mapping()
    bad["nodes"][1]["key"] = "employeeId"                     # wrong column
    bad["relationships"][0]["type"] = "X]->() DETACH DELETE a"  # injection attempt
    bad["relationships"][0]["to"] = "Manager"                 # unknown label
    with pytest.raises(gl.MappingError) as error:
        gl.build_plan(bad, tmp_path)
    message = str(error.value)
    assert "'employeeId' is not in employees.csv" in message
    assert "must use only letters" in message
    assert "'to: Manager' is not a label" in message


def test_load_reports_rows_whose_node_was_missing(tmp_path, capsys):
    make_csvs(tmp_path)
    steps = gl.build_plan(mapping(), tmp_path)
    # 2 constraints, Department (1 row), Employee (2 rows), REPORTS_TO: 0 of 1 matched
    driver = FakeDriver([], [], [{"done": 1}], [{"done": 2}], [{"done": 0}])
    gl.load(driver, steps)
    assert len(driver.queries) == 5
    assert "1 skipped: node not found" in capsys.readouterr().out
