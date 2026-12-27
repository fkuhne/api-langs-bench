//! Starts the backend: it reads the settings, makes the model's client, and serves the contract's
//! API until it's told to stop.

use std::error::Error;
use std::net::{Ipv4Addr, SocketAddr};
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;

use axum::serve::ListenerExt as _;
use tokio::net::TcpListener;
use tokio::sync::oneshot;
use tokio::time::timeout;

use crate::fake::{Fake, load_tokens};
use crate::llm::Llm;
use crate::server::router;
use crate::settings::{Provider, Settings};
use crate::upstream::Upstream;

/// Where every backend listens in its container (spec/decisions/0011).
pub const PORT: u16 = 8000;

/// How long open requests get to finish once the backend is told to stop.
const SHUTDOWN_GRACE: Duration = Duration::from_secs(10);

/// Every interface of the container, on `port`. Compose publishes it on 127.0.0.1 only
/// (spec/decisions/0008).
#[must_use]
pub fn address(port: u16) -> SocketAddr {
    (Ipv4Addr::UNSPECIFIED, port).into()
}

/// The client `settings` name: the upstream's, or the in-process fake with the tokens at `tokens`.
///
/// # Errors
/// When the tokens can't be read, or the TLS library can't start.
pub fn llm(settings: &Settings, tokens: &Path) -> Result<Llm, Box<dyn Error>> {
    Ok(match settings.provider {
        Provider::Fake => Llm::Fake(Fake::new(settings.fake, load_tokens(tokens)?)),
        Provider::OpenAiCompatible => Llm::Upstream(Upstream::new(settings)?),
    })
}

/// Serves on `listener` until `stop` ends, then gives open requests [`SHUTDOWN_GRACE`] to finish.
///
/// # Errors
/// When the server fails.
pub async fn serve(
    listener: TcpListener,
    llm: Llm,
    stop: impl Future<Output = ()> + Send + 'static,
) -> std::io::Result<()> {
    // Each event goes out at once, instead of waiting for the last one's acknowledgement, as
    // axum's documentation shows. Go's, Node.js's and asyncio's servers do this by default.
    let listener = listener.tap_io(|connection| {
        if let Err(error) = connection.set_nodelay(true) {
            tracing::warn!(%error, "can't set TCP_NODELAY");
        }
    });
    let (stopping, stopped) = oneshot::channel();
    let server = axum::serve(listener, router(Arc::new(llm)))
        .with_graceful_shutdown(async move {
            stop.await;
            let _ = stopping.send(());
        })
        .into_future();
    let grace = async {
        let _ = stopped.await;
        tokio::time::sleep(SHUTDOWN_GRACE).await;
    };
    tokio::select! {
        ended = server => ended,
        () = grace => Ok(()),
    }
}

/// Whether the backend on `port` of this machine says it's ready within 4 seconds, for Compose's
/// healthcheck: the image has no shell.
pub async fn is_ready(port: u16) -> bool {
    let url = format!("http://127.0.0.1:{port}/api/health/ready");
    let answer = timeout(Duration::from_secs(4), reqwest::get(url)).await;
    matches!(answer, Ok(Ok(response)) if response.status().is_success())
}
