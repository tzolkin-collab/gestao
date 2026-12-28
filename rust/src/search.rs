//! Busca dentro do texto das notas (`services/text_search.py`): cada linha que tem todas as
//! palavras vira um resultado. Sem acento e sem diferença de maiúsculas; entre barras, é uma
//! expressão regular. As posições contam letras, não bytes, como no app em Python.

use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::SystemTime;

use regex_automata::{meta::Regex, util::syntax};
use serde::Serialize;
use unicode_normalization::{char::canonical_combining_class, UnicodeNormalization};

use crate::vault;

const CONTEXT: usize = 50; // letras antes e depois do trecho achado
const PER_PAGE: usize = 3; // linhas por nota, para uma nota não tomar a lista toda
const REGEX_LIMIT: usize = 1 << 20; // uma expressão enorme não toma a memória

#[derive(Serialize, Debug, PartialEq)]
pub struct Hit {
    pub path: String,
    pub title: String,
    pub line: usize,
    pub pieces: Vec<(String, bool)>,
}

struct Line {
    number: usize,
    text: String,
    folded: String,
}

type Lines = Arc<Vec<Line>>;
type Span = (usize, usize);
/// Data e tamanho do arquivo quando foi lido, e as linhas dele.
type Kept = ((SystemTime, u64), Lines);

/// As linhas de cada nota, guardadas enquanto o arquivo não muda.
#[derive(Default)]
pub struct Search {
    cache: Mutex<HashMap<String, Kept>>,
}

fn fold_char(c: char) -> char {
    let plain = c.nfkd().find(|d| canonical_combining_class(*d) == 0);
    plain.unwrap_or(c).to_lowercase().next().unwrap_or(c)
}

/// O texto sem acento e em minúsculas, uma letra por letra: a posição vale no original.
pub fn fold(text: &str) -> String {
    text.chars().map(fold_char).collect()
}

enum Pattern {
    Words(Vec<String>),
    Regex(Regex),
}

impl Pattern {
    fn parse(query: &str) -> Option<Self> {
        let query = query.trim();
        if query.chars().count() >= 3 && query.starts_with('/') && query.ends_with('/') {
            return Regex::builder()
                .syntax(syntax::Config::new().case_insensitive(true))
                .configure(Regex::config().nfa_size_limit(Some(REGEX_LIMIT)))
                .build(&query[1..query.len() - 1])
                .ok()
                .map(Self::Regex);
        }
        let mut words: Vec<String> = Vec::new();
        for word in fold(query).split_whitespace() {
            if !words.iter().any(|known| known == word) {
                words.push(word.to_string());
            }
        }
        (!words.is_empty()).then_some(Self::Words(words))
    }

    /// Onde a linha casa, em letras; `None` quando falta alguma palavra.
    fn spans(&self, line: &Line) -> Option<Vec<Span>> {
        let (haystack, bytes): (&str, Vec<Span>) = match self {
            Self::Regex(regex) => {
                let all = regex.find_iter(&line.text).map(|m| (m.start(), m.end()));
                (&line.text, all.filter(|(s, e)| e > s).collect())
            }
            Self::Words(words) => {
                let mut all = Vec::new();
                for word in words {
                    let before = all.len();
                    let found = line.folded.match_indices(word.as_str());
                    all.extend(found.map(|(at, m)| (at, at + m.len())));
                    if all.len() == before {
                        return None;
                    }
                }
                (&line.folded, all)
            }
        };
        let letter = |byte: usize| haystack[..byte].chars().count();
        let spans: Vec<Span> = bytes
            .into_iter()
            .map(|(s, e)| (letter(s), letter(e)))
            .collect();
        (!spans.is_empty()).then_some(spans)
    }
}

/// Pedaços do trecho, `(texto, marcado)`, em volta da primeira palavra achada.
fn snippet(line: &str, mut spans: Vec<Span>) -> Vec<(String, bool)> {
    let line: Vec<char> = line.chars().collect();
    let cut = |from: usize, to: usize| line[from..to].iter().collect::<String>();
    spans.sort_unstable();
    let start = spans[0].0.saturating_sub(CONTEXT);
    let near = spans.iter().filter(|(s, _)| s - start < 160);
    let last = near.map(|(_, e)| *e).max().unwrap_or(start);
    let end = line.len().min(last + CONTEXT).min(start + 200);
    let mut pieces = Vec::new();
    if start > 0 {
        pieces.push(("…".to_string(), false));
    }
    let mut cursor = start;
    for (s, e) in spans {
        let (s, e) = (s.max(cursor), e.min(end));
        if s >= e {
            continue;
        }
        if s > cursor {
            pieces.push((cut(cursor, s), false));
        }
        pieces.push((cut(s, e), true));
        cursor = e;
    }
    if cursor < end {
        pieces.push((cut(cursor, end), false));
    }
    if end < line.len() {
        pieces.push(("…".to_string(), false));
    }
    pieces
}

impl Search {
    fn lines(&self, note: &vault::Note) -> Option<Lines> {
        if let Some((stamp, lines)) = self.cache.lock().unwrap().get(&note.path) {
            if *stamp == note.stamp {
                return Some(lines.clone());
            }
        }
        let text = std::fs::read_to_string(&note.file).ok()?;
        let text = text.replace("\r\n", "\n").replace('\r', "\n");
        let lines = vault::body(&text)
            .split('\n')
            .enumerate()
            .filter(|(_, line)| {
                let line = line.trim_start();
                !line.is_empty() && !line.starts_with("<!--") && !line.starts_with("```")
            })
            .map(|(at, line)| Line {
                number: at + 1,
                text: line.to_string(),
                folded: fold(line),
            })
            .collect::<Vec<_>>();
        let lines = Arc::new(lines);
        let kept = (note.stamp, lines.clone());
        self.cache.lock().unwrap().insert(note.path.clone(), kept);
        Some(lines)
    }

    pub fn find(&self, root: &Path, query: &str, limit: usize) -> Vec<Hit> {
        let mut hits = Vec::new();
        let Some(pattern) = Pattern::parse(query) else {
            return hits;
        };
        for note in vault::notes(root) {
            if vault::is_generated(&note.path) {
                continue;
            }
            let Some(lines) = self.lines(&note) else {
                continue;
            };
            let mut here = 0;
            for line in lines.iter() {
                let Some(spans) = pattern.spans(line) else {
                    continue;
                };
                let shown = line.text.trim();
                let lead = line.text.chars().count() - line.text.trim_start().chars().count();
                let spans: Vec<Span> = spans
                    .into_iter()
                    .filter(|(s, _)| *s >= lead)
                    .map(|(s, e)| (s - lead, e - lead))
                    .collect();
                if spans.is_empty() {
                    continue;
                }
                hits.push(Hit {
                    path: note.path.clone(),
                    title: note.title.clone(),
                    line: line.number,
                    pieces: snippet(shown, spans),
                });
                here += 1;
                if hits.len() >= limit {
                    return hits;
                }
                if here >= PER_PAGE {
                    break;
                }
            }
        }
        hits
    }
}
