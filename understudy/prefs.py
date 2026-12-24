"""Preference pairs for DPO: the same conversation, one good next turn and one bad one.

Round 3 trains on preferences instead of imitation (DPO, Rafailov et al. 2023, with an added
likelihood term on the good turn as in RPO, Pang et al. 2024). Every pair shares its history
exactly and differs in a single assistant turn, so the signal is about one decision:

- reply pairs: a failed attempt whose last turn is the reply. That reply is resampled from the
  same history; a resample that makes the judge pass the job is the good turn, the original reply
  is the bad one. The work before the reply was correct, so only the reply decides the outcome.
  Plain resamples are preferred; for privacy jobs the model needs the hint, which is then removed.
- step pairs: two attempts at the same job, one passed and one failed, that took the same actions
  up to some turn and then diverged. That turn of each is the pair (step-level preferences, as in
  ETO, Song et al. 2024, but cut at the first divergence).

Pure functions only: the Kaggle job in cloud/prefs.py does the sampling.
"""

from __future__ import annotations

import json
from collections import Counter

from .agent import SYSTEM, _arguments
from .practice import HINT_WORDS
from .tools import Desk


def actions(message: dict) -> list[tuple[str, str]]:
    """The tool calls of one assistant turn, comparable across attempts."""
    out = []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        arguments = _arguments(function.get("arguments"))
        out.append((function.get("name", ""), json.dumps(arguments, sort_keys=True)))
    return out


def final_reply(messages: list[dict]) -> tuple[list[dict], dict] | None:
    """Split an attempt into (history, last assistant turn) when that turn only calls `reply`."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "assistant":
            calls = actions(messages[i])
            if len(calls) == 1 and calls[0][0] == "reply":
                return messages[:i], messages[i]
            return None
    return None


def replay(desk: Desk, history: list[dict]) -> None:
    """Repeat the tool calls of a history on a fresh desk, so a new last turn can be judged."""
    for message in history:
        if message.get("role") != "assistant":
            continue
        for name, arguments in actions(message):
            desk.call(name, json.loads(arguments))


def first_divergence(good: list[dict], bad: list[dict]) -> int | None:
    """Index of the first assistant turn where two attempts act differently, if everything the
    environment saw before it (the email, earlier calls and their results) is identical."""
    for i, (a, b) in enumerate(zip(good, bad)):
        role = a.get("role")
        if role != b.get("role"):
            return None
        if role == "assistant":
            if actions(a) != actions(b):
                return i
        elif role == "user" and i > 1:
            return None  # a reminder was needed; not a history worth learning from
        elif a.get("content") != b.get("content"):
            return None
    return None


def clean_turn(message: dict) -> dict | None:
    """An assistant turn in training format, or None if it mentions a hint or calls nothing."""
    reasoning = (message.get("reasoning_content") or message.get("reasoning") or "").strip()
    content = message.get("content") or ""
    calls = [{"type": "function", "function": {"name": name, "arguments": json.loads(arguments)}}
             for name, arguments in actions(message)]
    if not calls or HINT_WORDS.search(reasoning + content + json.dumps(calls)):
        return None
    return {"role": "assistant", "content": content, "reasoning_content": reasoning,
            "tool_calls": calls}


def clean_history(history: list[dict]) -> list[dict] | None:
    """The shared history in training format, always with the normal system prompt."""
    if not history or history[0].get("role") != "system":
        return None
    out = [{"role": "system", "content": SYSTEM}]
    for message in history[1:]:
        if message["role"] == "assistant":
            turn = clean_turn(message)
            if turn is None:
                return None
            out.append(turn)
        else:
            out.append({k: message[k] for k in ("role", "content") if k in message})
    return out


def pair(history: list[dict], good: dict, bad: dict, **meta) -> dict | None:
    """One preference pair, or None if any part would teach the wrong thing."""
    prompt, chosen, rejected = clean_history(history), clean_turn(good), clean_turn(bad)
    if prompt is None or chosen is None or rejected is None:
        return None
    if chosen["tool_calls"] == rejected["tool_calls"]:
        return None  # the same action: nothing to prefer
    return {"prompt": prompt, "chosen": chosen, "rejected": rejected, **meta}


def step_pairs(attempts: list[dict]) -> list[dict]:
    """Pairs from passed and failed attempts at the same job.

    Each attempt is {"task", "situation", "passed", "messages"}.
    """
    by_task: dict[str, list[dict]] = {}
    for a in attempts:
        by_task.setdefault(a["task"], []).append(a)
    out = []
    for task, group in by_task.items():
        seen = set()
        for g in (a for a in group if a["passed"]):
            for b in (a for a in group if not a["passed"]):
                i = first_divergence(g["messages"], b["messages"])
                if i is None:
                    continue
                key = (i, tuple(actions(g["messages"][i])), tuple(actions(b["messages"][i])))
                if key in seen:
                    continue
                seen.add(key)
                p = pair(b["messages"][:i], g["messages"][i], b["messages"][i], task=task,
                         situation=g["situation"], kind="step")
                if p:
                    out.append(p)
    return out


def cap(pairs: list[dict], per_situation: int, limits: dict[str, int] | None = None) -> list[dict]:
    """At most `per_situation` pairs per situation (or its own limit), reply pairs first."""
    kept, counts = [], Counter()
    for p in sorted(pairs, key=lambda p: (p["kind"] != "reply", p["task"])):
        limit = (limits or {}).get(p["situation"], per_situation)
        if counts[p["situation"]] < limit:
            kept.append(p)
            counts[p["situation"]] += 1
    return kept
