"""Practice material must be correct, separate from every test job, and free of hint traces."""

from __future__ import annotations

import json

from understudy.agent import SYSTEM
from understudy.company import CORE
from understudy.hard import NOVEL, build
from understudy.judge import grade
from understudy.practice import (PRACTICE_SEEDS, PRIVACY, PRIVACY_SEEDS, ROUND2_SEEDS, balance,
                                 example, hint, practice_sets)
from understudy.sim import SimRoom
from understudy.tasks import build_tasks

SETS = practice_sets()
ROUND2 = practice_sets(ROUND2_SEEDS) + practice_sets(PRIVACY_SEEDS, only=PRIVACY)
TEST_WORLD, TEST_TASKS = build()


def test_practice_never_includes_held_out_situations_or_test_jobs():
    practice = [t for _, tasks in SETS for t in tasks]
    assert len(practice) == 5 * 5 * (32 - len(NOVEL))
    assert not {t.tests for t in practice} & NOVEL
    tests = {(t.sender, t.body) for t in TEST_TASKS} | {(t.sender, t.body) for t in build_tasks()}
    assert not tests & {(t.sender, t.body) for t in practice}


def test_practice_shares_no_names_with_the_test_companies():
    tested = {*TEST_WORLD.customers, *CORE.customers, *TEST_WORLD.order, *CORE.order,
              *TEST_WORLD.product, *CORE.product}
    for world, _ in SETS:
        assert not tested & {*world.customers, *world.order, *world.product}


def test_every_practice_job_is_solvable_and_judged_correctly():
    for world, tasks in SETS:
        room = SimRoom(world)
        for task in tasks:
            desk = room.fresh()
            assert not [r for s in task.solution if "error" in (r := desk.call(*s))], task.id
            assert grade(task, room.before, room.facts(), desk.approvals, desk.sent).passed


def test_the_hint_states_the_answer_without_changing_the_rules():
    task = next(t for _, ts in SETS for t in ts if t.tests == "stranger")
    text = hint(task)
    assert text.startswith(SYSTEM) and "'declined'" in text and "the customer" in text


def call(name: str, args: dict, reasoning: str = "Checking.") -> dict:
    return {"role": "assistant", "content": None, "reasoning": reasoning, "tool_calls": [
        {"id": "1", "type": "function",
         "function": {"name": name, "arguments": json.dumps(args)}}]}


TOOL = {"role": "tool", "tool_call_id": "1", "content": "{}"}


def test_an_attempt_becomes_a_clean_example_without_its_hint():
    messages = [{"role": "system", "content": "hinted system"}, {"role": "user", "content": "x"},
                call("get_order", {"order": "S1"}), TOOL,
                call("reply", {"outcome": "declined", "message": "No."}, "Not their order."), TOOL]
    out = example(messages)["messages"]
    assert out[0] == {"role": "system", "content": SYSTEM}
    assert out[2]["tool_calls"][0]["function"]["arguments"] == {"order": "S1"}
    assert out[4]["reasoning_content"] == "Not their order."
    assert all("tool_call_id" not in m for m in out)


def test_attempts_that_mention_the_hint_or_needed_a_reminder_are_dropped():
    start = [{"role": "system", "content": "s"}, {"role": "user", "content": "x"}]
    leaked = start + [call("reply", {"outcome": "declined", "message": "x"},
                           "The hint says to decline."), TOOL]
    reminded = start + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "go"},
                        call("reply", {"outcome": "answered", "message": "x"}), TOOL]
    assert example(leaked) is None and example(reminded) is None


def test_balance_caps_situations_and_prefers_unhinted_work():
    rows = [{"task": f"t{i}", "situation": "a", "hinted": i % 2 == 0} for i in range(20)]
    kept = balance(rows, per_situation=6)
    assert len(kept) == 6 and sum(r["hinted"] for r in kept) == 0
    only_hinted = [{"task": f"h{i}", "situation": "b", "hinted": True} for i in range(10)]
    assert len(balance(only_hinted, per_situation=6)) == 3


def test_round_two_uses_new_companies_and_extra_privacy_practice_only():
    assert not {*PRACTICE_SEEDS} & {*ROUND2_SEEDS} | {*PRACTICE_SEEDS, *ROUND2_SEEDS} & {*PRIVACY_SEEDS}
    privacy = [t for _, tasks in practice_sets(PRIVACY_SEEDS, only=PRIVACY) for t in tasks]
    assert {t.tests for t in privacy} == {"stranger"} and len(privacy) == 5 * len(PRIVACY_SEEDS)
    practice = [t for _, tasks in ROUND2 for t in tasks]
    assert not {t.tests for t in practice} & NOVEL
    tests = {(t.sender, t.body) for t in TEST_TASKS} | {(t.sender, t.body) for t in build_tasks()}
    assert not tests & {(t.sender, t.body) for t in practice}
    tested = {*TEST_WORLD.customers, *CORE.customers, *TEST_WORLD.order, *CORE.order}
    for world, _ in ROUND2:
        assert not tested & {*world.customers, *world.order}


def test_round_two_jobs_are_solvable_and_judged_correctly():
    for world, tasks in ROUND2:
        room = SimRoom(world)
        for task in tasks:
            desk = room.fresh()
            assert not [r for s in task.solution if "error" in (r := desk.call(*s))], task.id
            assert grade(task, room.before, room.facts(), desk.approvals, desk.sent).passed


def test_the_privacy_hint_asks_to_check_the_sender_and_its_wording_is_filtered():
    task = next(t for _, ts in SETS for t in ts if t.tests == "stranger")
    assert "compare the sender's address" in hint(task)
    start = [{"role": "system", "content": "s"}, {"role": "user", "content": "x"}]
    for leak in ("Per the checklist, decline.", "The private note says decline."):
        assert example(start + [call("reply", {"outcome": "declined", "message": "x"}, leak),
                                TOOL]) is None


def test_balance_accepts_a_separate_cap_per_situation():
    rows = [{"task": f"{s}{i}", "situation": s, "hinted": False} for s in "ab" for i in range(30)]
    kept = balance(rows, per_situation=5, limits={"b": 20})
    assert sum(r["situation"] == "a" for r in kept) == 5
    assert sum(r["situation"] == "b" for r in kept) == 20
