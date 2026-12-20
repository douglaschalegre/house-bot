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

## Conversa com o Dindin

No canal de finanças, mencione o bot selecionando `@house-bot` no Discord
ou use **Responder** em uma mensagem dele. Escrever “Dindin” sozinho não ativa o agente.

- “@house-bot quanto gastamos com as contas da casa este mês?”
- “@house-bot quanto eu tenho que pagar este mês?”
- “@house-bot quanto gastamos com assinaturas este mês?”
- “Quais foram as cinco maiores compras no crédito em dezembro? @house-bot”

O bot responde diretamente à mensagem que o chamou. Para continuar, use
**Responder** na resposta dele e escreva “E no débito?”. Funciona mesmo se
você desativar a menção na resposta. O bot usa até três trocas anteriores
por 15 minutos, apenas para o autor da consulta. Respostas a mensagens mais
antigas ou a consultas de outra pessoa iniciam uma conversa sem histórico.
Quem tem acesso ao canal pode consultar os dados e ver as respostas.

Para perguntas em primeira pessoa, configure `DISCORD_DOUGLAS_ID` e
`DISCORD_LUANA_ID` no `.env` com os IDs numéricos das respectivas contas.
O bot identifica o autor pelo ID, mesmo se o apelido mudar. Douglas é o dono
da planilha. Esses vínculos não alteram as permissões do canal. Se a conta
não tiver vínculo, o bot pergunta de quem é a contribuição.

“Minha parte” corresponde à contribuição prevista para o autor no mês da
planilha. A consulta pessoal envia ao modelo apenas a linha do autor, sem
salários ou totais. A planilha não informa se cada pessoa já pagou a sua parte.

O servidor MCP do Dindin precisa estar habilitado. Configure `DINDIN_MCP_TOKEN`
nos dois serviços com o mesmo segredo exclusivo de leitura. Sem ele o bot mantém
os comandos antigos e deixa o chat desabilitado. A conexão usa `DINDIN_URL` e
`/api/v1/finance/mcp/` na rede privada. O Housebot faz as consultas e envia à
OpenAI a pergunta, o contexto e os resultados das ferramentas, que podem incluir
dados financeiros pessoais. O agente usa o modelo `gpt-6-luna` pela Responses API
com `reasoning.effort` em `low` e `store=false`. Cada pergunta gera chamadas pagas
e permite até seis consultas MCP. A chave da OpenAI fica no Housebot.

No userver, o Tailscale Serve recebe tráfego da tailnet. Para os contêineres
no mesmo host, suba primeiro o gateway do Dindin e adicione ao `.env` do bot
`COMPOSE_FILE=docker-compose.yml:docker-compose.dindin.yml`. O segundo arquivo
conecta o bot à rede interna `dindin_finance` e define a origem do Dindin como
`http://dindin-web:8080` dentro do contêiner, inclusive para `/sincronizar`.
Mantenha a origem HTTPS em `DINDIN_URL` no arquivo para execuções fora do Docker.

Antes de cada pergunta, o bot consulta `listar_filtros` no Dindin. Essa leitura
conta no limite de seis consultas e dá ao modelo os nomes reais das categorias
e formas de pagamento, com os termos em português conhecidos pelo Dindin.
Por exemplo, “contas da casa” usa a categoria exata `House` em todas as seções.
Uma compra com “House” no nome em outra categoria fica fora dessa soma.
Para uma loja ou produto, use o nome completo. Quando uma busca não encontra
lançamentos, o Dindin devolve o total em branco. Se uma compra e um estorno
se anularem, o total líquido é zero.

O agente consulta o PostgreSQL sincronizado. Para atualizar um mês ou importar
um orçamento antigo, use `/sincronizar month:3 year:26` para março de 2026.
O mês é o da planilha da fatura e pode incluir compras de outras datas.
Os totais da planilha podem diferir da soma de lançamentos individuais, que
exclui reservas e subtotais.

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
