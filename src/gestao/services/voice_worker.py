"""Ouve o microfone o tempo todo e avisa quando chamam o assistente pelo nome ("Atom").

Roda no Python onde o faster-whisper está instalado (como `whisper_worker.py`), aberto e
lido por `desktop_voice.py`. O modelo fica carregado: nada de abrir um processo e carregar
o modelo a cada frase, que era o que fazia o ditado demorar. O som vem do ffmpeg
(DirectShow) e o detector de voz é o Silero que já vem com o faster-whisper.

    python voice_worker.py [--wake atom] [--mic "Nome do microfone"] [--hint "Aurora, ..."]

Escreve uma linha JSON por acontecimento:
    {"ready": {"device": "cuda", "model": "medium", "mic": "..."}}
    {"wake": true, "text": "o que veio junto"}   chamou pelo nome
    {"wake": true, "text": "...", "early": true} o nome no começo, com a frase ainda em curso
    {"call": true, "apps": ["..."]}              outro programa abriu (ou soltou) o microfone
    {"speech": true}                              começou a falar o pedido
    {"partial": "..."}                            o pedido até aqui (só com a placa de vídeo)
    {"command": "...", "stt_ms": 310, "audio_s": 2.4, "closed": "silencio"}   o pedido inteiro,
                                                  quanto custou transcrever e o que fechou a
                                                  frase (silencio, texto parado ou teto)
    {"timeout": true}                             chamou e não pediu nada
    {"error": "..."}
Lê linhas na entrada: "converse <ms>" (conversa: cada fala vira pedido, sem o nome,
até lá; o pedido sai com "free": true), "listen" (ouvir um pedido sem o nome, para um atalho),
"mute <ms>" (não ouvir enquanto o próprio assistente fala), "talk 1" / "talk 0" (a tecla
de falar desceu ou subiu: grava do começo ao fim, sem o nome, e o pedido sai com
"closed": "tecla"; um toque curto sai como {"tap": true}) e "quit".

As funções de texto (wake_split, normalize) não dependem de nada instalado e têm teste.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import unicodedata

RATE = 16000
FRAME = 512  # 32 ms, o passo do Silero
PREROLL = 10  # quadros antes da fala que entram junto (o começo da palavra)
START_PROB = 0.45
END_PROB = 0.3
# Ganho automático (_Gain): quem fala baixo ou longe do microfone chega ao detector e ao
# Whisper no nível de quem fala perto. Alvo é o RMS de uma fala normal; o teto evita
# transformar o chiado da sala em "fala".
GAIN_TARGET = 0.06
GAIN_MAX = 12.0
GAIN_FLOOR = 0.003  # abaixo disso é silêncio: o ganho para de subir
WAKE_SILENCE = 0.55  # segundos de silêncio que fecham a frase do nome
COMMAND_SILENCE = 0.9  # o pedido aceita pausas maiores
MAX_WAKE_SECONDS = 12.0
MAX_COMMAND_SECONDS = 15.0
# Quando parar de ouvir. A TV, outra pessoa ou o ventilador deixam o detector de voz
# ligado e o pedido não fechava nunca (até o teto). Três sinais fecham:
# - silêncio de verdade (o detector de voz abaixo de END_PROB);
# - volume bem abaixo do da própria fala dele (quem fala é quem está perto do microfone;
#   o resto da sala chega mais baixo): abaixo de QUIET_RATIO do pico da frase;
# - o texto parou de mudar: duas transcrições parciais iguais seguidas (só na placa de
#   vídeo, que faz as parciais).
# Um quadro alto isolado (um estalo) não zera a contagem do silêncio, só desconta.
QUIET_RATIO = 0.22
# Com o PC tocando som (uma chamada, um vídeo), o que vem da caixa chega ao microfone mais
# baixo que a voz de quem está na frente dele: abaixo de 45% do pico da frase já não é ele.
QUIET_RATIO_PLAYING = 0.45
MAX_KEY_SECONDS = 60.0  # o máximo de um pedido com a tecla presa
KEY_TAIL = 0.3  # depois de soltar a tecla, ainda entra o fim da última palavra
KEY_TAP = 0.4  # tecla solta antes disso é um toque: abre a escuta de um pedido
KEY_MIN = 0.7  # menos que isto não dá tempo de dizer um pedido
# O volume da voz dele, aprendido de quando fala com a tecla presa (aí é ele, com certeza).
# Um "chamado" que chega abaixo de 35% disso é outra pessoa, a chamada ou a TV.
FAR_RATIO = 0.35
EARLY_WAKE = 1.4  # segundos de fala para conferir o nome antes de a frase acabar
PEAK_DECAY = 0.997  # o pico da frase cai devagar, para seguir quem baixa a voz
BLIP_PENALTY = 3  # quadros de silêncio que um quadro alto desconta
COMMAND_WAIT = 8.0  # depois do nome, quanto espera o pedido começar
PARTIAL_EVERY = 0.8
_NOT_WAKE = {
    "ultra",
    "outra",
    "outro",
    "altar",
    "astro",
    "atomo",
    "atomos",
    "atoms",
}  # palavras de verdade, perto do nome
_LEADS = {"ei", "eis", "hei", "oi", "hey", "ok", "okay", "e", "o", "a", "fala", "ola"}


def normalize(text: str) -> str:
    """Sem acento, minúsculo, só letras, números e espaço."""
    bare = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]+", " ", bare.lower()).strip()


def _distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def _is_wake(word: str, wake: str) -> bool:
    if len(word) < 4 or word in _NOT_WAKE:
        return False
    return _distance(word, wake) <= (1 if len(wake) <= 4 else 2)


def _is_pair(pair: str, wake: str) -> bool:
    return pair == wake if len(wake) <= 4 else _is_wake(pair, wake)


def wake_split(text: str, wake: str = "atom") -> tuple[bool, str]:
    """O nome no começo da frase ("Atom, abre o mapa", "Ei Átom...")? Devolve se chamou
    e o resto da frase, como foi dito. O whisper escreve o nome de vários jeitos (Aton,
    Atam), então vale uma diferença de uma letra, ou de duas num nome comprido. Em duas
    palavras ("A Tom"), um nome curto tem de bater inteiro: "o tom da música" não chama."""
    wake = normalize(wake).replace(" ", "")
    words = list(re.finditer(r"\S+", text))
    for index, match in enumerate(words[:4]):
        word = normalize(match.group())
        pair = word + normalize(words[index + 1].group()) if index + 1 < len(words) else ""
        if _is_wake(word, wake) or (pair and _is_pair(pair, wake) and len(word) < len(wake)):
            end = words[index + 1].end() if pair and not _is_wake(word, wake) else match.end()
            rest = text[end:].lstrip(" ,.!?;:-–—")
            return True, rest.strip()
        if word not in _LEADS:
            return False, ""
    return False, ""


def name_inserted(
    rest: str, plain: str, seconds: float, strict: bool = False, wake: str = "atom"
) -> bool:
    """O nome foi posto pela palavra-chave, e não dito? `rest` é o que veio depois do nome
    na transcrição com a palavra-chave; `plain` é o mesmo áudio transcrito sem ela.

    Quando o nome é invenção, as duas transcrições começam pelas mesmas palavras: não havia
    nada antes do resto. Só o nome numa fala longa também é invenção (chamar leva menos de
    2 segundos). Isso não derruba nenhum chamado de verdade (137 de 137 na medição).

    `strict` é para reagir antes de a frase acabar, onde errar custa mais: exige que o
    resto apareça depois de alguma coisa (o nome torto, "Utrung", "Altron"). Derruba 3 em
    cada 10 chamados de verdade, que então são atendidos no fim da frase, como antes."""
    after, alone = normalize(rest).split(), normalize(plain).split()
    if not after:
        if seconds > 2.5 or (strict and len(alone) > 2):
            return True
        return bool(alone) and not name_like(alone[:3], wake)  # sem nada para comparar, vale
    start = "".join(after[:2])[:10]  # colado: "por que" e "porque" são a mesma coisa
    for skipped in range(1, min(4, len(alone)) + 1):  # o nome torto ocupa de 1 a 4 palavras
        if "".join(alone[skipped:]).startswith(start):
            # Havia alguma coisa antes do resto: só vale se soa como o nome.
            return not name_like(alone[:skipped], wake)
    if strict or "".join(alone).startswith(start):
        return True
    return not name_like(alone[:3], wake)  # frase diferente: o começo tem de soar como o nome


# Palavras comuns que soam como o nome e que a palavra-chave transforma nele.
_NOT_THE_NAME = frozenset(
    {"outro", "outra", "outros", "outras", "quatro", "dentro", "centro", "entre", "entra"}
    | {"entrou", "entro", "encontro", "contra", "metro", "litro", "nosso", "nossa"}
    | {"teatro", "registro"}
)


def name_like(words: list[str], wake: str = "atom") -> bool:
    """Estas palavras, do começo da transcrição sem a palavra-chave, soam como o nome?
    Sem ela o whisper escreve "Atom" como "Aton", "Atam", "Atum" ou "A Tom", e um nome
    com "tr" no meio como "Altron" ou "O tronco". "Outro dois em Michigan" não é chamado."""
    from difflib import SequenceMatcher

    spoken, words = words, [w for w in words if w not in _LEADS]
    if not words or words[-1] in _NOT_THE_NAME or words[0] in _NOT_THE_NAME:
        return False
    joined = "".join(words)
    if "tr" in wake and re.search(r"[ua]l?tr[aou]|tr[ou]n", joined):
        return True
    # Num nome curto o artigo faz parte do som: "A ton" é "Atom".
    heard = (joined, "".join(spoken)) if len(wake) <= 4 else (joined,)
    return any(SequenceMatcher(None, h[: len(wake) + 2], wake).ratio() >= 0.6 for h in heard)


def his_level(known: float, heard: float) -> float:
    """O volume de referência da voz dele, atualizado com uma fala que é dele com certeza."""
    return heard if not known else 0.7 * known + 0.3 * heard


def too_far(peak: float, known: float) -> bool:
    """Esta fala está baixa demais para ser ele chamando? Sem referência ainda: não."""
    return bool(known) and peak < known * FAR_RATIO


def name_loop(rest: str, wake: str = "atom") -> bool:
    """O que veio depois do nome é só o nome de novo ("Atom Atom Atom")? Ninguém
    chama assim: é o whisper em laço no barulho, e não um chamado."""
    wake = normalize(wake).replace(" ", "")
    words = normalize(rest).split()
    return bool(words) and all(_is_wake(word, wake) for word in words)


# -- o que precisa do faster-whisper (só no processo de verdade) ---------------------------


def key_loop(capture, control: dict, transcribe, wake: str = "atom", hint: str = "") -> None:
    """Só a tecla de falar, o modo de quando o "Ouvir pelo nome" está desligado: o que chega
    do microfone é jogado fora, menos enquanto a tecla está presa (e um terço de segundo
    antes, para não comer o começo da primeira palavra). Nada é transcrito fora dela.

    O microfone fica aberto de propósito: abrir ao apertar leva mais de um segundo, e o
    começo do pedido se perdia. `transcribe(áudio)` devolve o texto; `control` é o
    dicionário que a entrada padrão preenche."""
    from collections import deque

    import numpy as np

    recent: deque = deque(maxlen=10)  # 0,3 s
    gain = _Gain()
    frames: list = []
    peak = release_at = began = next_level = 0.0
    while not control["quit"]:
        raw = capture.stdout.read(FRAME * 4)
        if len(raw) < FRAME * 4:
            _say({"error": "o microfone parou"})
            return
        pcm = np.frombuffer(raw, dtype=np.float32)
        now = time.monotonic()
        if not began:
            recent.append(gain(pcm))
            if not (control["talk"] or control["pressed"]):
                continue
            control["pressed"] = False
            began, frames, peak, release_at = now, list(recent), 0.0, 0.0
            _say({"speech": True, "key": True})
            continue
        rms = float(np.sqrt(np.mean(pcm * pcm)))
        peak = max(peak, rms)
        if now >= next_level:  # o volume, para a tela reagir à voz enquanto a tecla está presa
            next_level = now + LEVEL_EVERY
            _say({"level": round(min(1.0, rms**0.5 * 2.2), 2)})
        frames.append(gain(pcm))
        if control["talk"] and now - began < MAX_KEY_SECONDS:
            continue
        control["talk"] = False  # soltou, ou passou do máximo
        if not release_at:
            release_at = now + KEY_TAIL  # ainda entra o fim da última palavra
            continue
        if now < release_at:
            continue
        held, began = now - began - KEY_TAIL, 0.0
        recent.clear()
        if held < KEY_TAP:
            _say({"tap": True})
            continue
        if held < KEY_MIN or peak < GAIN_FLOOR * 2:  # curto demais, ou segurou e não falou
            _say({"timeout": True})
            continue
        started = time.monotonic()
        heard = transcribe(np.concatenate(frames))
        called, rest = wake_split(heard, wake)
        text = rest if called else heard
        if not text or echoes_hints(heard, hint):  # no silêncio o whisper repete as dicas
            _say({"timeout": True})
            continue
        _say(
            {
                "command": text,
                "stt_ms": int((time.monotonic() - started) * 1000),
                "audio_s": round(len(frames) * FRAME / RATE, 1),
                "closed": "tecla",
            }
        )


LEVEL_EVERY = 0.08  # segundos entre dois avisos de volume


def _say(event: dict) -> None:
    sys.stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _first_mic() -> str:
    import shutil
    import subprocess

    listing = subprocess.run(
        [
            shutil.which("ffmpeg") or "ffmpeg",
            "-hide_banner",
            "-list_devices",
            "true",
            "-f",
            "dshow",
            "-i",
            "x",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stderr
    found = re.findall(r'"([^"]+)" \(audio\)', listing)
    if not found:
        raise RuntimeError("nenhum microfone encontrado")
    return found[0]


def _nvidia_dlls() -> list[str]:
    """As pastas das DLLs da NVIDIA que o pip instala (nvidia-cublas-cu12, nvidia-cudnn-cu12)
    no site-packages. O Windows não procura DLL ali: sem isto o modelo na placa falha com
    "cublas64_12.dll not found" e a voz cai para o processador, bem mais lenta."""
    import os
    import site

    folders = []
    for base in [*site.getsitepackages(), site.getusersitepackages()]:
        for lib in ("cublas", "cudnn", "cuda_nvrtc", "cuda_runtime"):
            folder = os.path.join(base, "nvidia", lib, "bin")
            if os.path.isdir(folder) and folder not in folders:
                folders.append(folder)
    for folder in folders:
        os.add_dll_directory(folder)
    if folders:  # o CTranslate2 carrega algumas pelo PATH, não pelas pastas acima
        os.environ["PATH"] = os.pathsep.join([*folders, os.environ.get("PATH", "")])
    return folders


def _load(device: str, wake: str):
    import numpy as np

    if device != "cpu" and sys.platform == "win32":
        _nvidia_dlls()
    from faster_whisper import WhisperModel

    tries = [("cuda", "medium", "float16"), ("cpu", "small", "int8")]
    if device == "cpu":
        tries = tries[1:]
    for where, name, kind in tries:
        try:
            model = WhisperModel(name, device=where, compute_type=kind, cpu_threads=4)
            list(model.transcribe(np.zeros(RATE // 2, dtype=np.float32), language="pt")[0])
            return model, where, name
        except Exception as error:  # noqa: BLE001 — sem a placa (ou sem as DLLs dela): processador
            if where == "cpu":
                raise
            _say({"note": f"placa de vídeo indisponível ({error}); usando o processador"})
    raise RuntimeError("sem modelo")


class _Gain:
    """Ganho automático quadro a quadro: o nível da fala sobe rápido quando alguém fala
    mais alto e desce devagar (uns 10 s) nas pausas, para o ganho não pular entre uma
    palavra e outra."""

    def __init__(self) -> None:
        self.level = GAIN_TARGET

    def __call__(self, frame):
        import numpy as np

        rms = float(np.sqrt(np.mean(frame * frame))) if len(frame) else 0.0
        rate = 0.3 if rms > self.level else 0.003
        self.level += (max(rms, GAIN_FLOOR) - self.level) * rate
        gain = min(GAIN_MAX, max(1.0, GAIN_TARGET / max(self.level, GAIN_FLOOR)))
        return np.clip(frame * gain, -1.0, 1.0).astype(np.float32)


def is_quiet(prob: float, rms: float, peak: float, ratio: float = QUIET_RATIO) -> bool:
    """Um quadro conta como silêncio: sem voz, ou bem mais baixo que a fala da pessoa."""
    return prob < END_PROB or (peak > GAIN_FLOOR and rms < peak * ratio)


_MIC_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
)
_OWN_CAPTURE = ("ffmpeg", "python")  # quem ouve pelo próprio assistente


def mic_users(entries: list[tuple[str, int]]) -> list[str]:
    """Os outros programas com o microfone aberto agora (uma chamada no WhatsApp, no Meet,
    uma gravação). `entries` são (nome, LastUsedTimeStop) do registro do Windows: zero
    quer dizer em uso."""
    return [
        name
        for name, stopped in entries
        if stopped == 0 and not any(own in name.lower() for own in _OWN_CAPTURE)
    ]


def _mic_entries() -> list[tuple[str, int]]:  # pragma: no cover - só no Windows
    """O que o Windows guarda de cada programa que já usou o microfone."""
    import winreg

    found: list[tuple[str, int]] = []

    def walk(path: str, deep: bool) -> None:
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return
        index = 0
        while True:
            try:
                name = winreg.EnumKey(key, index)
            except OSError:
                return
            index += 1
            try:
                with winreg.OpenKey(key, name) as sub:
                    found.append((name, int(winreg.QueryValueEx(sub, "LastUsedTimeStop")[0])))
            except OSError:
                if deep:  # "NonPackaged": os programas comuns ficam um nível abaixo
                    walk(path + "\\" + name, False)

    walk(_MIC_KEY, True)
    return found


class CallWatch:
    """Há uma chamada em curso? Olha de 2 em 2 segundos quem mais está com o microfone."""

    def __init__(self, read=None, every: float = 2.0) -> None:
        self.read = read or _mic_entries
        self.every = every
        self.at = -1e9
        self.users: list[str] = []

    def __call__(self, now: float) -> bool:
        if now - self.at >= self.every:
            self.at = now
            try:
                self.users = mic_users(self.read())
            except Exception:  # noqa: BLE001 — sem registro: segue como se não houvesse
                self.users = []
        return bool(self.users)


def next_quiet(quiet: int, silent: bool) -> int:
    """A contagem de quadros de silêncio: sobe no silêncio, desconta um pouco no som."""
    return quiet + 1 if silent else max(0, quiet - BLIP_PENALTY)


def settled(partials: list[str]) -> bool:
    """O texto parou de mudar: as duas últimas parciais iguais (e não vazias)."""
    return (
        len(partials) >= 2
        and bool(partials[-1])
        and normalize(partials[-1]) == normalize(partials[-2])
    )


def loud(audio):
    """A frase inteira no mesmo volume antes do Whisper: o pico (sem os estalos) em 0,6."""
    import numpy as np

    if not len(audio):
        return audio
    peak = float(np.percentile(np.abs(audio), 99.5))
    if peak <= 1e-4:
        return audio
    return np.clip(audio * min(20.0, 0.6 / peak), -1.0, 1.0).astype(np.float32)


class _Vad:
    """O Silero quadro a quadro, guardando o estado entre um e outro."""

    def __init__(self) -> None:
        import numpy as np
        from faster_whisper.vad import get_vad_model

        self.np = np
        self.session = get_vad_model().session
        self.h = np.zeros((1, 1, 128), dtype="float32")
        self.c = np.zeros((1, 1, 128), dtype="float32")
        self.context = np.zeros(64, dtype="float32")

    def __call__(self, frame) -> float:
        batch = self.np.concatenate([self.context, frame])[None, :]
        out, self.h, self.c = self.session.run(None, {"input": batch, "h": self.h, "c": self.c})
        self.context = frame[-64:]
        return float(out.reshape(-1)[0])


def echoes_hints(text: str, hints: str) -> bool:
    """A transcrição é só a lista de nomes da dica, repetida pelo whisper no silêncio ou
    no barulho (e não um pedido que cita um projeto)?"""

    def plain(t: str) -> list[str]:
        bare = "".join(
            c for c in unicodedata.normalize("NFKD", t.lower()) if not unicodedata.combining(c)
        )
        return re.findall(r"\w+", bare)

    words = plain(text)
    known = set(plain(hints))
    if len(words) < 3 or not known:
        return False
    return sum(w in known for w in words) / len(words) >= 0.8


PLAYBACK_LEVEL = 0.02  # pico de saída acima disso: o PC está tocando algo
PLAYBACK_HOLD = 0.4  # e conta como tocando até esse tanto depois do último pico (s)


def _peak_reader():  # pragma: no cover - só no Windows, com áudio de verdade
    """Lê o pico do que a saída de som padrão está tocando agora (0 a 1), pelo medidor do
    Windows. Sem comtypes ou sem saída: None."""
    import ctypes

    import comtypes
    from comtypes import CLSCTX_ALL, COMMETHOD, GUID, HRESULT, IUnknown

    class IAudioMeterInformation(IUnknown):
        _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
        _methods_ = [
            COMMETHOD(
                [], HRESULT, "GetPeakValue", (["out"], ctypes.POINTER(ctypes.c_float), "peak")
            )
        ]

    class IMMDevice(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [
            COMMETHOD(
                [],
                HRESULT,
                "Activate",
                (["in"], ctypes.POINTER(GUID), "iid"),
                (["in"], ctypes.c_uint, "ctx"),
                (["in"], ctypes.c_void_p, "params"),
                (["out"], ctypes.POINTER(ctypes.POINTER(IUnknown)), "out"),
            )
        ]

    class IMMDeviceEnumerator(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [
            COMMETHOD(
                [],
                HRESULT,
                "EnumAudioEndpoints",
                (["in"], ctypes.c_uint, "flow"),
                (["in"], ctypes.c_uint, "mask"),
                (["out"], ctypes.POINTER(ctypes.c_void_p), "devices"),
            ),
            COMMETHOD(
                [],
                HRESULT,
                "GetDefaultAudioEndpoint",
                (["in"], ctypes.c_uint, "flow"),
                (["in"], ctypes.c_uint, "role"),
                (["out"], ctypes.POINTER(ctypes.POINTER(IMMDevice)), "device"),
            ),
        ]

    comtypes.CoInitialize()
    enumerator = comtypes.CoCreateInstance(
        GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), IMMDeviceEnumerator, CLSCTX_ALL
    )
    device = enumerator.GetDefaultAudioEndpoint(0, 1)  # saída, multimídia
    meter = device.Activate(ctypes.byref(IAudioMeterInformation._iid_), CLSCTX_ALL, None)
    return meter.QueryInterface(IAudioMeterInformation).GetPeakValue


class Playback:
    """Se o PC está tocando som (vídeo, música, chamada): o que o microfone pega nessa
    hora pode ser o próprio PC, não o usuário. Mede o pico da saída num fio à parte e
    troca de saída sozinho (fone, caixa) a cada 10 s. Sem medidor, nunca diz que toca."""

    def __init__(self) -> None:
        self.last_loud = 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def playing(self, now: float) -> bool:
        return now - self.last_loud < PLAYBACK_HOLD

    def _run(self) -> None:  # pragma: no cover - áudio de verdade
        read, since = None, 0.0
        while True:
            now = time.monotonic()
            try:
                if read is None or now - since > 10:
                    read, since = _peak_reader(), now
                if read() > PLAYBACK_LEVEL:
                    self.last_loud = time.monotonic()
            except Exception:  # noqa: BLE001 — sem saída de som ou sem comtypes
                read = None
                time.sleep(5)
            time.sleep(0.05)


def main(argv: list[str]) -> None:
    import argparse
    import shutil
    import subprocess

    import numpy as np

    parser = argparse.ArgumentParser()
    parser.add_argument("--wake", default="atom")
    parser.add_argument("--mic", default="")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--hint", default="")  # nomes que aparecem nos pedidos (projetos, pessoas)
    parser.add_argument("--file", default="")  # para testar: um áudio no lugar do microfone
    parser.add_argument("--key-only", action="store_true")  # só a tecla: nada de ouvir a sala
    parser.add_argument("--pc-sound", action="store_true")  # para testar: o PC tocando som
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    model, device, name = _load(args.device, args.wake)
    mic = args.file or args.mic or _first_mic()
    source = (
        ["-re", "-i", args.file]
        if args.file
        else ["-f", "dshow", "-audio_buffer_size", "40", "-i", f"audio={mic}"]
    )

    def open_capture():
        return subprocess.Popen(
            [
                shutil.which("ffmpeg") or "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                *source,
                "-ac",
                "1",
                "-ar",
                str(RATE),
                "-f",
                "f32le",
                "-",
            ],
            stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    capture = open_capture()
    _say({"ready": {"device": device, "model": name, "mic": mic, "key_only": args.key_only}})
    hot = args.wake.capitalize()
    # O nome vai só como palavra-chave (hotwords), nunca no prompt. No prompt, o whisper
    # escrevia o nome em qualquer barulho que passasse pelo detector de voz: 15 de 18
    # trechos de puro ruído acordavam o assistente; sem ele, nenhum, e o chamado de verdade
    # é reconhecido igual (medido em 19/12 com 72 chamadas sintéticas).
    hints = args.hint.strip()

    def text_of(audio, prompt: str = "", bias: bool = True) -> str:
        segments, _ = model.transcribe(
            loud(audio),
            language="pt",
            beam_size=1,
            hotwords=hot if bias else None,
            initial_prompt=prompt or None,
            condition_on_previous_text=False,
            without_timestamps=True,
            vad_filter=False,
        )
        return "".join(segment.text for segment in segments).strip()

    def called_in(audio, prompt: str = "", strict: bool = False) -> tuple[bool, str]:
        """O nome no começo deste áudio, conferido: a palavra-chave que ajuda a ouvir o
        nome também o escreve em fala de outra pessoa, então quando ele aparece o áudio é
        transcrito de novo sem ela (`name_inserted`)."""
        heard = text_of(audio, prompt)
        called, rest = wake_split(heard, args.wake)
        if not called:
            return False, ""
        plain = text_of(audio, prompt, bias=False)
        seen.update(heard=heard[:80], plain=plain[:80])
        if name_inserted(rest, plain, len(audio) / RATE, strict, args.wake):
            return False, ""
        return called, rest

    seen = {"heard": "", "plain": ""}  # as duas transcrições do último chamado aceito

    control = {
        "listen": False,
        "mute_until": 0.0,
        "converse_until": 0.0,
        "quit": False,
        "talk": False,
        "pressed": False,
        "capture": capture,
    }

    def read_control() -> None:
        for line in sys.stdin:
            word, _, value = line.strip().partition(" ")
            if word == "listen":
                control["listen"] = True
            elif word == "mute":
                control["mute_until"] = time.monotonic() + int(value or 0) / 1000
            elif word == "converse":
                control["converse_until"] = time.monotonic() + int(value or 0) / 1000
            elif word == "talk":
                control["talk"] = value == "1"
                # A descida fica anotada: um toque que desce e sobe enquanto a escuta
                # está transcrevendo não se perde.
                control["pressed"] = control["pressed"] or value == "1"
            elif word == "quit":
                control["quit"] = True
                if control["capture"] is not None:
                    control["capture"].kill()
                return

    threading.Thread(target=read_control, daemon=True).start()
    if args.key_only:
        key_loop(capture, control, lambda audio: text_of(audio, hints), args.wake, args.hint)
        return
    vad = _Vad()
    gain = _Gain()

    recent: list = []  # os últimos quadros, para o começo da fala
    speech: list = []
    talking = False
    quiet = 0
    peak = 0.0  # o volume da fala desta frase (sem o ganho automático)
    partials: list[str] = []
    awaiting_until = 0.0  # ouvindo um pedido (depois do nome ou do atalho) até esse instante
    next_partial = 0.0  # quando cabe a próxima parcial
    talk_command = talk_free = False  # como a frase em curso começou
    pc_sound = False  # o PC tocou som durante a frase em curso
    playback = Playback()
    if args.pc_sound:
        playback.playing = lambda now: True
    in_call = CallWatch()
    checked = promoted = False  # o nome já foi procurado no começo desta frase? achou?
    call_now = False
    by_key = False  # gravando porque a tecla de falar está presa
    key_at = release_at = key_peak = 0.0
    next_level = 0.0  # quando cabe o próximo aviso de volume (a onda de voz do wallpaper)
    voice_level = 0.0  # o volume da voz dele (ver FAR_RATIO)
    while not control["quit"]:
        raw = capture.stdout.read(FRAME * 4)
        if len(raw) < FRAME * 4:
            _say({"error": "o microfone parou"})
            return
        pcm = np.frombuffer(raw, dtype=np.float32)
        rms = float(np.sqrt(np.mean(pcm * pcm)))
        frame = gain(pcm)
        now = time.monotonic()
        if now >= next_level and (by_key or (talking and talk_command) or now < awaiting_until):
            # Só enquanto ouve um pedido: o volume do microfone, para a tela reagir à voz.
            next_level = now + LEVEL_EVERY
            _say({"level": round(min(1.0, rms**0.5 * 2.2), 2)})
        if control["listen"]:
            control["listen"] = False
            awaiting_until = now + COMMAND_WAIT
        if (control["talk"] or control["pressed"]) and not by_key:
            control["pressed"] = False
            # Tecla presa: grava já, sem detector de voz, sem o nome e sem esperar silêncio.
            # O que estava sendo ouvido da sala é largado.
            by_key, key_at, release_at, key_peak = True, now, 0.0, rms
            talking, speech, partials = False, list(recent), []
            awaiting_until, next_partial = 0.0, now + PARTIAL_EVERY
            control["mute_until"] = 0.0
            _say({"speech": True, "key": True})
        if by_key:
            speech.append(frame)
            key_peak = max(key_peak, rms)
            seconds = len(speech) * FRAME / RATE
            if control["talk"] and seconds < MAX_KEY_SECONDS:
                if device == "cuda" and now >= next_partial and seconds > 1:
                    began = time.monotonic()
                    partial = text_of(np.concatenate(speech))
                    next_partial = time.monotonic() + max(
                        PARTIAL_EVERY, 2 * (time.monotonic() - began)
                    )
                    if partial:
                        _say({"partial": partial})
                continue
            if control["talk"]:  # passou do máximo com a tecla ainda presa: fecha aqui
                control["talk"] = False
            elif not release_at:
                release_at = now + KEY_TAIL
                continue
            elif now < release_at:
                continue
            by_key = False
            recent.clear()
            if now - key_at < KEY_TAP + KEY_TAIL:
                _say({"tap": True})
                continue
            if key_peak < GAIN_FLOOR * 2:  # segurou e não falou: o whisper inventaria algo
                _say({"timeout": True})
                continue
            started = time.monotonic()
            heard = text_of(np.concatenate(speech), hints)
            called, rest = wake_split(heard, args.wake)
            text = rest if called else heard
            if text:
                voice_level = his_level(voice_level, key_peak)
            if text and not echoes_hints(heard, args.hint):
                _say(
                    {
                        "command": text,
                        "stt_ms": int((time.monotonic() - started) * 1000),
                        "audio_s": round(seconds, 1),
                        "closed": "tecla",
                    }
                )
            else:
                _say({"timeout": True})
            continue
        if now < control["mute_until"]:
            recent.clear()
            continue
        # Em chamada (outro programa com o microfone), o que ele fala é para a outra pessoa:
        # só o nome abre um pedido, nunca a conversa aberta.
        if in_call(now) != call_now:
            call_now = not call_now
            _say({"call": call_now, "apps": in_call.users[:3]})
        conversing = now < control["converse_until"] and not call_now
        command = talk_command if talking else (now < awaiting_until or conversing)
        prob = vad(frame)
        if not talking:
            recent.append(frame)
            del recent[:-PREROLL]
            if prob >= START_PROB:
                talking, quiet, speech = True, 0, list(recent)
                peak, partials = rms, []
                talk_command, talk_free = command, command and now >= awaiting_until
                pc_sound = playback.playing(now)
                checked = promoted = False
                if command:
                    _say({"speech": True})
            elif awaiting_until and now > awaiting_until:
                awaiting_until = 0.0
                _say({"timeout": True})
            continue
        speech.append(frame)
        pc_sound = pc_sound or playback.playing(now)
        if prob >= START_PROB:
            peak = max(peak * PEAK_DECAY, rms)
        ratio = QUIET_RATIO_PLAYING if playback.playing(now) else QUIET_RATIO
        quiet = next_quiet(quiet, is_quiet(prob, rms, peak, ratio))
        seconds = len(speech) * FRAME / RATE
        if not command and not checked and device == "cuda" and seconds >= EARLY_WAKE:
            if too_far(peak, voice_level):
                checked = True
                continue
            # O nome no começo: reage já, sem esperar ele terminar a frase, e passa a
            # ouvir como pedido (parciais na tela, fecha quando o texto para).
            checked = True
            called, rest = called_in(np.concatenate(speech), strict=True)
            if called and not name_loop(rest, args.wake):
                promoted = talk_command = command = True
                talk_free = False
                next_partial = now + PARTIAL_EVERY
                _say({"wake": True, "text": rest, "early": True, **seen})
        limit = MAX_COMMAND_SECONDS if command else MAX_WAKE_SECONDS
        silence = (COMMAND_SILENCE if command else WAKE_SILENCE) * RATE / FRAME
        if command and device == "cuda" and now >= next_partial and seconds > 1:
            # A parcial transcreve a frase inteira até aqui, e fica mais cara a cada segundo.
            # Sem este freio, numa frase longa (uma chamada ao fundo) a escuta passava mais
            # tempo transcrevendo que ouvindo e respondia dezenas de segundos atrasada.
            began = time.monotonic()
            partial = text_of(np.concatenate(speech))
            next_partial = time.monotonic() + max(PARTIAL_EVERY, 2 * (time.monotonic() - began))
            partials.append(partial)
            if partial:
                _say({"partial": partial})
        done_talking = command and seconds > 2 and quiet > silence / 3 and settled(partials)
        if quiet < silence and seconds < limit and not done_talking:
            continue
        talking = False
        audio = np.concatenate(speech)
        if command:
            awaiting_until = 0.0
            started = time.monotonic()
            heard = text_of(audio, hints)
            # Quanto custou ouvir: para o registro de tempos (voz-tempos.jsonl).
            cost = {
                "stt_ms": int((time.monotonic() - started) * 1000),
                "audio_s": round(seconds, 1),
                "closed": "texto" if done_talking else "teto" if seconds >= limit else "silencio",
            }
            if echoes_hints(heard, args.hint):
                continue
            called, rest = wake_split(heard, args.wake)
            text = rest if called else heard
            if promoted and (
                not called
                or name_inserted(rest, text_of(audio, hints, bias=False), seconds, wake=args.wake)
            ):
                # o nome era engano do começo cortado, ou invenção da palavra-chave
                _say({"timeout": True})
                continue
            if promoted and len(text.split()) < 2:  # só chamou: agora espera o pedido
                _say({"wake": True, "text": text, **seen})
                awaiting_until = time.monotonic() + COMMAND_WAIT
                continue
            if talk_free and pc_sound and not called:
                continue  # sem o nome e com o PC tocando: pode ser o vídeo, não ele
            if text:
                _say({"command": text, **cost, **({"free": True} if talk_free else {})})
            elif not talk_free:
                _say({"timeout": True})
            continue
        # Sem pedido em curso: só interessa se começou pelo nome. Frase longa: confere o
        # começo antes de transcrever tudo (quem conversa na sala não pesa na máquina).
        if too_far(peak, voice_level):
            continue
        head = audio[: int(RATE * 2.5)] if seconds > 4 else audio
        called, rest = called_in(head)
        if not called or name_loop(rest, args.wake):
            continue
        if head is not audio:
            called, rest = called_in(audio, hints)
            if not called:  # o nome só apareceu no começo cortado: não era chamado
                continue
        if echoes_hints(rest, args.hint):
            rest = ""
        _say({"wake": True, "text": rest, **seen})
        if len(rest.split()) >= 2:
            _say({"command": rest})
        else:
            awaiting_until = time.monotonic() + COMMAND_WAIT


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as error:  # noqa: BLE001 — o app mostra o motivo
        _say({"error": str(error)})
        sys.exit(1)
