//! The in-process fake: the contract's tokens, at the contract's pace
//! (contract/README.md#the-fakes).

use std::collections::BTreeMap;
use std::path::Path;
use std::sync::Arc;

use futures_util::StreamExt as _;
use serde_json::value::RawValue;
use tokio::time::{Instant, sleep_until};

use crate::llm::{ChatRequest, Completion, Parts, ServiceError, StreamPart, Usage};
use crate::settings::FakeSettings;

/// Where every image and every gate finds the contract's tokens (spec/decisions/0011).
pub const TOKENS_FILE: &str = "/contract/fake-tokens.json";

/// The model the fake says it is.
const MODEL: &str = "fake";

/// Answers with the contract's tokens, wrapping around, each at its time. Cheap to clone.
#[derive(Clone, Debug)]
pub struct Fake {
    settings: FakeSettings,
    tokens: Arc<[String]>,
}

/// The tokens in the file at `path`, in order.
///
/// # Errors
/// When the file can't be read, or isn't a non-empty JSON list of non-empty strings.
pub fn load_tokens(path: &Path) -> Result<Vec<String>, String> {
    let named = |reason: String| format!("{}: {reason}", path.display());
    let text = std::fs::read_to_string(path).map_err(|error| named(error.to_string()))?;
    let tokens: Vec<String> =
        serde_json::from_str(&text).map_err(|error| named(error.to_string()))?;
    if tokens.is_empty() || tokens.iter().any(String::is_empty) {
        return Err(named("no tokens, or an empty one".to_owned()));
    }
    Ok(tokens)
}

/// What one request gets: how many tokens, how it ends, and where it fails, if it does.
struct Answer {
    reasoning_tokens: usize,
    /// The answer's own, the reasoning apart.
    tokens: usize,
    finish_reason: &'static str,
    usage: Usage,
    /// The failure `fake_error` asks for, and the token it takes the place of.
    failure: Option<(ServiceError, usize)>,
}

impl Fake {
    /// A fake that answers with `tokens`, at the pace `settings` give.
    #[must_use]
    pub fn new(settings: FakeSettings, tokens: Vec<String>) -> Self {
        Self {
            settings,
            tokens: tokens.into(),
        }
    }

    /// The whole answer, at the last token's time.
    ///
    /// # Errors
    /// The failure `fake_error` asks for.
    pub async fn complete(&self, request: &ChatRequest) -> Result<Completion, ServiceError> {
        let start = Instant::now();
        let answer = self.answer(request)?;
        if let Some((failure, at)) = answer.failure {
            self.wait_for(start, at).await;
            return Err(failure);
        }
        self.wait_for(start, answer.reasoning_tokens + answer.tokens - 1)
            .await;
        Ok(Completion {
            content: self.text(answer.tokens),
            reasoning: (answer.reasoning_tokens > 0).then(|| self.text(answer.reasoning_tokens)),
            model: MODEL.to_owned(),
            finish_reason: Some(answer.finish_reason.to_owned()),
            usage: Some(answer.usage),
        })
    }

    /// The reasoning, then the answer, a token at a time, then the end.
    pub fn stream(&self, request: &ChatRequest) -> Parts {
        let start = Instant::now();
        let answer = self.answer(request);
        let fake = self.clone();
        async_stream::try_stream! {
            let answer = answer?;
            let made = match &answer.failure {
                Some((_, at)) => *at,
                None => answer.reasoning_tokens + answer.tokens,
            };
            for index in 0..made {
                fake.wait_for(start, index).await;
                yield match index.checked_sub(answer.reasoning_tokens) {
                    None => StreamPart::Reasoning { text: fake.token(index).to_owned() },
                    Some(index) => StreamPart::Token { text: fake.token(index).to_owned() },
                };
            }
            if let Some((failure, at)) = answer.failure {
                fake.wait_for(start, at).await;
                Err(failure)?;
            }
            yield StreamPart::Done {
                model: MODEL.to_owned(),
                finish_reason: Some(answer.finish_reason.to_owned()),
                usage: Some(answer.usage),
            };
        }
        .boxed()
    }

    /// Waits until the token at `index` is due, counting the reasoning and the answer together;
    /// not at all once its time has passed, so delays don't add up.
    async fn wait_for(&self, start: Instant, index: usize) {
        let gaps = u32::try_from(index).unwrap_or(u32::MAX);
        let due = start + self.settings.first_token + self.settings.token_gap * gaps;
        if due > Instant::now() {
            sleep_until(due).await;
        }
    }

    fn token(&self, index: usize) -> &str {
        &self.tokens[index % self.tokens.len()]
    }

    fn text(&self, tokens: usize) -> String {
        (0..tokens).map(|index| self.token(index)).collect()
    }

    fn answer(&self, request: &ChatRequest) -> Result<Answer, ServiceError> {
        let length = self.settings.answer_tokens;
        let (answer_tokens, finish_reason) = match request.parameters.get("max_tokens").map(whole) {
            Some(Some(limit)) if 1 <= limit && limit < length => (limit, "length"),
            _ => (length, "stop"),
        };
        let reasoning_tokens = self.settings.reasoning_tokens;
        let made = reasoning_tokens + answer_tokens;
        let prompt = request
            .messages
            .iter()
            .map(|message| words(&message.content));
        let (prompt, completion) = (prompt.sum::<usize>() as u64, made as u64);
        Ok(Answer {
            reasoning_tokens,
            tokens: answer_tokens,
            finish_reason,
            usage: Usage {
                prompt_tokens: prompt,
                completion_tokens: completion,
                total_tokens: prompt + completion,
            },
            failure: request
                .parameters
                .get("fake_error")
                .filter(|value| *value != "null")
                .map(|value| failure(value, made))
                .transpose()?,
        })
    }
}

/// How many words `text` has, split by spaces, tabs, line feeds and carriage returns alone.
fn words(text: &str) -> usize {
    text.split([' ', '\t', '\n', '\r'])
        .filter(|word| !word.is_empty())
        .count()
}

/// A JSON whole number, 0 or more: 5, but not 5.0, "5" or true. One too large is the largest.
fn whole(json: &str) -> Option<usize> {
    let digits = json.bytes().all(|byte| byte.is_ascii_digit());
    digits.then(|| json.parse().unwrap_or(usize::MAX))
}

/// The failure `fake_error` asks for, and the token it takes the place of. A malformed one fails
/// at once, with 502, as an upstream refuses a parameter it doesn't accept.
fn failure(json: &str, tokens: usize) -> Result<(ServiceError, usize), ServiceError> {
    let refused = |reason| {
        let detail = format!("The fake refused fake_error: {reason}");
        ServiceError::new(502, detail)
    };
    // Each field as its JSON text, so a null one isn't taken for one that wasn't sent.
    let fields: BTreeMap<String, &RawValue> =
        serde_json::from_str(json).map_err(|_| refused("it must be an object"))?;
    let status = fields
        .get("status")
        .and_then(|status| whole(status.get()))
        .and_then(|status| u16::try_from(status).ok())
        .filter(|status| matches!(status, 429 | 502 | 503 | 504))
        .ok_or_else(|| refused("status must be 429, 502, 503 or 504"))?;
    let after = match fields.get("after_tokens") {
        None => 0,
        Some(after) => {
            whole(after.get()).ok_or_else(|| refused("after_tokens must be 0 or more"))?
        }
    };
    let detail = format!("The fake failed with {status}, as fake_error asked");
    Ok((ServiceError::new(status, detail), after.min(tokens)))
}
