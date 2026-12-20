use crate::{
    Bot, FINANCE,
    finance::{Period, brazil, table},
};
use anyhow::{Context, Result, ensure};
use chrono::{DateTime, Datelike, FixedOffset, Months, Utc};
use jsonwebtoken::{Algorithm, EncodingKey, Header, encode};
use reqwest::Method;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{fs, sync::Arc, time::Duration};

pub struct Account {
    email: String,
    key: EncodingKey,
}

impl Account {
    pub fn load(path: &str) -> Result<Self> {
        #[derive(Deserialize)]
        struct Credentials {
            client_email: String,
            private_key: String,
        }
        let data: Credentials =
            serde_json::from_slice(&fs::read(path).context("Cannot read GOOGLE_CREDENTIALS_PATH")?)
                .context("Invalid Google credentials")?;
        ensure!(
            !data.client_email.is_empty(),
            "Missing service account email"
        );
        let key = EncodingKey::from_rsa_pem(data.private_key.as_bytes())
            .context("Invalid Google service account key")?;
        Ok(Self {
            email: data.client_email,
            key,
        })
    }

    fn assertion(&self, audience: &str) -> Result<String> {
        let now = Utc::now().timestamp();
        Ok(encode(
            &Header::new(Algorithm::RS256),
            &json!({
                "iss":self.email,"aud":audience,"iat":now,"exp":now+3600,
                "scope":"https://www.googleapis.com/auth/drive.metadata.readonly https://www.googleapis.com/auth/spreadsheets.readonly"
            }),
            &self.key,
        )?)
    }
}

fn next_report(now: DateTime<FixedOffset>) -> DateTime<FixedOffset> {
    let date = now.date_naive().with_day(5).unwrap();
    let date = if now.day() >= 5 {
        date + Months::new(1)
    } else {
        date
    };
    date.and_hms_opt(0, 0, 0)
        .unwrap()
        .and_local_timezone(brazil())
        .unwrap()
}

impl Bot {
    async fn sheet_summary(&self, period: &Period) -> Result<Value> {
        let endpoints = &self.settings.endpoints;
        let assertion = self.settings.google.assertion(&endpoints.oauth)?;
        let auth: Value = self
            .http
            .post(&endpoints.oauth)
            .form(&[
                ("grant_type", "urn:ietf:params:oauth:grant-type:jwt-bearer"),
                ("assertion", &assertion),
            ])
            .send()
            .await?
            .error_for_status()?
            .json()
            .await?;
        let token = auth["access_token"].as_str().context("Google token")?;
        let q = format!(
            "name='Expenses {}' and mimeType='application/vnd.google-apps.spreadsheet' and trashed=false",
            period.label()
        );
        let mut page = String::new();
        let id = loop {
            let mut request = self.http.get(&endpoints.drive).bearer_auth(token).query(&[
                ("q", q.as_str()),
                ("fields", "nextPageToken,files(id)"),
                ("supportsAllDrives", "true"),
                ("includeItemsFromAllDrives", "true"),
            ]);
            if !page.is_empty() {
                request = request.query(&[("pageToken", &page)]);
            }
            let files: Value = request.send().await?.error_for_status()?.json().await?;
            if let Some(id) = files["files"][0]["id"].as_str() {
                break id.to_owned();
            }
            page = files["nextPageToken"]
                .as_str()
                .context("Spreadsheet not found")?
                .to_owned();
        };
        let url = format!("{}/{id}", endpoints.sheets);
        let sheets: Value = self
            .http
            .get(&url)
            .bearer_auth(token)
            .query(&[("fields", "sheets(properties(title))")])
            .send()
            .await?
            .error_for_status()?
            .json()
            .await?;
        let title = sheets["sheets"][0]["properties"]["title"]
            .as_str()
            .context("First sheet")?
            .replace('\'', "''");
        let range = format!("'{title}'!M6:O8");
        let mut result: Value = self
            .http
            .get(format!("{url}/values:batchGet"))
            .bearer_auth(token)
            .query(&[("ranges", range)])
            .send()
            .await?
            .error_for_status()?
            .json()
            .await?;
        let values = result["valueRanges"][0]["values"].take();
        ensure!(values.is_array(), "No monthly summary");
        Ok(values)
    }

    pub async fn send_report(&self) -> Result<()> {
        let period = Period::current();
        let rows = self.sheet_summary(&period).await?;
        let summary = table(&period.label(), &rows, None)?;
        self.discord(Method::POST,&format!("/channels/{FINANCE}/messages"),
            json!({"content":format!("@everyone\n```\n{summary}\n```"),"allowed_mentions":{"parse":["everyone"]}})).await?;
        Ok(())
    }

    pub(crate) async fn monthly_reports(self: Arc<Self>) {
        eprintln!("Scheduler started");
        loop {
            let now = Utc::now().with_timezone(&brazil());
            let delay = (next_report(now) - now).to_std().unwrap_or(Duration::ZERO);
            tokio::time::sleep(delay).await;
            if self.send_report().await.is_err() {
                eprintln!("Monthly finance report failed");
            }
        }
    }
}

#[test]
fn schedule_rolls_to_next_month_once() {
    for (now, expected) in [
        ("2026-12-04T23:59:59-03:00", "2026-12-05T00:00:00-03:00"),
        ("2026-12-05T00:00:00-03:00", "2027-01-05T00:00:00-03:00"),
    ] {
        assert_eq!(
            next_report(DateTime::parse_from_rfc3339(now).unwrap()).to_rfc3339(),
            expected
        );
    }
}
