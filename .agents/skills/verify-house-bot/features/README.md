# House-bot feature map

The map describes the current Discord entry points. A claim covering a feature must exercise its listed sub-features or explicitly name the ones left unverified. The generator's initial live proof may cover only `/help`.

| Feature | Entry points | Observable proof |
| --- | --- | --- |
| [Help](help.md) | `/help` | Submitted interaction and reply listing eight commands |
| [Shopping](shopping.md) | Shopping channel text or audio, `/lista`, `/ordenar`, `/zerar` | Persisted items, rendered list, sorted reply, retained history |
| [Finance views](finance.md) | `/dindin`, `/historico`, `/detalhado`, mentions and replies | Correct period, snapshot values and last-sync timestamp |
| [Finance synchronization](sync.md) | `/sincronizar` with optional month/year | Dindin confirmation and committed database snapshot |
| [Monthly report](monthly-report.md) | Automatic report on day 5 | One report in finance channel with current Sheets summary |

Source owners are `src/lib.rs`, `src/discord.rs`, `src/shopping.rs`, `src/finance.rs`, `src/chat.rs`, `src/agent.rs` and `src/google.rs`. There is no `!help` prefix handler, removal command, or manual monthly-report command.
