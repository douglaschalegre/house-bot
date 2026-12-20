# Testes de integração e memória do house-bot

O teste padrão usa a implementação Rust da raiz, com o mesmo código de gateway,
banco, comandos e clientes da imagem Docker. O executável `examples/replay.rs`
direciona as conexões a servidores de teste locais e sinaliza o fim de cada
evento. A imagem de produção contém apenas `house-bot`. O protótipo parcial
original permanece em `poc-rust/src` para reproduzir a primeira comparação.

## Executar a partir da raiz

Use Linux ou macOS, Rust estável, Python 3.12, uv, OpenSSL, compilador C e
`initdb` e `pg_ctl` no PATH. Execute com um usuário sem privilégios de root.

```sh
uv sync --directory poc-rust/python --locked
cargo test --release --locked
cargo build --release --locked --example replay
poc-rust/python/.venv/bin/python poc-rust/verify.py
poc-rust/python/.venv/bin/python poc-rust/bench.py > /tmp/house-bot.jsonl
python3 poc-rust/summary.py /tmp/house-bot.jsonl
```

`verify.py` exercita o gateway, o registro dos oito comandos, a interpretação de
áudio, o tratamento de erros de importação, o limite e a lista de ferramentas
MCP, o isolamento de contexto por autor e o relatório mensal. Dois casos
provocam falhas deliberadas do chat para verificar as respostas de erro.
O script gera uma chave descartável e nunca abre a conta Google real.

`bench.py` usa o mesmo simulador com carga fixa. Acrescente `--tmpfs` no Linux
para colocar os arquivos do PostgreSQL em memória. Para comparar com a PoC
parcial, compile `cargo build --release --locked --manifest-path poc-rust/Cargo.toml`
e passe `--original-poc` ao benchmark.

Para uma verificação curta, use `bench.py --rounds 1 --cycles 2`. Para comparar
as versões, use as quatro rodadas padrão. O primeiro programa alterna a cada
rodada para reduzir o efeito da ordem. Os arquivos JSONL começam pelos dados do
ambiente, seguidos de uma linha por execução validada.

## O que roda

Cada execução cria um cluster PostgreSQL novo, sem TCP, acessível por um socket
Unix em diretório privado. O controlador cria as tabelas pelo mapeamento Python
do projeto e insere dois meses sintéticos. O parâmetro `--no-sync` vale só para
a criação com `initdb`. Durante a carga, o PostgreSQL usa a configuração padrão de
durabilidade. O teste em `/dev/shm` serve para separar o efeito da espera pelo disco.
O controlador encerra os processos e remove o cluster ao sair.

O simulador escuta em uma porta aleatória de `127.0.0.1`. Ele envia eventos pelo
WebSocket, responde aos heartbeats e recebe as respostas HTTP e as solicitações
de sincronização. Não lê o `.env`, não usa as credenciais Google nem abre sessão
no Discord. Cada evento espera o anterior terminar, inclusive o commit da feira.

- **Python** usa `create_bot`, discord.py, os oito comandos registrados, o agendador,
  o chat habilitado, o cliente OpenAI, SQLAlchemy e psycopg. O cliente de planilhas
  é substituído e o gateway e as rotas HTTP apontam para o simulador.
- **Rust** usa Twilight, Tokio, reqwest e tokio-postgres. O modo padrão usa
  os clientes reais contra o simulador e mantém o agendador ativo. O modo
  `--original-poc` usa o protótipo reduzido.

## Carga e critérios de aprovação

Cada processo faz um ciclo de aquecimento e 20 ciclos cronometrados. Cada ciclo
tem 29 eventos, totalizando **580 eventos medidos** e 29 de aquecimento.

- Ignora cinco mensagens, incluindo autor bot, canal errado e prefixos reservados.
- Grava 16 mensagens de três linhas, com acentos, emoji, espaços e linhas vazias.
  Confere os blocos de 1.800 caracteres de `/lista`, executa `/zerar` e consulta a
  lista vazia. Ao final, compara os 1.008 itens em ordem, o histórico e o ID atual.
- Verifica `/dindin`, `/detalhado`, `/historico` com e sem dados e `/sincronizar`.
  Compara as respostas com a formatação do projeto, incluindo conversão de fuso
  com mudança de dia. Confere mês, autorização e confirmação da sincronização
  simulada. Os dois registros financeiros devem permanecer intactos.

## Como interpretar

- O RSS mede a memória residente. O PSS divide o custo das páginas compartilhadas
  entre os processos. São 11 amostras a cada 200 ms antes e depois da carga,
  com o gateway conectado. Os resultados usam a mediana por execução e depois
  a mediana das quatro execuções de cada versão.
- No Linux, `smaps_rollup` fornece RSS, PSS e swap. O pico é o `VmHWM` desde
  a inicialização até o fim da carga. A CPU soma tempo de usuário e kernel
  do processo em `/proc/PID/stat` durante os ciclos medidos. No macOS, `ps`
  fornece apenas RSS e CPU, com menor resolução para tempos curtos.
- Latência é o intervalo entre enviar um evento e receber o sinal de conclusão.
  Inclui transporte local, banco e respostas HTTP. O tempo total soma esses
  intervalos. A mediana geral inclui os eventos ignorados. A seção por tipo
  mostra a mediana de cada operação. CPU e memória excluem o banco e o simulador.
- Os ensaios medem o custo do processo e dos clientes. Não incluem a latência
  da internet, o tráfego real de uma guilda, chamadas pagas, conversas longas
  nem o pico de um áudio de 25 MB. Os resultados do protótipo abaixo são
  históricos e não representam a versão de produção.

## Primeira PoC parcial no userver

Com PostgreSQL em disco, **a PoC usou 130,1 MiB a menos de memória residente
após a carga**. A diferença foi estável nas quatro rodadas. O Python variou de
135,33 a 135,52 MiB e o Rust de 5,24 a 5,38 MiB. Nenhum dos dois usava swap
nas amostras após a carga. A memória do bot completo em produção pode diferir.

| Mediana das quatro rodadas | Python atual | Rust parcial |
| --- | ---: | ---: |
| RSS antes da carga | 133,90 MiB | 4,68 MiB |
| RSS após a carga | 135,38 MiB | 5,32 MiB |
| Pico de RSS | 135,38 MiB | 5,32 MiB |
| PSS após a carga | 121,06 MiB | 3,75 MiB |
| Tempo de CPU por 580 eventos | 2,490 s | 0,415 s |
| Soma das latências por 580 eventos | 6,48 s | 4,59 s |
| Latência mediana | 11,02 ms | 10,87 ms |
| Percentil 95 | 22,31 ms | 11,36 ms |
| Adicionar três itens | 11,16 ms | 11,05 ms |
| `/lista` com duas mensagens | 11,50 ms | 5,08 ms |
| `/dindin` com dados salvos | 9,71 ms | 4,13 ms |

As gravações da feira representam 16 dos 29 eventos de cada ciclo.
O tempo para adicionar itens ficou quase igual em disco. Houve variação entre
rodadas no servidor compartilhado. Na segunda, por exemplo, a mediana do Python
para adicionar itens foi de 33,18 ms, contra cerca de 11 ms nas outras três.

Com os arquivos do PostgreSQL em memória, a latência mediana para adicionar
itens caiu para 2,69 ms em Python e 0,47 ms em Rust. A diferença de RSS depois
da carga continuou em 96,1%. A espera pela gravação em disco explica parte da
proximidade das latências no primeiro cenário.

Em uma verificação separada de inicialização, o RSS de um processo Python
novo foi de 11,33 MiB, chegou a 40,72 MiB após importar `discord` e a 119,21 MiB
após importar também `app.bot`. Isso ocorreu antes de criar o bot ou abrir o banco.
Boa parte do custo vem das dependências carregadas na inicialização. Manter o
processo Python atual ativo ao lado de um serviço Rust de feira preservaria
esse custo.

Medições de 20/12/2026 em Linux x86_64, Python 3.12.3 no commit
`fdbbcaa`, Rust 1.100.1 em release e PostgreSQL 16.2.
Os dados brutos estão em [disco](results/userver-disk.jsonl) e
[tmpfs](results/userver-tmpfs.jsonl). Para recalcular as tabelas, execute
`python3 summary.py results/*.jsonl` nesta pasta.
