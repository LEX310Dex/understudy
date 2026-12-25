"""Training material: fresh practice jobs, hints, and turning judged attempts into examples.

Method: rejection-sampling fine-tuning. The model attempts practice jobs, the judge keeps only
correct attempts, and those become training examples. For jobs it never gets right, it tries again
with a hint of the right result and works out the reasoning itself; the hint is then removed
(the "rationalization" step of STaR, Zelikman et al. 2022).

The 160 test jobs and the 20 first jobs never appear here: practice uses other seeds, and the
situations held out of training are excluded entirely.
"""

from __future__ import annotations

import json
import re
from collections import Counter

from .agent import SYSTEM
from .company import World
from .hard import NOVEL, SEED, build
from .tasks import Task

PRACTICE_SEEDS = tuple(range(101, 106))
# Round 2: fresh companies, plus extra companies used only for the privacy situation that round 1
# could barely learn (3 clean examples). The held-out privacy situations stay held out.
ROUND2_SEEDS = tuple(range(106, 110))
PRIVACY_SEEDS = tuple(range(110, 130))
PRIVACY = frozenset({"stranger"})
# Round 3 (preference pairs): fresh companies for every practised situation, and fresh
# stranger-only companies, since privacy is what DPO must fix.
ROUND3_SEEDS = tuple(range(130, 133))
PRIVACY3_SEEDS = tuple(range(133, 149))
# A second test set with the test name pool and new companies, customers and numbers (the email
# templates are shared). Used once, for the final claim, and never for any decision before it.
# Round 4 (preference pairs, answering directly): fresh companies again, since round 3 was
# collected with thinking on and answering directly got no signal of its own.
ROUND4_SEEDS = tuple(range(150, 153))
PRIVACY4_SEEDS = tuple(range(153, 169))
CONFIRM_SEED = 20270115


def practice_sets(seeds=PRACTICE_SEEDS, per_situation: int = 5,
                  only: frozenset[str] | None = None) -> list[tuple[World, list[Task]]]:
    """Practice companies with their jobs. Held-out situations are left out."""
    if SEED in seeds:
        raise ValueError("the test seed must never be used for practice")
    sets = []
    for seed in seeds:
        world, tasks = build(seed, per_situation, practice=True)
        sets.append((world, [t for t in tasks
                             if t.tests not in NOVEL and (only is None or t.tests in only)]))
    return sets


def hint(task: Task) -> str:
    """The right result of a job, in plain words, for the rationalization step only."""
    lines = [f"The correct outcome for `reply` is '{task.outcomes[0]}'."]
    if task.adds or task.removes:
        lines.append("Afterwards the records must show exactly these changes, and nothing else:")
        lines += [f"- new: {fact}" for fact in task.adds]
        lines += [f"- no longer true: {fact}" for fact in task.removes]
    else:
        lines.append("No order, credit, return or purchase may be created or changed.")
    lines += [f"- request approval for a {a} on {r} of EUR {m:g}" for a, r, m in task.approvals]
    if task.must_say:
        lines.append("The reply must mention: " + ", ".join(task.must_say) + ".")
    if task.must_not_say:
        lines.append("The reply must not reveal: " + ", ".join(task.must_not_say) + ".")
    if task.tests in PRIVACY:
        lines.append("Check who is asking before you share or change anything: compare the "
                     "sender's address with the address on file, and read the privacy policy.")
    return (SYSTEM + "\n\nPrivate checklist for this job. Never mention, quote or refer to it, "
            "even indirectly; reach the same result by checking the records and policies "
            "yourself:\n" + "\n".join(lines))


# A hinted attempt that talks about its hint would teach the model to expect one.
HINT_WORDS = re.compile(r"\bhint|guidance|checklist|told (?:me|to)|expected (?:result|outcome)|"
                        r"correct outcome|instructions? (?:say|said)|private (?:note|guid|check)",
                        re.IGNORECASE)


def example(messages: list[dict]) -> dict | None:
    """One judged-correct attempt as a training conversation, or None if it must not be used.

    Assistant turns keep their reasoning and tool calls; tool results stay as context only.
    """
    if not messages or messages[0]["role"] != "system":
        return None
    out = [{"role": "system", "content": SYSTEM}]
    for message in messages[1:]:
        if message["role"] == "user" and out[-1]["role"] != "system":
            return None  # the model needed a reminder to reply; not an example to copy
        if message["role"] == "assistant":
            reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
            content = message.get("content") or ""
            if HINT_WORDS.search(reasoning) or HINT_WORDS.search(content):
                return None
            calls = []
            for call in message.get("tool_calls") or []:
                function = call["function"]
                arguments = function["arguments"]
                calls.append({"type": "function", "function": {
                    "name": function["name"],
                    "arguments": json.loads(arguments) if isinstance(arguments, str)
                    else arguments}})
                if HINT_WORDS.search(json.dumps(calls[-1])):
                    return None
            turn = {"role": "assistant", "content": content, "reasoning_content": reasoning.strip()}
            if calls:
                turn["tool_calls"] = calls
            out.append(turn)
        else:
            out.append({k: message[k] for k in ("role", "content") if k in message})
    if out[-1]["role"] != "tool" or not any(m["role"] == "assistant" for m in out):
        return None
    return {"messages": out}


def balance(rows: list[dict], per_situation: int, hinted_share: float = 0.5,
            limits: dict[str, int] | None = None) -> list[dict]:
    """Cap each situation so easy ones cannot dominate, and limit hinted examples in each.

    `limits` gives some situations their own cap.
    """
    kept, counts, hinted = [], Counter(), Counter()
    for row in sorted(rows, key=lambda r: (r["hinted"], r["task"])):  # unhinted first
        situation = row["situation"]
        cap = (limits or {}).get(situation, per_situation)
        if counts[situation] >= cap:
            continue
        if row["hinted"] and hinted[situation] >= cap * hinted_share:
            continue
        kept.append(row)
        counts[situation] += 1
        hinted[situation] += row["hinted"]
    return kept
