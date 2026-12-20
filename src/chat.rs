use crate::{Bot, FINANCE, discord::split};
use anyhow::{Context, Result};
use regex::{Captures, Regex};
use reqwest::Method;
use serde_json::{Value, json};
use std::{
    collections::{HashSet, VecDeque},
    sync::{LazyLock, Mutex},
    time::{Duration, Instant},
};

#[derive(Default)]
pub struct Conversations(Mutex<State>);

#[derive(Default)]
struct State {
    history: VecDeque<Turn>,
    busy: HashSet<String>,
}

struct Turn {
    author: String,
    message: String,
    expires: Instant,
    history: Vec<Value>,
}

impl State {
    fn previous(&mut self, author: &str, parent: &str) -> Option<Vec<Value>> {
        let now = Instant::now();
        self.history.retain(|t| t.expires > now);
        self.history
            .iter()
            .find(|t| t.author == author && t.message == parent)
            .map(|t| t.history.clone())
    }

    fn remember(
        &mut self,
        author: &str,
        message: String,
        mut history: Vec<Value>,
        question: &str,
        answer: &str,
    ) {
        if self.history.len() >= 100 {
            self.history.pop_front();
        }
        history.drain(..history.len().saturating_sub(4));
        history.push(json!({"role":"user","content":question}));
        history.push(json!({"role":"assistant","content":answer}));
        self.history.push_back(Turn {
            author: author.to_owned(),
            message,
            expires: Instant::now() + Duration::from_secs(900),
            history,
        });
    }
}

impl Bot {
    pub(super) async fn finance_message(&self, event: &Value, bot_id: &str) -> Result<()> {
        if !event["webhook_id"].is_null() {
            return Ok(());
        }
        let user = event["author"]["id"].as_str().context("Missing author")?;
        let mentioned = event["mentions"]
            .as_array()
            .is_some_and(|arr| arr.iter().any(|u| u["id"] == bot_id));
        let is_reply = event["type"] == 19;
        let parent = if is_reply {
            event["message_reference"]["message_id"]
                .as_str()
                .unwrap_or("")
        } else {
            ""
        };
        let prior = self.chat.0.lock().unwrap().previous(user, parent);
        if !mentioned
            && prior.is_none()
            && !(is_reply && event["referenced_message"]["author"]["id"] == bot_id)
        {
            return Ok(());
        }
        let ping = Regex::new(&format!(r"<@!?{}>[,:]?\s*", regex::escape(bot_id)))?;
        let raw = ping.replace_all(event["content"].as_str().unwrap_or_default(), "");
        static MENTION: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"<@!?(\d+)>").unwrap());
        let question = MENTION.replace_all(raw.trim(), |c: &Captures| {
            self.settings
                .users
                .get(&c[1])
                .copied()
                .unwrap_or("pessoa mencionada")
        });
        if question.is_empty() || question.chars().count() > 2000 {
            self.reply(event, "Envie uma pergunta de até 2.000 caracteres.")
                .await?;
            return Ok(());
        }
        if !self.chat.0.lock().unwrap().busy.insert(user.to_owned()) {
            self.reply(event, "Aguarde a resposta da consulta anterior.")
                .await?;
            return Ok(());
        }
        let result = self
            .respond(event, user, &question, prior.unwrap_or_default())
            .await;
        self.chat.0.lock().unwrap().busy.remove(user);
        result
    }

    async fn respond(
        &self,
        event: &Value,
        user: &str,
        question: &str,
        history: Vec<Value>,
    ) -> Result<()> {
        let person = self.settings.users.get(user).copied();
        let mut typing = tokio::time::interval(Duration::from_secs(8));
        let answer = tokio::time::timeout(
            Duration::from_secs(75),
            self.answer(question, history.clone(), person),
        );
        tokio::pin!(answer);
        let result = loop {
            tokio::select! {
                result=&mut answer=>break result,
                _=typing.tick()=>{
                    let _=tokio::time::timeout(Duration::from_secs(2),self.discord(Method::POST,&format!("/channels/{FINANCE}/typing"),Value::Null)).await;
                }
            }
        };
        let Ok(Ok(mut answer)) = result else {
            eprintln!("Finance chat failed");
            self.reply(
                event,
                "Não consegui consultar o Dindin agora. Tente novamente em instantes.",
            )
            .await?;
            return Ok(());
        };
        if answer.encode_utf16().count() > 1900 {
            answer = format!(
                "{}… Peça mais detalhes sobre um dos itens.",
                split(&answer, 1850)[0]
            );
        }
        let sent = self.reply(event, &answer).await?;
        self.chat
            .0
            .lock()
            .unwrap()
            .remember(user, sent, history, question, &answer);
        Ok(())
    }
}

#[test]
fn replies_are_private_bounded_and_expire() {
    let mut state = State::default();
    let mut history = Vec::new();
    for i in 0..105 {
        state.remember("1", i.to_string(), history, "q", "a");
        history = state.previous("1", &i.to_string()).unwrap();
    }
    assert_eq!(state.history.len(), 100);
    assert_eq!(history.len(), 6);
    assert!(state.previous("2", "104").is_none());
    state.history.back_mut().unwrap().expires = Instant::now();
    assert!(state.previous("1", "104").is_none());
}
