//! Stateless Dindin MCP (JSON over HTTP) and OpenAI Responses tool turns.
use crate::{Bot, finance::brazil};
use anyhow::{Context, Result, ensure};
use chrono::Utc;
use regex::Regex;
use serde_json::{Value, json};
use std::time::Duration;
use unicode_normalization::{UnicodeNormalization, char::is_combining_mark};

const READ_TOOLS: [&str; 5] = [
    "listar_filtros",
    "listar_meses",
    "resumo_mensal",
    "contribuicoes",
    "consultar_gastos",
];
const MAX_CALLS: usize = 6;
const PROTOCOL: &str = "2025-06-18";

struct Mcp<'a> {
    bot: &'a Bot,
    token: &'a str,
    id: u32,
}

impl Mcp<'_> {
    async fn rpc(&mut self, method: &str, params: Value) -> Result<Value> {
        let mut payload = json!({"jsonrpc":"2.0","method":method,"params":params});
        let notification = method.starts_with("notifications/");
        if !notification {
            self.id += 1;
            payload["id"] = json!(self.id);
        }
        let response = self
            .bot
            .http
            .post(format!("{}/api/v1/finance/mcp/", self.bot.settings.dindin))
            .bearer_auth(self.token)
            .header("Accept", "application/json, text/event-stream")
            .header("MCP-Protocol-Version", PROTOCOL)
            .timeout(Duration::from_secs(15))
            .json(&payload)
            .send()
            .await?
            .error_for_status()?;
        ensure!(response.status().is_success(), "Unexpected MCP status");
        if notification {
            return Ok(Value::Null);
        }
        let mut body: Value = response.json().await?;
        ensure!(
            body["jsonrpc"] == "2.0" && body["id"] == self.id && body["result"].is_object(),
            "MCP request failed"
        );
        Ok(body["result"].take())
    }

    async fn initialize(&mut self) -> Result<Vec<Value>> {
        let init = self
            .rpc(
                "initialize",
                json!({"protocolVersion":PROTOCOL,"capabilities":{},
            "clientInfo":{"name":"house-bot","version":env!("CARGO_PKG_VERSION")}}),
            )
            .await?;
        ensure!(
            init["protocolVersion"] == PROTOCOL,
            "Unsupported MCP version"
        );
        self.rpc("notifications/initialized", json!({})).await?;
        let available = self.rpc("tools/list", json!({})).await?;
        tools(&available["tools"])
    }

    async fn call(&mut self, name: &str, args: &Value, person: Option<&str>) -> Result<Value> {
        let personal = name == "minha_contribuicao";
        if personal {
            ensure!(
                person.is_some()
                    && args
                        .as_object()
                        .is_some_and(|m| m.len() == 1 && m.contains_key("mes")),
                "Invalid personal request"
            );
        }
        let tool = if personal { "contribuicoes" } else { name };
        let mut reply = self
            .rpc("tools/call", json!({"name":tool,"arguments":args}))
            .await?;
        ensure!(
            reply["isError"] != true && reply["structuredContent"].is_object(),
            "Finance tool failed"
        );
        let data = reply["structuredContent"].take();
        if personal {
            Ok(personal_row(&data, person.unwrap()))
        } else {
            Ok(data)
        }
    }
}

fn tools(available: &Value) -> Result<Vec<Value>> {
    let mut tools = Vec::new();
    for t in available.as_array().context("Missing MCP tools")? {
        let Some(name) = t["name"].as_str() else {
            continue;
        };
        if !READ_TOOLS.contains(&name) || t["annotations"]["readOnlyHint"] != true {
            continue;
        }
        let mut spec = json!({"type":"function","name":name,"description":t["description"],
            "parameters":t["inputSchema"],"strict":false});
        if name == "contribuicoes" {
            tools.push(spec.clone());
            spec["name"] = json!("minha_contribuicao");
            spec["description"] = json!("Quanto o autor deve contribuir para a casa no mês.");
        }
        tools.push(spec);
    }
    ensure!(
        tools.iter().any(|t| t["name"] == "listar_filtros"),
        "Missing read-only catalog"
    );
    Ok(tools)
}

fn personal_row(data: &Value, person: &str) -> Value {
    let amount = data["contribuicoes"]
        .as_array()
        .and_then(|rows| rows.iter().find(|r| r["nome"] == person))
        .map(|r| &r["contribuicao"]);
    json!({"nome":person,"contribuicao":amount,
        "sincronizado_em":data.get("sincronizado_em").cloned().unwrap_or(json!({})),
        "meses_ausentes":data.get("meses_ausentes").cloned().unwrap_or(json!([]))})
}

fn norm(text: &str) -> String {
    text.trim()
        .to_lowercase()
        .nfd()
        .filter(|c| !is_combining_mark(*c))
        .collect()
}

fn aliases<'a>(category: &'a str, entries: &'a Value) -> impl Iterator<Item = &'a str> {
    std::iter::once(category).chain(
        entries
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str),
    )
}

fn spending_filters(
    args: &mut Value,
    catalog: &Value,
    conversation: &str,
    first: bool,
) -> Result<Option<String>> {
    let names = catalog["categorias"]
        .as_object()
        .context("Missing categories")?;
    let resolve = |term: &str| {
        let key = norm(term);
        names.keys().find(|s| norm(s) == key).or_else(|| {
            names
                .iter()
                .find(|(name, labels)| aliases(name, labels).any(|term| norm(term) == key))
                .map(|(k, _)| k)
        })
    };
    let field = |key: &str| {
        if args[key].is_null() {
            Ok("")
        } else {
            args[key].as_str().context("Invalid filter")
        }
    };
    let category = field("categoria")?;
    let search = field("busca")?;
    let Some(name) = resolve(if category.is_empty() {
        search
    } else {
        category
    }) else {
        return Ok(None);
    };
    if resolve(search) == Some(name) {
        args.as_object_mut().unwrap().remove("busca");
    }
    args["categoria"] = json!(name);
    if first
        && ["busca", "descricao"]
            .iter()
            .all(|&k| args[k].as_str().unwrap_or_default().is_empty())
    {
        let text = norm(conversation);
        let mentioned = aliases(name, &names[name]).any(|term| {
            Regex::new(&format!(r"(?:^|\W){}(?:$|\W)", regex::escape(&norm(term))))
                .is_ok_and(|pattern| pattern.is_match(&text))
        });
        if !mentioned {
            return Ok(Some(format!(
                "Você quer o total da categoria `{name}` ou só uma parte dela? Se for uma compra específica, diga o nome do produto ou da loja."
            )));
        }
    }
    Ok(None)
}

fn tool_output(id: &str, data: Value) -> Result<Value> {
    let output = data.to_string();
    ensure!(output.chars().count() <= 16000, "Finance data too large");
    Ok(json!({"type":"function_call_output","call_id":id,"output":output}))
}

impl Bot {
    pub(super) async fn answer(
        &self,
        question: &str,
        mut input: Vec<Value>,
        person: Option<&str>,
    ) -> Result<String> {
        let mut session = Mcp {
            bot: self,
            token: self.settings.mcp_token.as_deref().context("MCP disabled")?,
            id: 0,
        };
        let tools = session.initialize().await?;
        let catalog = session.call("listar_filtros", &json!({}), None).await?;
        let instructions = include_str!("agent.txt")
            .replace("{person}", person.unwrap_or("não identificado"))
            .replace(
                "{date}",
                &Utc::now().with_timezone(&brazil()).date_naive().to_string(),
            );
        input.push(json!({"role":"user","content":question}));
        let conversation = input
            .iter()
            .filter_map(|m| m["content"].as_str())
            .collect::<Vec<_>>()
            .join("\n");
        input.push(json!({"type":"function_call","call_id":"call_filters","name":"listar_filtros","arguments":"{}"}));
        input.push(tool_output("call_filters", catalog.clone())?);

        for calls in 1..=MAX_CALLS {
            let mut response:Value=self.http.post(format!("{}/responses",self.settings.endpoints.openai))
                .bearer_auth(&self.settings.openai_key).timeout(Duration::from_secs(25))
                .json(&json!({"model":"gpt-6-luna","reasoning":{"effort":"low"},"instructions":instructions,
                    "input":input,"tools":tools,"tool_choice":if calls==MAX_CALLS{"none"}else{"auto"},
                    "include":["reasoning.encrypted_content"],"parallel_tool_calls":false,"store":false,"max_output_tokens":2048}))
                .send().await?.error_for_status()?.json().await?;
            ensure!(
                response["status"] == "completed",
                "Incomplete finance response"
            );
            let output = response["output"]
                .as_array_mut()
                .context("No model output")?;
            let functions: Vec<_> = output
                .iter_mut()
                .filter(|v| v["type"] == "function_call")
                .collect();
            if functions.is_empty() {
                let text: String = output
                    .iter()
                    .filter(|v| v["type"] == "message")
                    .flat_map(|v| v["content"].as_array().into_iter().flatten())
                    .filter(|c| c["type"] == "output_text")
                    .filter_map(|c| c["text"].as_str())
                    .collect();
                ensure!(!text.trim().is_empty(), "Empty response");
                return Ok(text.trim().to_owned());
            }
            ensure!(
                functions.len() == 1 && calls < MAX_CALLS,
                "Invalid tool sequence"
            );
            let f = functions.into_iter().next().unwrap();
            let name = f["name"].as_str().context("Missing tool name")?.to_owned();
            let mut args: Value =
                serde_json::from_str(f["arguments"].as_str().context("Invalid arguments")?)?;
            ensure!(
                args.is_object() && tools.iter().any(|t| t["name"] == name),
                "Unapproved finance tool"
            );
            if name == "minha_contribuicao" && person.is_none() {
                return Ok("Você quer consultar a contribuição de Douglas ou de Luana?".into());
            }
            if name == "consultar_gastos" {
                if let Some(question) =
                    spending_filters(&mut args, &catalog, &conversation, calls == 1)?
                {
                    return Ok(question);
                }
                f["arguments"] = json!(args.to_string());
            }
            let id = f["call_id"].as_str().context("Missing call identifier")?;
            let reply = tool_output(id, session.call(&name, &args, person).await?)?;
            // Stateless Responses turns require the reasoning items as well as the call.
            input.append(output);
            input.push(reply);
        }
        anyhow::bail!("Query limit exceeded")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn personal_does_not_expose_other_rows_or_salaries() {
        let data = json!({"contribuicoes":[{"nome":"Douglas","contribuicao":"200","salario":"private"},{"nome":"Total","contribuicao":"400"}]});
        let row = personal_row(&data, "Douglas");
        assert_eq!(row["contribuicao"], "200");
        assert!(!row.to_string().contains("private"));
        assert!(!row.to_string().contains("400"));
        assert!(personal_row(&data, "Luana")["contribuicao"].is_null());
    }
    #[test]
    fn only_advertised_read_tools() {
        let mut available = json!([{"name":"listar_filtros","annotations":{"readOnlyHint":true}},
            {"name":"sync","annotations":{"readOnlyHint":true}},{"name":"contribuicoes"}]);
        assert_eq!(tools(&available).unwrap().len(), 1);
        available[0]["annotations"]["readOnlyHint"] = json!(false);
        assert!(tools(&available).is_err());
        assert!(tool_output("id", json!("a".repeat(16001))).is_err());
    }
    #[test]
    fn exact_category_not_fuzzy_product() {
        let catalog =
            json!({"categorias":{"House":["Casa","Contas da casa"],"Food":["Alimentação"]}});
        let mut args = json!({"busca":"ALIMENTACAO","pagamento":"Pix"});
        assert!(
            spending_filters(&mut args, &catalog, "Gastos com alimentação?", true)
                .unwrap()
                .is_none()
        );
        assert_eq!(args, json!({"categoria":"Food","pagamento":"Pix"}));
        assert!(
            spending_filters(&mut args, &catalog, "Gastos com café?", true)
                .unwrap()
                .is_some()
        );
        let mut args = json!({"busca":"House Café"});
        spending_filters(&mut args, &catalog, "House Café", true).unwrap();
        assert_eq!(args, json!({"busca":"House Café"}));
    }
}
