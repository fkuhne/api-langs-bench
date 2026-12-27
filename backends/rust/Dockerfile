# The Rust backend's image, in stages (spec/decisions/0036):
#   base     the Rust toolchain
#   build    the server's binary, in Cargo's release profile
#   runtime  that binary alone, run as a non-root user: what `docker compose up` starts
#   dev      rustfmt, clippy and cargo-llvm-cov too, for `docker compose run --rm rust-checks`

FROM rust:1.100.1-slim-trixie AS base
WORKDIR /src

FROM base AS build
COPY Cargo.toml Cargo.lock ./
COPY src src
# Cargo's registry and its compiled dependencies, kept between builds, as Docker's guide to Rust
# images does (docs.docker.com/guides/rust/build-images/).
RUN --mount=type=cache,target=/usr/local/cargo/registry --mount=type=cache,target=/src/target \
    cargo build --locked --release && cp target/release/server /server

# Distroless's image with a C library and no shell, of the same Debian release as the build's.
# Pinned by digest, since its tags move.
FROM gcr.io/distroless/cc-debian13:nonroot@sha256:147226966a55b5d45e282d5c504872f2b0abcc2ef2a3a7eba44f8e175f872bdd AS runtime
# The fake's tokens, from Compose's named build context (spec/decisions/0011).
COPY --from=contract fake-tokens.json /contract/fake-tokens.json
COPY --from=build /server /app/server
USER nonroot:nonroot
EXPOSE 8000
# One process, with tokio's defaults: a worker thread for each CPU of the container's limit
# (spec/decisions/0027).
ENTRYPOINT ["/app/server"]

FROM base AS dev
RUN rustup component add rustfmt clippy llvm-tools-preview \
    && cargo install --locked cargo-llvm-cov@0.9.4 \
    && rm -rf /usr/local/cargo/registry
COPY Cargo.toml Cargo.lock ./
COPY src src
# Into the image, so the checks find the crates without the network.
RUN cargo fetch --locked
# The contract, from Compose's named build context (spec/decisions/0011). The checks also mount
# it read-only at the same place, so they see the current file.
COPY --from=contract . /contract/
COPY . .
