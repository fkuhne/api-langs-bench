//! The upstream client, through the backend's API, against an upstream each test writes
//! (contract/README.md#the-upstream).

mod common;

use std::sync::{Arc, Mutex};
use std::time::Duration;

use common::{asking, events, listen, post, start, whole};
use serde_json::{Value, json};
use tokio::io::{AsyncReadExt as _, AsyncWriteExt as _};
use tokio::net::TcpStream;
use tokio::sync::mpsc;
use tokio::time::timeout;

const USAGE: &str =
    r#"{"completion_tokens":2,"prompt_tokens":1,"total_tokens":3,"prompt_tokens_details":{}}"#;

/// What an upstream does once it has read a request.
#[derive(Clone)]
enum Does {
    /// Answers with this status and this body, and keeps the connection.
    Answer(u16, String),
    /// Starts an answer with this much of its body, then stays silent.
    Stall(&'static str),
    /// Starts an answer with this much of its body, then closes the connection.
    Cut(&'static str),
}

/// An upstream on a real socket: the requests it got, head and body, and its connections.
struct Upstream {
    url: String,
    requests: Arc<Mutex<Vec<(String, String)>>>,
    /// One message for each connection opened, "open", and closed, "closed".
    connections: mpsc::UnboundedReceiver<&'static str>,
}

async fn read_request(socket: &mut TcpStream) -> Option<(String, String)> {
    let mut read = Vec::new();
    loop {
        let text = String::from_utf8_lossy(&read).into_owned();
        if let Some((head, body)) = text.split_once("\r\n\r\n") {
            let length = head.lines().find_map(|line| {
                let (name, value) = line.split_once(':')?;
                name.eq_ignore_ascii_case("content-length")
                    .then(|| value.trim().parse::<usize>().unwrap())
            });
            if body.len() >= length.unwrap_or(0) {
                return Some((head.to_owned(), body.to_owned()));
            }
        }
        let mut piece = [0; 4096];
        match socket.read(&mut piece).await {
            Ok(0) | Err(_) => return None,
            Ok(n) => read.extend_from_slice(&piece[..n]),
        }
    }
}

async fn upstream(does: Does) -> Upstream {
    let (listener, url) = listen().await;
    let requests = Arc::new(Mutex::new(Vec::new()));
    let (seen, connections) = mpsc::unbounded_channel();
    let got = Arc::clone(&requests);
    tokio::spawn(async move {
        while let Ok((mut socket, _)) = listener.accept().await {
            let (does, got, seen) = (does.clone(), Arc::clone(&got), seen.clone());
            tokio::spawn(async move {
                let _ = seen.send("open");
                while let Some(request) = read_request(&mut socket).await {
                    got.lock().unwrap().push(request);
                    let chunked = |body: &str| format!("{:x}\r\n{body}\r\n", body.len());
                    let head = |status| {
                        format!("HTTP/1.1 {status} X\r\nTransfer-Encoding: chunked\r\n\r\n")
                    };
                    match &does {
                        Does::Answer(status, body) => {
                            let answer = format!("{}{}0\r\n\r\n", head(*status), chunked(body));
                            socket.write_all(answer.as_bytes()).await.unwrap();
                        }
                        Does::Stall(body) | Does::Cut(body) => {
                            if !body.is_empty() {
                                let answer = head(200) + &chunked(body);
                                socket.write_all(answer.as_bytes()).await.unwrap();
                            }
                            if matches!(does, Does::Cut(_)) {
                                break;
                            }
                        }
                    }
                }
                let _ = seen.send("closed");
            });
        }
    });
    Upstream {
        url,
        requests,
        connections,
    }
}

/// A backend that calls `upstream`, with these other variables.
async fn backend(upstream: &Upstream, others: &[(&str, &str)]) -> String {
    let base = format!("{}/v1/", upstream.url);
    let mut variables = vec![
        ("LLM_PROVIDER", "openai-compatible"),
        ("LLM_BASE_URL", &base),
    ];
    variables.extend(others);
    start(&variables).await
}

fn chunk(delta: &str) -> String {
    format!(
        "data: {{\"choices\":[{{\"finish_reason\":null,\"index\":0,\"delta\":{delta}}}],\"model\":\"m\"}}\n\n"
    )
}

fn named(name: &str, data: Value) -> (String, Value) {
    (name.to_owned(), data)
}

#[tokio::test]
async fn a_whole_answer_is_asked_for_and_read() {
    let answer = format!(
        r#"{{"choices":[{{"finish_reason":"length","message":{{"content":"A","reasoning_content":"Hm"}}}}],"model":"m","usage":{USAGE}}}"#
    );
    let up = upstream(Does::Answer(200, answer)).await;
    let url = backend(&up, &[("LLM_API_KEY", "secret")]).await;
    let big = "1".repeat(30);

    let got = whole(&url, &asking(&format!(r#"{{"seed": 5.0, "big": {big}}}"#))).await;

    let usage = json!({"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3});
    let want = json!({"content": "A", "reasoning": "Hm", "model": "m", "finish_reason": "length",
        "usage": usage});
    assert_eq!(got, (200, want));
    let requests = up.requests.lock().unwrap();
    let (head, body) = &requests[0];
    assert!(head.starts_with("POST /v1/chat/completions HTTP/1.1\r\n"));
    assert!(head.contains("authorization: Bearer secret"));
    assert!(head.contains("content-type: application/json"));
    let messages = r#""messages":[{"role":"user","content":"Hi"}]"#;
    let sent = format!(r#"{{"big":{big},"seed":5.0,"model":"local",{messages}}}"#);
    assert_eq!(body, &sent);
}

#[tokio::test]
async fn a_whole_answer_with_little_in_it() {
    let answer = r#"{"choices":[{"finish_reason":"","message":{"content":null}}],"usage":{"prompt_tokens":1}}"#;
    let up = upstream(Does::Answer(200, answer.to_owned())).await;
    let url = backend(&up, &[("LLM_MODEL", "mine")]).await;

    let want = json!({"content": "", "reasoning": null, "model": "mine", "finish_reason": null,
        "usage": null});
    assert_eq!(whole(&url, &asking("{}")).await, (200, want));
}

#[tokio::test]
async fn a_stream_is_read_as_servers_write_it_on_one_connection() {
    // A chunk with only the role; both names of the reasoning; a comment; no space after the
    // colon; a carriage return; a chunk with both texts; empty ones; another field.
    let body = [
        ": ping\r\n\r\n".to_owned(),
        chunk(r#"{"role":"assistant","content":null}"#),
        chunk(r#"{"reasoning_content":"Hm"}"#),
        "data:{\"choices\":[{\"delta\":{\"reasoning\":\"so\",\"content\":\"A\"}}]}\r\n\r\n"
            .to_owned(),
        chunk(r#"{"content":""}"#),
        chunk("null"),
        "event: other\n\n".to_owned(),
        "data: {\"choices\":[{\"finish_reason\":\"stop\",\"delta\":{}}],\"model\":\"m\"}\n\n"
            .to_owned(),
        format!("data: {{\"choices\":[],\"usage\":{USAGE}}}\n\n"),
        "data: [DONE]\n\n".to_owned(),
    ]
    .concat();
    let mut up = upstream(Does::Answer(200, body)).await;
    let url = backend(&up, &[]).await;

    let usage = json!({"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3});
    let want = [
        named("reasoning", json!({"text": "Hm"})),
        named("reasoning", json!({"text": "so"})),
        named("token", json!({"text": "A"})),
        named(
            "done",
            json!({"model": "m", "finish_reason": "stop", "usage": usage}),
        ),
    ];
    for _ in 0..3 {
        assert_eq!(events(&url, &asking("{}")).await, want);
    }

    // All three went on the first one's connection.
    assert_eq!(up.connections.try_recv(), Ok("open"));
    assert!(up.connections.try_recv().is_err());
    let sent = common::json(&up.requests.lock().unwrap()[0].1);
    assert_eq!(sent["stream"], true);
    assert_eq!(sent["stream_options"], json!({"include_usage": true}));
}

#[tokio::test]
async fn a_stream_may_end_without_done_or_a_last_line_end() {
    let body = "data: {\"choices\":[{\"delta\":{\"content\":\"A\"}}]}";
    let up = upstream(Does::Answer(200, body.to_owned())).await;
    let url = backend(&up, &[]).await;

    let done = json!({"model": "local", "finish_reason": null, "usage": null});
    let want = [named("token", json!({"text": "A"})), named("done", done)];
    assert_eq!(events(&url, &asking("{}")).await, want);
}

#[tokio::test]
async fn a_failed_answer_gets_the_contracts_status_and_its_reason() {
    for (status, body, want, reason) in [
        (429, "", 429, "rate-limiting"),
        (
            503,
            r#"{"error":{"message":" loading "}}"#,
            503,
            "status 503: loading",
        ),
        (529, r#"{"error":"busy"}"#, 503, "status 529: busy"),
        (400, r#"{"detail":"no"}"#, 502, "status 400: no"),
        (404, "not JSON", 502, "status 404."),
        (200, "not JSON", 502, "can't read"),
        (200, r#"{"choices":[]}"#, 502, "can't read"),
    ] {
        let up = upstream(Does::Answer(status, body.to_owned())).await;
        let url = backend(&up, &[]).await;

        let (got, answer) = whole(&url, &asking("{}")).await;

        assert_eq!(got, want, "{status} {body}");
        let detail = answer["detail"].as_str().unwrap();
        assert!(detail.contains(reason), "{detail}");
        if status != 200 {
            let error = named("error", json!({"status": want, "detail": detail}));
            assert_eq!(events(&url, &asking("{}")).await, [error]);
        }
    }
}

#[tokio::test]
async fn a_failure_inside_a_stream_is_mapped_by_its_code() {
    for (line, want) in [
        (r#"data: {"error":{"code":429,"message":"slow"}}"#, 429),
        (r#"data: {"error":{"code":503,"message":"down"}}"#, 503),
        (r#"data: {"error":{"code":400,"message":"no"}}"#, 502),
        (r#"data: {"error":{"code":"x","message":"no"}}"#, 502),
        ("data: not JSON", 502),
    ] {
        let body = chunk(r#"{"content":"A"}"#) + line + "\n\n";
        let up = upstream(Does::Answer(200, body)).await;
        let url = backend(&up, &[]).await;

        let got = events(&url, &asking("{}")).await;

        assert_eq!(got.len(), 2, "{line}");
        assert_eq!(got[1].0, "error");
        assert_eq!(got[1].1["status"], want, "{line}");
    }
}

#[tokio::test]
async fn silence_is_a_504_and_a_cut_connection_a_503() {
    let started = "data: {\"choices\":[{\"delta\":{\"content\":\"A\"}}]}\n\n";
    for (does, want) in [
        (Does::Stall(""), 504),
        (Does::Stall(started), 504),
        (Does::Cut(""), 503),
        (Does::Cut(started), 503),
    ] {
        let up = upstream(does).await;
        let url = backend(&up, &[("LLM_TIMEOUT_SECONDS", "0.2")]).await;

        assert_eq!(whole(&url, &asking("{}")).await.0, want);
        let streamed = events(&url, &asking("{}")).await;
        assert_eq!(streamed.last().unwrap().1["status"], want);
    }
}

#[tokio::test]
async fn an_upstream_that_isnt_there_is_a_503_and_not_ready() {
    let (listener, url) = listen().await;
    drop(listener);
    let base = format!("{url}/v1");
    let url = start(&[
        ("LLM_PROVIDER", "openai-compatible"),
        ("LLM_BASE_URL", &base),
    ])
    .await;

    assert_eq!(whole(&url, &asking("{}")).await.0, 503);
    let ready = reqwest::get(format!("{url}/api/health/ready"))
        .await
        .unwrap();
    assert_eq!(ready.status(), 503);
    let want = json!({"status": "unavailable", "checks": {"llm": "unavailable"}});
    assert_eq!(common::json(&ready.text().await.unwrap()), want);
}

#[tokio::test]
async fn it_is_ready_when_the_upstream_answers_one_token_or_refuses_it() {
    for (status, ready) in [(200, 200), (400, 200), (503, 503)] {
        let up = upstream(Does::Answer(status, "{}".to_owned())).await;
        let url = backend(&up, &[]).await;

        let answer = reqwest::get(format!("{url}/api/health/ready"))
            .await
            .unwrap();

        assert_eq!(answer.status(), ready);
        let sent = common::json(&up.requests.lock().unwrap()[0].1);
        let ping = json!([{"role": "user", "content": "ping"}]);
        assert_eq!(
            sent,
            json!({"model": "local", "messages": ping, "max_tokens": 1})
        );
    }
}

#[tokio::test]
async fn no_more_connections_are_opened_than_the_setting_allows() {
    let mut up = upstream(Does::Stall("")).await;
    let others = [("LLM_MAX_CONNECTIONS", "1"), ("LLM_TIMEOUT_SECONDS", "0.3")];
    let url = backend(&up, &others).await;

    let body = asking("{}");
    let both = tokio::join!(whole(&url, &body), whole(&url, &body));

    assert_eq!((both.0.0, both.1.0), (504, 504));
    // The second waited for the first one's connection, which closed first.
    assert_eq!(up.connections.recv().await, Some("open"));
    assert_eq!(up.connections.recv().await, Some("closed"));
}

#[tokio::test]
async fn a_client_that_leaves_closes_the_upstreams_connection() {
    let up = "data: {\"choices\":[{\"delta\":{\"content\":\"A\"}}]}\n\n";
    let mut up = upstream(Does::Stall(up)).await;
    let url = backend(&up, &[]).await;

    let mut response = post(&url, "/api/chat/stream", &asking("{}")).await;
    response.chunk().await.unwrap().unwrap();
    assert_eq!(up.connections.recv().await, Some("open"));
    drop(response);

    let closed = timeout(Duration::from_secs(1), up.connections.recv()).await;
    assert_eq!(closed, Ok(Some("closed")));
}
