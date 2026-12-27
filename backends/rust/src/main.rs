//! The Rust backend's command. With the argument `healthcheck`, it asks a running backend whether
//! it's ready; otherwise it serves until it's told to stop.

use std::error::Error;
use std::path::Path;
use std::process::ExitCode;

use backend::app::{PORT, address, is_ready, llm, serve};
use backend::fake::TOKENS_FILE;
use backend::settings::Settings;
use tokio::net::TcpListener;
use tokio::signal::unix::{SignalKind, signal};

// One worker thread for each CPU of the container's limit, as tokio counts them
// (spec/decisions/0027).
#[tokio::main]
async fn main() -> ExitCode {
    if std::env::args().nth(1).as_deref() == Some("healthcheck") {
        return if is_ready(PORT).await {
            ExitCode::SUCCESS
        } else {
            ExitCode::FAILURE
        };
    }
    tracing_subscriber::fmt()
        .with_writer(std::io::stderr)
        .init();
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            tracing::error!(%error, "stopped");
            ExitCode::FAILURE
        }
    }
}

async fn run() -> Result<(), Box<dyn Error>> {
    let settings = Settings::load(|name| std::env::var(name).ok())?;
    let llm = llm(&settings, Path::new(TOKENS_FILE))?;
    let (mut interrupt, mut terminate) = (
        signal(SignalKind::interrupt())?,
        signal(SignalKind::terminate())?,
    );
    let listener = TcpListener::bind(address(PORT)).await?;
    tracing::info!(address = %listener.local_addr()?, "listening");
    let stop = async move {
        tokio::select! {
            _ = interrupt.recv() => (),
            _ = terminate.recv() => (),
        }
    };
    serve(listener, llm, stop).await?;
    Ok(())
}
