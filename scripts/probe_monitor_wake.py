#!/usr/bin/env python3
"""What the SDK stream carries when a ``Monitor`` event wakes main after a turn.

A spike, not a test: it drives the real bundled CLI with the user's login and
costs a few cents, so it lives in ``scripts/``. It prints every raw SDK message
from the moment a Monitor is armed until main has answered the event, so the
wake-up's shape is read off the wire rather than assumed
(``specs5/known-issues.md`` § *Main's reply to a Monitor event*).

The sequence:

1. Arm a Monitor on ``tail -F`` of an empty scratch file and end the turn.
2. Keep reading the stream between turns, the way ``_drain_background`` does.
3. Append a matching line and print everything that arrives until a second
   ``ResultMessage``.

Options mirror the app's where they change what the stream carries:
``include_partial_messages`` and ``--replay-user-messages``.

Usage::

    .venv/bin/python scripts/probe_monitor_wake.py [--model haiku] [--bash]

``--bash`` arms a ``run_in_background`` Bash command instead, the other wake-up
the same gap swallows.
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


def _show(t0: float, message: Any) -> None:
    from claude_agent_sdk import StreamEvent

    if isinstance(message, StreamEvent):
        event = message.event or {}
        kind = event.get("type")
        # Deltas are noise for this question; their framing is not.
        if kind in ("content_block_delta",):
            return
        print(
            f"[{time.monotonic() - t0:6.1f}s] StreamEvent {kind} "
            f"parent={message.parent_tool_use_id}",
            flush=True,
        )
        return
    text = json.dumps(_plain(message), default=str)
    if len(text) > 1500:
        text = text[:1500] + " …"
    print(f"[{time.monotonic() - t0:6.1f}s] {text}", flush=True)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="haiku")
    parser.add_argument("--bash", action="store_true")
    parser.add_argument("--wait", type=float, default=90.0)
    args = parser.parse_args()

    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage

    scratch = Path(tempfile.mkdtemp(prefix="aic-monitor-probe-"))
    watched = scratch / "watch.log"
    watched.write_text("")

    if args.bash:
        prompt = (
            "You must call the Bash tool now, with command `sleep 8; echo "
            "DONE-42` and run_in_background set to true. Do not wait for it "
            "or poll. Only after the tool result says it is running, reply "
            "with just the word armed and end your turn. When it finishes, "
            "reply with just: finished."
        )
        tools = ["Bash"]
    else:
        prompt = (
            "Use the Monitor tool with the command "
            f"`tail -n0 -F {watched} | grep --line-buffered READY` and the "
            "description 'probe'. After it starts, reply with just the word "
            "armed and end your turn. When an event arrives, reply with just: "
            "got it."
        )
        tools = ["Monitor"]

    options = ClaudeAgentOptions(
        cwd=str(scratch),
        model=args.model,
        allowed_tools=tools,
        include_partial_messages=True,
        extra_args={"replay-user-messages": None},
    )
    t0 = time.monotonic()
    async with ClaudeSDKClient(options=options) as client:
        await client.query(prompt)
        print("=== turn 1 ===", flush=True)
        async for message in client.receive_response():
            _show(t0, message)

        print("=== between turns ===", flush=True)
        results = 0

        async def drain() -> None:
            nonlocal results
            async for message in client.receive_messages():
                _show(t0, message)
                if isinstance(message, ResultMessage):
                    results += 1
                    return

        reader = asyncio.create_task(drain())
        if not args.bash:
            await asyncio.sleep(3)
            print(f"[{time.monotonic() - t0:6.1f}s] >>> appending READY line", flush=True)
            with watched.open("a") as fh:
                fh.write("READY 42\n")
        try:
            await asyncio.wait_for(reader, timeout=args.wait)
        except asyncio.TimeoutError:
            print("=== no wake-up result within the wait ===", flush=True)
        else:
            print("=== wake-up ended ===", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
