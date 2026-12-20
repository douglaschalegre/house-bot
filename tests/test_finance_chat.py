import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, Mock, call, patch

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
                ("listar_filtros", True),
                ("consultar_gastos", True),
                ("sync", True),
                ("contribuicoes", False),
            ]
        ]
        self.session = AsyncMock()
        self.session.list_tools.return_value = Obj(tools=tools)
        self.labels = {
            "categorias": {
                "House": ["Casa", "Contas da casa"],
                "Food": ["Alimentação"],
                "Pets": [],
            },
            "categorias_orcamento": ["House"],
            "pagamentos": ["Pix"],
        }
        self.session.call_tool.side_effect = lambda name, args: Obj(
            isError=False,
            structuredContent=self.labels
            if name == "listar_filtros"
            else {"total_brl": "10.10"},
        )

    async def test_selected_mcp_tool_result_reaches_model_without_token(self):
        self.create.side_effect = [completion("consultar_gastos"), completion()]
        answer = await self.agent._chat(self.session, "Quanto?", [])
        self.assertIn("10,10", answer)
        self.assertEqual(
            self.session.call_tool.await_args_list,
            [
                call("listar_filtros", {}),
                call("consultar_gastos", {"inicio": "2026-12"}),
            ],
        )
        first = self.create.call_args_list[0].kwargs["messages"]
        self.assertEqual(first[-1]["role"], "tool")
        self.assertEqual(json.loads(first[-1]["content"]), self.labels)
        args = self.create.call_args.kwargs
        self.assertFalse(args["store"])
        self.assertEqual(
            [t["function"]["name"] for t in args["tools"]],
            ["listar_filtros", "consultar_gastos"],
        )
        self.assertNotIn("private-test-token", str(args))
        result = args["messages"][-1]
        self.assertEqual(result["tool_call_id"], "call_1")
        self.assertEqual(json.loads(result["content"]), {"total_brl": "10.10"})

    async def test_unapproved_calls_and_invalid_arguments_never_reach_mcp(self):
        for invalid in [
            completion("sync"),
            completion("contribuicoes"),
            completion("consultar_gastos", "[]"),
        ]:
            self.create.return_value = invalid
            with self.assertRaises(ValueError):
                await self.agent._chat(self.session, "Pergunta", [])
        self.assertEqual(
            self.session.call_tool.await_args_list, [call("listar_filtros", {})] * 3
        )

    async def test_catalog_must_be_read_only(self):
        self.session.list_tools.return_value.tools[0].annotations.readOnlyHint = False
        with self.assertRaises(RuntimeError):
            await self.agent._chat(self.session, "Pergunta", [])
        self.session.call_tool.assert_not_awaited()
        self.create.assert_not_called()

    async def test_real_names_and_translations_select_exact_category(self):
        for asked, expected in [
            ({"categoria": "contas da casa"}, {"categoria": "House"}),
            ({"busca": "CONTAS DA CASA"}, {"categoria": "House"}),
            ({"busca": "house"}, {"categoria": "House"}),
            (
                {"categoria": "Casa", "busca": "House", "secao": "fixos"},
                {"categoria": "House", "secao": "fixos"},
            ),
            (
                {"busca": "alimentacao", "pagamento": "Pix"},
                {"categoria": "Food", "pagamento": "Pix"},
            ),
            ({"busca": "pets"}, {"categoria": "Pets"}),
            ({"busca": "House Café"}, {"busca": "House Café"}),
            ({"descricao": "House"}, {"descricao": "House"}),
            (
                {"categoria": "Food", "busca": "Café"},
                {"categoria": "Food", "busca": "Café"},
            ),
        ]:
            with self.subTest(asked=asked):
                self.create.side_effect = [
                    completion(
                        "consultar_gastos", json.dumps({"inicio": "2026-12", **asked})
                    ),
                    completion(),
                ]
                term = (
                    asked.get("categoria")
                    or asked.get("busca")
                    or asked.get("descricao")
                )
                await self.agent._chat(self.session, f"Quanto gastamos com {term}?", [])
                actual = {"inicio": "2026-12", **expected}
                self.session.call_tool.assert_awaited_with("consultar_gastos", actual)
                sent_call = self.create.call_args.kwargs["messages"][-2]["tool_calls"][
                    0
                ]
                self.assertEqual(json.loads(sent_call["function"]["arguments"]), actual)

    async def test_does_not_quote_a_whole_category_for_a_specific_item(self):
        self.create.return_value = completion(
            "consultar_gastos", '{"inicio":"2026-12","categoria":"Food"}'
        )
        answer = await self.agent._chat(self.session, "Quanto gastamos com café?", [])
        self.assertIn("categoria `Food`", answer)
        self.assertIn("?", answer)
        self.session.call_tool.assert_awaited_once_with("listar_filtros", {})

    async def test_followup_can_use_a_category_from_the_previous_question(self):
        self.create.side_effect = [
            completion(
                "consultar_gastos",
                '{"inicio":"2026-12","categoria":"House","pagamento":"Pix"}',
            ),
            completion(),
        ]
        await self.agent._chat(
            self.session,
            "E no Pix?",
            [{"role": "user", "content": "Quanto gastamos com as contas da casa?"}],
        )
        self.session.call_tool.assert_awaited_with(
            "consultar_gastos",
            {
                "inicio": "2026-12",
                "categoria": "House",
                "pagamento": "Pix",
            },
        )

    async def test_bounded_calls_and_no_raw_errors(self):
        self.create.return_value = completion("consultar_gastos")
        with self.assertRaises(RuntimeError):
            await self.agent._chat(self.session, "Pergunta", [])
        self.assertEqual(self.session.call_tool.await_count, MAX_CALLS)
        self.session.call_tool.side_effect = None
        self.session.call_tool.return_value = Obj(isError=True, content="sensitive")
        with self.assertRaisesRegex(RuntimeError, "^Finance query failed$"):
            await self.agent._chat(self.session, "Pergunta", [])


class DiscordFinanceTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
        bot._connection.user = Obj(id=77)
        self.state = bot._connection
        self.agent = AsyncMock()
        self.agent.answer.return_value = "R$ 20,00"
        register_finance_chat(bot, self.agent, 45)
        self.receive = bot.extra_events["on_message"][0]

    def message(
        self,
        text,
        *,
        author=1,
        mentions=(),
        channel=45,
        ref=None,
        parent_author=None,
        message_id=90,
        bot=False,
    ):
        # Exercise discord.py's real Message.reply, stopping at channel.send.
        def user(uid, is_bot=False):
            return {
                "id": str(uid),
                "username": "user",
                "discriminator": "0",
                "avatar": None,
                "bot": is_bot,
            }

        data = {
            "id": str(message_id),
            "type": discord.MessageType.reply.value
            if ref
            else discord.MessageType.default.value,
            "content": text,
            "author": user(author, bot),
            "mentions": [user(uid, uid == 77) for uid in mentions],
        }
        if ref:
            data["message_reference"] = {
                "message_id": str(ref),
                "channel_id": str(channel),
            }
            if parent_author:
                data["referenced_message"] = {
                    "id": str(ref),
                    "type": 0,
                    "content": "Mensagem anterior",
                    "author": user(parent_author, parent_author == 77),
                }
        target = Obj(
            id=channel,
            typing=nullcontext,
            send=AsyncMock(return_value=Obj(id=message_id + 1)),
        )
        return discord.Message(state=self.state, channel=target, data=data)

    def test_help_advertises_chat_only_when_configured(self):
        self.assertNotIn("@house-bot", build_help_text())
        help_text = build_help_text(chat_enabled=True)
        self.assertIn("@house-bot", help_text)
        self.assertNotIn("Dindin,", help_text)
        self.assertLessEqual(len(help_text), 2000)

    async def test_ignores_plain_text_other_users_and_wrong_channel(self):
        for msg in [
            self.message("Quanto?"),
            self.message("Dindin, quanto gastamos?"),
            self.message("@house-bot oi"),
            self.message("`<@77>`"),
            self.message("<@77> oi", author=88, bot=True, mentions=(77,)),
            self.message("<@77> oi", channel=1, mentions=(77,)),
            self.message("<@88> oi", mentions=(88,)),
            self.message("E ontem?", ref=94, parent_author=2),
            self.message("E ontem?", ref=95),
        ]:
            await self.receive(msg)
            msg.channel.send.assert_not_awaited()
        self.agent.answer.assert_not_awaited()

    async def test_mentions_anywhere_reply_to_the_invoking_message(self):
        for text, question in [
            ("<@!77>, Quanto?", "Quanto?"),
            ("Quanto? <@77>", "Quanto?"),
            ("Quanto <@77> foi?", "Quanto foi?"),
        ]:
            with self.subTest(text=text):
                msg = self.message(text, mentions=(77,))
                await self.receive(msg)
                self.agent.answer.assert_awaited_with(question, [])
                msg.channel.send.assert_awaited_once()
                args = msg.channel.send.call_args.kwargs
                self.assertIs(args["reference"], msg)
                self.assertFalse(args["mention_author"])
                self.assertFalse(args["allowed_mentions"].everyone)
                self.assertTrue(args["suppress_embeds"])

    async def test_reply_without_ping_keeps_only_own_recent_context(self):
        await self.receive(self.message("<@77> Café?", mentions=(77,)))
        followup = self.message("E no débito?", ref=91, parent_author=77, message_id=92)
        await self.receive(followup)
        self.agent.answer.assert_awaited_with(
            "E no débito?",
            [
                {"role": "user", "content": "Café?"},
                {"role": "assistant", "content": "R$ 20,00"},
            ],
        )
        self.assertIs(followup.channel.send.call_args.kwargs["reference"], followup)

        await self.receive(
            self.message("Outra pergunta", author=2, ref=91, parent_author=77)
        )
        self.agent.answer.assert_awaited_with("Outra pergunta", [])
        with patch("app.bot.finance_chat.time", monotonic=lambda: float("inf")):
            await self.receive(self.message("E ontem?", ref=91, parent_author=77))
        self.agent.answer.assert_awaited_with("E ontem?", [])

    async def test_reply_to_bot_without_history_starts_new_question(self):
        msg = self.message("Quanto foi?", ref=20, parent_author=77)
        await self.receive(msg)
        self.agent.answer.assert_awaited_once_with("Quanto foi?", [])
        self.assertIs(msg.channel.send.call_args.kwargs["reference"], msg)

    async def test_known_answer_id_works_when_discord_omits_parent(self):
        await self.receive(self.message("<@77> Café?", mentions=(77,)))
        await self.receive(self.message("E ontem?", ref=91, message_id=92))
        self.assertEqual(self.agent.answer.await_count, 2)
        self.assertEqual(self.agent.answer.call_args.args[1][0]["content"], "Café?")

    async def test_failure_is_generic_and_conversation_recovers(self):
        self.agent.answer.side_effect = [TimeoutError("secret"), "a" * 2500]
        first = self.message("<@77> teste", mentions=(77,))
        with self.assertLogs("app.bot.finance_chat") as logs:
            await self.receive(first)
        self.assertIs(first.channel.send.call_args.kwargs["reference"], first)
        self.assertNotIn("secret", str(logs.output) + str(first.channel.send.call_args))
        second = self.message("<@77> outra", mentions=(77,))
        await self.receive(second)
        self.assertLessEqual(len(second.channel.send.call_args.args[0]), 2000)
        self.assertEqual(self.agent.answer.await_count, 2)
