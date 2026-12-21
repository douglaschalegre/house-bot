"""Small loopback peer for the Discord gateway, interaction REST API and Dindin."""

from contextlib import asynccontextmanager

from aiohttp import web

SHOPPING = "1328396042689052682"
USER = {"id": "20", "username": "test", "discriminator": "0", "avatar": None}
BOT = dict(USER, id="10", bot=True)
CHANNEL = {"id": SHOPPING, "type": 0, "name": "feira", "position": 0}
GUILD = {"id": "30", "name": "test", "channels": [CHANNEL]}


def reply(payload):
    return web.json_response(payload)


def message(content, *, channel=SHOPPING, author=USER):
    return {
        "type": 0,
        "content": content,
        "channel_id": channel,
        "author": author,
        "guild_id": "30",
    }


def command(name, **params):
    options = [{"name": k, "value": v, "type": 4} for k, v in params.items()]
    return {
        "type": 2,
        "application_id": "10",
        "version": 1,
        "channel": CHANNEL,
        "user": USER,
        "data": {"name": name, "type": 1, "id": "40", "options": options},
    }


class Gateway:
    def __init__(self):
        self.sequence = 0
        self.responses = []
        self.registered = set()

    async def connect(self, request):
        ws = self.ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"op": 10, "d": {"heartbeat_interval": 1000}})
        async for frame in ws:
            op = frame.json()["op"]
            if op == 1:
                await ws.send_json({"op": 11, "d": None})
            elif op == 2:
                ready = {
                    "session_id": "test",
                    "resume_gateway_url": f"ws://{request.host}",
                    "user": BOT,
                    "guilds": [GUILD],
                }
                await ws.send_json({"op": 0, "s": 0, "t": "READY", "d": ready})
        return ws

    async def register(self, request):
        commands = await request.json()
        self.registered = {c["name"] for c in commands}
        return reply(
            [
                dict(c, id=str(i), application_id="10", guild_id="30")
                for i, c in enumerate(commands, 1)
            ]
        )

    async def callback(self, request):
        body = await request.json()
        self.responses.append((body["type"], body.get("data", {}).get("content")))
        return reply({"interaction": {"id": request.match_info["id"]}})

    async def followup(self, request):
        text = (await request.json())["content"]
        self.responses.append(("followup", text))
        return reply(dict(message(text, author=BOT), id="50"))

    async def sync(self, request):
        if request.headers.get("Authorization") != "Bearer offline":
            raise web.HTTPUnauthorized()
        month = (await request.json())["month"]
        self.responses.append(("sync", month))
        return reply({"month": month, "syncedAt": "2024-03-01T02:30:00Z"})

    async def send(self, event):
        self.sequence += 1
        self.responses.clear()
        uid = str(1000 + self.sequence)
        data = dict(event, id=uid)
        kind = "MESSAGE_CREATE"
        if "data" in event:
            kind = "INTERACTION_CREATE"
            data["token"] = uid
        await self.ws.send_json({"op": 0, "t": kind, "s": self.sequence, "d": data})
        return uid


@asynccontextmanager
async def simulator(gateway):
    app = web.Application()
    app.router.add_get("/", gateway.connect)
    app.router.add_get(
        f"/channels/{SHOPPING}", lambda _: reply(dict(CHANNEL, guild_id="30"))
    )
    app.router.add_put("/applications/10/guilds/30/commands", gateway.register)
    app.router.add_post("/interactions/{id}/{token}/callback", gateway.callback)
    app.router.add_post("/webhooks/10/{token}", gateway.followup)
    app.router.add_post("/api/v1/finance/sync", gateway.sync)
    gateway.extra_routes(app.router)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        yield gateway, runner.addresses[0][1]
    finally:
        await runner.cleanup()
