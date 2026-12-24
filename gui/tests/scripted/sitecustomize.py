"""Stands in for Claude in the end-to-end tests of Ask Claude (tests/ask.spec.ts): the app's own
engine, sessions and permission cards, with the Agent SDK client replaced by a script. Python runs
this at startup when the folder is on PYTHONPATH; it acts only in the app's backend.

What Claude does is chosen by words in the question: `[web]` asks to search the web first. Every
answer stops halfway until the file `~/.watchdog/e2e-answer` exists, so a test can leave the screen
while Claude is working."""

import asyncio
import sys
from pathlib import Path

if any("watchdog.gui.server" in a for a in getattr(sys, "orig_argv", [])):
    from claude_agent_sdk import (AssistantMessage, PermissionResultAllow, ResultMessage, StreamEvent,
                                  TextBlock, ToolPermissionContext, ToolResultBlock, ToolUseBlock, UserMessage)

    from watchdog.gui import chat

    GO = Path.home() / ".watchdog" / "e2e-answer"

    class ScriptedClaude:
        def __init__(self, options):
            self.options, self.prompt, self.stopped, self.cost = options, "", False, 0.0

        async def connect(self):
            pass

        async def disconnect(self):
            pass

        async def interrupt(self):
            self.stopped = True

        async def query(self, prompt):
            self.prompt, self.stopped = prompt, False

        async def _use(self, name, tool_input):
            hook_free = await self.options.can_use_tool(name, tool_input, ToolPermissionContext())
            return isinstance(hook_free, PermissionResultAllow)

        async def receive_response(self):
            if "[web]" in self.prompt:
                query = {"query": "Port Calder harbour lease"}
                yield AssistantMessage(content=[ToolUseBlock("t1", "WebSearch", query)], model="m")
                allowed = await self._use("WebSearch", query)
                yield UserMessage(content=[ToolResultBlock("t1", "Links: []" if allowed else "Declined", not allowed)])
            yield StreamEvent(uuid="u", session_id="scripted", event={
                "type": "content_block_delta", "delta": {"type": "text_delta", "text": "The first half, "}})
            while not GO.exists() and not self.stopped:
                await asyncio.sleep(0.05)
            if not self.stopped:
                yield AssistantMessage(content=[TextBlock(f"The first half, then the rest. You sent: {self.prompt}")], model="m")
            self.cost += 0.03
            yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                                session_id="scripted", total_cost_usd=self.cost, result=None)

    chat.make_client = ScriptedClaude
    chat.session_auth_env = lambda session: {}
