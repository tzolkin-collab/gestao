// Cores do código: os blocos ```lang das respostas e das notas, os comandos dos passos
// e o terminal. Feito aqui, sem biblioteca: um leitor por família de linguagem, com as
// cores do tema (classes tk-*, em ai.css). Recebe o texto cru e devolve HTML escapado.

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const words = (list, flags = "") => new RegExp(`\\b(?:${list.trim().split(/\s+/).join("|")})\\b`, `y${flags}`);

// Uma regra: [classe, expressão (com y), teste opcional]. Classe vazia: texto comum que
// a regra só consome inteiro (uma palavra), para outra regra não pegar o meio dela.
const WORD = ["", /[A-Za-z_$][\w$]*/y];
const NUMBER = ["num", /\b(?:0x[\da-fA-F_]+|0b[01_]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?)\b/y];
const CALL = ["fn", /[A-Za-z_$][\w$]*(?=\s*\()/y];
const TYPE = ["type", /\b[A-Z][a-z]\w*\b/y];
const DQ = ["str", /"(?:\\.|[^"\\\n])*"?/y];
const SQ = ["str", /'(?:\\.|[^'\\\n])*'?/y];
const SLASH_COMMENT = ["com", /\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$)/y];
// "#" só é comentário no começo da linha ou depois de espaço (no shell, a#b é uma palavra).
const lineStartOrSpace = (code, at) => at === 0 || /\s/.test(code[at - 1]);
const HASH_COMMENT = ["com", /#[^\n]*/y, lineStartOrSpace];

const JS = [
  SLASH_COMMENT,
  ["str", /`(?:\\.|[^`\\])*`?/y],
  DQ,
  SQ,
  ["kw", words("as async await break case catch class const continue debugger default delete do else enum export extends finally for from function if implements import in instanceof interface let new of private protected public readonly return static super switch this throw try type typeof var void while with yield")],
  ["lit", words("true false null undefined NaN Infinity")],
  NUMBER,
  CALL,
  TYPE,
  WORD,
];

const JSON_RULES = [["prop", /"(?:\\.|[^"\\\n])*"(?=\s*:)/y], DQ, ["lit", words("true false null")], ["num", /-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/y]];

const PYTHON = [
  HASH_COMMENT,
  ["str", /[rRbBfFuU]{0,2}("""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$))/y],
  ["str", /[rRbBfFuU]{0,2}("(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)/y],
  ["meta", /@[\w.]+/y],
  ["kw", words("and as assert async await break class continue def del elif else except finally for from global if import in is lambda match case nonlocal not or pass raise return try while with yield")],
  ["lit", words("True False None self cls")],
  NUMBER,
  CALL,
  TYPE,
  WORD,
];

const RUST = [
  SLASH_COMMENT,
  ["str", /b?"(?:\\.|[^"\\])*"?/y],
  ["str", /'(?:\\.|[^'\\\n])'/y],
  ["meta", /#!?\[[^\]\n]*\]/y],
  ["fn", /[a-z_]\w*!/y],
  ["kw", words("as async await break const continue crate dyn else enum extern fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait type unsafe use where while")],
  ["lit", words("true false None Some Ok Err")],
  NUMBER,
  CALL,
  TYPE,
  WORD,
];

const C_LIKE = [
  SLASH_COMMENT,
  DQ,
  SQ,
  ["meta", /#\s*\w+/y, lineStartOrSpace],
  ["kw", words("abstract break case catch chan class const continue default defer do else enum extends final finally for func go goto if implements import interface map namespace new package private protected public range return select static struct switch this throw throws try type using var void volatile while")],
  ["lit", words("true false null nil nullptr")],
  NUMBER,
  CALL,
  TYPE,
  WORD,
];

// Shells. O nome do comando (começo da linha, depois de | && ; ou `(`) ganha a cor de função.
const commandStart = (code, at) => {
  const before = code.slice(Math.max(0, at - 40), at).replace(/[ \t]+$/, "");
  return !before || /[\n|;&({]$/.test(before);
};
const BASH = [
  HASH_COMMENT,
  DQ,
  ["str", /'[^']*'?/y],
  ["var", /\$(?:\{[^}\n]*\}?|\w+|[@#?$!*-]|\()/y],
  ["kw", words("if then else elif fi for in do done while until case esac function return export local exit source sudo")],
  ["flag", /--?[A-Za-z][\w-]*/y, lineStartOrSpace],
  NUMBER,
  ["fn", /[\w./~-]+/y, commandStart],
  ["", /[\w./~-]+/y],
];

const POWERSHELL = [
  ["com", /<#[\s\S]*?(?:#>|$)/y],
  HASH_COMMENT,
  ["str", /@"[\s\S]*?(?:\n"@|$)|@'[\s\S]*?(?:\n'@|$)/y],
  DQ,
  ["str", /'(?:''|[^'])*'?/y],
  ["lit", /\$(?:true|false|null)\b/iy],
  ["var", /\$(?:\{[^}\n]*\}?|[\w:?^$]+)/y],
  ["type", /\[[A-Za-z][\w.]*(?:\[\])?\]/y],
  ["kw", /-(?:eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|contains|notcontains|in|notin|and|or|not|xor|replace|split|join|is|isnot|as|f)\b/iy, lineStartOrSpace],
  ["flag", /-[A-Za-z][\w]*/y, lineStartOrSpace],
  ["kw", words("if elseif else foreach for while do until switch function filter param begin process end return break continue try catch finally throw trap exit in", "i")],
  NUMBER,
  ["fn", /[A-Z][a-z]+-[A-Z][A-Za-z]*\b/y],
  ["fn", /[\w./\\:~-]+/y, commandStart],
  ["", /[\w./\\:~-]+/y],
];

const CMD = [
  ["com", /(?:rem\b|::)[^\n]*/iy, commandStart],
  DQ,
  ["var", /%%?[\w~]+%?|![\w]+!/y],
  ["kw", words("if else for in do goto call exit set setlocal endlocal not exist defined errorlevel equ neq lss leq gtr geq", "i")],
  ["flag", /\/[A-Za-z?][\w:-]*/y, lineStartOrSpace],
  NUMBER,
  ["fn", /[\w./\\:~-]+/y, commandStart],
  ["", /[\w./\\:~-]+/y],
];

const HTML = [
  ["com", /<!--[\s\S]*?(?:-->|$)/y],
  ["meta", /\{[{%][\s\S]*?(?:[%}]\}|$)/y],
  ["tag", /<\/?[A-Za-z][\w:-]*|\/?>/y],
  ["prop", /[A-Za-z_:@][\w:.-]*(?==)/y],
  ["str", /"[^"]*"?|'[^']*'?/y],
];

const CSS = [
  ["com", /\/\*[\s\S]*?(?:\*\/|$)/y],
  DQ,
  SQ,
  ["kw", /@[\w-]+/y],
  ["prop", /-{0,2}[A-Za-z][\w-]*(?=\s*:[^{\n]*(?:;|\}|$))/my],
  ["num", /#[\da-fA-F]{3,8}\b|-?\d*\.?\d+(?:px|r?em|%|vh|vw|dvh|ms|s|deg|fr|ch)?\b/y],
  ["fn", /[A-Za-z-]+(?=\()/y],
  ["", /[\w-]+/y],
];

const SQL = [
  ["com", /--[^\n]*|\/\*[\s\S]*?(?:\*\/|$)/y],
  ["str", /'(?:''|[^'])*'?/y],
  ["prop", /"[^"\n]*"|`[^`\n]*`/y],
  ["kw", words("select from where and or not insert into values update set delete create table alter add drop index view join left right inner outer full cross on as group by order having limit offset distinct union all is in like between case when then else end primary key foreign references default exists if returning with asc desc unique constraint begin commit rollback", "i")],
  ["lit", words("null true false", "i")],
  NUMBER,
  CALL,
  WORD,
];

const CONFIG = [
  ["com", /[#;][^\n]*/y, (code, at) => at === 0 || /\n[ \t]*$/.test(code.slice(Math.max(0, at - 60), at)) || /\s/.test(code[at - 1])],
  ["tag", /^[ \t]*\[[^\]\n]+\]/my],
  ["prop", /[\w.-]+(?=[ \t]*[:=])/y, (code, at) => at === 0 || /(?:^|\n)[ \t-]*$/.test(code.slice(Math.max(0, at - 60), at))],
  DQ,
  SQ,
  ["lit", words("true false yes no on off null", "i")],
  NUMBER,
  WORD,
];

const FAMILIES = [
  [JS, "js jsx ts tsx mjs cjs javascript typescript node vue svelte"],
  [JSON_RULES, "json jsonc json5 webmanifest"],
  [PYTHON, "py python python3 pyi"],
  [RUST, "rs rust"],
  [C_LIKE, "c h cpp cc hpp cs csharp java kotlin kt go swift dart php"],
  [BASH, "sh bash zsh shell console terminal git"],
  [POWERSHELL, "ps ps1 psm1 powershell pwsh"],
  [CMD, "cmd bat batch dos"],
  [HTML, "html htm xml svg jinja jinja2 j2 xhtml"],
  [CSS, "css scss sass less"],
  [SQL, "sql mysql postgres postgresql sqlite"],
  [CONFIG, "yaml yml toml ini env conf cfg properties dotenv editorconfig"],
];
const BY_LANG = new Map(FAMILIES.flatMap(([rules, names]) => names.split(" ").map((n) => [n, rules])));

/** O nome que aparece no topo do bloco ("ps1" vira "PowerShell"). */
const LABELS = { js: "JavaScript", javascript: "JavaScript", jsx: "JSX", ts: "TypeScript", typescript: "TypeScript", tsx: "TSX", py: "Python", rs: "Rust", sh: "Bash", zsh: "Zsh", ps1: "PowerShell", ps: "PowerShell", powershell: "PowerShell", pwsh: "PowerShell", bat: "cmd", batch: "cmd", yml: "YAML", md: "Markdown", markdown: "Markdown", csharp: "C#", cs: "C#", cpp: "C++", scss: "SCSS", jinja: "Jinja" };
export function langLabel(lang) {
  const key = String(lang || "").toLowerCase();
  if (!key) return "";
  if (LABELS[key]) return LABELS[key];
  if (["json", "html", "css", "sql", "xml", "yaml", "toml", "cmd", "svg"].includes(key)) return key.toUpperCase().replace("CMD", "cmd");
  return key.charAt(0).toUpperCase() + key.slice(1);
}

/** Sabe colorir esta linguagem? */
export const knows = (lang) => BY_LANG.has(String(lang || "").toLowerCase()) || /^(diff|patch)$/i.test(lang || "");

const MAX = 60000; // bloco enorme (um log colado) vai sem cor: o leitor é char a char

/** O código cru vira HTML com as cores da linguagem; sem linguagem conhecida, só escapado. */
export function highlight(code, lang) {
  const key = String(lang || "").toLowerCase();
  if (code.length > MAX) return esc(code);
  if (key === "diff" || key === "patch") return diffLines(code);
  const rules = BY_LANG.get(key);
  return rules ? run(code, rules) : esc(code);
}

function run(code, rules) {
  let out = "";
  let plain = "";
  let at = 0;
  while (at < code.length) {
    let hit = null;
    for (const [kind, pattern, test] of rules) {
      pattern.lastIndex = at;
      const found = pattern.exec(code);
      if (found && found[0] && (!test || test(code, at))) {
        hit = [kind, found[0]];
        break;
      }
    }
    if (!hit) {
      plain += code[at++];
      continue;
    }
    if (plain) out += esc(plain);
    plain = "";
    out += hit[0] ? `<span class="tk-${hit[0]}">${esc(hit[1])}</span>` : esc(hit[1]);
    at += hit[1].length;
  }
  return out + esc(plain);
}

function diffLines(code) {
  return code
    .split("\n")
    .map((line) => {
      const kind = /^(\+\+\+|---|diff |index )/.test(line) ? "meta" : line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
      return kind ? `<span class="tk-${kind}">${esc(line)}</span>` : esc(line);
    })
    .join("\n");
}

// -- cores ANSI (saída do terminal) ------------------------------------------------------
// Programas como git, cargo, pytest e npm pintam a saída com códigos ESC[...m. Aqui eles
// viram classes (as mesmas cores do tema); os outros códigos de controle somem.

const ANSI_FG = { 30: "dim", 31: "del", 32: "add", 33: "num", 34: "fn", 35: "kw", 36: "type", 37: "", 90: "dim", 91: "del", 92: "add", 93: "num", 94: "fn", 95: "kw", 96: "type", 97: "" };

/** Texto com códigos ANSI vira HTML escapado com spans de cor. `state` guarda a cor entre pedaços. */
export function ansiToHtml(text, state = { color: "", bold: false }) {
  let out = "";
  const parts = text.split(/\x1b\[([\d;]*)m/);
  parts.forEach((part, index) => {
    if (index % 2) {
      const codes = part === "" ? [0] : part.split(";").map(Number);
      for (let i = 0; i < codes.length; i++) {
        const c = codes[i];
        if (c === 0) Object.assign(state, { color: "", bold: false });
        else if (c === 1) state.bold = true;
        else if (c === 22) state.bold = false;
        else if (c === 39) state.color = "";
        else if (c in ANSI_FG) state.color = ANSI_FG[c];
        else if (c === 38 || c === 48) i += codes[i + 1] === 5 ? 2 : 4; // 256 cores / RGB: ignora
      }
      return;
    }
    // Outros controles (cursor, limpar linha, título da janela) não têm o que mostrar.
    const clean = part.replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[\d;?]*[A-Za-z]|\x1b[()][\w]|[\x00-\x08\x0b\x0c\x0e-\x1d\x1f]/g, "");
    if (!clean) return;
    const classes = [state.color && `tk-${state.color}`, state.bold && "tk-bold"].filter(Boolean).join(" ");
    out += classes ? `<span class="${classes}">${esc(clean)}</span>` : esc(clean);
  });
  return out;
}
