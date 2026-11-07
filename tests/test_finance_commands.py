import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from app.bot.finance_commands import register_finance_commands
from app.domain.finance import FinancePeriod, FinanceSnapshot
from app.finance.service import FinanceService
from app.finance.sync_client import SyncInProgress, SyncUnconfirmed


class FinanceReadCommandTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.period = FinancePeriod("11", "26")
        self.snapshot = FinanceSnapshot(
            period=self.period, summary_rows=[["100", "10%", "50"]] * 3,
            detail_rows=[], synced_at="2026-11-07T12:00:00+00:00",
        )
        self.store, self.sync = Mock(), Mock()
        self.bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
        register_finance_commands(self.bot, FinanceService(self.store, Mock()), self.sync)
        self.defer = self.enterContext(patch(
            "app.bot.finance_commands.safe_defer", new=AsyncMock(return_value=True)
        ))
        self.send = self.enterContext(patch(
            "app.bot.finance_commands.safe_followup_send", new=AsyncMock()
        ))
        self.enterContext(patch.object(FinancePeriod, "current", return_value=self.period))

    async def invoke(self, name="dindin", **kwargs):
        await self.bot.tree.get_command(name).callback(Mock(), **kwargs)

    async def test_missing_snapshot_imports_then_returns_report(self):
        state = {"snapshot": None}
        self.store.get_snapshot.side_effect = lambda period: state["snapshot"]

        def synchronize(period):
            state["snapshot"] = self.snapshot
            return self.snapshot.synced_at

        self.sync.synchronize.side_effect = synchronize
        await self.invoke()
        self.sync.synchronize.assert_called_once_with(self.period)
        self.assertEqual(self.store.get_snapshot.call_count, 2)
        self.send.assert_awaited_once()
        report = self.send.call_args.args[1]
        self.assertIn("Sheet: Expenses 11/26", report)
        self.assertIn("Douglas", report)
        self.assertNotIn("/sincronizar", report)

    async def test_existing_snapshot_returns_without_import(self):
        self.store.get_snapshot.return_value = self.snapshot
        await self.invoke()
        self.sync.synchronize.assert_not_called()
        self.assertIn("Sheet: Expenses 11/26", self.send.call_args.args[1])

    async def test_import_errors_do_not_claim_success_or_retry(self):
        for error, expected in [
            (SyncUnconfirmed(), "did not confirm"),
            (SyncInProgress(), "already synchronizing"),
            (RuntimeError("HTTP 503"), "synchronization failed"),
        ]:
            with self.subTest(error=type(error).__name__):
                self.store.reset_mock()
                self.sync.reset_mock()
                self.send.reset_mock()
                self.store.get_snapshot.return_value = None
                self.sync.synchronize.side_effect = error
                with patch("app.bot.finance_commands.logger"):
                    await self.invoke()
                self.sync.synchronize.assert_called_once_with(self.period)
                self.store.get_snapshot.assert_called_once_with(self.period)
                self.send.assert_awaited_once()
                self.assertIn(expected, self.send.call_args.args[1])

    async def test_confirmed_import_without_snapshot_does_not_loop(self):
        self.store.get_snapshot.return_value = None
        self.sync.synchronize.return_value = self.snapshot.synced_at
        await self.invoke()
        self.sync.synchronize.assert_called_once_with(self.period)
        self.assertEqual(self.store.get_snapshot.call_count, 2)
        self.assertIn("still unavailable", self.send.call_args.args[1])

    async def test_other_read_commands_preserve_manual_sync(self):
        self.store.get_snapshot.return_value = None
        for name, args in [("historico", {"month": 3, "year": 24}), ("detalhado", {})]:
            await self.invoke(name, **args)
            self.assertIn("/sincronizar", self.send.call_args.args[1])
        self.sync.synchronize.assert_not_called()

    async def test_expired_interaction_does_not_import(self):
        self.defer.return_value = False
        await self.invoke()
        self.store.get_snapshot.assert_not_called()
        self.sync.synchronize.assert_not_called()
        self.send.assert_not_awaited()
