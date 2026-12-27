//! What the backend needs from a chat model: a request, its answer, whole or in parts, and its
//! failures (contract/README.md#the-request).

use std::collections::BTreeMap;
use std::fmt;

use futures_util::stream::BoxStream;
use serde::{Deserialize, Deserializer, Serialize, de};
use serde_json::value::RawValue;

use crate::fake::Fake;
use crate::upstream::Upstream;

/// Who wrote a message.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Role {
    /// The instructions.
    System,
    /// The person asking.
    User,
    /// The model.
    Assistant,
}

/// One message of the conversation sent to the model.
#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Message {
    /// Who wrote it.
    pub role: Role,
    /// Its text, never empty.
    #[serde(deserialize_with = "not_empty")]
    pub content: String,
}

fn not_empty<'de, D: Deserializer<'de>>(deserializer: D) -> Result<String, D::Error> {
    let text = String::deserialize(deserializer)?;
    if text.is_empty() {
        return Err(de::Error::custom("content must not be empty"));
    }
    Ok(text)
}

/// The parameters the backend sets itself, which a request can't send.
const RESERVED: [&str; 4] = ["messages", "model", "stream", "stream_options"];

type Raw = BTreeMap<String, Box<RawValue>>;

/// Generation parameters, such as `max_tokens` or `seed`, each kept as the JSON text it came as,
/// so it's sent on unchanged.
#[derive(Clone, Debug, Default, Deserialize, Serialize)]
#[serde(try_from = "Raw")]
pub struct Parameters(Raw);

impl Parameters {
    /// The JSON text of the parameter `name`.
    #[must_use]
    pub fn get(&self, name: &str) -> Option<&str> {
        self.0.get(name).map(|value| value.get())
    }
}

impl TryFrom<Raw> for Parameters {
    type Error = String;

    fn try_from(values: Raw) -> Result<Self, String> {
        let sent: Vec<_> = RESERVED
            .into_iter()
            .filter(|name| values.contains_key(*name))
            .collect();
        if sent.is_empty() {
            Ok(Self(values))
        } else {
            Err(format!(
                "the backend sets these parameters itself: {}",
                sent.join(", ")
            ))
        }
    }
}

/// The conversation so far, and any generation parameters. Other fields are ignored.
#[derive(Clone, Debug, Deserialize)]
pub struct ChatRequest {
    /// One message or more.
    #[serde(deserialize_with = "one_or_more")]
    pub messages: Vec<Message>,
    /// None by default.
    #[serde(default)]
    pub parameters: Parameters,
}

fn one_or_more<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Vec<Message>, D::Error> {
    let messages = Vec::deserialize(deserializer)?;
    if messages.is_empty() {
        return Err(de::Error::custom("messages: one or more are needed"));
    }
    Ok(messages)
}

/// The tokens one answer used, as the upstream counts them.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
pub struct Usage {
    /// Those of the request.
    pub prompt_tokens: u64,
    /// Those of the answer, its reasoning included.
    pub completion_tokens: u64,
    /// Their sum.
    pub total_tokens: u64,
}

/// A whole answer, with the model's reasoning when it shows it.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct Completion {
    /// The answer's text.
    pub content: String,
    /// The model's reasoning.
    pub reasoning: Option<String>,
    /// The model that answered.
    pub model: String,
    /// Why the answer ended.
    pub finish_reason: Option<String>,
    /// What it used.
    pub usage: Option<Usage>,
}

/// One part of a streamed answer, serialized as its event's data.
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(untagged)]
pub enum StreamPart {
    /// The next piece of the model's reasoning, which comes before the answer.
    Reasoning {
        /// The piece.
        text: String,
    },
    /// The next piece of the answer.
    Token {
        /// The piece.
        text: String,
    },
    /// The last part of a stream that ended normally.
    Done {
        /// The model that answered.
        model: String,
        /// Why the answer ended.
        finish_reason: Option<String>,
        /// What it used.
        usage: Option<Usage>,
    },
}

impl StreamPart {
    /// The name the contract's stream sends the part as.
    #[must_use]
    pub fn event(&self) -> &'static str {
        match self {
            Self::Reasoning { .. } => "reasoning",
            Self::Token { .. } => "token",
            Self::Done { .. } => "done",
        }
    }
}

/// An upstream's failure, serialized as an `error` event's data: the status the API answers it
/// with, and its reason (contract/README.md#errors).
#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
pub struct ServiceError {
    /// 429 (rate-limited), 502 (refused), 503 (unavailable) or 504 (timed out).
    pub status: u16,
    /// Why.
    pub detail: String,
}

impl ServiceError {
    /// The failure with this status, for this reason.
    pub fn new(status: u16, detail: impl Into<String>) -> Self {
        Self {
            status,
            detail: detail.into(),
        }
    }
}

impl fmt::Display for ServiceError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.detail)
    }
}

impl std::error::Error for ServiceError {}

/// A streamed answer: its parts, then a [`StreamPart::Done`], or the failure that ends it.
/// Dropping it stops the model.
pub type Parts = BoxStream<'static, Result<StreamPart, ServiceError>>;

/// The model the backend calls.
#[derive(Debug)]
pub enum Llm {
    /// The fake inside this process.
    Fake(Fake),
    /// An OpenAI-compatible API.
    Upstream(Upstream),
}

impl Llm {
    /// The whole answer to `request`.
    ///
    /// # Errors
    /// The upstream's failure.
    pub async fn complete(&self, request: &ChatRequest) -> Result<Completion, ServiceError> {
        match self {
            Self::Fake(fake) => fake.complete(request).await,
            Self::Upstream(upstream) => upstream.complete(request).await,
        }
    }

    /// The answer to `request`, part by part.
    pub fn stream(&self, request: ChatRequest) -> Parts {
        match self {
            Self::Fake(fake) => fake.stream(&request),
            Self::Upstream(upstream) => upstream.stream(request),
        }
    }

    /// Whether the model can take requests right now. The fake always can.
    pub async fn ready(&self) -> bool {
        match self {
            Self::Fake(_) => true,
            Self::Upstream(upstream) => upstream.ready().await,
        }
    }
}
