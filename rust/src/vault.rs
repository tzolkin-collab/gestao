//! O cofre: uma pasta de notas em Markdown (`services/vault.py`).

use std::path::{Path, PathBuf};
use std::time::SystemTime;

const TRASH: &str = ".lixeira";

pub struct Note {
    /// Relativo ao cofre, com "/".
    pub path: String,
    pub title: String,
    pub file: PathBuf,
    pub stamp: (SystemTime, u64),
}

/// Todas as notas, fora as pastas de sistema (começam com "." ou "_") e a lixeira.
pub fn notes(root: &Path) -> Vec<Note> {
    let mut found = Vec::new();
    let mut stack = vec![(root.to_path_buf(), String::new())];
    while let Some((folder, prefix)) = stack.pop() {
        let Ok(entries) = std::fs::read_dir(&folder) else {
            continue;
        };
        for entry in entries.flatten() {
            // `metadata` da entrada não segue atalhos e, no Windows, não abre o arquivo.
            let (Ok(name), Ok(meta)) = (entry.file_name().into_string(), entry.metadata()) else {
                continue;
            };
            if meta.is_dir() {
                if name != TRASH && !name.starts_with(['.', '_']) {
                    stack.push((entry.path(), format!("{prefix}{name}/")));
                }
            } else if let Some(title) = name.strip_suffix(".md") {
                found.push(Note {
                    path: format!("{prefix}{name}"),
                    title: title.to_string(),
                    file: entry.path(),
                    stamp: (
                        meta.modified().unwrap_or(SystemTime::UNIX_EPOCH),
                        meta.len(),
                    ),
                });
            }
        }
    }
    found.sort_by_cached_key(|note| note.path.to_lowercase());
    found
}

/// O corpo da nota, sem o topo entre traços.
pub fn body(text: &str) -> &str {
    let Some(rest) = text.strip_prefix("---\n") else {
        return text;
    };
    let mut from = 0;
    while let Some(at) = rest[from..].find("\n---") {
        let after = rest[from + at + 4..].trim_start_matches([' ', '\t']);
        if after.is_empty() || after.starts_with('\n') {
            return after.trim_start_matches('\n');
        }
        from += at + 1;
    }
    text
}

/// O índice e o log da base de um projeto: o app os reescreve, não são notas de ninguém.
pub fn is_generated(path: &str) -> bool {
    let parts: Vec<&str> = path.split('/').collect();
    parts.len() >= 3 && parts[0] == "Projetos" && GENERATED.contains(&parts[parts.len() - 1])
}
const GENERATED: [&str; 2] = ["index.md", "log.md"];
