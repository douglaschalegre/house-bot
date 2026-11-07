import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

from app.bot.discord_utils import safe_defer, safe_followup_send
from app.finance.service import FinancePeriod, FinanceService
from app.finance.sync_client import FinanceSyncClient, SyncUnconfirmed, SyncInProgress


logger = logging.getLogger(__name__)


def register_finance_commands(
    bot: commands.Bot, finance_service: FinanceService, sync_client: FinanceSyncClient
) -> None:
    async def synchronize_period(
        interaction: discord.Interaction, period: FinancePeriod
    ) -> str | None:
        try:
            return await asyncio.to_thread(sync_client.synchronize, period)
        except SyncUnconfirmed:
            await safe_followup_send(
                interaction,
                "Dindin did not confirm completion. The import may still finish; "
                "check the last synchronization time before retrying.",
            )
            return None
        except SyncInProgress:
            await safe_followup_send(
                interaction, "This period is already synchronizing. Try again shortly."
            )
            return None
        except Exception:
            logger.exception(
                "Failed to synchronize finance data for %s/%s",
                period.month,
                period.year,
            )
            await safe_followup_send(
                interaction,
                f"Finance synchronization failed for {period.month}/{period.year}.",
            )
            return None

    async def send_finance_response(
        interaction: discord.Interaction,
        period: FinancePeriod | None = None,
        detailed: bool = False,
        synchronize_missing: bool = False,
    ) -> None:
        period = period or FinancePeriod.current()
        try:
            message = await asyncio.to_thread(finance_service.response, period, detailed)
            if message is None and synchronize_missing:
                if await synchronize_period(interaction, period) is None:
                    return
                message = await asyncio.to_thread(
                    finance_service.response, period, detailed
                )
                if message is None:
                    message = "Finance data is still unavailable after synchronization."
        except Exception:
            logger.exception("Failed to build finance response")
            await safe_followup_send(
                interaction, "An error occurred while reading finance data."
            )
            return
        await safe_followup_send(
            interaction,
            message
            if message is not None
            else (
                "Finance data is not synchronized for this period. "
                "Run `/sincronizar` first."
            ),
        )

    @bot.tree.command(
        name="dindin",
        description=(
            "Shows the current month's financial summary including salaries "
            "and contributions."
        ),
    )
    async def dindin_command(interaction: discord.Interaction) -> None:
        if await safe_defer(interaction):
            await send_finance_response(interaction, synchronize_missing=True)

    @bot.tree.command(
        name="sincronizar",
        description="Synchronizes a finance period from Google Sheets to the local database.",
    )
    @app_commands.describe(month="Month number from 1 to 12", year="Two-digit year (0-99)")
    async def sincronizar_command(
        interaction: discord.Interaction,
        month: app_commands.Range[int, 1, 12] | None = None,
        year: app_commands.Range[int, 0, 99] | None = None,
    ) -> None:
        if not await safe_defer(interaction):
            return
        current = FinancePeriod.current()
        period = FinancePeriod(
            month=f"{month:02d}" if month is not None else current.month,
            year=f"{year:02d}" if year is not None else current.year,
        )
        synced_at = await synchronize_period(interaction, period)
        if synced_at is None:
            return
        await safe_followup_send(
            interaction,
            f"Finance data synchronized for {period.month}/{period.year} at {synced_at}.",
        )

    @bot.tree.command(
        name="historico", description="Shows financial data for a specific month and year."
    )
    @app_commands.describe(month="Month number from 1 to 12", year="Two-digit year (0-99)")
    async def historico_command(
        interaction: discord.Interaction,
        month: app_commands.Range[int, 1, 12],
        year: app_commands.Range[int, 0, 99],
    ) -> None:
        if await safe_defer(interaction):
            await send_finance_response(
                interaction, FinancePeriod(month=f"{month:02d}", year=f"{year:02d}")
            )

    @bot.tree.command(
        name="detalhado",
        description=(
            "Shows a detailed view of the current month's finances, "
            "including all expenses."
        ),
    )
    async def detalhado_command(interaction: discord.Interaction) -> None:
        if await safe_defer(interaction):
            await send_finance_response(interaction, detailed=True)

