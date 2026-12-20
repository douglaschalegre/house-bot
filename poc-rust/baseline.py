"""Run the project's actual Discord bot against the loopback simulator only."""

import asyncio
import re
import sys
from pathlib import Path

import app.bot
from app.config import Settings
from discord.gateway import DiscordWebSocket
from discord.http import Route
from yarl import URL


async def main(port: int, socket: str):
    if not re.fullmatch(r"/tmp/hb-[a-z0-9_]+", socket):
        raise ValueError("Run through bench.py with a disposable cluster")
    origin = f"http://127.0.0.1:{port}"
    Route.BASE = origin
    DiscordWebSocket.DEFAULT_GATEWAY = URL(origin).with_scheme("ws")
    # No service account or real spreadsheet, even if the monthly job fires.
    app.bot._create_sheets_client = lambda _: None
    settings = Settings(
        discord_token="offline",
        database_url=f"postgresql://bench@/postgres?host={socket}",
        openai_api_key="offline",
        credentials_path=Path("unused"),
        dindin_url=origin,
        dindin_sync_token="offline",
        dindin_mcp_token="offline",
    )
    bot = app.bot.create_bot(settings)
    bot._connection.guild_ready_timeout = 0.01  # Only one synthetic guild.
    ready, message = bot.on_ready, bot.on_message

    @bot.event
    async def on_ready():
        await ready()
        print("ready", flush=True)

    # Messages have no HTTP reply. Acknowledge only after the commit, so the
    # driver can send the next event without racing the thread pool.
    @bot.event
    async def on_message(event):
        await message(event)
        print(event.id, flush=True)

    @bot.listen()
    async def on_app_command_completion(interaction, command):
        print(interaction.id, flush=True)

    async with bot:
        await bot.start(settings.discord_token, reconnect=False)


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), sys.argv[2]))
