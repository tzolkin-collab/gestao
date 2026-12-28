//! `gestao-local <pasta do cofre> [porta]`

use std::path::PathBuf;

#[tokio::main]
async fn main() -> std::io::Result<()> {
    let mut args = std::env::args().skip(1);
    let Some(vault) = args.next().map(PathBuf::from).filter(|p| p.is_dir()) else {
        eprintln!("uso: gestao-local <pasta do cofre> [porta]");
        std::process::exit(2);
    };
    let port = args.next().and_then(|p| p.parse().ok()).unwrap_or(8410);
    let listener = tokio::net::TcpListener::bind(("127.0.0.1", port)).await?;
    println!("http://{}", listener.local_addr()?);
    axum::serve(listener, gestao_local::router(vault)).await
}
