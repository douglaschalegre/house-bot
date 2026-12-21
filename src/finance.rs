use crate::{Bot, discord::split};
use anyhow::{Context, Result, ensure};
use chrono::{DateTime, FixedOffset, NaiveDateTime, Utc};
use serde_json::{Value, json};
use std::{fmt::Write, time::Duration};

#[derive(Clone, Debug, PartialEq)]
pub struct Period {
    month: String,
    year: String,
}

impl Period {
    pub fn current() -> Self {
        let now = Utc::now().with_timezone(&brazil());
        Self {
            month: now.format("%m").to_string(),
            year: now.format("%y").to_string(),
        }
    }

    fn parse(data: &Value) -> Result<Self> {
        let mut period = Self::current();
        for option in data["options"].as_array().into_iter().flatten() {
            let v = option["value"].as_u64().context("invalid option")?;
            match option["name"].as_str() {
                Some("month") if (1..=12).contains(&v) => period.month = format!("{v:02}"),
                Some("year") if v <= 99 => period.year = format!("{v:02}"),
                _ => anyhow::bail!("Invalid option"),
            }
        }
        Ok(period)
    }

    pub fn label(&self) -> String {
        format!("{}/{}", self.month, self.year)
    }
    fn iso(&self) -> String {
        format!("20{}-{}", self.year, self.month)
    }
}

pub fn brazil() -> FixedOffset {
    FixedOffset::west_opt(3 * 3600).unwrap()
}

fn cell(row: &Value, i: usize) -> String {
    match &row[i] {
        Value::Null => "-".into(),
        Value::String(s) if s.trim().is_empty() => "-".into(),
        Value::String(s) => s.trim().into(),
        other => other.to_string(),
    }
}

pub fn table(period: &str, summary: &Value, details: Option<&Value>) -> Result<String> {
    let mut text = format!(
        "Sheet: Expenses {period}\n{:<10} {:<10} {:<10} {:<15}\n{}\n",
        "Name",
        "Salary",
        "Percent",
        "Contribution",
        "-".repeat(45)
    );
    for (i, name) in ["Douglas", "Luana", "Total"].iter().enumerate() {
        let row = &summary[i];
        writeln!(
            text,
            "{name:<10} {:<10} {:<10} {:<15}",
            cell(row, 0),
            cell(row, 1),
            cell(row, 2)
        )?;
    }
    if let Some(rows) = details.and_then(Value::as_array) {
        writeln!(text, "{}", "-".repeat(45))?;
        for row in rows {
            if row.as_array().is_some_and(|cells| {
                cells
                    .iter()
                    .all(|v| v.is_null() || v.as_str().is_some_and(|s| s.trim().is_empty()))
            }) {
                continue;
            }
            writeln!(
                text,
                "{:<20} {:<10} {:<15}",
                cell(row, 0),
                cell(row, 1),
                cell(row, 2)
            )?;
        }
    }
    Ok(text)
}

fn report(period: &str, summary: &Value, details: Option<&Value>, stamp: &str) -> Result<String> {
    let time = DateTime::parse_from_rfc3339(stamp)
        .map(|d| d.to_utc())
        .or_else(|_| {
            NaiveDateTime::parse_from_str(&stamp.replace('T', " "), "%Y-%m-%d %H:%M:%S%.f")
                .map(|d| d.and_utc())
        })?;
    let local = time.with_timezone(&brazil());
    Ok(format!(
        "```\n{}\n```\n_Última sincronização: {}_",
        table(period, summary, details)?,
        local.format("%d/%m/%Y %H:%M:%S")
    ))
}

const UNCONFIRMED: &str = "Dindin did not confirm completion. The import may still finish; check the last synchronization time before retrying.";

impl Bot {
    async fn snapshot(&self, period: &Period, detailed: bool) -> Result<Option<String>> {
        let Some(row)=self.pool.get().await?.query_opt(
            "SELECT summary_rows,detail_rows,synced_at FROM dindin.finance_snapshots WHERE month=$1 AND year=$2",
            &[&period.month,&period.year]).await? else {return Ok(None)};
        let summary: Value = serde_json::from_str(row.try_get(0)?)?;
        let details: Value = serde_json::from_str(row.try_get(1)?)?;
        ensure!(
            summary.is_array() && details.is_array(),
            "Invalid finance snapshot"
        );
        Ok(Some(report(
            &period.label(),
            &summary,
            detailed.then_some(&details),
            row.try_get(2)?,
        )?))
    }

    // A timed-out POST may have committed. Never retry it automatically.
    async fn synchronize(&self, period: &Period) -> Result<String, String> {
        let response = self
            .http
            .post(format!("{}/api/v1/finance/sync", self.settings.dindin))
            .bearer_auth(&self.settings.sync_token)
            .timeout(Duration::from_secs(240))
            .json(&json!({"month":period.iso()}))
            .send()
            .await
            .map_err(|_| UNCONFIRMED.to_owned())?;
        match response.status().as_u16() {
            409 => return Err("This period is already synchronizing. Try again shortly.".into()),
            502 | 504 => return Err(UNCONFIRMED.into()),
            200..=299 => (),
            _ => {
                return Err(format!(
                    "Finance synchronization failed for {}.",
                    period.label()
                ));
            }
        }
        let reply: Value = response.json().await.map_err(|_| UNCONFIRMED.to_owned())?;
        if reply["month"] != period.iso() {
            return Err(UNCONFIRMED.into());
        }
        reply["syncedAt"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .ok_or_else(|| UNCONFIRMED.to_owned())
    }

    pub(super) async fn finance_command(&self, name: &str, data: &Value) -> Result<Vec<String>> {
        let period = Period::parse(data)?;
        if name == "sincronizar" {
            return Ok(vec![match self.synchronize(&period).await {
                Ok(at) => format!("Finance data synchronized for {} at {at}.", period.label()),
                Err(message) => message,
            }]);
        }
        let mut report = self.snapshot(&period, name == "detalhado").await?;
        if report.is_none() && name == "dindin" {
            if let Err(message) = self.synchronize(&period).await {
                return Ok(vec![message]);
            }
            report = self.snapshot(&period, false).await?;
            if report.is_none() {
                return Ok(vec![
                    "Finance data is still unavailable after synchronization.".into(),
                ]);
            }
        }
        let Some(text) = report else {
            return Ok(vec![
                "Finance data is not synchronized for this period. Run `/sincronizar` first."
                    .into(),
            ]);
        };
        if text.encode_utf16().count() <= 2000 {
            return Ok(vec![text]);
        }
        let (body, footer) = text[4..].rsplit_once("\n```\n").context("report footer")?;
        let mut parts: Vec<_> = split(body, 1750)
            .into_iter()
            .map(|s| format!("```\n{s}\n```"))
            .collect();
        parts.last_mut().unwrap().push_str(&format!("\n{footer}"));
        Ok(parts)
    }
}

#[test]
fn partial_cells_and_timezone() {
    let out = report(
        "03/24",
        &json!([[" 123 ", null]]),
        Some(&json!([[], [" "], ["Pix", 1]])),
        "2024-03-01T02:30:00Z",
    )
    .unwrap();
    assert!(out.contains("Douglas    123        -          -"));
    assert!(out.contains("Pix                  1          -"));
    assert!(out.ends_with("29/02/2024 23:30:00_"));
}

#[test]
fn validate_period() {
    let options =
        |m: u64, y: u64| json!({"options":[{"name":"year","value":y},{"name":"month","value":m}]});
    assert_eq!(Period::parse(&options(1, 0)).unwrap().iso(), "2000-01");
    assert!(Period::parse(&options(13, 22)).is_err());
    assert!(Period::parse(&options(1, 100)).is_err());
    assert!(
        report("03/24", &json!([]), None, "2024-03-01T02:30:00")
            .unwrap()
            .contains("29/02/2024 23:30:00")
    );
}
