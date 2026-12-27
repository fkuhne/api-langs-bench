//! The backend's settings, read from the environment at start-up (contract/README.md#settings).

use std::fmt;
use std::str::FromStr;
use std::time::Duration;

use reqwest::Url;

/// Where the answers come from.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Provider {
    /// The fake inside this process.
    Fake,
    /// The upstream the settings name.
    OpenAiCompatible,
}

/// Every setting the contract names.
#[derive(Clone, Debug)]
pub struct Settings {
    /// Where the answers come from.
    pub provider: Provider,
    /// Where the upstream's API is.
    pub base_url: String,
    /// The model asked for.
    pub model: String,
    /// The upstream's key.
    pub api_key: String,
    /// How long to wait while nothing arrives from the upstream.
    pub timeout: Duration,
    /// How many connections to the upstream to open at most, and to keep idle.
    pub max_connections: usize,
    /// The fake's settings.
    pub fake: FakeSettings,
}

/// The in-process fake's settings (contract/README.md#the-fakes).
#[derive(Clone, Copy, Debug)]
pub struct FakeSettings {
    /// The answer's length when `max_tokens` doesn't cut it.
    pub answer_tokens: usize,
    /// Reasoning tokens before the answer.
    pub reasoning_tokens: usize,
    /// From the start to the first token.
    pub first_token: Duration,
    /// Between one token and the next.
    pub token_gap: Duration,
}

/// A setting with a value the contract doesn't allow.
#[derive(Debug, Eq, PartialEq)]
pub struct InvalidSetting {
    name: &'static str,
    must: &'static str,
    value: String,
}

impl fmt::Display for InvalidSetting {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{} must be {}, not {:?}",
            self.name, self.must, self.value
        )
    }
}

impl std::error::Error for InvalidSetting {}

impl Settings {
    /// Each setting as `lookup` gives it, or its default when it's unset.
    ///
    /// # Errors
    /// The first setting with an invalid value.
    pub fn load(lookup: impl Fn(&str) -> Option<String>) -> Result<Self, InvalidSetting> {
        let read = Reader(lookup);
        let count = |name, default, must| read.get(name, default, must, |_: &usize| true);
        let millis = |name| {
            read.get(name, 0, "a whole number, 0 or more", |_: &u64| true)
                .map(Duration::from_millis)
        };
        let one = "a whole number, 1 or more";
        let provider = read.get(
            "LLM_PROVIDER",
            "fake".to_owned(),
            "fake or openai-compatible",
            |name: &String| name == "fake" || name == "openai-compatible",
        )?;
        let seconds = read.get(
            "LLM_TIMEOUT_SECONDS",
            300.0,
            "a number above 0",
            |seconds: &f64| *seconds > 0.0 && Duration::try_from_secs_f64(*seconds).is_ok(),
        )?;
        let text = |name, default: &str| {
            read.get(name, default.to_owned(), "not empty", |text: &String| {
                !text.is_empty()
            })
        };
        Ok(Self {
            provider: if provider == "fake" {
                Provider::Fake
            } else {
                Provider::OpenAiCompatible
            },
            base_url: read.get(
                "LLM_BASE_URL",
                "http://fake-server:8080/v1".to_owned(),
                "an http or https URL",
                |url: &String| {
                    Url::parse(url)
                        .is_ok_and(|url| matches!(url.scheme(), "http" | "https") && url.has_host())
                },
            )?,
            model: text("LLM_MODEL", "local")?,
            api_key: text("LLM_API_KEY", "local")?,
            timeout: Duration::from_secs_f64(seconds),
            max_connections: read.get("LLM_MAX_CONNECTIONS", 10_000, one, |n: &usize| *n > 0)?,
            fake: FakeSettings {
                answer_tokens: read.get("FAKE_ANSWER_TOKENS", 256, one, |n: &usize| *n > 0)?,
                reasoning_tokens: count("FAKE_REASONING_TOKENS", 0, "a whole number, 0 or more")?,
                first_token: millis("FAKE_FIRST_TOKEN_MS")?,
                token_gap: millis("FAKE_TOKEN_GAP_MS")?,
            },
        })
    }
}

/// Reads one setting at a time from where `Settings::load` was told to look.
struct Reader<L>(L);

impl<L: Fn(&str) -> Option<String>> Reader<L> {
    fn get<T: FromStr>(
        &self,
        name: &'static str,
        default: T,
        must: &'static str,
        allowed: impl Fn(&T) -> bool,
    ) -> Result<T, InvalidSetting> {
        let Some(value) = (self.0)(name) else {
            return Ok(default);
        };
        value
            .parse()
            .ok()
            .filter(allowed)
            .ok_or(InvalidSetting { name, must, value })
    }
}
