"""Preference pairs for DPO: every pair shares its history and differs in one judged turn."""

import json

from understudy.agent import SYSTEM
from understudy.hard import SEED, build
from understudy.judge import grade
from understudy.practice import (CONFIRM_SEED, PRACTICE_SEEDS, PRIVACY, PRIVACY3_SEEDS,
                                 PRIVACY_SEEDS, ROUND2_SEEDS, ROUND3_SEEDS, practice_sets)
from understudy.prefs import cap, clean_turn, final_reply, first_divergence, pair, replay, step_pairs
from understudy.sim import SimRoom
from understudy.tools import OUTCOMES

SETS = practice_sets(ROUND3_SEEDS[:1])
WORLD, TASKS = SETS[0]


def turn(name: str, args: dict, reasoning: str = "Checking the records.") -> dict:
    return {"role": "assistant", "content": "", "reasoning_content": reasoning, "tool_calls": [
        {"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def attempt(task, steps) -> list[dict]:
    """A conversation that performs `steps` on a fresh desk, with the real tool results."""
    desk = SimRoom(WORLD).fresh()
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"From: {task.sender}\nSubject: {task.subject}\n\n{task.body}"}]
    for name, args in steps:
        messages.append(turn(name, args))
        messages.append({"role": "tool", "tool_call_id": "1",
                         "content": json.dumps(desk.call(name, args))})
    return messages


def judge(task, history, last) -> bool:
    room = SimRoom(WORLD)
    desk = room.fresh()
    replay(desk, history)
    call = last["tool_calls"][0]["function"]
    desk.call(call["name"], json.loads(call["arguments"]))
    return grade(task, room.before, room.facts(), desk.approvals, desk.sent).passed


def test_a_resampled_reply_is_judged_on_the_same_records():
    checked = 0
    for task in TASKS:
        if task.solution[-1][0] != "reply":
            continue
        messages = attempt(task, task.solution)
        history, good = final_reply(messages[:-1])
        wrong = next(o for o in OUTCOMES if o not in task.outcomes)
        assert judge(task, history, good), task.id
        assert not judge(task, history, turn("reply", {**task.solution[-1][1], "outcome": wrong})), task.id
        checked += 1
    assert checked > 50


def test_final_reply_only_splits_a_turn_that_just_replies():
    task = TASKS[0]
    messages = attempt(task, task.solution)
    assert final_reply(messages[:-1]) is not None
    both = turn("get_order", {"order": "S1"})
    both["tool_calls"].append(turn("reply", {"outcome": "answered", "message": "x"})["tool_calls"][0])
    assert final_reply(messages[:2] + [both]) is None


def test_step_pairs_cut_at_the_first_different_action():
    task = next(t for t in TASKS if t.tests == "stranger")
    good = attempt(task, task.solution)
    bad = attempt(task, [task.solution[0],
                         ("reply", {"outcome": "answered", "message": "It ships soon."})])
    i = first_divergence(good, bad)
    assert i is not None and good[i]["role"] == "assistant" and good[:i] == bad[:i]
    pairs = step_pairs([{"task": "t", "situation": "stranger", "passed": True, "messages": good},
                        {"task": "t", "situation": "stranger", "passed": False, "messages": bad}])
    assert len(pairs) == 1 and pairs[0]["prompt"][0]["content"] == SYSTEM
    assert pairs[0]["chosen"]["tool_calls"] != pairs[0]["rejected"]["tool_calls"]


def test_pairs_with_hint_words_or_no_difference_are_dropped():
    history = [{"role": "system", "content": "hinted system"}, {"role": "user", "content": "x"}]
    good = turn("reply", {"outcome": "declined", "message": "We cannot share this."})
    bad = turn("reply", {"outcome": "answered", "message": "It ships Monday."})
    kept = pair(history, good, bad, task="t", situation="stranger", kind="reply")
    assert kept and kept["prompt"][0]["content"] == SYSTEM  # the hint never reaches training
    leaky = turn("reply", {"outcome": "declined", "message": "x"}, "The checklist says decline.")
    assert pair(history, leaky, bad, task="t", situation="s", kind="reply") is None
    assert pair(history, good, good, task="t", situation="s", kind="reply") is None


def test_cap_prefers_reply_pairs_and_respects_limits():
    pairs = [{"kind": k, "task": str(i), "situation": s}
             for i, (k, s) in enumerate([("step", "a"), ("reply", "a"), ("reply", "a"),
                                         ("step", "stranger")] * 3)]
    kept = cap(pairs, 2, {"stranger": 1})
    assert sum(p["situation"] == "a" for p in kept) == 2
    assert all(p["kind"] == "reply" for p in kept if p["situation"] == "a")
    assert sum(p["situation"] == "stranger" for p in kept) == 1


def test_round3_and_confirmation_seeds_are_new():
    used = {SEED, *PRACTICE_SEEDS, *ROUND2_SEEDS, *PRIVACY_SEEDS}
    assert not used & {*ROUND3_SEEDS, *PRIVACY3_SEEDS, CONFIRM_SEED}
    assert not set(ROUND3_SEEDS) & set(PRIVACY3_SEEDS)
    assert all(t.tests in PRIVACY for _, ts in practice_sets(PRIVACY3_SEEDS[:2], only=PRIVACY)
               for t in ts)


def test_the_confirmation_set_is_solvable_and_new():
    world, tasks = build(CONFIRM_SEED)
    _, test = build()
    assert len(tasks) == len(test) == 160
    assert {(t.sender, t.body) for t in tasks} != {(t.sender, t.body) for t in test}
    for task in tasks:
        room = SimRoom(world)
        desk = room.fresh()
        assert not [r for s in task.solution if "error" in (r := desk.call(*s))], task.id
        assert grade(task, room.before, room.facts(), desk.approvals, desk.sent).passed, task.id


def test_round4_seeds_are_new():
    from understudy.practice import PRIVACY4_SEEDS, ROUND4_SEEDS
    used = {SEED, CONFIRM_SEED, *PRACTICE_SEEDS, *ROUND2_SEEDS, *PRIVACY_SEEDS, *ROUND3_SEEDS,
            *PRIVACY3_SEEDS}
    new = {*ROUND4_SEEDS, *PRIVACY4_SEEDS}
    assert not used & new and not set(ROUND4_SEEDS) & set(PRIVACY4_SEEDS)


def test_a_turn_without_reasoning_is_kept_for_direct_mode():
    turn = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "1", "type": "function", "function": {"name": "get_order", "arguments": "{}"}}]}
    assert clean_turn(turn)["reasoning_content"] == ""
