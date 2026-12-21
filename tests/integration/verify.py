"""Integration checks for the production Rust implementation, entirely offline."""

import asyncio
import json
import os

from aiohttp import web
from gateway import BOT, Gateway, command, message, reply, simulator
from support import CURRENT, REPLAY, cluster, expect, replay_env

FINANCE = "1328396082375295078"


class Services(Gateway):
    def __init__(self, sql):
        super().__init__()
        self.sql = sql
        self.posts = []
        self.calls = []
        self.models = []
        self.sync_status = 200
        self.restore = False
        self.fail_audio = False
        self.tool = "minha_contribuicao"
        self.repeat = False
        self.registrations = 0

    def extra_routes(self, router):
        router.add_post("/channels/{id}/messages", self.post)
        router.add_post(
            f"/channels/{FINANCE}/typing", lambda _: web.Response(status=204)
        )
        router.add_post("/v1/audio/transcriptions", self.transcribe)
        router.add_post("/v1/chat/completions", self.completion)
        router.add_post("/v1/responses", self.respond)
        router.add_post("/api/v1/finance/mcp/", self.mcp)
        router.add_get("/audio", lambda _: web.Response(body=b"OggS-audio"))
        router.add_post("/token", self.oauth)
        router.add_get("/drive", self.drive)
        router.add_get(
            "/sheets/book",
            lambda _: reply({"sheets": [{"properties": {"title": "Planilha 1"}}]}),
        )
        router.add_get("/sheets/book/values:batchGet", self.cells)

    async def register(self, request):
        self.registrations += 1
        return await super().register(request)

    async def post(self, request):
        assert request.headers["Authorization"] == "Bot offline"
        body = await request.json()
        self.posts.append(body)
        return reply({"id": str(2000 + len(self.posts))})

    async def sync(self, request):
        result = await super().sync(request)
        if self.sync_status != 200:
            return web.Response(status=self.sync_status)
        if self.restore:
            self.sql("INSERT INTO dindin.finance_snapshots SELECT * FROM saved")
            self.restore = False
        return result

    async def transcribe(self, request):
        assert request.headers["Authorization"] == "Bearer offline"
        fields = await request.post()
        assert fields["model"] == "gpt-transcribe" and fields["languages[]"] == "pt"
        assert fields["file"].file.read() == b"OggS-audio"
        if self.fail_audio and fields["file"].filename == "second.ogg":
            return web.Response(status=503)
        return reply({"text": "2 kg de maçãs, leite não"})

    async def completion(self, request):
        body = await request.json()
        if body["model"] == "gpt-4o-mini":
            assert body["response_format"]["json_schema"]["strict"]
            content = json.dumps({"items": ["  2 kg  de maçãs "]})
        else:
            assert (
                body["model"] == "gpt-4" and "maçãs" in body["messages"][1]["content"]
            )
            content = "- 2 kg de maçãs"
        return reply(
            {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
        )

    async def mcp(self, request):
        assert request.headers["Authorization"] == "Bearer read-only"
        body = await request.json()
        method = body["method"]
        if method == "initialize":
            result = {"protocolVersion": body["params"]["protocolVersion"]}
        elif method == "notifications/initialized":
            return web.Response(status=202)
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": name,
                        "description": "test",
                        "inputSchema": {"type": "object"},
                        "annotations": {"readOnlyHint": True},
                    }
                    for name in [
                        "listar_filtros",
                        "contribuicoes",
                        "consultar_gastos",
                        "write",
                    ]
                ]
            }
        else:
            assert method == "tools/call"
            params = body["params"]
            self.calls.append(params)
            data = {
                "listar_filtros": {"categorias": {"House": ["contas da casa"]}},
                "contribuicoes": {
                    "contribuicoes": [
                        {
                            "nome": "Douglas",
                            "contribuicao": "200",
                            "salario": "PRIVATE",
                        },
                        {"nome": "Luana", "contribuicao": "PRIVATE"},
                    ]
                },
                "consultar_gastos": {"total_brl": "100"},
            }[params["name"]]
            result = {"isError": False, "structuredContent": data}
        return reply({"jsonrpc": "2.0", "id": body["id"], "result": result})

    async def respond(self, request):
        assert request.headers["Authorization"] == "Bearer offline"
        body = await request.json()
        self.models.append(body)
        assert (
            body["store"] is False
            and body["model"] == "gpt-6-luna"
            and not body["parallel_tool_calls"]
        )
        assert "PRIVATE" not in str(body) and "read-only" not in str(body)
        assert "write" not in [t["name"] for t in body["tools"]]
        if self.repeat or body["input"][-1]["call_id"] == "call_filters":
            args = (
                {"mes": "2026-12"}
                if self.tool == "minha_contribuicao"
                else {"busca": "contas da casa"}
            )
            output = [
                {"type": "reasoning", "encrypted_content": "opaque"},
                {
                    "type": "function_call",
                    "name": self.tool,
                    "arguments": json.dumps(args),
                    "call_id": "call_test",
                },
            ]
        else:
            assert body["input"][-3]["encrypted_content"] == "opaque"
            output = [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "Resposta validada"}],
                }
            ]
        return reply({"status": "completed", "output": output})

    async def oauth(self, request):
        assert len((await request.post())["assertion"].split(".")) == 3
        return reply({"access_token": "fake-google"})

    async def drive(self, request):
        assert request.headers["Authorization"] == "Bearer fake-google"
        assert f"Expenses {CURRENT:%m/%y}" in request.query["q"]
        return reply({"files": [{"id": "book"}]})

    async def cells(self, request):
        assert request.query["ranges"] == "'Planilha 1'!M6:O8"
        return reply({"valueRanges": [{"values": [["100", "10%", "20"]] * 3}]})


async def check(s, port, proc):
    async def send(event):
        await expect(proc, await s.send(event))
        return s.responses

    assert s.registered == {
        "help",
        "zerar",
        "ordenar",
        "lista",
        "dindin",
        "detalhado",
        "historico",
        "sincronizar",
    }
    assert "@house-bot" in (await send(command("help")))[0][1]
    # A second READY after reconnection must not re-register the commands.
    await s.ws.send_json(
        {
            "op": 0,
            "t": "READY",
            "s": s.sequence,
            "d": {
                "session_id": "next",
                "user": BOT,
                "resume_gateway_url": f"ws://127.0.0.1:{port}",
            },
        }
    )
    s.sql(
        "CREATE TABLE saved AS TABLE dindin.finance_snapshots; "
        "DELETE FROM dindin.finance_snapshots"
    )
    for status, fragment in [
        (409, "already synchronizing"),
        (504, "did not confirm"),
        (503, "failed"),
        (200, "still unavailable"),
    ]:
        s.sync_status = status
        answers = await send(command("dindin"))
        assert (
            fragment in answers[-1][1]
            and len([r for r in answers if r[0] == "sync"]) == 1
        ), answers
    s.restore = True
    assert "Sheet: Expenses" in (await send(command("dindin")))[-1][1]
    assert not any(r[0] == "sync" for r in await send(command("dindin")))

    assert "Café" in (await send(command("detalhado")))[-1][1]
    history = (await send(command("historico", month=3, year=24)))[-1][1]
    assert "03/24" in history and "29/02/2024 23:30:00" in history
    assert (
        "not synchronized" in (await send(command("historico", month=1, year=7)))[-1][1]
    )
    sync = await send(command("sincronizar", month=3, year=24))
    assert ("sync", "2024-03") in sync and "synchronized for 03/24" in sync[-1][1]

    audio = {
        "filename": "voice.ogg",
        "size": 10,
        "url": f"http://127.0.0.1:{port}/audio",
        "content_type": "audio/ogg",
    }

    async def upload(*files):
        await send(dict(message("ignored caption"), attachments=list(files)))
        return s.posts[-1]["content"]

    assert "25 MB" in await upload(dict(audio, size=25_000_001))
    assert "não suportado" in await upload(dict(audio, filename="voice.bad"))
    s.fail_audio = True
    assert "Nenhum item" in await upload(audio, dict(audio, filename="second.ogg"))
    assert "empty" in (await send(command("lista")))[0][1]
    assert "2 kg de maçãs" in await upload(audio)
    items = (await send(command("lista")))[0][1]
    assert items.count("maçãs") == 1 and "caption" not in items
    assert "Sorted Shopping List" in (await send(command("ordenar")))[-1][1]

    for event in (
        message("ignore", channel="99"),
        message("ignore", author=BOT),
        message("!teste"),
        message("[ ! ] aviso"),
        message("  "),
    ):
        await send(event)
    groceries = [f"{i} café, feijão e maçãs 🍎 para a semana" for i in range(48)]
    await send(message("  \r\n\n".join(groceries)))
    parts = await send(command("lista"))
    assert len(parts) == 2
    assert "".join(text.split("```\n", 1)[1][:-4] for _, text in parts) == "\n".join(
        f"- {item}" for item in ["2 kg de maçãs", *groceries]
    )
    assert "list_id 2" in (await send(command("zerar")))[0][1]
    assert "empty" in (await send(command("lista")))[0][1]
    assert (
        s.sql("SELECT count(*) FROM house_bot.shopping_items WHERE list_id=1") == "49"
    )
    assert (
        s.sql("SELECT value FROM house_bot.shopping_state WHERE key='current_list_id'")
        == "2"
    )

    def chat(question, **fields):
        return dict(message(question, channel=FINANCE), mentions=[BOT], **fields)

    await send(chat("<@10>, Minha parte?"))
    assert s.posts[-1]["content"] == "Resposta validada"
    assert s.posts[-1]["allowed_mentions"]["parse"] == []
    assert json.loads(s.models[-1]["input"][-1]["output"])["contribuicao"] == "200"
    assert s.calls[-1] == {"name": "contribuicoes", "arguments": {"mes": "2026-12"}}
    ref = {"message_id": str(2000 + len(s.posts))}
    s.tool = "consultar_gastos"
    follow = dict(
        message("E as contas da casa?", channel=FINANCE), type=19, message_reference=ref
    )
    await send(follow)
    assert s.models[-1]["input"][0]["content"] == "Minha parte?"
    assert s.calls[-1]["arguments"] == {"categoria": "House"}
    await send(dict(follow, author={"id": "21"}, referenced_message={"author": BOT}))
    assert s.models[-1]["input"][0]["content"] == "E as contas da casa?"
    assert "Discord é Luana" in s.models[-1]["instructions"]
    s.tool = "minha_contribuicao"
    await send(dict(chat("<@10> Minha parte?"), author={"id": "22"}))
    assert "Douglas ou de Luana" in s.posts[-1]["content"]
    s.tool = "write"
    await send(chat("<@10> teste"))
    assert (
        "Não consegui" in s.posts[-1]["content"]
        and s.calls[-1]["name"] == "listar_filtros"
    )
    s.calls.clear()
    s.tool = "consultar_gastos"
    s.repeat = True
    await send(chat("<@10> contas da casa?"))
    assert len(s.calls) == 6 and s.models[-1]["tool_choice"] == "none"
    assert "Não consegui" in s.posts[-1]["content"]
    assert s.registrations == 1


async def main():
    if not __debug__:
        raise RuntimeError("Run verification without -O")
    with cluster() as (socket, sql):
        async with simulator(Services(sql)) as (s, port):
            env = {"PATH": os.environ["PATH"], **replay_env(port, socket)}

            async def start(*args):
                return await asyncio.create_subprocess_exec(
                    REPLAY,
                    str(port),
                    *args,
                    cwd=socket,
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                )

            report = await start("--report")
            assert await report.wait() == 0
            assert s.posts[-1]["content"].startswith("@everyone\n```\nSheet: Expenses")
            assert s.posts[-1]["allowed_mentions"] == {"parse": ["everyone"]}
            proc = await start()
            try:
                await expect(proc, "ready")
                await check(s, port, proc)
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()
            print(
                "PASS: gateway, eight commands, sync outcomes, audio atomicity, MCP, private replies, Google report"
            )


if __name__ == "__main__":
    asyncio.run(main())
