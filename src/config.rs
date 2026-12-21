use crate::google::Account;
use anyhow::{Context, Result, ensure};
use reqwest::Url;
use std::{collections::HashMap, env};

pub struct Settings {
    pub(crate) token: String,
    pub(crate) db: tokio_postgres::Config,
    pub(crate) openai_key: String,
    pub(crate) google: Account,
    pub(crate) dindin: String,
    pub(crate) sync_token: String,
    pub(crate) mcp_token: Option<String>,
    pub(crate) users: HashMap<String, &'static str>,
    pub(crate) endpoints: Endpoints,
}

pub(crate) struct Endpoints {
    pub discord: String,
    pub gateway: Option<String>,
    pub openai: String,
    pub oauth: String,
    pub drive: String,
    pub sheets: String,
}

fn required(key: &str) -> Result<String> {
    env::var(key)
        .ok()
        .filter(|s| !s.trim().is_empty())
        .with_context(|| format!("{key} is required"))
}

impl Settings {
    pub fn load() -> Result<Self> {
        let mut users = HashMap::new();
        for name in ["Douglas", "Luana"] {
            let key = format!("DISCORD_{}_ID", name.to_uppercase());
            let raw = env::var(&key).unwrap_or_default();
            if !raw.trim().is_empty() {
                let id = raw
                    .trim()
                    .parse::<u64>()
                    .with_context(|| format!("Invalid {key}"))?;
                ensure!(
                    id > 0 && users.insert(id.to_string(), name).is_none(),
                    "Discord IDs must be positive and distinct"
                );
            }
        }
        let dindin = required("DINDIN_URL")?;
        let url = Url::parse(&dindin).context("Invalid DINDIN_URL")?;
        ensure!(
            matches!(url.scheme(), "https" | "http")
                && url.has_host()
                && url.username().is_empty()
                && url.password().is_none()
                && url.query().is_none()
                && url.fragment().is_none()
                && url.path() == "/",
            "DINDIN_URL must be a private HTTP(S) origin"
        );
        let database =
            required("DATABASE_URL")?.replacen("postgresql+psycopg://", "postgresql://", 1);
        let db = database
            .parse()
            .map_err(|_| anyhow::anyhow!("Invalid DATABASE_URL"))?;
        Ok(Self {
            token: required("DISCORD_TOKEN")?,
            db,
            users,
            openai_key: required("OPENAI_API_KEY")?,
            dindin: dindin.trim_end_matches('/').to_owned(),
            sync_token: required("DINDIN_SYNC_TOKEN")?,
            mcp_token: env::var("DINDIN_MCP_TOKEN")
                .ok()
                .filter(|s| !s.trim().is_empty()),
            google: Account::load(
                &env::var("GOOGLE_CREDENTIALS_PATH").unwrap_or_else(|_| "credentials.json".into()),
            )?,
            endpoints: Endpoints {
                discord: "https://discord.com/api/v10".into(),
                gateway: None,
                openai: "https://api.openai.com/v1".into(),
                oauth: "https://oauth2.googleapis.com/token".into(),
                drive: "https://www.googleapis.com/drive/v3/files".into(),
                sheets: "https://sheets.googleapis.com/v4/spreadsheets".into(),
            },
        })
    }

    // Only used by the replay example. Production never reads endpoint overrides.
    pub fn loopback(&mut self, port: u16) -> Result<()> {
        let base = format!("http://127.0.0.1:{port}");
        ensure!(
            self.token == "offline"
                && self.openai_key == "offline"
                && self.dindin == base
                && self.sync_token == "offline"
                && self.mcp_token.as_deref() == Some("read-only"),
            "Invalid simulator credentials"
        );
        ensure!(
            self.db.get_user() == Some("integration")
                && matches!(self.db.get_hosts(),[tokio_postgres::config::Host::Unix(path)] if path.to_string_lossy().starts_with("/tmp/hb-")),
            "Expected private simulator database"
        );
        self.endpoints = Endpoints {
            discord: base.clone(),
            gateway: Some(format!("ws://127.0.0.1:{port}")),
            openai: format!("{base}/v1"),
            oauth: format!("{base}/token"),
            drive: format!("{base}/drive"),
            sheets: format!("{base}/sheets"),
        };
        Ok(())
    }
}
