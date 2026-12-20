import logging
import re
import time

import discord
from discord.ext import commands

from app.domain.finance import FinancePerson
from app.finance.agent import FinanceAgent

logger = logging.getLogger(__name__)
CONTEXT_SECONDS = 15 * 60


def register_finance_chat(
    bot: commands.Bot,
    agent: FinanceAgent,
    channel_id: int,
    users: dict[int, FinancePerson],
) -> None:
    # Only replies to the same person's recent answers carry context.
    conversations: dict[tuple[int, int], tuple[float, list[dict]]] = {}
    busy: set[int] = set()

    @bot.listen("on_message")
    async def on_finance_message(message: discord.Message) -> None:
        if (
            message.channel.id != channel_id
            or message.author.bot
            or message.webhook_id
            or not bot.user
        ):
            return
        user_id = message.author.id
        now = time.monotonic()
        for key, (expires, _) in list(conversations.items()):
            if expires <= now:
                del conversations[key]
        bot_id = bot.user.id
        mentioned = any(user.id == bot_id for user in message.mentions)
        previous = None
        reply_to_bot = False
        if message.type is discord.MessageType.reply and message.reference:
            ref = message.reference
            previous = conversations.get((user_id, ref.message_id))
            # A Discord reply can have the ping disabled, or outlive our context.
            parent = ref.resolved or ref.cached_message
            reply_to_bot = (
                isinstance(parent, discord.Message) and parent.author.id == bot_id
            )
        if not (mentioned or reply_to_bot or previous):
            return
        question = re.sub(rf"<@!?{bot_id}>[,:]?\s*", "", message.content).strip()
        # A mention can identify the subject of a question, never its author.
        question = re.sub(
            r"<@!?(\d+)>",
            lambda match: users.get(int(match[1]), "pessoa mencionada"),
            question,
        )
        options = {
            "mention_author": False,
            "allowed_mentions": discord.AllowedMentions.none(),
            "suppress_embeds": True,
        }
        if not question or len(question) > 2000:
            await message.reply(
                "Envie uma pergunta de até 2.000 caracteres.", **options
            )
            return
        if user_id in busy:
            await message.reply("Aguarde a resposta da consulta anterior.", **options)
            return
        busy.add(user_id)
        try:
            history = previous[1] if previous else []
            async with message.channel.typing():
                try:
                    answer = await agent.answer(
                        question, history, person=users.get(user_id)
                    )
                except Exception as exc:
                    logger.warning("Finance chat failed (%s)", type(exc).__name__)
                    await message.reply(
                        "Não consegui consultar o Dindin agora. Tente novamente em instantes.",
                        **options,
                    )
                    return
            if len(answer) > 1900:
                answer = answer[:1850] + "… Peça mais detalhes sobre um dos itens."
            sent = await message.reply(answer, **options)
            if len(conversations) >= 100:
                del conversations[next(iter(conversations))]
            conversations[user_id, sent.id] = (
                time.monotonic() + CONTEXT_SECONDS,
                [
                    *history[-4:],
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ],
            )
        finally:
            busy.discard(user_id)
