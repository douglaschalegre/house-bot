"""Synthetic cases and independent checks against the existing SQL schema."""

import json

from app.database import Database
from app.database.models.finance import FinanceSnapshotRecord as Snapshot
from app.database.models.shopping import ShoppingItemRecord as Item
from app.database.models.shopping import ShoppingStateRecord as State
from app.domain.finance import FinancePeriod
from app.finance.service import format_detailed_expenses, format_finance_summary
from gateway import BOT, command, message
from sqlalchemy import select

CURRENT = FinancePeriod.current()
PAST = FinancePeriod("03", "24")
STAMP = "2024-03-01T02:30:00Z"
DETAIL = [[f"Despesa {i}", f"{i},99", "Débito"] for i in range(24)] + [[], [" "]]


def summary(period):
    salary = "3000" if period == PAST else "4000"
    return [
        [salary, "60%", "600"],
        ["2000", "40%", "400"],
        [str(int(salary) + 2000), "100%", "1000"],
    ]


def prepare(socket):
    db = Database(f"postgresql://bench@/postgres?host={socket}")
    Snapshot.__table__.create(db.engine)
    with db.session() as session:
        session.add(State(key="current_list_id", value=1))
        for period in {CURRENT, PAST}:
            session.add(
                Snapshot(
                    month=period.month,
                    year=period.year,
                    synced_at=STAMP,
                    summary_rows=json.dumps(summary(period)),
                    detail_rows=json.dumps(DETAIL),
                )
            )
        session.commit()
    return db


def check_database(db, expected, list_id):
    with db.session() as session:
        rows = session.execute(
            select(Item.list_id, Item.content).order_by(Item.id)
        ).all()
        if rows != expected or session.get(State, "current_list_id").value != list_id:
            raise ValueError("Shopping history or current list differs")
        for period in {CURRENT, PAST}:
            row = session.get(Snapshot, (period.month, period.year))
            if (
                row.synced_at != STAMP
                or json.loads(row.summary_rows) != summary(period)
                or json.loads(row.detail_rows) != DETAIL
            ):
                raise ValueError("Finance snapshot changed")


def report(period, detailed=False):
    if detailed:
        text = format_detailed_expenses(summary(period), DETAIL, period)
    else:
        text = format_finance_summary(summary(period), period)
    return f"```\n{text}\n```\n_Última sincronização: 29/02/2024 23:30:00_"


def cycle(n, expected):
    for event in (
        message("fora", channel="99"),
        message("bot", author=BOT),
        message("!teste"),
        message("[ ! ] aviso"),
        message(" \n "),
    ):
        yield "ignore", event, []

    items = []
    for i in range(16):
        group = [
            f"{n}-{i}: {name} · embalagem para a semana"
            for name in ("café torrado", "feijão preto", "maçãs 🍎")
        ]
        items.extend(group)
        yield "add", message("  " + "  \r\n\n".join(group) + "\n"), []
    expected.extend((n, item) for item in items)
    text = "\n".join(f"- {item}" for item in items)
    replies = [(4, f"[ ! ] Shopping List (list_id: {n}):\n```\n{text[:1800]}\n```")]
    replies.extend(
        ("followup", f"```\n{text[i : i + 1800]}\n```")
        for i in range(1800, len(text), 1800)
    )
    yield "lista", command("lista"), replies
    yield (
        "zerar",
        command("zerar"),
        [(4, f"[ ! ] Started a new shopping list with list_id {n + 1}.")],
    )
    yield (
        "empty",
        command("lista"),
        [(4, f"[ ! ] Shopping list {n + 1} is currently empty.")],
    )

    defer = (5, None)
    yield "dindin", command("dindin"), [defer, ("followup", report(CURRENT))]
    yield (
        "detalhado",
        command("detalhado"),
        [defer, ("followup", report(CURRENT, True))],
    )
    yield (
        "historico",
        command("historico", month=3, year=24),
        [defer, ("followup", report(PAST))],
    )
    yield (
        "missing",
        command("historico", month=1, year=7),
        [
            defer,
            (
                "followup",
                "Finance data is not synchronized for this period. Run `/sincronizar` first.",
            ),
        ],
    )
    yield (
        "sincronizar",
        command("sincronizar", month=3, year=24),
        [
            defer,
            ("sync", "2024-03"),
            ("followup", f"Finance data synchronized for 03/24 at {STAMP}."),
        ],
    )
