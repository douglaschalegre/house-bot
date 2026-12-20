import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from mcp.types import Tool, ToolAnnotations
from openai.types.chat import ChatCompletion

from app.bot import build_help_text
from app.bot.finance_chat import register_finance_chat
from app.finance.agent import MAX_CALLS, FinanceAgent


def completion(name=None, arguments='{"inicio":"2026-12"}'):
    message = {"role": "assistant", "content": "Foi R$ 10,10."}
    if name:
        message = {
            "role": "assistant",
            "tool_calls": [
                {
                    "type": "function",
                    "id": "call_1",
                    "function": {"name": name, "arguments": arguments},
                }
            ],
        }
    return ChatCompletion(
        id="answer",
        model="test",
        object="chat.completion",
        created=1,
        choices=[
            {
                "index": 0,
                "finish_reason": "tool_calls" if name else "stop",
                "message": message,
            }
        ],
    )


class AgentTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        client = Mock()
        self.create = client.with_options.return_value.chat.completions.create
        self.agent = FinanceAgent(client, "https://dindin.test", "private-test-token")
        tools = [
            Tool(
                name=name,
                description="test",
                inputSchema={"type": "object"},
                annotations=ToolAnnotations(readOnlyHint=read_only),
            )
            for name, read_only in [
                ("consultar_gastos", True),
                ("sync", True),
                ("contribuicoes", False),
            ]
        ]
        self.session = AsyncMock()
        self.session.list_tools.return_value = Obj(tools=tools)
        self.session.call_tool.return_value = Obj(
            isError=False, structuredContent={"total_brl": "10.10"}
        )

    async def test_selected_mcp_tool_result_reaches_model_without_token(self):
        self.create.side_effect = [completion("consultar_gastos"), completion()]
        answer = await self.agent._chat(self.session, "Quanto?", [])
        self.assertIn("10,10", answer)
        self.session.call_tool.assert_awaited_once_with(
            "consultar_gastos", {"inicio": "2026-12"}
        )
        args = self.create.call_args.kwargs
        self.assertFalse(args["store"])
        self.assertEqual(
            [t["function"]["name"] for t in args["tools"]], ["consultar_gastos"]
        )
        self.assertNotIn("private-test-token", str(args))
        result = args["messages"][-1]
        self.assertEqual(result["tool_call_id"], "call_1")
        self.assertEqual(json.loads(result["content"]), {"total_brl": "10.10"})

    async def test_unapproved_calls_and_invalid_arguments_never_reach_mcp(self):
        for call in [
            completion("sync"),
            completion("contribuicoes"),
            completion("consultar_gastos", "[]"),
        ]:
            self.create.return_value = call
            with self.assertRaises(ValueError):
                await self.agent._chat(self.session, "Pergunta", [])
        self.session.call_tool.assert_not_awaited()

    async def test_bounded_calls_and_no_raw_errors(self):
        self.create.return_value = completion("consultar_gastos")
        with self.assertRaises(RuntimeError):
            await self.agent._chat(self.session, "Pergunta", [])
        self.assertEqual(self.session.call_tool.await_count, MAX_CALLS)
        self.session.call_tool.return_value = Obj(isError=True, content="sensitive")
        with self.assertRaisesRegex(RuntimeError, "^Finance query failed$"):
            await self.agent._chat(self.session, "Pergunta", [])


class DiscordFinanceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
        bot._connection.user = Obj(id=77)
        self.agent = AsyncMock()
        self.agent.answer.return_value = "R$ 20,00"
        register_finance_chat(bot, self.agent, 45)
        self.receive = bot.extra_events["on_message"][0]

    def message(self, text, *, author=1, ref=None, channel=45, bot=False):
        return Obj(
            author=Obj(id=author, bot=bot),
            content=text,
            webhook_id=None,
            channel=Obj(id=channel, typing=nullcontext),
            reference=Obj(message_id=ref) if ref else None,
            reply=AsyncMock(return_value=Obj(id=93)),
        )

    def test_help_advertises_chat_only_when_configured(self):
        self.assertNotIn("Dindin,", build_help_text())
        help_text = build_help_text(chat_enabled=True)
        self.assertIn("Dindin,", help_text)
        self.assertLessEqual(len(help_text), 2000)

    async def test_channel_and_trigger(self):
        for msg in [
            self.message("Quanto?"),
            self.message("Dindin, teste", bot=True),
            self.message("<@77> oi", channel=1),
            self.message("<@88> oi"),
        ]:
            await self.receive(msg)
            msg.reply.assert_not_awaited()
        self.agent.answer.assert_not_awaited()
        msg = self.message("<@!77> Quanto?")
        await self.receive(msg)
        self.agent.answer.assert_awaited_once_with("Quanto?", [])
        args = msg.reply.call_args.kwargs
        self.assertFalse(args["mention_author"])
        self.assertFalse(args["allowed_mentions"].everyone)
        self.assertTrue(args["suppress_embeds"])

    async def test_context_bound_to_author_and_reply_and_expires(self):
        await self.receive(self.message("Dindin, Café?"))
        await self.receive(self.message("E ontem?", author=2, ref=93))
        await self.receive(self.message("E ontem?", ref=94))
        self.assertEqual(self.agent.answer.await_count, 1)
        await self.receive(self.message("E no débito?", ref=93))
        self.agent.answer.assert_awaited_with(
            "E no débito?",
            [
                {"role": "user", "content": "Café?"},
                {"role": "assistant", "content": "R$ 20,00"},
            ],
        )
        with patch("app.bot.finance_chat.time", monotonic=lambda: float("inf")):
            await self.receive(self.message("E ontem?", ref=93))
        self.assertEqual(self.agent.answer.await_count, 2)

    async def test_failure_is_generic_and_conversation_recovers(self):
        self.agent.answer.side_effect = [TimeoutError("secret"), "a" * 2500]
        first = self.message("Dindin, teste")
        with self.assertLogs("app.bot.finance_chat") as logs:
            await self.receive(first)
        self.assertNotIn("secret", str(logs.output) + str(first.reply.call_args))
        second = self.message("Dindin, outra")
        await self.receive(second)
        self.assertLessEqual(len(second.reply.call_args.args[0]), 2000)
        self.assertEqual(self.agent.answer.await_count, 2)
