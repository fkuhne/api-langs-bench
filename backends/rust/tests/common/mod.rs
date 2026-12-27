//! What the tests share: a backend on a real socket, and what it answers.

use std::path::Path;

use backend::app::{address, llm, serve};
use backend::fake::TOKENS_FILE;
use backend::settings::{InvalidSetting, Settings};
use reqwest::Response;
use serde_json::Value;
use tokio::net::TcpListener;

/// The settings these variables give, the others at their defaults.
pub fn settings(variables: &[(&str, &str)]) -> Result<Settings, InvalidSetting> {
    Settings::load(|name| {
        let found = variables.iter().find(|(variable, _)| *variable == name);
        found.map(|(_, value)| (*value).to_owned())
    })
}

/// A listener on a port of its own, and where it is.
pub async fn listen() -> (TcpListener, String) {
    let listener = TcpListener::bind(address(0)).await.unwrap();
    let port = listener.local_addr().unwrap().port();
    (listener, format!("http://127.0.0.1:{port}"))
}

/// Starts a backend with these variables, and returns where it is.
pub async fn start(variables: &[(&str, &str)]) -> String {
    let settings = settings(variables).unwrap();
    let llm = llm(&settings, Path::new(TOKENS_FILE)).unwrap();
    let (listener, url) = listen().await;
    tokio::spawn(serve(listener, llm, std::future::pending()));
    url
}

pub async fn post(url: &str, path: &str, body: &str) -> Response {
    let request = reqwest::Client::new().post(format!("{url}{path}"));
    let request = request.header("Content-Type", "application/json");
    request.body(body.to_owned()).send().await.unwrap()
}

/// A one-message request with these parameters.
pub fn asking(parameters: &str) -> String {
    format!(r#"{{"messages": [{{"role": "user", "content": "Hi"}}], "parameters": {parameters}}}"#)
}

pub fn json(text: &str) -> Value {
    serde_json::from_str(text).unwrap_or_else(|_| panic!("not JSON: {text:?}"))
}

/// The whole answer's status and body.
pub async fn whole(url: &str, body: &str) -> (u16, Value) {
    let response = post(url, "/api/chat", body).await;
    (
        response.status().as_u16(),
        json(&response.text().await.unwrap()),
    )
}

/// A stream's events, each its name and its data.
pub async fn events(url: &str, body: &str) -> Vec<(String, Value)> {
    let response = post(url, "/api/chat/stream", body).await;
    assert_eq!(response.status(), 200);
    let text = response.text().await.unwrap();
    let blocks = text.split("\n\n").filter(|block| !block.is_empty());
    blocks
        .map(|block| {
            let (event, data) = block.split_once('\n').unwrap();
            let name = event.strip_prefix("event:").unwrap().trim_start();
            let data = data.strip_prefix("data:").unwrap();
            (name.to_owned(), json(data))
        })
        .collect()
}
