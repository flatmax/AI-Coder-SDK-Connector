#!/usr/bin/env python3
"""What ``background_tasks_changed`` lists, and when the CLI sends it.

A spike, not a test: it drives the real bundled CLI with the user's login and
costs a few cents, so it lives in ``scripts/``. The question is what an
indicator of running background work can be driven by
(``specs5/known-issues.md`` § *Nothing shows that background work is
running*): a ``Monitor`` is already known to appear in the snapshot; this
measures a ``run_in_background`` Bash command and a background subagent.

Prints only the task traffic — every ``SystemMessage`` but ``init``, every
``Task*`` message, and each ``ResultMessage`` — from the first turn until the
snapshot is empty again after a second result, or ``--wait`` runs out.

Usage::

    .venv/bin/python scripts/probe_background_tasks.py [--model haiku]
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import tempfile
import time
from pathlib import Path
from typing import Any

PROMPT = (
    "Do exactly these two things, in one message, then end your turn:\n"
    "1. Call the Bash tool with command `sleep 6; echo BASH-DONE` and "
    "run_in_background set to true.\n"
    "2. Call the Task tool with subagent_type general-purpose, "
    "run_in_background set to true, description 'probe agent', and prompt "
    "'Run the Bash command `sleep 10; echo AGENT-DONE` and reply with its "
    "output.'\n"
    "After both tool results arrive, reply with just the word armed. Do not "
    "wait for either. When each finishes, reply with just: noted."
)


def _plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out = {"__class__": type(value).__name__}
        for f in dataclasses.fields(value):
            out[f.name] = _plain(getattr(value, f.name))
        return out
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _show(t0: float, message: Any) -> bool:
    """Print ``message`` if it is task traffic; True if it emptied the set."""
    from claude_agent_sdk import ResultMessage, SystemMessage

    stamp = f"[{time.monotonic() - t0:6.1f}s]"
    if isinstance(message, ResultMessage):
        print(f"{stamp} ResultMessage subtype={message.subtype}", flush=True)
        return False
    if not isinstance(message, SystemMessage):
        return False
    if getattr(message, "subtype", None) == "init":
        return False
    plain = _plain(message)
    data = plain.get("data") or {}
    for noisy in ("uuid", "session_id"):
        data.pop(noisy, None)
    print(f"{stamp} {type(message).__name__} {json.dumps(plain, default=str)[:900]}", flush=True)
    return message.subtype == "background_tasks_changed" and not data.get("tasks")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--wait", type=float, default=120.0)
    args = parser.parse_args()

    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage

    scratch = Path(tempfile.mkdtemp(prefix="aic-bgtasks-probe-"))
    options = ClaudeAgentOptions(
        cwd=str(scratch),
        model=args.model,
        allowed_tools=["Bash", "Task"],
        include_partial_messages=True,
        extra_args={"replay-user-messages": None},
    )
    t0 = time.monotonic()
    async with ClaudeSDKClient(options=options) as client:
        await client.query(PROMPT)
        print("=== turn 1 ===", flush=True)
        async for message in client.receive_response():
            _show(t0, message)

        print("=== between turns ===", flush=True)
        results = 0

        async def drain() -> None:
            nonlocal results
            emptied = False
            async for message in client.receive_messages():
                emptied = _show(t0, message) or emptied
                if isinstance(message, ResultMessage):
                    results += 1
                if emptied and results >= 1:
                    # Read briefly past the last change, for a trailing reply.
                    try:
                        await asyncio.wait_for(_rest(client, t0), timeout=8)
                    except asyncio.TimeoutError:
                        pass
                    return

        try:
            await asyncio.wait_for(drain(), timeout=args.wait)
        except asyncio.TimeoutError:
            print("=== the set never emptied within the wait ===", flush=True)
        else:
            print("=== background set empty ===", flush=True)


async def _rest(client: Any, t0: float) -> None:
    async for message in client.receive_messages():
        _show(t0, message)


if __name__ == "__main__":
    asyncio.run(main())
