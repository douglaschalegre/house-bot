# house-bot

Bot doméstico do Discord em Rust. Um único processo mantém a conexão com o
gateway, registra oito comandos na guilda e envia o relatório financeiro no
dia 5, à meia-noite em UTC−3. A feira e o Dindin usam o PostgreSQL existente.
No banco `house`, o bot mantém `house_bot.shopping_state` e
`house_bot.shopping_items` e lê `dindin.finance_snapshots` para os relatórios.
O Compose anuncia `DATABASE_SCHEMA=house_bot` ao painel de backups. As finanças
ficam no escopo do Dindin. As consultas usam nomes completos de tabelas.

Em uma instalação antiga, pare o bot, a API e o worker financeiro e aplique
`backend/migrations/house-schemas.up.sql` do Dindin no banco compartilhado
antes de subir as imagens novas.

## Configuração e desenvolvimento

Use Rust estável com Cargo (edição 2024), compilador C, pkg-config e as
bibliotecas de desenvolvimento do OpenSSL no Linux. O contêiner já inclui as
dependências de execução.

1. Copie `.env-example` para `.env`. Configure `DISCORD_TOKEN`, `DATABASE_URL`,
   `OPENAI_API_KEY`, `DINDIN_URL` e `DINDIN_SYNC_TOKEN`. Mantenha habilitado o
   **Message Content Intent** para o bot no Discord.
2. Coloque a chave da conta de serviço Google em `credentials.json`. Localmente
   é possível definir `GOOGLE_CREDENTIALS_PATH`. No Compose, o arquivo é montado
   somente para leitura em `/app/credentials.json` e deve ser legível pelo UID 1000.
3. Compile, teste e confira a configuração sem abrir conexões.

```sh
cargo test --release --locked
cargo build --release --locked
./target/release/house-bot --check
```

O comando `--check` valida a configuração local e a chave de assinatura.
A inicialização normal abre conexões reais e sincroniza os comandos.
Execute `./target/release/house-bot` somente se a mesma identidade estiver livre.
Nunca inicie uma segunda instância junto do contêiner.

### Teste de integração

O [simulador](tests/integration/verify.py) usa o bot Rust com Discord, Google,
Dindin e OpenAI locais e um PostgreSQL descartável. Não lê o arquivo de
configuração do bot. Execute na raiz, em Linux ou macOS, sem privilégios de
root, com Python 3.12, OpenSSL, `initdb`, `pg_ctl` e `psql` no PATH.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install 'aiohttp>=3.10,<4'
cargo build --locked --example replay
.venv/bin/python tests/integration/verify.py
```

O teste verifica os oito comandos, o histórico da feira após zerar a lista,
áudios, falhas de sincronização, consultas MCP, isolamento do chat por autor
e entrega do relatório mensal. Os casos de erro do chat são intencionais.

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

## Leitura e sincronização financeira

`/dindin` consulta o mês atual. Se o mês ainda não existir, solicita uma única
importação ao Dindin e relê o banco após a confirmação. `/detalhado` e
`/historico` apenas consultam dados salvos. `/sincronizar` pede uma nova
importação do período indicado ou do mês atual. Se o pedido expirar, confira
a última sincronização antes de repetir. A importação ainda pode terminar.

Use em `DINDIN_SYNC_TOKEN` o valor de `DINDIN_FINANCE_SYNC_TOKEN` do Dindin.
O relatório mensal lê a primeira aba de `Expenses MM/YY`, intervalo `M6:O8`,
com permissões de leitura de metadados do Drive e do Google Sheets.

## Deploy com Docker Compose

No userver, a troca é feita apenas depois de compilar e validar a nova imagem.
A tag de reversão pressupõe que já exista um contêiner `house-bot`.

```sh
cd ~/house-bot
git pull --ff-only
sudo docker compose config -q
sudo docker image tag "$(sudo docker inspect -f '{{.Image}}' house-bot)" house-bot:previous
sudo docker compose build house-bot
sudo docker compose run --rm --no-deps house-bot --check
sudo docker compose up -d --no-deps --no-build --force-recreate house-bot
sudo docker compose ps house-bot
sudo docker compose logs --tail=30 house-bot
```

Confirme `Logged in as`, `Scheduler started` e `Synced 8 slash commands to guild`.
Não há porta HTTP. Se o serviço falhar, restaure a imagem anterior com os
comandos abaixo. O histórico da feira e os dados financeiros são compatíveis.
Corrija ou reverta o código antes da próxima compilação.

```sh
sudo docker image tag house-bot:previous "$(sudo docker compose config --images house-bot)"
sudo docker compose up -d --no-deps --no-build --force-recreate house-bot
```
