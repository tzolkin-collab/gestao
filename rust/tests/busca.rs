//! Os mesmos casos de `tests/test_text_search.py`.

use std::path::{Path, PathBuf};

use axum::{body::Body, http::Request};
use gestao_local::search::{Hit, Search};
use tower::ServiceExt;

struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn vault(name: &str) -> Folder {
    let root = std::env::temp_dir().join(format!("gestao-local-{}-{name}", std::process::id()));
    let folder = Folder(root);
    let call = "---\nregistro: reunioes:1\n---\n# Call com a Carol\n\n\
        **Carol** · 04:29\nA Reunião de quinta ficou para sexta.\n\
        Fatura 2041 paga, fatura 2042 em aberto.\n";
    write(&folder.0, "Reuniões/Call Carol.md", call);
    write(&folder.0, "Diário/hoje.md", "Nada de reunião hoje.\n");
    write(&folder.0, ".lixeira/velha.md", "reunião apagada\n");
    write(&folder.0, "Projetos/A/log.md", "reunião no log\n");
    folder
}

fn write(root: &Path, path: &str, text: &str) {
    let file = root.join(path);
    std::fs::create_dir_all(file.parent().unwrap()).unwrap();
    std::fs::write(file, text).unwrap();
}

fn find(folder: &Folder, query: &str) -> Vec<Hit> {
    Search::default().find(&folder.0, query, 40)
}

#[test]
fn words_without_accents_in_any_order() {
    let folder = vault("palavras");
    let hits = find(&folder, "sexta reuniao");
    assert_eq!((hits.len(), hits[0].line), (1, 4));
    assert!(hits[0].pieces.contains(&("Reunião".into(), true)));
    let paths: Vec<_> = find(&folder, "Reunião")
        .into_iter()
        .map(|h| h.path)
        .collect();
    assert_eq!(paths, ["Diário/hoje.md", "Reuniões/Call Carol.md"]);
    assert!(find(&folder, "registro").is_empty() && find(&folder, "  ").is_empty());
}

#[test]
fn regex_and_long_lines() {
    let folder = vault("regex");
    let hits = find(&folder, r"/fatura 20\d\d em aberto/");
    assert!(
        hits.len() == 1
            && hits[0]
                .pieces
                .contains(&("fatura 2042 em aberto".into(), true))
    );
    assert!(find(&folder, "/(sem fechar/").is_empty());
    let long = format!("    {} palavra {}\n", "á".repeat(300), "b".repeat(300));
    write(&folder.0, "Longa.md", &long);
    assert!(find(&folder, "/^ +/").is_empty());
    let text: String = find(&folder, "palavra")[0]
        .pieces
        .iter()
        .map(|p| p.0.as_str())
        .collect();
    assert!(text.starts_with('…') && text.ends_with('…') && text.chars().count() < 220);
}

#[test]
fn a_changed_note_is_read_again() {
    let folder = vault("mudou");
    let search = Search::default();
    assert!(search.find(&folder.0, "novidade", 40).is_empty());
    write(
        &folder.0,
        "Diário/hoje.md",
        "Uma novidade, com outro tamanho.\n",
    );
    assert_eq!(search.find(&folder.0, "novidade", 40).len(), 1);
}

#[tokio::test]
async fn only_this_machine_reads_the_notes() {
    let folder = vault("host");
    let app = gestao_local::router(folder.0.clone());
    for (host, status) in [("127.0.0.1:8410", 200), ("malicioso.example", 403)] {
        let request = Request::get("/api/vault/text?q=reuniao").header("host", host);
        let reply = app
            .clone()
            .oneshot(request.body(Body::empty()).unwrap())
            .await
            .unwrap();
        assert_eq!(reply.status(), status);
    }
}
