"""Measure how well a local model understands requests the built-in rules don't.

Run (uses the local Ollama only):
    .venv/bin/python tests/agent_eval.py                 # the model in DropSort's settings
    .venv/bin/python tests/agent_eval.py qwen2.5:14b llama3.2

Each case is a natural request and the tool it should become. Only requests that the rules
leave as "unknown" reach the model, so those are what this measures. Not part of pytest.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dropsort.agent.llm_nlu import parse_with_ollama  # noqa: E402
from dropsort.agent.rules_nlu import parse  # noqa: E402
from dropsort.config import DropSortConfig  # noqa: E402

CASES = [
    # (request, acceptable tool names)
    ("grab me that picture of the car", {"open_file", "search"}),
    ("roughly how big is my pile of pdf stuff", {"count_files", "folder_info", "space_report"}),
    ("i need the thing from stripe, the invoice one", {"search", "open_file"}),
    ("could you put together a little list of stuff to pack for a beach weekend", {"create_document"}),
    ("whip up a budget for my sister's wedding", {"create_document"}),
    ("give me a quick rundown of what you tidied up recently", {"recent_activity"}),
    ("is there anything sitting around waiting for me to look at", {"pending_review", "pending_files", "status"}),
    ("stop organising stuff for like half an hour", {"pause"}),
    ("ok you can carry on sorting now", {"resume"}),
    ("oops, take back what you just did", {"undo"}),
    ("show me where my tax stuff ended up", {"search", "open_file", "folder_info"}),
    ("which of my folders is the heaviest", {"folder_info", "space_report"}),
    ("throw out the zoom installer", {"trash_files"}),
    ("i'd like the lease file opened in preview please", {"open_with", "open_file"}),
    ("shoot the contract over to someone by mail", {"share_file"}),
    ("what does the acme agreement say, in short", {"summarize"}),
    ("how much did i spend on invoices in november", {"ask_total"}),
    ("ping me as soon as the bank statement lands", {"watch_for"}),
    ("i keep getting duplicate downloads, sort that out", {"trash_duplicates", "duplicates"}),
    ("from now on stick anything from razorpay into finance", {"create_rule"}),
    ("pull every receipt from this month into one zip", {"bundle_files"}),
    ("change the name of the cv to Amit Resume", {"rename_file"}),
    ("count up the amount column in sales.csv", {"sheet_stats"}),
    ("get rid of repeated lines in contacts.csv", {"sheet_dedupe"}),
    ("jot down meeting notes for tomorrow's design review", {"create_document"}),
    ("how many folders have i got in downloads", {"folder_info"}),
    ("what's eating up all my disk", {"space_report"}),
    ("tell me a joke", {"help", None}),  # chit-chat: no tool (handled by the conversational reply)
    # everyday life (Phase 2)
    ("nudge me about the electricity bill on monday morning", {"reminder_add"}),
    ("ping me in twenty minutes to check the oven", {"reminder_add", "timer_start"}),
    ("what does my day look like tomorrow", {"calendar_list"}),
    ("have i got anything on this weekend", {"calendar_list"}),
    ("put dinner with mum in the diary for saturday at 8", {"event_add"}),
    ("count down 15 minutes for the tea", {"timer_start"}),
    ("scribble down that the gate code is 4471", {"note_add"}),
    ("is my afternoon free tomorrow", {"calendar_free"}),
]


def run(model: str) -> None:
    cfg = DropSortConfig.load()
    cats = ["PDFs", "Images", "Installers", "Documents", "Finance"]
    hits, llm_cases, total_t = 0, 0, 0.0
    print(f"\n=== {model} ===")
    for text, expected in CASES:
        rule = parse(text, categories=cats)
        if rule.action != "unknown":
            ok = rule.action in expected
            print(f"  {'✓' if ok else '✗'} rules  {rule.action:18} {text}")
            hits += ok
            continue
        llm_cases += 1
        t0 = time.time()
        got = parse_with_ollama(text, url=cfg.ollama_url, model=model, categories=cats, state_summary="auto-sort running, 2 pending files", timeout=60)
        dt = time.time() - t0
        total_t += dt
        action = got.action if got else None
        ok = action in expected
        hits += ok
        print(f"  {'✓' if ok else '✗'} {dt:4.1f}s  {str(action):18} {text}")
    print(f"  score: {hits}/{len(CASES)}   model calls: {llm_cases}, average {total_t / max(1, llm_cases):.1f}s")


PLAN_CASES = [
    # (multi-step request, tools the plan must contain, in this order)
    ("total last month's invoices into a spreadsheet and draft an email to my accountant", ["create_document", "draft_email"]),
    ("find all the screenshots from this week, zip them and email them to raj@example.com", ["search", "bundle_files", "draft_email"]),
    ("make a packing checklist for my Goa trip and then pause sorting for an hour", ["create_document", "pause"]),
    ("clean up old installers and then tell me how much space i have", ["trash_files", "space_report"]),
    ("find the lease, summarize it and rename it to Flat Lease 2026", ["summarize", "rename_file"]),
    ("find the bank statement and remind me to pay it on friday", ["search", "reminder_add"]),
    ("check what's on tomorrow and set a reminder to prepare at 8am", ["calendar_list", "reminder_add"]),
]


def run_plans(model: str) -> None:
    from types import SimpleNamespace

    from dropsort.agent import planner

    cfg = DropSortConfig.load()
    cfg.ollama_model = model
    host = SimpleNamespace(config=cfg)
    hits, total_t = 0, 0.0
    print(f"\n=== plans: {model} ===")
    for text, must in PLAN_CASES:
        t0 = time.time()
        steps = planner.plan_with_ai(host, text, ["PDFs", "Images", "Installers", "Documents"], "auto-sort running")
        dt = time.time() - t0
        total_t += dt
        got = [s.action for s in steps or []]
        it = iter(got)
        ok = bool(steps) and all(any(g == m for g in it) for m in must)  # in order, gaps allowed
        hits += ok
        print(f"  {'✓' if ok else '✗'} {dt:4.1f}s  {' > '.join(got) or 'NO PLAN':60} {text}")
    print(f"  plans: {hits}/{len(PLAN_CASES)}   average {total_t / len(PLAN_CASES):.1f}s")


if __name__ == "__main__":
    models = sys.argv[1:] or [DropSortConfig.load().ollama_model]
    for m in models:
        run(m)
        run_plans(m)
