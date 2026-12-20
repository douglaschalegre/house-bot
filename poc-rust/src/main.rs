//! Sequential client for the local benchmark peer. No production login.
mod finance;
mod shopping;

use std::time::Duration;

use anyhow::{Context, Result, bail};
use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio_postgres::{Client, Config, NoTls};
use tokio_tungstenite::{connect_async, tungstenite::Message};

struct Bot {
    db: Client,
    http: reqwest::Client,
    origin: String,
}

impl Bot {
    async fn post(&self, path: &str, payload: Value) -> Result<()> {
        self.http
            .post(format!("{}{path}", self.origin))
            .json(&payload)
            .send()
            .await?
            .error_for_status()?
            .json::<Value>()
            .await?;
        Ok(())
    }

    async fn command(&self, event: &Value) -> Result<()> {
        let data = &event["data"];
        let id = event["id"].as_str().context("missing id")?;
        let token = event["token"].as_str().context("missing token")?;
        let callback = format!("/interactions/{id}/{token}/callback");
        let followup = format!("/webhooks/10/{token}");
        let messages = match data["name"].as_str() {
            Some("lista") => shopping::list(&self.db).await?,
            Some("zerar") => vec![shopping::reset(&self.db).await?],
            Some("dindin" | "historico" | "detalhado" | "sincronizar") => {
                self.post(&callback, json!({"type":5})).await?;
                let text = finance::run(self, data).await?;
                return self.post(&followup, json!({"content":text})).await;
            }
            _ => bail!("unsupported command"),
        };
        for (i, content) in messages.iter().enumerate() {
            let payload = json!({"content":content, "allowed_mentions":{"parse":[]}});
            if i == 0 {
                self.post(&callback, json!({"type":4, "data":payload}))
                    .await?;
            } else {
                self.post(&followup, payload).await?;
            }
        }
        Ok(())
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let port: u16 = args.next().context("missing simulator port")?.parse()?;
    let dir = args.next().context("missing Unix socket directory")?;
    anyhow::ensure!(dir.starts_with("/tmp/hb-"), "use bench.py");
    let (db, connection) = Config::new()
        .host_path(dir)
        .user("bench")
        .dbname("postgres")
        .connect(NoTls)
        .await?;
    tokio::spawn(connection);
    let bot = Bot {
        db,
        http: reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .build()?,
        origin: format!("http://127.0.0.1:{port}"),
    };
    let (mut ws, _) = connect_async(format!("ws://127.0.0.1:{port}/")).await?;
    let hello = ws.next().await.context("missing hello")??;
    let hello: Value = serde_json::from_str(hello.to_text()?)?;
    let ms = hello["d"]["heartbeat_interval"]
        .as_u64()
        .context("heartbeat")?;
    let mut heartbeat = tokio::time::interval(Duration::from_millis(ms));
    ws.send(Message::text(
        json!({"op":2,"d":{"token":"offline"}}).to_string(),
    ))
    .await?;
    let mut seq = Value::Null;
    loop {
        let frame = tokio::select! {
            frame = ws.next() => frame.context("gateway closed")??,
            _ = heartbeat.tick() => {
                ws.send(Message::text(json!({"op":1,"d":seq}).to_string())).await?;
                continue;
            }
        };
        if frame.is_close() {
            return Ok(());
        }
        let event: Value = serde_json::from_str(frame.to_text()?)?;
        if event["op"] == 11 {
            continue;
        }
        seq = event["s"].clone();
        let data = &event["d"];
        match event["t"].as_str() {
            Some("READY") => {
                println!("ready");
                continue;
            }
            Some("MESSAGE_CREATE") => shopping::add(&bot.db, data).await?,
            Some("INTERACTION_CREATE") => bot.command(data).await?,
            _ => bail!("unexpected event"),
        }
        println!("{}", data["id"].as_str().context("missing id")?);
    }
}
