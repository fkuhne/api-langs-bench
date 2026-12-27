//! The upstream client: an OpenAI-compatible chat API, such as llama.cpp's server or the fake
//! server, called with reqwest (contract/README.md#the-upstream, spec/decisions/0036).

use std::sync::Arc;
use std::time::Duration;

use futures_util::StreamExt as _;
use reqwest::header::{AUTHORIZATION, CONTENT_TYPE};
use reqwest::{Client, Response, StatusCode};
use serde::{Deserialize, Serialize};
use serde_json::value::RawValue;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};
use tokio::time::timeout;

use crate::llm::{
    ChatRequest, Completion, Message, Parameters, Parts, Role, ServiceError, StreamPart, Usage,
};
use crate::settings::Settings;

/// How long a readiness check waits at most, or the setting's timeout if that's shorter.
const READINESS_TIMEOUT: Duration = Duration::from_secs(5);

/// How a stream says it has ended.
const DONE: &[u8] = b"[DONE]";

/// The longest line of a stream the client reads: one chunk.
const MAX_LINE: usize = 16 << 20;

/// How the upstream is named in an error's detail.
const SERVICE: &str = "The LLM endpoint";

/// How much of the upstream's own reason an error's detail carries.
const REASON_CHARACTERS: usize = 200;

/// Calls `POST {LLM_BASE_URL}/chat/completions`, whole or streamed. It sends the caller's
/// parameters as given, and adds none of its own. Cheap to clone.
#[derive(Clone, Debug)]
pub struct Upstream {
    http: Client,
    url: Arc<str>,
    authorization: Arc<str>,
    model: Arc<str>,
    timeout: Duration,
    /// One permit for each connection that may be open: reqwest bounds only those kept idle.
    connections: Arc<Semaphore>,
}

/// The body sent to the upstream. The parameters can't hold the other fields: they're reserved.
#[derive(Serialize)]
struct Call<'a> {
    #[serde(flatten)]
    parameters: &'a Parameters,
    model: &'a str,
    messages: &'a [Message],
    #[serde(skip_serializing_if = "Option::is_none")]
    max_tokens: Option<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    stream: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    stream_options: Option<StreamOptions>,
}

#[derive(Serialize)]
struct StreamOptions {
    include_usage: bool,
}

/// A response, with the connection it holds.
struct Answered {
    response: Response,
    connection: OwnedSemaphorePermit,
}

impl Upstream {
    /// The client `settings` describe.
    ///
    /// # Errors
    /// When the TLS library can't start.
    pub fn new(settings: &Settings) -> reqwest::Result<Self> {
        let http = Client::builder()
            // Each wait is bounded, not the whole answer, which would cut a long stream.
            .connect_timeout(settings.timeout)
            .read_timeout(settings.timeout)
            // As many kept idle as may be open, so a steady load uses them again.
            .pool_max_idle_per_host(settings.max_connections)
            .retry(reqwest::retry::never())
            .build()?;
        let base = settings.base_url.trim_end_matches('/');
        Ok(Self {
            http,
            url: format!("{base}/chat/completions").into(),
            authorization: format!("Bearer {}", settings.api_key).into(),
            model: settings.model.as_str().into(),
            timeout: settings.timeout,
            connections: Arc::new(Semaphore::new(
                settings.max_connections.min(Semaphore::MAX_PERMITS),
            )),
        })
    }

    /// The whole answer to `request`.
    ///
    /// # Errors
    /// The upstream's failure, as the contract maps it.
    pub async fn complete(&self, request: &ChatRequest) -> Result<Completion, ServiceError> {
        let Answered {
            response,
            connection: _connection,
        } = self.send(request, false).await?;
        let status = response.status();
        let body = response.bytes().await.map_err(|error| failed(&error))?;
        if !status.is_success() {
            return Err(status_error(status.as_u16(), &body));
        }
        let answer: Answer = serde_json::from_slice(&body).map_err(|_| unreadable())?;
        let (finish_reason, message) = answer
            .choices
            .and_then(|choices| choices.into_iter().next())
            .and_then(|choice| Some((choice.finish_reason, choice.message?)))
            .ok_or_else(unreadable)?;
        let (reasoning, content) = message.texts();
        Ok(Completion {
            content: content.unwrap_or_default(),
            reasoning,
            model: not_empty(answer.model).unwrap_or_else(|| self.model.as_ref().to_owned()),
            finish_reason: not_empty(finish_reason),
            usage: answer.usage.and_then(Counts::all),
        })
    }

    /// One part for each piece of text the upstream sends, then the end. Dropping the stream
    /// closes the upstream's connection, which stops the model.
    pub fn stream(&self, request: ChatRequest) -> Parts {
        let client = self.clone();
        async_stream::try_stream! {
            let Answered { response, connection: _connection } = client.send(&request, true).await?;
            let status = response.status();
            if !status.is_success() {
                let body = response.bytes().await.map_err(|error| failed(&error))?;
                Err(status_error(status.as_u16(), &body))?;
                return;
            }
            let mut lines = Lines::new(response);
            let (mut model, mut finish_reason, mut usage) = (None, None, None);
            while let Some(line) = lines.next().await? {
                let Some(data) = event_data(&line) else { continue };
                if data == DONE {
                    // HTTP/1.1 uses a connection again only once its answer is read to the end,
                    // which comes just after [DONE].
                    while let Ok(Some(_)) = lines.next().await {}
                    break;
                }
                let chunk: Chunk = serde_json::from_slice(data).map_err(|_| unreadable())?;
                if let Some(error) = chunk.error {
                    Err(stream_error(&error))?;
                }
                model = not_empty(chunk.model).or(model);
                usage = chunk.usage.and_then(Counts::all).or(usage);
                let Some(choice) = chunk.choices.and_then(|choices| choices.into_iter().next()) else {
                    continue;
                };
                finish_reason = not_empty(choice.finish_reason).or(finish_reason);
                let (reasoning, content) = choice.delta.map_or_default(Texts::texts);
                if let Some(text) = reasoning {
                    yield StreamPart::Reasoning { text };
                }
                if let Some(text) = content {
                    yield StreamPart::Token { text };
                }
            }
            yield StreamPart::Done {
                model: model.unwrap_or_else(|| client.model.as_ref().to_owned()),
                finish_reason,
                usage,
            };
        }
        .boxed()
    }

    /// Tries a completion of one token, as ai-bootstrap does: a server can list its model before
    /// it can serve it. A 400 counts as ready: the upstream answered, and refused only the
    /// check's own `max_tokens`.
    pub async fn ready(&self) -> bool {
        let ping = [Message {
            role: Role::User,
            content: "ping".to_owned(),
        }];
        let call = Call {
            parameters: &Parameters::default(),
            model: &self.model,
            messages: &ping,
            max_tokens: Some(1),
            stream: None,
            stream_options: None,
        };
        let answer = async {
            let Answered {
                response,
                connection: _connection,
            } = self.post(&call).await?;
            let status = response.status();
            // Read to the end, so the connection can be used again.
            response.bytes().await.map_err(|error| failed(&error))?;
            Ok::<_, ServiceError>(status)
        };
        matches!(
            timeout(READINESS_TIMEOUT.min(self.timeout), answer).await,
            Ok(Ok(status)) if status.is_success() || status == StatusCode::BAD_REQUEST
        )
    }

    async fn send(&self, request: &ChatRequest, stream: bool) -> Result<Answered, ServiceError> {
        self.post(&Call {
            parameters: &request.parameters,
            model: &self.model,
            messages: &request.messages,
            max_tokens: None,
            stream: stream.then_some(true),
            // The usage comes in a last chunk without choices.
            stream_options: stream.then_some(StreamOptions {
                include_usage: true,
            }),
        })
        .await
    }

    async fn post(&self, call: &Call<'_>) -> Result<Answered, ServiceError> {
        // What a request can carry, parsed from JSON, always encodes.
        let body = serde_json::to_vec(call).map_err(|_| unreadable())?;
        let connection = timeout(self.timeout, Arc::clone(&self.connections).acquire_owned())
            .await
            .map_err(|_| timed_out())?
            .map_err(|_| unreachable())?;
        let response = self
            .http
            .post(self.url.as_ref())
            .header(CONTENT_TYPE, "application/json")
            .header(AUTHORIZATION, self.authorization.as_ref())
            .body(body)
            .send()
            .await
            .map_err(|error| failed(&error))?;
        Ok(Answered {
            response,
            connection,
        })
    }
}

/// A streamed response's lines, without their ends.
struct Lines {
    response: Response,
    buffer: Vec<u8>,
    /// How much of the buffer has been given out, and how much searched for a line's end.
    given: usize,
    searched: usize,
}

impl Lines {
    fn new(response: Response) -> Self {
        Self {
            response,
            buffer: Vec::new(),
            given: 0,
            searched: 0,
        }
    }

    async fn next(&mut self) -> Result<Option<Vec<u8>>, ServiceError> {
        loop {
            let end = self.buffer[self.searched..]
                .iter()
                .position(|byte| *byte == b'\n');
            if let Some(end) = end {
                let end = self.searched + end;
                let line = self.buffer[self.given..end].to_vec();
                self.given = end + 1;
                self.searched = self.given;
                return Ok(Some(line));
            }
            self.buffer.drain(..self.given);
            self.given = 0;
            self.searched = self.buffer.len();
            if self.buffer.len() > MAX_LINE {
                return Err(unreadable());
            }
            match self
                .response
                .chunk()
                .await
                .map_err(|error| failed(&error))?
            {
                Some(piece) => self.buffer.extend_from_slice(&piece),
                None if self.buffer.is_empty() => return Ok(None),
                // A last line without its end.
                None => {
                    self.searched = 0;
                    return Ok(Some(std::mem::take(&mut self.buffer)));
                }
            }
        }
    }
}

/// A server-sent event's data, from its line. There's none in a blank line, a comment or another
/// field.
fn event_data(line: &[u8]) -> Option<&[u8]> {
    let data = line.strip_prefix(b"data:")?;
    Some(data.trim_ascii())
}

/// What a message or a delta carries. Servers put the model's reasoning under two names:
/// llama.cpp and `DeepSeek` use the first, Ollama and `OpenRouter` the second.
#[derive(Deserialize)]
struct Texts {
    content: Option<String>,
    reasoning_content: Option<String>,
    reasoning: Option<String>,
}

impl Texts {
    /// The reasoning, then the content, each when it isn't empty.
    fn texts(self) -> (Option<String>, Option<String>) {
        (
            not_empty(self.reasoning_content).or(not_empty(self.reasoning)),
            not_empty(self.content),
        )
    }
}

/// A whole answer.
#[derive(Deserialize)]
struct Answer {
    model: Option<String>,
    usage: Option<Counts>,
    choices: Option<Vec<Choice>>,
}

#[derive(Deserialize)]
struct Choice {
    finish_reason: Option<String>,
    message: Option<Texts>,
}

/// One piece of a stream.
#[derive(Deserialize)]
struct Chunk {
    /// Set when the upstream fails inside its stream.
    error: Option<Box<RawValue>>,
    model: Option<String>,
    usage: Option<Counts>,
    choices: Option<Vec<ChunkChoice>>,
}

#[derive(Deserialize)]
struct ChunkChoice {
    finish_reason: Option<String>,
    delta: Option<Texts>,
}

/// The tokens an answer used. llama.cpp adds details the contract doesn't carry.
#[derive(Deserialize)]
#[expect(clippy::struct_field_names, reason = "the API's names")]
struct Counts {
    prompt_tokens: Option<u64>,
    completion_tokens: Option<u64>,
    total_tokens: Option<u64>,
}

impl Counts {
    /// The three counts, when the upstream gives all three.
    fn all(self) -> Option<Usage> {
        Some(Usage {
            prompt_tokens: self.prompt_tokens?,
            completion_tokens: self.completion_tokens?,
            total_tokens: self.total_tokens?,
        })
    }
}

fn not_empty(text: Option<String>) -> Option<String> {
    text.filter(|text| !text.is_empty())
}

/// The error a request that got no whole answer is: a timeout, or an upstream that can't be
/// reached.
fn failed(error: &reqwest::Error) -> ServiceError {
    if error.is_timeout() {
        timed_out()
    } else {
        unreachable()
    }
}

fn timed_out() -> ServiceError {
    ServiceError::new(504, format!("{SERVICE} didn't answer in time."))
}

fn unreachable() -> ServiceError {
    ServiceError::new(503, format!("{SERVICE} can't be reached."))
}

/// The upstream answered something that isn't the API's answer.
fn unreadable() -> ServiceError {
    ServiceError::new(
        502,
        format!("{SERVICE} sent an answer the backend can't read."),
    )
}

/// The error a failed answer is: rate-limited for a 429; unavailable while the upstream is down;
/// any other status a refusal, with its reason.
fn status_error(status: u16, body: &[u8]) -> ServiceError {
    match status {
        429 => ServiceError::new(429, format!("{SERVICE} is rate-limiting requests.")),
        502..=504 | 529 => ServiceError::new(
            503,
            format!("{SERVICE} failed with status {status}{}", reason(body)),
        ),
        _ => ServiceError::new(
            502,
            format!(
                "{SERVICE} refused the request with status {status}{}",
                reason(body)
            ),
        ),
    }
}

/// The error an `error` object inside a stream is, by its code. Without a whole number as its
/// code, it's a refusal.
fn stream_error(error: &RawValue) -> ServiceError {
    #[derive(Deserialize)]
    struct Coded {
        code: u16,
    }
    let body = format!("{{\"error\":{}}}", error.get());
    match serde_json::from_str::<Coded>(error.get()) {
        Ok(Coded { code }) => status_error(code, body.as_bytes()),
        Err(_) => ServiceError::new(
            502,
            format!(
                "{SERVICE} failed inside its stream{}",
                reason(body.as_bytes())
            ),
        ),
    }
}

/// The upstream's own reason in an error's body: ": <reason>", or "." when it gives none. It
/// reads `OpenAI`'s `{"error": {"message": …}}`, a plain `{"error": …}` and `{"detail": …}`.
fn reason(body: &[u8]) -> String {
    let fields: serde_json::Value = serde_json::from_slice(body).unwrap_or_default();
    let found = fields.get("error").or_else(|| fields.get("detail"));
    let text = found
        .and_then(|found| found.get("message").or(Some(found)))
        .and_then(serde_json::Value::as_str)
        .map(str::trim)
        .filter(|text| !text.is_empty());
    match text {
        Some(text) => format!(
            ": {}",
            text.chars().take(REASON_CHARACTERS).collect::<String>()
        ),
        None => ".".to_owned(),
    }
}
