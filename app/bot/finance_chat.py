import logging
import re
import time

import discord
from discord.ext import commands

from app.finance.agent import FinanceAgent

logger = logging.getLogger(__name__)
CONTEXT_SECONDS = 15 * 60


def register_finance_chat(
    bot: commands.Bot, agent: FinanceAgent, channel_id: int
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
        reference = message.reference.message_id if message.reference else None
        previous = conversations.get((user_id, reference))
        prefix = re.match(
            rf"^(?:<@!?{bot.user.id}>|dindin\b)[\s,:]*", message.content, re.I
        )
        if not previous and not prefix:
            return
        question = message.content[prefix.end() if prefix else 0 :].strip()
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
                    answer = await agent.answer(question, history)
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
