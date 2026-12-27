//! The Rust backend: the contract's chat API on axum, answered by the in-process fake or by an
//! upstream (contract/README.md, spec/decisions/0036).

pub mod app;
pub mod fake;
pub mod llm;
pub mod server;
pub mod settings;
pub mod upstream;
