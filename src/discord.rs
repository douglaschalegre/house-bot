use crate::{Bot, SHOPPING};
use anyhow::{Context, Result, ensure};
use reqwest::{Method, StatusCode};
use serde_json::{Value, json};
use std::time::Duration;

fn commands() -> Vec<Value> {
    [
        ("lista","Shows the current shopping list."),
        ("zerar","Starts a new shopping list while keeping history."),
        ("ordenar","Organizes the shopping list using GPT-4."),
        ("help","Shows all available slash commands."),
        ("dindin","Shows the current month's financial summary including salaries and contributions."),
        ("sincronizar","Synchronizes a finance period from Google Sheets to the local database."),
        ("historico","Shows financial data for a specific month and year."),
        ("detalhado","Shows a detailed view of the current month's finances, including all expenses."),
    ].into_iter().map(|(name,description)| {
        let mut cmd = json!({"name":name,"description":description,"type":1});
        if matches!(name,"historico"|"sincronizar") {
            let required = name=="historico";
            cmd["options"]=json!([
                {"type":4,"name":"month","description":"Month number from 1 to 12","min_value":1,"max_value":12,"required":required},
                {"type":4,"name":"year","description":"Two-digit year (0-99)","min_value":0,"max_value":99,"required":required}
            ]);
        }
        cmd
    }).collect()
}

fn help(chat: bool) -> String {
    let mut text = include_str!("help.txt").to_owned();
    if chat {
        text.push_str("\n**Conversa no canal de finanças**\nMencione o bot com `@house-bot` ou use **Responder** em uma mensagem dele.\nPara manter o contexto, responda ao bot em até 15 minutos. A consulta usa a OpenAI.\n");
    }
    text
}

// Discord limits messages to 2000 UTF-16 code units. Preserve Unicode boundaries.
pub fn split(text: &str, limit: usize) -> Vec<&str> {
    let mut chunks = Vec::new();
    let (mut start, mut len, mut units) = (0, 0, 0);
    for (index, ch) in text.char_indices() {
        if len == limit || units + ch.len_utf16() > 1900 {
            chunks.push(&text[start..index]);
            start = index;
            len = 0;
            units = 0;
        }
        len += 1;
        units += ch.len_utf16();
    }
    chunks.push(&text[start..]);
    chunks
}

pub fn blocks(header: &str, text: &str) -> Vec<String> {
    split(text, 1800)
        .into_iter()
        .enumerate()
        .map(|(i, p)| {
            let prefix = if i == 0 { header } else { "" };
            format!("{prefix}```\n{p}\n```")
        })
        .collect()
}

impl Bot {
    pub(crate) async fn discord(&self, method: Method, path: &str, body: Value) -> Result<Value> {
        let url = format!("{}{path}", self.settings.endpoints.discord);
        // Interaction callbacks and webhook replies already carry their own token.
        for attempt in 0..3 {
            let mut request = self.http.request(method.clone(), &url);
            if !path.starts_with("/interactions/") && !path.starts_with("/webhooks/") {
                request = request.header("Authorization", format!("Bot {}", self.settings.token));
            }
            if !body.is_null() {
                request = request.json(&body);
            }
            let response = request.send().await?;
            if response.status() == StatusCode::TOO_MANY_REQUESTS && attempt < 2 {
                let wait = response.json::<Value>().await?["retry_after"]
                    .as_f64()
                    .unwrap_or(1.);
                tokio::time::sleep(Duration::from_secs_f64(wait.clamp(0.05, 60.))).await;
                continue;
            }
            let response = response.error_for_status()?;
            ensure!(
                response.status().is_success(),
                "Unexpected Discord response"
            );
            if response.status() == StatusCode::NO_CONTENT {
                return Ok(Value::Null);
            }
            return Ok(response.json().await?);
        }
        unreachable!()
    }

    pub(crate) async fn register(&self, app: &str) -> Result<()> {
        let channel = self
            .discord(Method::GET, &format!("/channels/{SHOPPING}"), Value::Null)
            .await?;
        let guild = channel["guild_id"].as_str().context("Shopping guild")?;
        let registered = self
            .discord(
                Method::PUT,
                &format!("/applications/{app}/guilds/{guild}/commands"),
                json!(commands()),
            )
            .await?;
        ensure!(
            registered.as_array().is_some_and(|v| v.len() == 8),
            "Incomplete registration"
        );
        eprintln!("Synced 8 slash commands to guild {guild}");
        Ok(())
    }

    pub(crate) async fn reply(&self, event: &Value, content: &str) -> Result<String> {
        let channel = event["channel_id"].as_str().context("channel")?;
        let message = self
            .discord(
                Method::POST,
                &format!("/channels/{channel}/messages"),
                json!({"content":content,"flags":4,"message_reference":{"message_id":event["id"]},
                   "allowed_mentions":{"parse":[],"replied_user":false}}),
            )
            .await?;
        Ok(message["id"].as_str().context("sent ID")?.to_owned())
    }

    pub(crate) async fn command(&self, event: &Value) -> Result<()> {
        let id = event["id"].as_str().context("interaction id")?;
        let token = event["token"].as_str().context("interaction token")?;
        let app = event["application_id"].as_str().context("application id")?;
        let data = &event["data"];
        let name = data["name"].as_str().context("command name")?;
        let callback = format!("/interactions/{id}/{token}/callback?with_response=true");
        let followup = format!("/webhooks/{app}/{token}?wait=true");
        let deferred = matches!(
            name,
            "dindin" | "detalhado" | "historico" | "sincronizar" | "ordenar"
        );
        if deferred {
            self.discord(Method::POST, &callback, json!({"type":5}))
                .await?;
        }
        let messages = match name {
            "help" => vec![help(self.settings.mcp_token.is_some())],
            "zerar" | "lista" | "ordenar" => {
                self.shopping_command(name).await.unwrap_or_else(|_| {
                    vec![
                        "[ ! ] Não consegui confirmar a operação. Confira /lista antes de repetir."
                            .into(),
                    ]
                })
            }
            _ if deferred => self
                .finance_command(name, data)
                .await
                .unwrap_or_else(|_| vec!["An error occurred while reading finance data.".into()]),
            _ => return Ok(()),
        };
        for (i, text) in messages.iter().enumerate() {
            let payload = json!({"content":text,"allowed_mentions":{"parse":[]}});
            if !deferred && i == 0 {
                self.discord(Method::POST, &callback, json!({"type":4,"data":payload}))
                    .await?;
            } else {
                self.discord(Method::POST, &followup, payload).await?;
            }
        }
        Ok(())
    }
}

#[test]
fn registration_and_help() {
    let commands = commands();
    assert_eq!(commands.len(), 8);
    for cmd in commands {
        assert!(help(false).contains(&format!("/{}", cmd["name"].as_str().unwrap())));
    }
    assert!(!help(false).contains("@house-bot"));
    assert!(help(true).contains("@house-bot"));
    assert!(help(true).len() < 2000);
}

#[test]
fn split_respects_discord_limit() {
    let text = "🍎".repeat(1200);
    let parts = blocks("List\n", &text);
    assert_eq!(parts.len(), 2);
    assert!(parts.iter().all(|s| s.encode_utf16().count() <= 2000));
}
