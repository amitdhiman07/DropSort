"""Two-column spreadsheet math + remembered formulas."""

from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace

from dropsort.agent.memory import MemoryStore, find_formula, parse_remember_body
from dropsort.agent.rules_nlu import AgentIntent, parse
from dropsort.agent.tools_edit import parse_formula_expr, run_sheet_calc


def _csv(path: Path) -> Path:
    path.write_text("Revenue,Cost,Qty,Price\n100,40,2,10\n50,20,3,5\n", encoding="utf-8")
    return path


def _host(tmp_path: Path, watch: Path):
    return SimpleNamespace(
        config=SimpleNamespace(watch_dirs=[str(watch)]),
        store=SimpleNamespace(db_path=tmp_path / "store.db", get_latest=lambda **_kw: []),
    )


def test_parse_formula_expr() -> None:
    assert parse_formula_expr("revenue minus cost") == ("subtract", "revenue", "cost")
    assert parse_formula_expr("price times quantity") == ("multiply", "price", "quantity")
    assert parse_formula_expr("subtract cost from revenue") == ("subtract", "revenue", "cost")
    assert parse_formula_expr("add price and qty") == ("add", "price", "qty")


def test_parse_sheet_calc_nlu() -> None:
    intent = parse("revenue minus cost in budget.xlsx")
    assert intent.action == "sheet_calc"
    assert intent.args["op"] == "subtract"
    assert "revenue" in intent.args["left"].lower()
    assert "cost" in intent.args["right"].lower()


def test_parse_subtract_from_nlu() -> None:
    intent = parse("subtract cost from revenue in the spreadsheet")
    assert intent.action == "sheet_calc"
    assert intent.args["op"] == "subtract"


def test_remember_formula_kind() -> None:
    kind, key, val = parse_remember_body("profit is revenue minus cost")
    assert kind == "formula"
    assert key == "profit"
    assert "minus" in val


def test_parse_remember_formula_command() -> None:
    intent = parse("remember that profit is revenue minus cost")
    assert intent.action == "memory_remember"
    assert "profit" in intent.args["text"].lower()


def test_parse_run_named_formula() -> None:
    intent = parse("run profit on invoices.xlsx")
    assert intent.action == "sheet_calc"
    assert intent.args.get("formula_name", "").lower() == "profit"


def test_sheet_calc_subtract(tmp_path: Path) -> None:
    watch = tmp_path / "Downloads"
    watch.mkdir()
    sheet = _csv(watch / "budget.csv")
    host = _host(tmp_path, watch)
    session = SimpleNamespace(last_paths=[], last_records=[])
    intent = AgentIntent(
        "sheet_calc",
        args={"query": "budget", "op": "subtract", "left": "Revenue", "right": "Cost"},
    )
    res = run_sheet_calc(host, intent, session)
    assert res.ok
    # (100-40)+(50-20) = 90
    assert "90" in res.reply.replace(",", "")


def test_sheet_calc_remembered_formula(tmp_path: Path) -> None:
    watch = tmp_path / "Downloads"
    watch.mkdir()
    _csv(watch / "invoices.csv")
    store = MemoryStore(tmp_path / "sunny_memory.db")
    store.upsert(kind="formula", key="profit", value="Revenue minus Cost", note="profit is Revenue minus Cost")
    host = _host(tmp_path, watch)
    host.memory_store = store
    session = SimpleNamespace(last_paths=[], last_records=[])
    intent = AgentIntent("sheet_calc", args={"query": "invoices", "formula_name": "profit"})
    res = run_sheet_calc(host, intent, session)
    assert res.ok
    assert "90" in res.reply.replace(",", "")
    assert "profit" in res.reply.lower()


def test_find_formula(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "m.db")
    store.upsert(kind="formula", key="margin", value="Price times Qty", note="margin is Price times Qty")
    hit = find_formula(store, "margin")
    assert hit is not None
    assert hit.key == "margin"
