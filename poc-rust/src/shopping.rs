use anyhow::{Context, Result};
use serde_json::Value;
use tokio_postgres::Client;

const CHANNEL: &str = "1328396042689052682";

pub async fn add(db: &Client, msg: &Value) -> Result<()> {
    let text = msg["content"].as_str().unwrap_or_default();
    if msg["channel_id"] != CHANNEL
        || msg["author"]["bot"] == true
        || text.starts_with('!')
        || text.starts_with("[ ! ]")
    {
        return Ok(());
    }
    let items: Vec<_> = text
        .lines()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect();
    if !items.is_empty() {
        db.execute(
            "INSERT INTO shopping_items (list_id, content)
             SELECT value, unnest($1::text[]) FROM shopping_state WHERE key='current_list_id'",
            &[&items],
        )
        .await?;
    }
    Ok(())
}

pub async fn reset(db: &Client) -> Result<String> {
    let row = db
        .query_one(
            "UPDATE shopping_state SET value=value+1 WHERE key='current_list_id' RETURNING value",
            &[],
        )
        .await?;
    let id: i32 = row.get(0);
    Ok(format!(
        "[ ! ] Started a new shopping list with list_id {id}."
    ))
}

pub async fn list(db: &Client) -> Result<Vec<String>> {
    let rows = db
        .query(
            "SELECT s.value, i.content FROM shopping_state s
         LEFT JOIN shopping_items i ON i.list_id=s.value
         WHERE s.key='current_list_id' ORDER BY i.id",
            &[],
        )
        .await?;
    let id: i32 = rows.first().context("missing list state")?.get(0);
    let items: Vec<_> = rows
        .iter()
        .filter_map(|row| row.get::<_, Option<&str>>(1))
        .collect();
    Ok(format_list(id, &items))
}

fn format_list(id: i32, items: &[&str]) -> Vec<String> {
    if items.is_empty() {
        return vec![format!("[ ! ] Shopping list {id} is currently empty.")];
    }
    let text = format!("- {}", items.join("\n- "));
    let mut chunks = Vec::new();
    let mut chars = text.chars().peekable();
    while chars.peek().is_some() {
        let chunk: String = chars.by_ref().take(1800).collect();
        let header = if chunks.is_empty() {
            format!("[ ! ] Shopping List (list_id: {id}):\n")
        } else {
            String::new()
        };
        chunks.push(format!("{header}```\n{chunk}\n```"));
    }
    chunks
}

#[test]
fn chunks_count_unicode_characters() {
    let item = "ç".repeat(1798) + "🍎";
    let chunks = format_list(7, &[&item]);
    assert_eq!(chunks.len(), 2);
    assert_eq!(chunks[1], "```\n🍎\n```");
}
