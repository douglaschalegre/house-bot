import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from app.domain.finance import FinancePerson


@dataclass(frozen=True)
class Settings:
    discord_token: str
    database_url: str
    openai_api_key: str
    credentials_path: Path
    dindin_url: str
    dindin_sync_token: str
    dindin_mcp_token: str = ""
    finance_users: dict[int, FinancePerson] = field(default_factory=dict)


def _finance_users() -> dict[int, FinancePerson]:
    users = {}
    for person in FinancePerson:
        key = f"DISCORD_{person.name}_ID"
        value = os.getenv(key, "").strip()
        if not value:
            continue
        if not value.isdecimal() or int(value) <= 0:
            raise RuntimeError(f"{key} must be a Discord user ID")
        if int(value) in users:
            raise RuntimeError(
                "Each finance profile must have a distinct Discord user ID"
            )
        users[int(value)] = person
    return users


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        dindin_url=_required_env("DINDIN_URL").rstrip("/"),
        dindin_sync_token=_required_env("DINDIN_SYNC_TOKEN"),
        dindin_mcp_token=os.getenv("DINDIN_MCP_TOKEN", ""),
        finance_users=_finance_users(),
        discord_token=_required_env("DISCORD_TOKEN"),
        database_url=_required_env("DATABASE_URL"),
        openai_api_key=_required_env("OPENAI_API_KEY"),
        credentials_path=Path(
            os.getenv("GOOGLE_CREDENTIALS_PATH", "credentials.json")
        ),
    )


def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"{name} is required")
    return value
