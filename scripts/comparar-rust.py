"""Compara a busca em Rust com a do app em Python: mesmas respostas e quanto cada uma leva.

    cargo build --release --manifest-path rust/Cargo.toml
    python scripts/comparar-rust.py [quantas notas]

Usa um cofre inventado numa pasta temporária. Sai com 1 se alguma resposta for diferente.
"""

import json
import random
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gestao.services import project_base, text_search  # noqa: E402
from gestao.services.vault import Vault  # noqa: E402

WORDS = [
    "reunião",
    "projeto",
    "cliente",
    "fatura",
    "ação",
    "coração",
    "Ângela",
    "página",
    "não",
    "já",
    "código",
    "entrega",
    "sexta",
    "orçamento",
    "revisão",
    "İstanbul",
    "ﬁm",
    "Ⅳ",
    "2042",
    "R$",
    "1.600",
    "época",
    "日本",
    "🚀",
    "**negrito**",
    "[[Nota]]",
]
QUERIES = [
    "reuniao",
    "sexta orcamento",
    "ACAO",
    "a",
    "istanbul",
    "fim",
    "epoca",
    "日本",
    "🚀 codigo",
    "nada-disso-existe",
    "cliente cliente",
    "",
    "/fatura \\S+/",
    "/^ +/",
    "/(quebrada/",
    "/AÇÃO|página/",
]


def build(root: Path, count: int) -> None:
    rng = random.Random(7)
    for number in range(count):
        lines = []
        for _ in range(rng.randint(5, 80)):
            text = " ".join(rng.choices(WORDS, k=rng.randint(0, 40)))
            lines.append(rng.choice(["", "", "    ", "\t", "<!-- "]) + text)
        top = "---\nregistro: reuniao\n---\n\n" if number % 3 == 0 else ""
        folder = root / rng.choice(["Diário", "Projetos/Ágata", "Projetos/beta/Reuniões", "_x"])
        folder.mkdir(parents=True, exist_ok=True)
        name = "log" if number % 50 == 0 else f"Nota {number}"
        end = "\r\n" if number % 4 == 0 else "\n"
        (folder / f"{name}.md").write_bytes((top + "\n".join(lines)).replace("\n", end).encode())


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    suffix = ".exe" if sys.platform == "win32" else ""
    binary = ROOT / "rust" / "target" / "release" / f"gestao-local{suffix}"
    if not binary.is_file():
        print("Compile antes: cargo build --release --manifest-path rust/Cargo.toml")
        return 2
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "cofre"
        build(root, int(sys.argv[1]) if len(sys.argv) > 1 else 2000)
        server = subprocess.Popen([binary, root, "0"], stdout=subprocess.PIPE, text=True)
        try:
            base = server.stdout.readline().strip()
            vault = Vault(root)

            def rust(query: str) -> list:
                url = f"{base}/api/vault/text?{urllib.parse.urlencode({'q': query})}"
                with urllib.request.urlopen(url, timeout=60) as reply:
                    return json.load(reply)

            def python(query: str) -> list:
                hits = text_search.search(vault, query, skip=project_base.is_generated)
                return json.loads(json.dumps(hits))

            def timed(find, query: str) -> tuple[float, list]:
                start = time.perf_counter()
                hits = find(query)
                return (time.perf_counter() - start) * 1000, hits

            def empty_call(_: str) -> list:
                return urllib.request.urlopen(f"{base}/health", timeout=60).readlines()

            first = [timed(find, "nada-disso-existe")[0] for find in (python, rust)]
            trip = statistics.median(timed(empty_call, "")[0] for _ in range(20))
            wrong, spent = 0, ([], [])
            for query in QUERIES:
                for _ in range(5):
                    (one, expected), (two, got) = timed(python, query), timed(rust, query)
                    spent[0].append(one)
                    spent[1].append(two)
                same = expected == got
                wrong += not same
                print(f"{'igual    ' if same else 'DIFERENTE'} {len(expected):3} {query!r}")
        finally:
            server.terminate()
            server.wait()
    print(f"\nprimeira busca: Python {first[0]:.0f} ms, Rust {first[1]:.0f} ms")
    middle = [statistics.median(times) for times in spent]
    print(f"depois (mediana): Python {middle[0]:.1f} ms, Rust {middle[1]:.1f} ms")
    print(f"  (o Rust inclui {trip:.1f} ms só da chamada HTTP; o Python roda direto)")
    worst = [max(times) for times in spent]
    print(f"pior: Python {worst[0]:.0f} ms, Rust {worst[1]:.0f} ms")
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
