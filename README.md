# house-bot

Discord bot to help manage house management data.

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- Docker Engine + Docker Compose plugin

## Local Development with uv

1. Create `.env` from `.env-example` and fill values:
   - `DISCORD_TOKEN`
   - `OPENAI_API_KEY`
   - `DATABASE_URL`
2. Place `credentials.json` at the repository root.
3. Install dependencies:

```bash
uv sync
```

4. Run bot:

```bash
uv run python main.py
```

## Lista da feira por áudio

Envie uma mensagem de voz ou um arquivo de áudio no `#feira`. Por exemplo:
"Coloca dois quilos de tomate, seis bananas e um pacote de arroz. Leite não,
já temos." O bot transcreve com `gpt-transcribe`, interpreta o pedido com
`gpt-4o-mini` e adiciona os itens à lista atual, preservando quantidades.
A resposta confirma os itens adicionados; `/lista` mostra a lista completa.

Usa a mesma `OPENAI_API_KEY`, sem configuração adicional. Cada áudio gera uma
chamada de transcrição e, quando há fala transcrita, uma de interpretação.
Os formatos aceitos são OGG (incluindo mensagens de voz do Discord), MP3, MP4,
MPEG, MPGA, M4A, WAV, WEBM e FLAC, com até 25 MB por arquivo.
Cada áudio pode gerar até 50 itens, com até 200 caracteres por item.

O áudio permite adicionar itens; pedidos apenas de remoção, consulta ou reset
não alteram a lista. Quando uma mensagem contém áudio, a legenda não é adicionada
como item. Vários áudios da mesma mensagem são processados antes de uma única
gravação; se algum falhar, nenhum item dessa mensagem é adicionado.
Arquivos sem itens identificáveis recebem um aviso. Os áudios são processados
em memória, sem arquivos locais permanentes. A transcrição e a interpretação
enviam dados à OpenAI.

Mensagens só de texto continuam adicionando um item por linha.

`/dindin` automatically requests a Dindin import when the current month has no
saved snapshot, then returns the financial report.
Existing snapshots are returned immediately. Use `/sincronizar` to refresh them.

Financial imports are owned by Dindin. The `/sincronizar` command requests
an import from Dindin and confirms success only after the database transaction
commits. On a timeout, completion is unconfirmed; inspect the last sync timestamp
before retrying. Dindin imports the current month at startup and hourly.

Configure these environment variables alongside the existing Discord and Google settings:

- `DATABASE_URL`: the existing PostgreSQL connection, shared with Dindin.
- `DINDIN_URL`: Dindin's private Tailscale HTTPS origin (no `/api` suffix).
- `DINDIN_SYNC_TOKEN`: the service token configured as `DINDIN_FINANCE_SYNC_TOKEN` in Dindin.

Dindin's `docs/finance-import-cutover.md` describes cutover and rollback. The bot no longer
creates or writes financial tables. Its monthly report still reads the summary
from Google Sheets, so Google credentials remain required.

## Docker Compose

After pulling new commits on the server, rebuild and recreate the container:

```bash
cd ~/house-bot
git pull
sudo docker compose up -d --build --force-recreate
```

Tail logs:

```bash
sudo docker compose logs -f house-bot
```

Restart without code changes:

```bash
sudo docker compose restart house-bot
```

Stop:

```bash
sudo docker compose down
```

## Remove the legacy systemd deployment

Docker runs the bot on userver. The legacy unit is `discord-house-bot.service`.
Remove that unit to prevent a second bot process and scheduler from starting.

```bash
sudo systemctl disable --now discord-house-bot.service
sudo cp /etc/systemd/system/discord-house-bot.service /root/discord-house-bot.service.bak
sudo rm /etc/systemd/system/discord-house-bot.service
sudo systemctl daemon-reload
```

Confirm that the unit is absent and the Docker bot is running:

```bash
systemctl status discord-house-bot.service
sudo docker compose ps house-bot
```

The unit status command reports that the service cannot be found.
