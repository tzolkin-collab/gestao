"""O assistente por voz do gestão de desktop: chama-se pelo nome ("Atom").

- `Listener` mantém aberto o `services/voice_worker.py` (no Python do faster-whisper), que
  ouve o microfone o tempo todo e avisa quando ouve o nome e o pedido.
- `NeuralSpeaker` fala as respostas com o Kokoro (`services/tts_worker.py`), uma voz neural
  que roda na própria máquina, frase a frase. Sem o modelo baixado, ou se ele falhar, fica
  `Speaker`, a voz do Windows em português (Maria).
- `Assistant` junta os dois ao resto: ao ouvir o nome, responde ("Pois não?") e a cena do
  wallpaper desce para o mapa das notas; o pedido vira uma sessão de IA (salva na tela da
  IA do gestão, sem abrir a janela), e o começo da resposta é dito em voz alta.

O microfone só abre se o usuário ligar "Ouvir «Atom»" na bandeja; tudo é transcrito na
própria máquina, nada de áudio sai dela.
"""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import random
import re
import subprocess
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gestao.services import brand, owner_gate, quick_screen, voice_fast

log = logging.getLogger(__name__)

WORKER = Path(__file__).parent / "services" / "voice_worker.py"
TTS_WORKER = Path(__file__).parent / "services" / "tts_worker.py"
VOICES = {"pm_alex": "Alex", "pm_santa": "Santa", "pf_dora": "Dora"}  # as do tts_worker
GREETINGS = ("Pois não?", "Sim?", "Estou ouvindo.", "Pode falar.")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SPOKEN_LIMIT = 320  # da resposta, só o começo é falado; o resto está na tela


# Siglas que a voz lê como palavra; as outras são soletradas ("CRM" vira "C R M").
_SAID_AS_WORD = {"OK", "ONU", "PIX", "CEP", "FAQ", "UOL", "SUS", "INSS"}
_SYMBOLS = [
    (r"R\$\s*([\d.,]+)", r"\1 reais"),
    (r"US\$\s*([\d.,]+)", r"\1 dólares"),
    (r"(\d)\s*%", r"\1 por cento"),
    (r"\s*&\s*", " e "),
    (r"\s*[→⇒]\s*", ", "),
    (r"\s*[+]\s*", " mais "),
    (r"(\w)/(\w)", r"\1 ou \2"),
    (r"\s*[–—]\s*", ", "),
    (r"\bnº\s*", "número "),
    (r"\bvs\.?\s", "contra "),
]


def _letters(match: re.Match[str]) -> str:
    word = match.group(0)
    return word if word in _SAID_AS_WORD else " ".join(word)


def said(text: str) -> str:
    """Texto que a voz lê direito: símbolos viram palavras e siglas são soletradas."""
    for pattern, by in _SYMBOLS:
        text = re.sub(pattern, by, text)
    text = re.sub(r"\b[A-Z]{2,5}s?\b", _letters, text)
    text = re.sub(r"[^\w\s.,;:!?¿¡'\"()-]", " ", text)  # emoji e o que sobrar de símbolo
    return re.sub(r"\s+", " ", text).strip()


def final_body(text: str) -> str | None:
    """O texto depois de "Para falar:", se a resposta já chegou nele."""
    found = re.search(r"^\W*Para falar\W*:\s*", text, flags=re.M | re.I)
    return text[found.end() :] if found else None


def for_speech(answer: str) -> str:
    """O que falar de uma resposta: a linha "Para falar:" (pedida ao agente quando o pedido
    veio por voz) ou, sem ela, o começo da resposta."""
    found = re.search(r"^\W*Para falar\W*:\s*(.+)$", answer, flags=re.M | re.I)
    return said(spoken(found.group(1) if found else answer))


def spoken(text: str, limit: int = _SPOKEN_LIMIT) -> str:
    """O começo da resposta em frases que se falam: sem markdown, código, endereços nem
    listas longas, cortado no fim de uma frase."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)  # [nome](link) vira "nome"
    text = re.sub(r"https?://\S+|file:///\S+|[A-Za-z]:\\\S+", "", text)
    text = re.sub(r"[`*_#>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[: end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + "…"


def hints(vault: Path) -> str:
    """Os nomes que mais aparecem nos pedidos (os projetos), para o whisper acertar a grafia."""
    folder = vault / "Projetos"
    try:
        names = sorted(
            {p.name for p in folder.iterdir() if p.is_dir()}
            | {p.name for p in folder.glob("*/*") if p.is_dir()}
        )
    except OSError:
        return ""
    words = {re.split(r"\s+[-–(]", name)[0].strip() for name in names}
    # Pastas de apoio (features, decisions...) e as de sempre não são nomes que se falam.
    skip = {"Reuniões", "Tarefas", "Contatos", "Metas"}
    return ", ".join(sorted(w for w in words if w[:1].isupper() and w not in skip))[:400]


class Speaker:
    """A voz do Windows, num PowerShell aberto que lê uma frase por linha."""

    SCRIPT = r"""
[Console]::InputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() |
  Where-Object { $_.VoiceInfo.Culture.Name -eq 'pt-BR' } | Select-Object -First 1
if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }
while (($line = [Console]::In.ReadLine()) -ne $null) {
  $s.SpeakAsyncCancelAll()
  if ($line) { [void]$s.SpeakAsync($line) }
}
"""

    def __init__(self) -> None:
        self._process: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()

    def say(self, text: str) -> int:
        """Fala (cortando o que estava falando) e devolve quanto deve durar, em ms."""
        text = " ".join(text.split())
        with self._lock:
            try:
                if self._process is None or self._process.poll() is not None:
                    command = base64.b64encode(self.SCRIPT.encode("utf-16-le")).decode()
                    self._process = subprocess.Popen(
                        ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=_NO_WINDOW,
                    )
                assert self._process.stdin is not None
                self._process.stdin.write((text + "\n").encode("utf-8"))
                self._process.stdin.flush()
            except OSError:
                log.warning("voz: não consegui falar", exc_info=True)
                return 0
        return 600 + len(text) * 70  # ~14 caracteres por segundo, mais a folga do começo

    def stop(self) -> None:
        with self._lock:
            if self._process is not None:
                self._process.kill()
                self._process = None


class NeuralSpeaker:
    """A voz neural (Kokoro) num tts_worker aberto. Cada trecho que começa a tocar chama
    `on_start(ms)`, para o microfone ficar surdo só enquanto ela fala. Se o worker não sobe
    ou cai, as frases vão para a voz do Windows."""

    def __init__(
        self,
        python: str,
        models: Path,
        voice: str = "pm_alex",
        on_start: Callable[[int], None] | None = None,
    ) -> None:
        self.python = python
        self.models = models
        self.voice = voice if voice in VOICES else "pm_alex"
        self.on_start = on_start
        self.fallback = Speaker()
        self.failed = ""
        self._process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()

    @staticmethod
    def available(models: Path) -> bool:
        return (models / "kokoro-v1.0.onnx").is_file() and (models / "voices-v1.0.bin").is_file()

    def _ensure(self) -> subprocess.Popen[str] | None:
        if self.failed:
            return None
        if self._process is None or self._process.poll() is not None:
            self._process = subprocess.Popen(
                [
                    self.python,
                    "-I",
                    str(TTS_WORKER),
                    "--models",
                    str(self.models),
                    "--voice",
                    self.voice,
                    "--warm",
                    "|".join(GREETINGS),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            threading.Thread(target=self._read, args=(self._process,), daemon=True).start()
        return self._process

    def _read(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if "start" in event and self.on_start is not None:
                self.on_start(int(event["start"]))
            elif "error" in event:
                log.warning("voz neural: %s", event["error"])
        if process.poll() not in (None, 0) and process is self._process:
            self.failed = "a voz neural parou"
            log.warning("voz neural: o worker saiu (%s); usando a voz do Windows", process.poll())

    def _send(self, line: str) -> bool:
        with self._lock:
            try:
                process = self._ensure()
                if process is None or process.stdin is None:
                    return False
                process.stdin.write(line + "\n")
                process.stdin.flush()
                return True
            except OSError:
                self.failed = "a voz neural não abriu"
                log.warning("voz neural: não consegui falar", exc_info=True)
                return False

    def warm(self) -> None:
        """Abre o worker já (o modelo leva uns 3 s para carregar), sem falar nada."""
        self._send("stop")

    def say(self, text: str) -> int:
        """Fala (cortando o que estava falando) e devolve quanto deve durar, em ms. A conta
        inclui gerar o primeiro trecho; `on_start` acerta o tempo de cada um quando toca."""
        text = " ".join(text.split())
        if not self._send(text):
            return self.fallback.say(text)
        return 900 + len(text) * 75

    def say_more(self, text: str) -> int:
        """Fala depois do que já está falando, sem cortar (a resposta chegando aos poucos)."""
        text = " ".join(text.split())
        if not self._send(f"more {text}"):
            return self.fallback.say(text)
        return 900 + len(text) * 75

    def set_voice(self, voice: str) -> None:
        if voice in VOICES:
            self.voice = voice
            self._send(f"voice {voice}")

    def stop(self) -> None:
        with self._lock:
            if self._process is not None:
                try:
                    assert self._process.stdin is not None
                    self._process.stdin.write("quit\n")
                    self._process.stdin.flush()
                    self._process.wait(2)
                except (OSError, AssertionError, subprocess.TimeoutExpired):
                    self._process.kill()
                self._process = None
        self.fallback.stop()


class Listener:
    """O voice_worker aberto, com cada linha dele virando `on_event(dict)`."""

    def __init__(
        self,
        python: str,
        on_event: Callable[[dict[str, Any]], None],
        hint: str = "",
        wake: str = "",
    ) -> None:
        self.python = python
        self.on_event = on_event
        self.hint = hint
        self.wake = wake or brand.call_word()
        self.key_only = False  # só a tecla de falar: o microfone fechado fora dela
        self._process: subprocess.Popen[str] | None = None
        self.ready: dict[str, Any] = {}

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        if self.running:
            return
        self._process = subprocess.Popen(
            [
                self.python,
                "-I",
                str(WORKER),
                "--wake",
                self.wake,
                "--hint",
                self.hint,
                *(["--key-only"] if self.key_only else []),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_NO_WINDOW,
        )
        threading.Thread(target=self._read, args=(self._process,), daemon=True).start()

    def _read(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        for line in process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if "ready" in event:
                self.ready = event["ready"]
            try:
                self.on_event(event)
            except Exception:  # noqa: BLE001 — um evento ruim não derruba quem ouve
                log.exception("voz: evento %s", event)

    def send(self, line: str) -> None:
        if self.running and self._process and self._process.stdin:
            try:
                self._process.stdin.write(line + "\n")
                self._process.stdin.flush()
            except OSError:
                pass

    def stop(self) -> None:
        if self._process is not None:
            self.send("quit")
            try:
                self._process.wait(2)
            except subprocess.TimeoutExpired:
                self._process.kill()
            self._process = None


# Conversa falada: o Sonnet com esforço baixo. Medido no mesmo pedido ("quantas tarefas
# estão atrasadas?"), 9 s contra 15 s do modelo padrão, com a mesma resposta. A conversa
# fica salva com isso; na tela da IA dá para trocar o modelo dela e seguir.
VOICE_OPTIONS = {"models": {"claude": "sonnet"}, "effort": "low"}
# Uma conversa só com o Atom: o pedido continua a última sessão falada até meia hora
# depois da resposta, mesmo com o app reiniciado. Abre outra quando ele pede ("nova
# conversa") ou quando o pedido é de outro projeto.
FOLLOW_UP_SECONDS = 1800
# Quanto esperar pelo modelo rápido (a primeira voz) antes de seguir sem ele.
FIRST_SECONDS = 7
NEW_CHAT = ("nova conversa", "conversa nova", "outra conversa", "novo assunto", "outro assunto")


def _plain(text: str) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", text.lower())
    return " ".join(re.findall(r"\w+", "".join(c for c in text if not unicodedata.combining(c))))


def match_project(text: str, projects: list[dict[str, Any]]) -> str:
    """O projeto de que o pedido fala, pelo nome ("Aurora", "Mentoria Bruno") ou pelo
    cliente ("da Carol"). Ambíguo ou nenhum: vazio, e a sessão fica no cofre."""
    said = f" {_plain(text)} "
    keys: list[tuple[str, str]] = []
    for project in projects:
        name = re.split(r"\s+[-–(]", str(project.get("name", "")))[0]
        for key in filter(None, (_plain(name), _plain(str(project.get("client", ""))))):
            keys.append((str(project["id"]), key))
    # "Mentoria" sozinho não decide entre "Mentoria Bruno" e "Mentoria (pessoal Rui)".
    names = {key for _, key in keys}
    found: dict[str, int] = {}
    for pid, key in keys:
        if any(other.startswith(f"{key} ") for other in names):
            continue
        if f" {key} " in said:
            found[pid] = max(found.get(pid, 0), len(key))
    if not found:
        return ""
    best = max(found.values())
    winners = [pid for pid, size in found.items() if size == best]
    return winners[0] if len(winners) == 1 else ""


# Quem abre um pedido: a tecla de falar ou, com "Ouvir Atom" ligado, o nome. Aberta a
# conversa, ele segue ouvindo sem o nome até o usuário fechar com "perfeito, Atom"
# (regra dele, 19/12/2026). Por segurança ela também fecha sozinha depois de 3 minutos
# sem pedido: sem isso, uma conversa esquecida aberta deixava a sala virar pedido.
# No modo só de tecla não há conversa aberta: o microfone fica fechado fora da tecla.
CONVERSE_MS = 180_000
CLOSING = ("perfeito", "perfeita")
SHORT_ANSWERS = {"sim", "não", "nao", "pode", "ok", "isso", "claro", "beleza", "manda", "faz"}
GOODBYES = ("pode parar", "obrigado", "obrigada", "valeu", "tchau", "só isso", "era isso")
# Comandos curtos que mandam no turno em andamento, com ou sem o nome antes.
CANCEL = ("cancela", "cancelar", "cancele", "para tudo", "pare", "esquece", "aborta")
PAUSE = ("pausa", "pausar", "espera", "pera", "aguarda", "segura")
RESUME = ("continua", "continuar", "pode seguir", "segue", "prossiga", "pode continuar")
# "Para" sozinho também para: só quando a frase é só isso ("para", "Atom, para", "chega"),
# para "manda para o Igor" não virar um cancelamento.
STOP_ALONE = {"para", "parar", "pare", "chega", "stop", "por", "favor", "agora"}
WORKING_MS = 1_800_000  # enquanto o agente trabalha, ouve os comandos sem o nome (30 min)
_ENGLISH = re.compile(r"\b(the|let me|i'll|i will|good|now i|still|okay|done)\b", re.I)


def progress_lines(text: str, said: int) -> tuple[list[str], int]:
    """As frases novas do agente enquanto trabalha, para falar na hora: cada parágrafo
    já terminado (veio outro depois), curto e em português. Para no "Para falar" (a
    resposta final, que é falada no fim). Devolve as frases e até onde já foi."""
    stop = re.search(r"Para falar\W*:", text, flags=re.I)
    text = text[: stop.start()].rstrip() + "\n\n" if stop else text
    done = text.rfind("\n\n")
    if done <= said:
        return [], said
    lines = []
    for part in text[said:done].split("\n\n"):
        part = spoken(part, 200)
        if part and len(part) <= 200 and not _ENGLISH.search(part):
            lines.append(part)
    return lines, done


class Assistant:
    """O que acontece com cada coisa ouvida. `shell` é o desktop_shell.Shell aberto."""

    def __init__(
        self,
        shell: Any,
        python: str,
        vault: Path,
        agent: str = "claude",
        models: Path | None = None,
        voice: str = "pm_alex",
        timings: Path | None = None,
        talk_key: str = "",
    ) -> None:
        self.shell = shell
        # Um registro por pedido ouvido (voz-tempos.jsonl): quanto levou cada etapa.
        self.timings = timings
        self.in_call = False
        # A tecla de segurar para falar: a combinação pedida e, na falta, as de costume.
        from gestao.desktop_hotkey import DEFAULT_COMBOS, HoldKey

        combos = (talk_key, *DEFAULT_COMBOS) if talk_key else DEFAULT_COMBOS
        self.hotkey = HoldKey(self.key_down, self.key_up, combos)
        self.talk_key = ""  # a que o Windows aceitou registrar
        self._holding = False
        self._heard: dict[str, Any] = {}
        self.agent = agent
        self.speaker: Any = (
            NeuralSpeaker(python, models, voice, on_start=self._speaking)
            if models is not None and NeuralSpeaker.available(models)
            else Speaker()
        )
        self.listener = Listener(python, self.handle, hints(vault))
        self.last_error = ""
        # A última conversa falada e quando ela respondeu: um pedido logo depois (um "sim"
        # ao que o Atom perguntou, um "e o outro?") continua nela, com o contexto.
        self.chat_id = ""
        self.answered_at = 0.0
        self.chat_project = ""  # o projeto da conversa falada aberta
        self._projects: tuple[float, list[dict[str, Any]]] = (0.0, [])
        # O que ele falou enquanto o agente ainda trabalhava: vai junto no próximo turno.
        self.pending: list[str] = []
        self._busy = threading.Lock()
        self.narrated = 0  # até onde o texto do turno já foi falado
        self.final_said = ""  # quanto da linha "Para falar" já foi mandado para a voz
        self.paused = False  # parou no meio a pedido dele: "continua" retoma
        self.cancelled = False  # parou a pedido dele: o que saiu até ali não é falado

    @property
    def on(self) -> bool:
        """Ouvindo o nome ("Ouvir Atom" ligado)? Só com a tecla não conta."""
        return self.listener.running and not self.listener.key_only

    def start(self, listening: bool = True) -> None:
        """Sobe a escuta. `listening`: ouve o nome o tempo todo. Sem isso vale só a tecla
        de falar, e o microfone fica fechado fora dela."""
        if self.listener.running and self.listener.key_only == listening:
            self.listener.stop()  # troca de modo: a escuta sobe de novo
        self.listener.key_only = not listening
        self.listener.start()
        if isinstance(self.speaker, NeuralSpeaker):
            self.speaker.warm()
        if not self.talk_key:
            self.talk_key = self.hotkey.start()
        self.note(
            "tecla de falar", combo=self.talk_key or "nenhuma livre", ouvindo_o_nome=listening
        )

    def _speaking(self, ms: int) -> None:
        self.listener.send(f"mute {ms + 250}")  # o trecho que começou a tocar, e uma folga
        self.scene(speaking=ms)  # a cena mostra que ele está falando agora

    def set_voice(self, voice: str) -> None:
        if isinstance(self.speaker, NeuralSpeaker):
            self.speaker.set_voice(voice)
            self.say("Agora eu falo assim.")

    def stop(self) -> None:
        self.hotkey.stop()
        self.listener.stop()
        self.speaker.stop()

    # A tecla de falar: enquanto presa, o que ele diz é o pedido, do começo ao fim.

    def key_down(self) -> None:
        self._holding = True  # enquanto ele fala, o Atom não fala por cima
        self.hush()
        self.note("tecla apertada")
        self.listener.send("talk 1")
        self.scene(wake=True)

    def key_up(self) -> None:
        self._holding = False
        self.listener.send("talk 0")

    def hush(self) -> None:
        """Cala o que estiver falando agora (ele apertou a tecla para falar por cima)."""
        send = getattr(self.speaker, "_send", None)
        if send is not None:
            send("stop")
        else:
            self.speaker.stop()
        self.scene(quiet=True)

    def listen(self) -> None:
        """Ouvir um pedido sem precisar do nome (clique no robô do wallpaper)."""
        self.say(random.choice(GREETINGS))
        self.listener.send("listen")
        self.scene(wake=True)

    def say(self, text: str) -> None:
        if self._holding:
            return
        self._first_word()
        ms = self.speaker.say(text)
        self.listener.send(f"mute {ms}")  # não ouvir a própria voz
        self.scene(say=text, ms=ms)  # a legenda do que ele fala

    # Os tempos de cada pedido: ouvido, sessão aberta, primeira palavra falada, fim.

    def _first_word(self) -> None:
        if self._heard and "first_ms" not in self._heard:
            self._heard["first_ms"] = self._since()

    def _since(self) -> int:
        return int((time.monotonic() - self._heard.get("t0", time.monotonic())) * 1000)

    def _timed(self, kind: str, **extra: Any) -> None:
        """Fecha o registro do pedido em curso e grava a linha dele."""
        heard, self._heard = self._heard, {}
        if not heard or self.timings is None:
            return
        line = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "kind": kind,
            "total_ms": int((time.monotonic() - heard.pop("t0")) * 1000),
            **heard,
            **extra,
        }
        with contextlib.suppress(OSError), self.timings.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")

    def say_more(self, text: str) -> None:
        """Continua falando sem cortar o trecho anterior (a voz do Windows corta)."""
        if self._holding:
            return
        self._first_word()
        more = getattr(self.speaker, "say_more", self.speaker.say)
        ms = more(text)
        self.listener.send(f"mute {ms}")
        self.scene(say=text, ms=ms, more=True)

    def speak_final(self, text: str, finished: bool) -> None:
        """A resposta falada ("Para falar: …") enquanto ela é escrita: cada frase terminada
        sai na hora, a primeira cortando a narração, as outras em fila; no fim, o resto."""
        body = final_body(text)
        if body is None or self.cancelled or len(self.final_said) >= _SPOKEN_LIMIT:
            return  # sem a linha ainda, parado, ou já falou o bastante (o resto está na tela)
        body = body.split("\n", 1)[0]  # só a linha "Para falar"
        if not body.startswith(self.final_said):
            return  # o texto final não bate com o que já foi dito: não repete
        rest = body[len(self.final_said) :]
        if not finished:
            ends = [m.end() for m in re.finditer(r"[.!?…](?=\s)", rest)]
            if not ends:
                return
            rest = rest[: ends[-1]]
        chunk = said(spoken(rest))
        first = not self.final_said
        self.final_said += rest
        if chunk:
            (self.say if first else self.say_more)(chunk)

    def scene(self, **event: Any) -> None:
        self.shell.wallpaper_event(event)

    def handle(self, event: dict[str, Any]) -> None:
        if "level" in event:  # o volume do microfone enquanto ouve: só a cena usa
            self.scene(level=event["level"])
        elif "error" in event:
            self.last_error = str(event["error"])
            log.warning("voz: %s", self.last_error)
        elif "call" in event:  # outro programa abriu ou soltou o microfone (uma chamada)
            self.in_call = bool(event["call"])
            self.note("chamada" if self.in_call else "fim da chamada", apps=event.get("apps"))
        elif event.get("tap"):  # um toque na tecla: ouve um pedido, como o clique no robô
            if self.listener.key_only:  # só a tecla: não há escuta para abrir
                self.scene(done=True)
            else:
                self.listen()
        elif event.get("wake"):
            # "early": ele ainda está falando o pedido; cumprimentar agora cortaria a frase.
            if not event.get("early") and len(str(event.get("text", "")).split()) < 2:
                self.say(random.choice(GREETINGS))
            self.scene(wake=True)
            self.note(
                "chamou",
                early=bool(event.get("early")),
                heard=str(event.get("heard", "")),
                plain=str(event.get("plain", "")),
            )
        elif "partial" in event:
            if not voice_fast.noise(str(event["partial"])):  # laço do whisper não vai à tela
                self.scene(partial=event["partial"])
        elif "command" in event:
            text = str(event["command"]).strip()
            if voice_fast.noise(text):  # invenção do whisper no silêncio: não é pedido
                self.note("ruído descartado", text=text[:80])
                if not event.get("free"):
                    self.scene(done=True)
                return
            if self.closing(text):
                return
            room = event.get("free") and self._busy.locked()  # a sala, não ele: ver abaixo
            if not room and self.on_screen(
                text
            ):  # antes do controle: "pausa a música" não é com ele
                return
            if self.control(text):
                return
            if event.get("free") and self._busy.locked():
                # Trabalhando, sem o nome: só "cancela", "pausa", "continua" (acima). O resto
                # da sala, de uma chamada ou de um vídeo não entra no turno do agente.
                self.note("sem o nome, ignorado", text=text[:80])
                return
            if event.get("free") and not self.worth_hearing(text):
                self.note("sem o nome, ignorado", text=text[:80])
                return
            if not self._busy.locked():  # no meio de um turno, o registro é o dele
                self._heard = {
                    "t0": time.monotonic(),
                    "text": text[:120],
                    **{k: event[k] for k in ("stt_ms", "audio_s", "closed") if k in event},
                }
            if self.answer_now(text):
                return
            self.scene(command=text)
            threading.Thread(target=self.ask, args=(text,), daemon=True).start()
        elif event.get("timeout"):
            self.scene(done=True)
            self.note("chamou e não pediu")

    def on_screen(self, text: str) -> bool:
        """ "Desce a página", "próxima aba", "aumenta o volume": faz na hora, calado (o
        efeito é a resposta). Sem dar certo, o pedido segue para o agente."""
        if quick_screen.find(text) is None:
            return False
        began = time.monotonic()
        try:
            done = self._api("POST", "/api/computer/rapido", {"texto": text}, timeout=8)
        except Exception:  # noqa: BLE001 — servidor fora: o agente responde
            return False
        if not done.get("feito"):
            return False
        self.note("tela na hora", text=text[:80], ms=int((time.monotonic() - began) * 1000))
        self.scene(partial=text)
        if not self._busy.locked():  # com um turno rodando, a escuta longa dele continua
            self.converse()
        return True

    def answer_now(self, text: str) -> bool:
        """Pergunta de resposta certa (hora, data, tarefas atrasadas, o que tem para
        hoje): responde na hora, sem abrir turno de agente."""
        from datetime import datetime

        if camera := voice_fast.camera(text):
            self.scene(partial=text)
            if camera == "abrir":
                self.shell.open_camera()
                self.say("Modo câmera aberto.")
            else:
                self.shell.close_camera()
                self.say("Fechei o modo câmera.")
            if not self._busy.locked():
                self.converse()
                self._timed("instante")
            return True
        if name := voice_fast.bring(text):
            # Um quadro que já existe volta na hora, sem agente. Sem achar, o pedido segue.
            try:
                found = self._api("POST", "/api/atom/quadro/trazer", {"nome": name}, timeout=8)
            except Exception:  # noqa: BLE001 — servidor fora: o agente responde
                found = {}
            if found.get("achou"):
                self.scene(partial=text)
                self.say(f"Aqui está: {found['titulo']}.")
                if not self._busy.locked():
                    self.converse()
                    self._timed("instante")
                return True
        tasks = None
        if voice_fast.needs_tasks(text):
            try:
                tasks = self._api("GET", "/api/c/tarefas")
            except Exception:  # noqa: BLE001 — servidor fora: o agente responde
                return False
        reply = voice_fast.instant(text, datetime.now(), tasks)
        if not reply:
            return False
        self.scene(partial=text)
        self.say(reply)
        if not self._busy.locked():  # com um turno rodando, a escuta longa dele continua
            self.converse()
            self._timed("instante")
        return True

    def closing(self, text: str) -> bool:
        """ "Perfeito, Atom" fecha a conversa: dali em diante, só o nome ou a tecla. A
        frase tem de ser só isso; "perfeito, agora manda o relatório" é um pedido."""
        words = [
            w for w in re.findall(r"\w+", text.lower()) if w not in (brand.call_word(), "ultra")
        ]
        if not words or len(words) > 2 or words[0] not in CLOSING:
            return False
        if len(words) == 2 and words[1] not in ("obrigado", "obrigada", "valeu"):
            return False
        self.converse(0)
        self.note("conversa fechada", text=text[:80])
        return True

    def control(self, text: str) -> bool:
        """Cancelar, pausar ou continuar o turno. Só frase curta: "cancela a reunião de
        amanhã" é um pedido, não um comando."""
        words = re.findall(r"\w+", text.lower())
        name = brand.call_word()
        phrase = " ".join(words)
        if not words or len(words) > 4:
            return False
        has = lambda options: any(  # noqa: E731
            re.search(rf"\b{re.escape(o)}\b", phrase) for o in options
        )
        alone = set(words) <= STOP_ALONE | {name} and bool(
            set(words) - {name, "por", "favor", "agora"}
        )
        if has(CANCEL) or alone:
            stopped = self.stop_turn()
            self.pending.clear()
            self.paused = False
            self.say("Cancelei." if stopped else "Não tem nada rodando agora.")
            return True
        if has(PAUSE):
            if self.stop_turn():
                self.paused = True
                self.say("Pausei. Diga continua quando quiser.")
            else:
                self.say("Não tem nada rodando agora.")
            return True
        if has(RESUME) and self.paused:
            self.paused = False
            self.scene(command="Continuar de onde parou")
            threading.Thread(
                target=self.ask, args=("Continue de onde parou.",), daemon=True
            ).start()
            return True
        return False

    def stop_turn(self) -> bool:
        """Para o turno da conversa falada, se ele estiver rodando."""
        if not (self.chat_id and self._busy.locked()):
            return False
        self.cancelled = True
        try:
            self._api("POST", f"/api/ai/chats/{self.chat_id}/stop")
        except Exception as error:  # noqa: BLE001
            log.warning("voz: não parei o turno: %s", error)
            return False
        return True

    def worth_hearing(self, text: str) -> bool:
        """Na conversa (sem o nome): despedida encerra, palavra solta é barulho."""
        words = re.findall(r"\w+", text.lower())
        if any(bye in " ".join(words) for bye in GOODBYES) and len(words) <= 5:
            self.converse(0)
            self.say("Tá bom, até mais.")
            self.scene(done=True)
            return False
        return len(words) >= 2 or (len(words) == 1 and words[0] in SHORT_ANSWERS)

    def converse(self, ms: int = CONVERSE_MS) -> None:
        """Ouvir sem o nome por `ms` (a conversa aberta). Zero: só o nome ou a tecla."""
        if self.listener.key_only:
            ms = 0
        self.listener.send(f"converse {ms}")
        if ms > 0:
            self.scene(converse=ms / 1000)
        else:
            self.scene(done=True)

    def note(self, kind: str, **extra: Any) -> None:
        """O que a escuta fez, no mesmo registro dos tempos: para ver depois por que ele
        respondeu (ou não) a alguma coisa."""
        if self.timings is None:
            return
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind, **extra}
        with contextlib.suppress(OSError), self.timings.open("a", encoding="utf-8") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")

    # O pedido vira uma sessão de IA, como se tivesse sido escrito no chat.

    def _api(self, method: str, path: str, data: dict | None = None, timeout: float = 20) -> Any:
        body = json.dumps(data).encode() if data is not None else None
        # As telas abrem em localhost, mas daqui o endereço vai pelo número: no Windows
        # "localhost" tenta IPv6 primeiro e cada chamada levava 2 s (medido em 19/12/2026;
        # 7 ms pelo número). Eram uns 10 s antes de o agente começar e 4 s a cada olhada.
        base = self.shell.base_url.replace("//localhost:", "//127.0.0.1:")
        request = urllib.request.Request(
            base + path,
            data=body,
            method=method,
            headers={
                **({"Content-Type": "application/json"} if body else {}),
                **(dict(owner_gate.mark_headers()) if path == "/api/computer/rapido" else {}),
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — o próprio servidor
            return json.loads(response.read() or b"null")

    def ask(self, text: str, wait: float = 1800) -> str:
        """Abre a sessão com o pedido (ou continua a última, se ela respondeu há pouco) e
        fala o começo da resposta. A janela do gestão não abre: o wallpaper mostra o
        trabalho, e a sessão fica salva na tela da IA para quem quiser ver depois.

        Com um turno em andamento, o pedido entra na fila e vai, junto com o que mais ele
        disser, logo depois da resposta. No fim, a conversa segue aberta por um tempo curto."""
        if not self._busy.acquire(blocking=False):
            self.add_mid_turn(text)
            return ""
        # Enquanto ele trabalha, "para", "cancela" e "pausa" funcionam sem o nome; qualquer
        # outra coisa para ele precisa do nome.
        self.listener.send(f"converse {WORKING_MS}")
        try:
            answer = self._ask(text, wait)
        finally:
            self._busy.release()
            self.stop_recording()
            self._timed("agente", agent=self.agent)
        self.converse(CONVERSE_MS)  # a conversa segue aberta até "perfeito, Atom"
        if self.pending:
            later, self.pending = " ".join(self.pending), []
            return self.ask(later, wait)
        return answer

    def ended_by_hand(self, chat_id: str) -> bool:
        """Ele encerrou o uso do computador com Esc duas vezes?"""
        with contextlib.suppress(Exception):
            return self._api("GET", f"/api/computer/controle/{chat_id}").get("state") == "ended"
        return False

    def stop_recording(self) -> None:
        """O turno acabou (ou foi parado) com uma gravação da tela aberta: fecha e guarda."""
        with contextlib.suppress(Exception):  # sem gravação ou app fechando
            self._api("POST", "/api/computer/gravacao/parar", {})

    def narrate(self, chat_id: str) -> None:
        """Fala as frases novas que o agente escreve entre as ações (o que está fazendo)."""
        try:
            running = self._api("GET", "/api/ai/sessions/status").get("running") or {}
        except Exception:  # noqa: BLE001
            return
        turn = running.get(chat_id) if isinstance(running, dict) else None
        agents = (turn or {}).get("agents") or []
        text = str(agents[0].get("text", "")) if agents else ""
        if len(text) < self.narrated:  # turno novo
            self.narrated = 0
        lines, self.narrated = progress_lines(text, self.narrated)
        if lines and not self.cancelled and not self.final_said:
            self.say(lines[-1])  # atrasou? fala só a mais nova
        self.speak_final(text, finished=False)

    def add_mid_turn(self, text: str) -> None:
        """Fala no meio do turno. O Claude recebe na hora, pela mesa, depois da próxima
        ação dele; para quem não lê a mesa (Antigravity), vai na fila, logo depois."""
        if self.agent == "claude" and self.chat_id:
            try:
                self._api("POST", f"/api/ai/chats/{self.chat_id}/mesa", {"text": text})
            except Exception:  # noqa: BLE001 — o turno acabou de terminar: vai na fila
                pass
            else:
                self.say("Anotei, já passei para ele.")
                return
        self.pending.append(text)
        self.say("Anotei, vai logo depois.")

    def projects(self) -> list[dict[str, Any]]:
        at, cached = self._projects
        if time.monotonic() - at > 600 or not cached:
            with contextlib.suppress(Exception):
                found = self._api("GET", "/api/ai/projects")
                if isinstance(found, list):
                    cached = [p for p in found if isinstance(p, dict) and p.get("id")]
                    self._projects = (time.monotonic(), cached)
        return cached

    def resume_last(self) -> None:
        """Depois de reiniciar: a última conversa falada, se respondeu há menos de meia hora."""
        from datetime import datetime

        with contextlib.suppress(Exception):
            chats = self._api("GET", "/api/ai/chats")
            if not isinstance(chats, list):
                return
            for chat in sorted(chats, key=lambda c: str(c.get("updated", "")), reverse=True):
                if not chat.get("atom"):
                    continue
                age = (
                    datetime.now() - datetime.fromisoformat(str(chat["updated"]))
                ).total_seconds()
                if 0 <= age < FOLLOW_UP_SECONDS:
                    self.chat_id = str(chat["id"])
                    self.chat_project = str(chat.get("project_id") or "")
                    self.answered_at = time.monotonic() - age
                return

    def back_to(self, text: str) -> dict[str, Any] | None:
        """Ele pediu para voltar a uma conversa falada de antes: o pedido entra nela, com
        tudo o que foi dito lá, em vez de abrir outra que não sabe do assunto."""
        if not voice_fast.wants_back(text):
            return None
        try:
            chats = self._api("GET", "/api/ai/chats")
        except Exception:  # noqa: BLE001 — servidor fora: segue como um pedido comum
            return None
        spoken = sorted(
            (c for c in chats if isinstance(c, dict) and c.get("atom")),
            key=lambda c: str(c.get("updated", "")),
            reverse=True,
        )
        target = voice_fast.resume_target(text, spoken, self.chat_id)
        found = next((c for c in spoken if str(c.get("id")) == target), None)
        if not found:
            return None
        self.chat_id = target
        self.chat_project = str(found.get("project_id") or "")
        return {"id": target}

    def picked(self) -> str | None:
        """A conversa escolhida no widget de sessão ("" = uma nova); None = nada escolhido."""
        try:
            got = self._api("POST", "/api/atom/sessao/pegar", {})
        except Exception:  # noqa: BLE001 — servidor fora: segue pela regra de sempre
            return None
        return str(got.get("chat") or "") if got.get("tem") else None

    def project_of(self, chat_id: str) -> str:
        with contextlib.suppress(Exception):
            options = self._api("GET", f"/api/ai/chats/{chat_id}").get("options") or {}
            return str(options.get("project") or "")
        return ""

    def tell_current(self) -> None:
        """Avisa o widget de sessão em que conversa a voz está."""
        with contextlib.suppress(Exception):
            self._api("POST", "/api/atom/sessao/atual", {"chat": self.chat_id})

    def _session(self, text: str) -> dict[str, Any]:
        """A conversa onde o pedido entra: a falada que está aberta (mesmo assunto, pouco
        tempo) ou uma nova, já no projeto de que ele fala."""
        if not self.chat_id and not self.answered_at:
            self.resume_last()
        picked = self.picked()  # o que ele escolheu no widget de sessão do wallpaper
        if picked:
            self.chat_id, self.chat_project = picked, self.project_of(picked)
            return {"id": picked}
        if back := self.back_to(text):  # "volta naquela conversa do onboarding"
            return back
        project = match_project(text, self.projects())
        fresh = picked == "" or any(phrase in _plain(text) for phrase in NEW_CHAT)
        recent = self.chat_id and time.monotonic() - self.answered_at < FOLLOW_UP_SECONDS
        same = not project or not self.chat_project or project == self.chat_project
        if recent and same and not fresh:
            if project and not self.chat_project:  # agora se sabe de que projeto é
                with contextlib.suppress(Exception):
                    now = self._api("GET", f"/api/ai/chats/{self.chat_id}").get("options") or {}
                    options = {**now, "project": project}
                    self._api("PATCH", f"/api/ai/chats/{self.chat_id}", {"options": options})
                self.chat_project = project
            return {"id": self.chat_id}
        options = {**VOICE_OPTIONS, **({"project": project} if project else {})}
        chat = self._api("POST", "/api/ai/chats", {"title": text[:80], "options": options})
        self.chat_project = project
        return chat

    def first(self, chat_id: str, text: str) -> dict[str, Any]:
        """Quem responde primeiro: o modelo rápido. Devolve o que ele disse e se o pedido
        segue para o executor; sem resposta a tempo, segue direto, como era antes."""
        try:
            data = {"texto": text, "chat": chat_id}
            found = self._api("POST", "/api/atom/primeiro", data, timeout=FIRST_SECONDS)
        except Exception:  # noqa: BLE001 — sem o modelo rápido, o executor responde
            return {"fala": "", "repassa": True}
        return found if isinstance(found, dict) else {"fala": "", "repassa": True}

    def _ask(self, text: str, wait: float) -> str:
        try:
            chat = self._session(text)
            self.chat_id = chat["id"]
            self.tell_current()
            first = self.first(chat["id"], text)
            said = str(first.get("fala") or "")
            if said:
                self.say(said)
                if self._heard and "first_ms" not in self._heard:
                    self._heard["first_ms"] = self._since()
                    self._heard["flash_ms"] = first.get("ms")
            if said and first.get("repassa") is False:  # a conversa ele mesmo respondeu
                if self._heard:
                    self._heard["by"] = "flash"
                self.answered_at = time.monotonic()
                return said
            message = {"text": text, "stream": False, "agents": [self.agent], "voice": True}
            if said:
                message["first"] = said
            self._api("POST", f"/api/ai/chats/{chat['id']}/messages", message)
            if self._heard:
                self._heard["session_ms"] = self._since()
        except Exception as error:  # noqa: BLE001
            log.warning("voz: não abri a sessão: %s", error)
            self.say("Não consegui abrir a sessão.")
            return ""
        deadline = time.monotonic() + wait
        self.narrated = 0
        self.final_said = ""
        while time.monotonic() < deadline:
            time.sleep(0.6)  # a resposta falada sai frase a frase, enquanto é escrita
            self.narrate(chat["id"])
            try:
                state = self._api("GET", f"/api/ai/chats/{chat['id']}")
            except Exception:  # noqa: BLE001 — servidor reiniciando: tenta de novo
                continue
            if not state.get("running"):
                answer = next(
                    (
                        m.get("text", "")
                        for m in reversed(state.get("messages", []))
                        if m.get("role") != "user"
                    ),
                    "",
                )
                self.answered_at = time.monotonic()
                if self.cancelled:  # parou a pedido dele: já ouviu "cancelei" ou "pausei"
                    self.cancelled = False
                    return answer
                if self.ended_by_hand(chat["id"]):  # Esc duas vezes: não fala por cima
                    return answer
                spoken_answer = for_speech(answer)
                if self.final_said:  # já falando a resposta: só o que falta
                    self.speak_final(answer, finished=True)
                elif spoken_answer:
                    self.say(spoken_answer)
                return spoken_answer
        return ""
