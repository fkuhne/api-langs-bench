//! The contract's endpoints, answered by the in-process fake, over a real socket.

mod common;

use common::{asking, events, json, listen, post, settings, start, whole};
use serde_json::json;
use std::path::Path;
use std::time::Duration;
use tokio::sync::oneshot;
use tokio::time::{Instant, timeout};

const QUESTION: &str = r#"{"messages": [{"role": "user", "content": "In one sentence, what is an LLM?"}],
    "parameters": {"max_tokens": 5}}"#;

#[tokio::test]
async fn it_is_alive_and_ready() {
    let url = start(&[]).await;

    for (path, want) in [
        ("/api/health", json!({"status": "ok"})),
        (
            "/api/health/ready",
            json!({"status": "ok", "checks": {"llm": "ok"}}),
        ),
    ] {
        let response = reqwest::get(format!("{url}{path}")).await.unwrap();
        assert_eq!(response.status(), 200);
        assert_eq!(json(&response.text().await.unwrap()), want);
    }
}

#[tokio::test]
async fn the_whole_answer_is_the_contracts() {
    let url = start(&[]).await;

    let answer = whole(&url, QUESTION).await;

    let want = json!({
        "content": "A backend in front of", "reasoning": null, "model": "fake",
        "finish_reason": "length",
        "usage": {"prompt_tokens": 7, "completion_tokens": 5, "total_tokens": 12},
    });
    assert_eq!(answer, (200, want));
}

#[tokio::test]
async fn the_stream_is_the_contracts() {
    let url = start(&[("FAKE_REASONING_TOKENS", "1")]).await;

    let response = post(&url, "/api/chat/stream", QUESTION).await;
    assert_eq!(response.headers()["content-type"], "text/event-stream");
    assert_eq!(response.headers()["cache-control"], "no-cache");

    let mut want = vec![("reasoning".to_owned(), json!({"text": "A"}))];
    for text in ["A", " backend", " in", " front", " of"] {
        want.push(("token".to_owned(), json!({"text": text})));
    }
    let usage = json!({"prompt_tokens": 7, "completion_tokens": 6, "total_tokens": 13});
    let done = json!({"model": "fake", "finish_reason": "length", "usage": usage});
    want.push(("done".to_owned(), done));
    assert_eq!(events(&url, QUESTION).await, want);
}

#[tokio::test]
async fn an_invalid_body_answers_422() {
    let url = start(&[]).await;
    let messages = [
        r#"{"messages": ["#,
        "",
        "[1]",
        "{}",
        r#"{"messages": []}"#,
        r#"{"messages": null}"#,
        r#"{"messages": [{"role": "tool", "content": "x"}]}"#,
        r#"{"messages": [{"content": "x"}]}"#,
        r#"{"messages": [{"role": "user", "content": ""}]}"#,
        r#"{"messages": [{"role": "user"}]}"#,
        r#"{"messages": [{"role": "user", "content": 1}]}"#,
    ];
    let parameters = ["[1]", "null", r#"{"stream": true}"#, r#"{"model": "x"}"#].map(asking);
    let bodies = messages.map(str::to_owned).into_iter().chain(parameters);

    for body in bodies {
        for path in ["/api/chat", "/api/chat/stream"] {
            let response = post(&url, path, &body).await;
            assert_eq!(response.status(), 422, "{path} {body}");
            assert!(json(&response.text().await.unwrap())["detail"].is_string());
        }
    }
}

#[tokio::test]
async fn only_a_smaller_positive_whole_number_cuts_the_answer() {
    let url = start(&[("FAKE_ANSWER_TOKENS", "9")]).await;
    let long = "1".repeat(30);

    for (max_tokens, tokens, reason) in [
        ("5", 5, "length"),
        ("9", 9, "stop"),
        ("0", 9, "stop"),
        ("-1", 9, "stop"),
        ("5.0", 9, "stop"),
        ("\"5\"", 9, "stop"),
        ("true", 9, "stop"),
        (long.as_str(), 9, "stop"),
    ] {
        let body = asking(&format!(r#"{{"max_tokens": {max_tokens}}}"#));
        let (_, answer) = whole(&url, &body).await;
        assert_eq!(answer["usage"]["completion_tokens"], tokens, "{max_tokens}");
        assert_eq!(answer["finish_reason"], reason, "{max_tokens}");
    }
}

#[tokio::test]
async fn an_upstreams_failure_takes_the_next_tokens_place() {
    let url = start(&[("FAKE_ANSWER_TOKENS", "3")]).await;

    for (after, made) in [("0", 0), ("2", 2), ("99999999999999999999", 3)] {
        let error = format!(r#"{{"fake_error": {{"status": 429, "after_tokens": {after}}}}}"#);

        assert_eq!(whole(&url, &asking(&error)).await.0, 429);
        let streamed = events(&url, &asking(&error)).await;
        assert_eq!(streamed.len(), made + 1);
        assert_eq!(streamed[made].0, "error");
        assert_eq!(streamed[made].1["status"], 429);
    }
}

#[tokio::test]
async fn a_malformed_fake_error_is_a_502() {
    let url = start(&[]).await;

    for error in [
        "\"soon\"",
        "[429]",
        "{}",
        r#"{"status": 500}"#,
        r#"{"status": 503.0}"#,
        r#"{"status": 503, "after_tokens": -1}"#,
        r#"{"status": 503, "after_tokens": null}"#,
    ] {
        let body = asking(&format!(r#"{{"fake_error": {error}}}"#));
        let (status, answer) = whole(&url, &body).await;
        assert_eq!(status, 502, "{error}");
        let want = json!({"status": 502, "detail": answer["detail"]});
        assert_eq!(events(&url, &body).await, [("error".to_owned(), want)]);
    }
}

#[tokio::test]
async fn each_token_comes_at_its_time() {
    let url = start(&[
        ("FAKE_FIRST_TOKEN_MS", "100"),
        ("FAKE_TOKEN_GAP_MS", "50"),
        ("FAKE_ANSWER_TOKENS", "4"),
    ])
    .await;

    let started = Instant::now();
    let mut response = post(&url, "/api/chat/stream", &asking("{}")).await;
    // The headers come before the first token.
    assert!(started.elapsed() < Duration::from_millis(100));
    for token in 0..4 {
        let chunk = response.chunk().await.unwrap().unwrap();
        assert!(chunk.starts_with(b"event: token\n"), "{chunk:?}");
        assert!(started.elapsed() >= Duration::from_millis(100 + 50 * token));
    }
    let started = Instant::now();
    whole(&url, &asking("{}")).await;
    assert!(started.elapsed() >= Duration::from_millis(250));
}

#[tokio::test]
async fn told_to_stop_it_finishes_open_requests() {
    let settings = settings(&[("FAKE_FIRST_TOKEN_MS", "200")]).unwrap();
    let llm = backend::app::llm(&settings, Path::new(backend::fake::TOKENS_FILE)).unwrap();
    let (listener, url) = listen().await;
    let (stop, stopped) = oneshot::channel::<()>();
    let server = tokio::spawn(backend::app::serve(listener, llm, async {
        let _ = stopped.await;
    }));
    let answer = tokio::spawn(async move { whole(&url, QUESTION).await.0 });
    tokio::time::sleep(Duration::from_millis(100)).await;

    stop.send(()).unwrap();

    assert_eq!(answer.await.unwrap(), 200);
    let ended = timeout(Duration::from_secs(5), server).await;
    ended.unwrap().unwrap().unwrap();
}

#[tokio::test]
async fn the_healthcheck_asks_for_readiness() {
    let url = start(&[]).await;
    let port = url.rsplit_once(':').unwrap().1.parse().unwrap();
    // Nothing listens on a port just given back.
    let (listener, _) = listen().await;
    let free = listener.local_addr().unwrap().port();
    drop(listener);

    assert!(backend::app::is_ready(port).await);
    assert!(!backend::app::is_ready(free).await);
}

#[tokio::test]
async fn a_body_past_axums_limit_is_refused() {
    let url = start(&[]).await;
    let body = asking(&format!(r#"{{"x": "{}"}}"#, "x".repeat(3 << 20)));

    assert_eq!(post(&url, "/api/chat", &body).await.status(), 413);
}

#[test]
fn an_invalid_setting_is_refused_by_name() {
    for (name, value) in [
        ("LLM_PROVIDER", "psychic"),
        ("LLM_BASE_URL", "fake-server:8080"),
        ("LLM_MODEL", ""),
        ("LLM_API_KEY", ""),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_TIMEOUT_SECONDS", "inf"),
        ("LLM_MAX_CONNECTIONS", "0"),
        ("FAKE_ANSWER_TOKENS", "0"),
        ("FAKE_REASONING_TOKENS", "-1"),
        ("FAKE_FIRST_TOKEN_MS", "1.5"),
        ("FAKE_TOKEN_GAP_MS", "soon"),
    ] {
        let error = settings(&[(name, value)]).unwrap_err().to_string();
        assert!(error.starts_with(name), "{error}");
    }
}

#[test]
fn a_malformed_tokens_file_is_refused() {
    let file = std::env::temp_dir().join(format!("tokens-{}.json", std::process::id()));
    for content in ["", "{}", "[]", r#"["A", ""]"#] {
        std::fs::write(&file, content).unwrap();
        assert!(backend::fake::load_tokens(&file).is_err(), "{content}");
    }
    std::fs::remove_file(&file).unwrap();
    assert!(backend::fake::load_tokens(&file).is_err());
}
