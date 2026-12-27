//! The contract's four endpoints, on axum.

use std::sync::Arc;

use axum::body::Bytes;
use axum::extract::{FromRequest, Request, State};
use axum::http::StatusCode;
use axum::response::sse::{Event, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use futures_util::{Stream, StreamExt as _};
use serde::Serialize;

use crate::llm::{ChatRequest, Completion, Llm, ServiceError};

/// The contract's endpoints, under `/api`, answered by `llm`.
pub fn router(llm: Arc<Llm>) -> Router {
    Router::new()
        .route("/api/health", get(liveness))
        .route("/api/health/ready", get(readiness))
        .route("/api/chat", post(chat))
        .route("/api/chat/stream", post(chat_stream))
        .with_state(llm)
}

#[derive(Serialize)]
struct Liveness {
    status: &'static str,
}

#[derive(Serialize)]
struct Readiness {
    status: &'static str,
    checks: Checks,
}

#[derive(Serialize)]
struct Checks {
    llm: &'static str,
}

#[derive(Serialize)]
struct Detail {
    detail: String,
}

async fn liveness() -> Json<Liveness> {
    Json(Liveness { status: "ok" })
}

async fn readiness(State(llm): State<Arc<Llm>>) -> (StatusCode, Json<Readiness>) {
    let (code, status) = if llm.ready().await {
        (StatusCode::OK, "ok")
    } else {
        (StatusCode::SERVICE_UNAVAILABLE, "unavailable")
    };
    let checks = Checks { llm: status };
    (code, Json(Readiness { status, checks }))
}

/// Answers with the whole answer.
async fn chat(
    State(llm): State<Arc<Llm>>,
    request: ChatRequest,
) -> Result<Json<Completion>, ServiceError> {
    llm.complete(&request).await.map(Json)
}

/// Answers with server-sent events, one for each part as soon as it's made. A failure ends the
/// stream with an `error` event, since the status has gone out. When the client leaves, axum
/// drops the stream, which stops the model.
async fn chat_stream(
    State(llm): State<Arc<Llm>>,
    request: ChatRequest,
) -> Sse<impl Stream<Item = Result<Event, axum::Error>>> {
    Sse::new(llm.stream(request).map(|part| match part {
        Ok(part) => Event::default().event(part.event()).json_data(part),
        Err(error) => {
            tracing::warn!(%error, "a streamed answer ended with an error");
            Event::default().event("error").json_data(error)
        }
    }))
}

impl IntoResponse for ServiceError {
    fn into_response(self) -> Response {
        if self.status >= 500 {
            tracing::warn!(error = %self, "the upstream failed");
        }
        let status = StatusCode::from_u16(self.status).unwrap_or(StatusCode::BAD_GATEWAY);
        let detail = self.detail;
        (status, Json(Detail { detail })).into_response()
    }
}

/// The body, read as a chat request. Any fault answers 422, which axum's own `Json` keeps for
/// some: it answers 400 or 415 to others.
impl<S: Send + Sync> FromRequest<S> for ChatRequest {
    type Rejection = Response;

    async fn from_request(request: Request, state: &S) -> Result<Self, Response> {
        let body = Bytes::from_request(request, state)
            .await
            .map_err(IntoResponse::into_response)?;
        serde_json::from_slice(&body).map_err(|error| {
            let detail = error.to_string();
            (StatusCode::UNPROCESSABLE_ENTITY, Json(Detail { detail })).into_response()
        })
    }
}
