"""Fiscaliza o repositório antes de publicar: segredos, dados pessoais e licenças.

    python scripts/fiscalizar.py               # os arquivos que o Git acompanha
    python scripts/fiscalizar.py --historico   # também tudo o que já passou pelo Git
    python scripts/fiscalizar.py --pasta X     # uma pasta exportada

Mostra o arquivo e a linha, nunca o valor. Palavras que não podem sair (nomes de clientes,
seu e-mail) vão em `data/palavras-privadas.txt`, uma por linha: o arquivo fica fora do Git.
Sai com 1 se achar algo. Exemplo falso de propósito: ponha `fiscal: ok` na linha.
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = {
    "chave do Google": r"AIza[0-9A-Za-z_\-]{35}|GOCSPX-[\w-]{20,}",
    "chave de IA": r"sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{24,}",
    "token do GitHub": r"gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{40,}",
    "chave da AWS": r"AKIA[0-9A-Z]{16}",
    "token do Slack": r"xox[abp]-[\w-]{20,}",
    "token da Meta": r"\bEAA[A-Za-z0-9]{60,}",
    "chave da Stripe": r"\b[rs]k_live_[A-Za-z0-9]{16,}",
    "chave privada": r"-----BEGIN [A-Z ]*PRIVATE KEY",
    "JWT": r"eyJ[\w-]{15,}\.eyJ[\w-]{15,}\.[\w-]{10,}",
    "e-mail de provedor pessoal": r"[\w.+-]+@(?:gmail|hotmail|outlook|yahoo|icloud)\.com",
    "CPF ou CNPJ": r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b|\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b",
}
FORBIDDEN = re.compile(r"(^|/)\.env$|^data/|\.(db|sqlite3?|pem|key|pfx|p12)$")
NEEDED = ("LICENSE", "NOTICE", "README.md", "SECURITY.md", "CONTRIBUTING.md")
VENDOR = "src/gestao/web/static/vendor/"


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, check=True).stdout


def tracked(folder: Path | None):
    if folder:
        for file in sorted(folder.rglob("*")):
            if file.is_file() and ".git" not in file.relative_to(folder).parts:
                yield file.relative_to(folder).as_posix(), file.read_bytes()
        return
    for name in git("ls-files", "-z").decode().split("\0"):
        if name and (ROOT / name).is_file():
            yield name, (ROOT / name).read_bytes()


def history():
    listed = git("rev-list", "--objects", "--all").decode("utf-8", "replace").splitlines()
    names = dict(line.split(" ", 1) for line in listed if " " in line)
    reader = subprocess.Popen(
        ["git", "-C", str(ROOT), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    for sha, name in names.items():
        reader.stdin.write(sha.encode() + b"\n")
        reader.stdin.flush()
        _, kind, size = reader.stdout.readline().split()
        data = reader.stdout.read(int(size))
        reader.stdout.read(1)
        if kind == b"blob":
            yield name, data


def private_words() -> list[str]:
    file = ROOT / "data" / "palavras-privadas.txt"
    lines = file.read_text(encoding="utf-8").splitlines() if file.is_file() else []
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def problems(files, rules: dict[str, re.Pattern[str]]) -> set[str]:
    found = set()
    for name, data in files:
        if FORBIDDEN.search(name):
            found.add(f"{name}: este arquivo não pode ser publicado")
        if name.startswith(VENDOR) or b"\0" in data[:4000]:
            continue
        for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if "fiscal: ok" in line:
                continue
            for label, rule in rules.items():
                if rule.search(line):
                    found.add(f"{name}:{number}: {label}")
    return found


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Fiscaliza antes de publicar.")
    parser.add_argument("--historico", action="store_true")
    parser.add_argument("--pasta", type=Path)
    args = parser.parse_args()
    rules = {label: re.compile(rule) for label, rule in RULES.items()}
    if words := private_words():
        rules["palavra privada"] = re.compile("|".join(map(re.escape, words)), re.I)
    files = list(tracked(args.pasta))
    found = problems(files, rules)
    names = {name for name, _ in files}
    found |= {f"{name}: falta" for name in NEEDED if name not in names}
    parts = {n[len(VENDOR) :].split("/")[0].split(".")[0] for n in names if n.startswith(VENDOR)}
    parts = {p for p in parts if not p.startswith("LICENSE")}
    found |= {
        f"{VENDOR}{p}: biblioteca sem LICENSE-{p}.txt"
        for p in parts
        if f"{VENDOR}LICENSE-{p}.txt" not in names
    }
    if args.historico:
        found |= {f"(histórico) {item}" for item in problems(history(), rules)}
    for item in sorted(found)[:200]:
        print(item)
    print(f"\n{len(files)} arquivos, {len(found)} problema(s).")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
