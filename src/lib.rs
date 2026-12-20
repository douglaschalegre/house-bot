mod agent;
mod chat;
mod config;
mod discord;
mod finance;
mod google;
mod shopping;

use anyhow::{Context, Result, bail};
pub use config::Settings;
use deadpool_postgres::{Manager, Pool};
use futures_util::StreamExt;
use postgres_native_tls::MakeTlsConnector;
use serde_json::Value;
use std::{sync::Arc, time::Duration};
use tokio::signal::unix::{SignalKind, signal};
use twilight_gateway::{ConfigBuilder, Intents, Message, Shard, ShardId};

const SHOPPING: &str = "1328396042689052682";
const FINANCE: &str = "1328396082375295078";

pub struct Bot {
    settings: Settings,
    http: reqwest::Client,
    pool: Pool,
    chat: chat::Conversations,
    audio: tokio::sync::Semaphore,
}

impl Bot {
    pub async fn new(mut settings: Settings) -> Result<Self> {
        settings.db.connect_timeout(Duration::from_secs(10));
        let tls = MakeTlsConnector::new(native_tls::TlsConnector::new()?);
        let manager = Manager::new(settings.db.clone(), tls);
        let pool = Pool::builder(manager)
            .max_size(4)
            .runtime(deadpool_postgres::Runtime::Tokio1)
            .wait_timeout(Some(Duration::from_secs(10)))
            .build()?;
        shopping::init(&pool)
            .await
            .context("Shopping store startup failed")?;
        Ok(Self {
            settings,
            pool,
            http: reqwest::Client::builder()
                .redirect(reqwest::redirect::Policy::none())
                .retry(reqwest::retry::never())
                .timeout(Duration::from_secs(30))
                .user_agent("DiscordBot (https://github.com/douglaschalegre/house-bot, 0.1.0)")
                .build()?,
            chat: chat::Conversations::default(),
            audio: tokio::sync::Semaphore::new(1),
        })
    }

    async fn dispatch(&self, kind: &str, event: &Value, bot_id: &str) -> Result<()> {
        match kind {
            "INTERACTION_CREATE" if event["type"] == 2 => self.command(event).await?,
            "MESSAGE_CREATE" if event["author"]["bot"] != true => {
                if event["channel_id"] == SHOPPING {
                    self.shopping_message(event).await?;
                } else if event["channel_id"] == FINANCE && self.settings.mcp_token.is_some() {
                    self.finance_message(event, bot_id).await?;
                }
            }
            _ => (),
        }
        Ok(())
    }
}

pub async fn run(settings: Settings, completed: fn(&str)) -> Result<()> {
    let intents = Intents::GUILDS | Intents::GUILD_MESSAGES | Intents::MESSAGE_CONTENT;
    let mut config = ConfigBuilder::new(settings.token.clone(), intents);
    if let Some(url) = &settings.endpoints.gateway {
        config = config.proxy_url(url.clone());
    }
    let bot = Arc::new(Bot::new(settings).await?);
    let mut shard = Shard::with_config(ShardId::ONE, config.build());
    let mut terminate = signal(SignalKind::terminate())?;
    let mut identity = None;
    let mut tasks = tokio::task::JoinSet::new();
    loop {
        let frame = tokio::select! {
            _ = terminate.recv() => break,
            _ = tokio::signal::ctrl_c() => break,
            Some(done) = tasks.join_next(), if !tasks.is_empty() => {
                if done.is_err() { eprintln!("Discord handler stopped unexpectedly"); }
                continue;
            }
            frame = shard.next() => frame,
        };
        let raw = match frame {
            Some(Ok(Message::Text(raw))) => raw,
            Some(Ok(Message::Close(frame))) => {
                eprintln!("Gateway closed (code {:?})", frame.map(|f| f.code));
                continue;
            }
            Some(Err(_)) => {
                eprintln!("Discord gateway receive error");
                continue;
            }
            None => bail!("Discord gateway closed permanently. Check bot token and intents."),
        };
        let Ok(mut envelope) = serde_json::from_str::<Value>(&raw) else {
            continue;
        };
        let event = envelope["d"].take();
        let kind = match envelope["t"].as_str() {
            Some("READY") if identity.is_none() => {
                let id = event["user"]["id"]
                    .as_str()
                    .context("Missing bot ID")?
                    .to_owned();
                eprintln!("Logged in as {id}");
                identity = Some(id.clone());
                tokio::spawn(bot.clone().monthly_reports());
                let bot = bot.clone();
                tasks.spawn(async move {
                    loop {
                        if bot.register(&id).await.is_ok() {
                            completed("ready");
                            break;
                        }
                        eprintln!("Command registration failed. Retrying in 30 seconds.");
                        tokio::time::sleep(Duration::from_secs(30)).await;
                    }
                });
                continue;
            }
            Some("MESSAGE_CREATE") => "MESSAGE_CREATE",
            Some("INTERACTION_CREATE") => "INTERACTION_CREATE",
            _ => continue,
        };
        let Some(id) = identity.clone() else { continue };
        let bot = bot.clone();
        tasks.spawn(async move {
            if let Err(err) = bot.dispatch(kind, &event, &id).await {
                // HTTP errors can contain interaction tokens, signed URLs or private data.
                let status = err
                    .downcast_ref::<reqwest::Error>()
                    .and_then(|e| e.status());
                eprintln!("{kind} failed (HTTP {status:?})");
            }
            if let Some(id) = event["id"].as_str() {
                completed(id);
            }
        });
    }
    // Allow any in-flight commits or interaction callbacks to finish on shutdown.
    let _ = tokio::time::timeout(Duration::from_secs(7), async {
        while tasks.join_next().await.is_some() {}
    })
    .await;
    Ok(())
}
