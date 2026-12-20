FROM rust:1.96-bookworm AS build
WORKDIR /build
COPY Cargo.toml Cargo.lock ./
COPY src ./src
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/build/target \
    nice -n 15 cargo build -j 2 --locked --release --bin house-bot && cp target/release/house-bot /house-bot

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libssl3 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /house-bot /usr/local/bin/house-bot
USER 1000:1000
ENTRYPOINT ["house-bot"]
