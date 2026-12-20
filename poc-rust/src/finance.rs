use std::fmt::Write;

use anyhow::{Context, Result, ensure};
use chrono::{DateTime, FixedOffset, Utc};
use serde_json::{Value, json};
use tokio_postgres::Client;

use crate::Bot;

fn cell(row: &Value, i: usize) -> String {
    match &row[i] {
        Value::Null => "-".into(),
        Value::String(s) if s.trim().is_empty() => "-".into(),
        Value::String(s) => s.trim().into(),
        other => other.to_string(),
    }
}

fn report(period: &str, summary: &Value, details: Option<&Value>, stamp: &str) -> Result<String> {
    let mut text = format!(
        "```\nSheet: Expenses {period}\n{:<10} {:<10} {:<10} {:<15}\n{}\n",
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
    let local = DateTime::parse_from_rfc3339(stamp)?.with_timezone(&brazil());
    write!(
        text,
        "\n```\n_Última sincronização: {}_",
        local.format("%d/%m/%Y %H:%M:%S")
    )?;
    Ok(text)
}

fn brazil() -> FixedOffset {
    FixedOffset::west_opt(3 * 3600).unwrap()
}

async fn snapshot(db: &Client, month: &str, year: &str, detailed: bool) -> Result<String> {
    let row = db
        .query_opt(
            "SELECT summary_rows, detail_rows, synced_at FROM finance_snapshots
         WHERE month=$1 AND year=$2",
            &[&month, &year],
        )
        .await?;
    let Some(row) = row else {
        return Ok(
            "Finance data is not synchronized for this period. Run `/sincronizar` first.".into(),
        );
    };
    let summary = serde_json::from_str(row.get(0))?;
    let details = serde_json::from_str(row.get(1))?;
    report(
        &format!("{month}/{year}"),
        &summary,
        detailed.then_some(&details),
        row.get(2),
    )
}

pub async fn run(bot: &Bot, data: &Value) -> Result<String> {
    let now = Utc::now().with_timezone(&brazil());
    let mut month = now.format("%m").to_string();
    let mut year = now.format("%y").to_string();
    if let Some(options) = data["options"].as_array() {
        for opt in options {
            let value = format!("{:02}", opt["value"].as_u64().context("invalid option")?);
            match opt["name"].as_str() {
                Some("month") => month = value,
                Some("year") => year = value,
                _ => (),
            }
        }
    }
    if data["name"] == "sincronizar" {
        let period = format!("20{year}-{month}");
        let reply: Value = bot
            .http
            .post(format!("{}/api/v1/finance/sync", bot.origin))
            .bearer_auth("offline")
            .json(&json!({"month":period}))
            .send()
            .await?
            .error_for_status()?
            .json()
            .await?;
        ensure!(reply["month"] == period, "wrong month");
        let stamp = reply["syncedAt"].as_str().context("missing timestamp")?;
        return Ok(format!(
            "Finance data synchronized for {month}/{year} at {stamp}."
        ));
    }
    snapshot(&bot.db, &month, &year, data["name"] == "detalhado").await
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
