//! O Tzolkin Gestão local em Rust. Cada rota daqui responde igual à do app em Python; o
//! `scripts/comparar-rust.py` confere. Só leitura por enquanto.

pub mod search;
pub mod vault;

use std::path::PathBuf;
use std::sync::Arc;

use axum::{
    extract::{Query, Request, State},
    http::{header::HOST, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::get,
    Json, Router,
};
use serde::Deserialize;

struct App {
    vault: PathBuf,
    search: search::Search,
}

#[derive(Deserialize)]
struct Words {
    #[serde(default)]
    q: String,
}

/// Só atende quem chama pelo endereço da própria máquina: um site aberto no navegador, com
/// o domínio apontado para 127.0.0.1, não lê as notas.
async fn only_local(request: Request, next: Next) -> Response {
    let host = request.headers().get(HOST).and_then(|h| h.to_str().ok());
    let name = host.map(|h| h.rsplit_once(':').map_or(h, |(name, _)| name));
    match name {
        Some("127.0.0.1" | "localhost") => next.run(request).await,
        _ => StatusCode::FORBIDDEN.into_response(),
    }
}

async fn vault_text(State(app): State<Arc<App>>, Query(words): Query<Words>) -> Response {
    let work = tokio::task::spawn_blocking(move || app.search.find(&app.vault, &words.q, 40));
    match work.await {
        Ok(hits) => Json(hits).into_response(),
        Err(_) => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}

pub fn router(vault: PathBuf) -> Router {
    let app = Arc::new(App {
        vault,
        search: search::Search::default(),
    });
    Router::new()
        .route("/health", get(|| async { "ok" }))
        .route("/api/vault/text", get(vault_text))
        .layer(middleware::from_fn(only_local))
        .with_state(app)
}
