"""A mesa de trabalho do Atom: o painel do wallpaper que o agente monta ao vivo.

O agente da conversa (Claude ou Antigravity, pelas ferramentas `painel_*`) põe cartões no
painel, com os mesmos visuais da explicação (gráfico, número, linha do tempo, 3D,
desenho), marca o que está fazendo e o que terminou, abre um cartão grande e limpa. O
wallpaper acompanha pela versão (`snapshot`) e redesenha só o que mudou: o usuário vê o
trabalho acontecer, como numa mesa.

O caminho de volta também existe: o que o usuário faz no painel (abrir, detalhar,
descartar um cartão) vira um evento que o agente lê com `painel_ler`.

Fica em memória: é o painel desta execução do app, não um registro.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from gestao.services import explain

STATES = {"fazendo", "feito", "erro", ""}
MAX_EVENTS = 40


class Panel:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.version = 0
        self.state: dict[str, Any] = self._empty()
        self._events: list[dict[str, Any]] = []
        self._seq = 0  # número do último evento
        self._read = 0  # até qual evento o agente já leu

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {"titulo": "", "caixas": [], "ligacoes": [], "marcas": {}, "foco": "", "quem": ""}

    def _bump(self) -> dict[str, Any]:
        self.version += 1
        return self.snapshot()

    def snapshot(self) -> dict[str, Any]:
        return {"versao": self.version, **json.loads(json.dumps(self.state))}

    def show(
        self,
        titulo: str,
        caixas: list[Any],
        ligacoes: list[Any] | None = None,
        acrescentar: bool = False,
        quem: str = "",
        icons: set[str] | None = None,
    ) -> dict[str, Any]:
        """Põe cartões no painel; com `acrescentar`, junta aos que já estão (mesmo id
        substitui o cartão). As regras são as da explicação (explain.parse)."""
        with self._lock:
            before = self.state["caixas"] if acrescentar else []
            before_links = self.state["ligacoes"] if acrescentar else []
            fresh = {b.get("id") for b in caixas if isinstance(b, dict)}
            boxes = [b for b in before if b["id"] not in fresh] + list(caixas)
            parsed = explain.parse(
                json.dumps(
                    {
                        "titulo": titulo or self.state["titulo"] or "Mesa de trabalho",
                        "caixas": boxes,
                        "ligacoes": [*before_links, *(ligacoes or [])],
                    }
                ),
                icons,
                limit=24,
                keep_unlinked=True,
            )
            if not parsed["caixas"]:
                raise ValueError("Nenhum cartão válido: cada um precisa de pelo menos um título.")
            ids = {b["id"] for b in parsed["caixas"]}
            marks = (
                {k: v for k, v in self.state["marcas"].items() if k in ids} if acrescentar else {}
            )
            self.state = {
                "titulo": parsed["titulo"],
                "caixas": parsed["caixas"],
                "ligacoes": parsed["ligacoes"],
                "marcas": marks,
                "foco": self.state["foco"] if acrescentar and self.state["foco"] in ids else "",
                "quem": quem or self.state.get("quem", ""),
            }
            return self._bump()

    def mark(self, caixa: str, estado: str, nota: str = "") -> dict[str, Any]:
        with self._lock:
            if caixa not in {b["id"] for b in self.state["caixas"]}:
                raise ValueError(f"Não há cartão '{caixa}' no painel.")
            if estado not in STATES:
                raise ValueError("Estado: fazendo, feito, erro ou vazio.")
            if estado or nota:
                self.state["marcas"][caixa] = {
                    "estado": estado,
                    "nota": " ".join(nota.split())[:80],
                }
            else:
                self.state["marcas"].pop(caixa, None)
            return self._bump()

    def focus(self, caixa: str) -> dict[str, Any]:
        with self._lock:
            if caixa and caixa not in {b["id"] for b in self.state["caixas"]}:
                raise ValueError(f"Não há cartão '{caixa}' no painel.")
            self.state["foco"] = caixa
            return self._bump()

    def clear(self) -> dict[str, Any]:
        with self._lock:
            self.state = self._empty()
            return self._bump()

    def event(self, kind: str, caixa: str = "", titulo: str = "") -> None:
        """O que o usuário fez no painel (vindo do wallpaper)."""
        with self._lock:
            self._seq += 1
            self._events.append(
                {
                    "n": self._seq,
                    "quando": time.strftime("%H:%M:%S"),
                    "tipo": kind[:20],
                    "caixa": caixa[:24],
                    "titulo": " ".join(titulo.split())[:60],
                }
            )
            if kind == "limpou":
                self.state = self._empty()
            if kind == "descartou":
                self.state["caixas"] = [b for b in self.state["caixas"] if b["id"] != caixa]
                self.state["ligacoes"] = [
                    link for link in self.state["ligacoes"] if caixa not in link
                ]
                self.state["marcas"].pop(caixa, None)
            del self._events[:-MAX_EVENTS]

    def read(self) -> dict[str, Any]:
        """O painel e o que o usuário fez desde a última leitura."""
        with self._lock:
            news = [e for e in self._events if e["n"] > self._read]
            self._read = self._seq
            return {**self.snapshot(), "eventos": list(news)}
