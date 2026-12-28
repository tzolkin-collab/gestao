"""Evolution API (v2): o motor do WhatsApp da central de comunicações.

O app fala com uma Evolution que já existe (a do EasyPanel), numa instância própria.
Dois modos de instância: `baileys` (WhatsApp comum, por QR code) e `oficial` (a API
da Meta, pela mesma Evolution). O app roda só nesta máquina e não recebe webhook:
as mensagens novas são buscadas de tempos em tempos (`services/whatsapp.py`).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

# Quem mais pode estar ouvindo a mesma instância: a rota da Evolution e o nome na tela.
LISTENERS = {
    "webhook": "um webhook",
    "chatwoot": "Chatwoot",
    "rabbitmq": "RabbitMQ",
    "sqs": "SQS",
    "websocket": "WebSocket",
    "nats": "NATS",
    "evolutionBot": "robô da Evolution",
    "n8n": "n8n",
    "typebot": "Typebot",
    "openai": "robô da OpenAI",
    "dify": "Dify",
    "flowise": "Flowise",
    "evoai": "Evo AI",
}
_FLAGS = (
    "rejectCall", "groupsIgnore", "alwaysOnline", "readMessages", "readStatus", "syncFullHistory",
)  # fmt: skip

INTEGRATIONS = {"baileys": "WHATSAPP-BAILEYS", "oficial": "WHATSAPP-BUSINESS"}


class EvolutionProblem(Exception):
    """`kind`: config (falta endereço ou chave), auth (chave recusada), missing (a
    instância não existe), offline (a Evolution não respondeu) ou error."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class Evolution:
    def __init__(
        self,
        url: str | None,
        key: str | None,
        instance: str,
        mode: str = "baileys",
        transport: httpx.BaseTransport | None = None,
        meta: dict[str, str] | None = None,
    ) -> None:
        self.url = (url or "").strip().rstrip("/")
        self.key = (key or "").strip()
        self.instance = instance
        self.mode = mode if mode in INTEGRATIONS else "baileys"
        self.account = "oficial" if self.mode == "oficial" else "pessoal"
        # Conta oficial: token, id do número e id da conta do WhatsApp Business (Meta).
        self.meta = {k: (v or "").strip() for k, v in (meta or {}).items()}
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    def _call(self, method: str, path: str, body: dict | None = None, timeout: float = 20) -> Any:
        if not self.configured:
            raise EvolutionProblem("config", "Falta o endereço ou a chave da Evolution no .env.")
        try:
            with httpx.Client(
                base_url=self.url,
                headers={"apikey": self.key},
                timeout=timeout,
                transport=self._transport,
            ) as http:
                answer = http.request(method, path, json=body)
        except httpx.HTTPError as failure:
            raise EvolutionProblem(
                "offline", f"A Evolution não respondeu ({failure})."
            ) from failure
        if answer.status_code in (401, 403):
            raise EvolutionProblem(
                "auth", "A Evolution recusou a chave (GESTAO_EVOLUTION_API_KEY)."
            )
        if answer.status_code == 404:
            raise EvolutionProblem(
                "missing", "A instância do WhatsApp ainda não existe na Evolution."
            )
        if answer.status_code == 400 and "disabled" in answer.text.lower():
            raise EvolutionProblem("disabled", "A Evolution não tem essa integração ligada.")
        if answer.is_error:
            raise EvolutionProblem(
                "error", f"A Evolution respondeu {answer.status_code}: {answer.text[:200]}"
            )
        try:
            return answer.json()
        except ValueError:
            return {}

    # -- instância -------------------------------------------------------------------

    def state(self) -> str:
        """open (conectado), connecting (esperando o QR), close ou missing."""
        try:
            data = self._call("GET", f"/instance/connectionState/{self.instance}")
        except EvolutionProblem as problem:
            if problem.kind == "missing":
                return "missing"
            raise
        return str((data.get("instance") or {}).get("state") or data.get("state") or "close")

    @property
    def missing_meta(self) -> list[str]:
        """O que falta para criar a instância oficial (nomes das variáveis do .env)."""
        if self.mode != "oficial":
            return []
        names = {
            "token": "GESTAO_WHATSAPP_OFFICIAL_TOKEN",
            "number": "GESTAO_WHATSAPP_OFFICIAL_NUMBER_ID",
            "businessId": "GESTAO_WHATSAPP_OFFICIAL_BUSINESS_ID",
        }
        return [name for field, name in names.items() if not self.meta.get(field)]

    def create(self) -> dict:
        body: dict[str, Any] = {
            "instanceName": self.instance,
            "integration": INTEGRATIONS[self.mode],
            "qrcode": self.mode == "baileys",
        }
        if self.mode == "oficial":
            if self.missing_meta:
                raise EvolutionProblem(
                    "config", "Faltam os dados da Meta: " + ", ".join(self.missing_meta) + "."
                )
            body.update(self.meta)
        return self._call("POST", "/instance/create", body, timeout=40)

    def connect(self) -> dict:
        """O QR code da vez: {base64, code, pairingCode}, o que a Evolution mandar."""
        return self._call("GET", f"/instance/connect/{self.instance}", timeout=40)

    def logout(self) -> None:
        self._call("DELETE", f"/instance/logout/{self.instance}")

    def groups_on(self) -> bool:
        """A instância guarda as mensagens de grupo?"""
        return not self._call("GET", f"/settings/find/{self.instance}").get("groupsIgnore")

    def set_groups(self, on: bool) -> None:
        """Liga ou desliga os grupos. A Evolution exige todas as opções no pedido: as
        outras voltam como estavam."""
        now = self._call("GET", f"/settings/find/{self.instance}")
        body = {flag: bool(now.get(flag)) for flag in _FLAGS}
        body.update({k: now[k] for k in ("msgCall", "wavoipToken") if now.get(k)})
        body["groupsIgnore"] = not on
        self._call("POST", f"/settings/set/{self.instance}", body)

    def listeners(self) -> list[str]:
        """Quem mais recebe as mensagens desta instância (robôs, webhooks): ligar os
        grupos faz as mensagens de grupo chegarem a eles também. O que não deu para
        conferir aparece com "?"."""

        def ask(entry: tuple[str, str]) -> str:
            route, label = entry
            try:
                data = self._call("GET", f"/{route}/find/{self.instance}")
            except EvolutionProblem as problem:
                # Integração que o servidor não tem ligada responde 400 ou 404.
                return "" if problem.kind in ("missing", "disabled") else f"{label}?"
            items = data if isinstance(data, list) else [data or {}]
            return label if any(i.get("enabled") for i in items if isinstance(i, dict)) else ""

        with ThreadPoolExecutor(5) as pool:
            return [label for label in pool.map(ask, LISTENERS.items()) if label]

    # -- conversas -------------------------------------------------------------------

    def messages(
        self, jid: str = "", page: int = 1, size: int = 50, message_id: str = ""
    ) -> list[dict]:
        key = {"id": message_id} if message_id else {"remoteJid": jid} if jid else {}
        where = {"key": key} if key else {}
        data = self._call(
            "POST",
            f"/chat/findMessages/{self.instance}",
            {"where": where, "page": page, "offset": size},
            timeout=40,
        )
        found = data.get("messages", data) if isinstance(data, dict) else data
        if isinstance(found, dict):
            found = found.get("records", [])
        return [item for item in found or [] if isinstance(item, dict)]

    def chats(self) -> list[dict]:
        data = self._call("POST", f"/chat/findChats/{self.instance}", {}, timeout=40)
        return [item for item in data or [] if isinstance(item, dict)]

    def contacts(self) -> list[dict]:
        data = self._call("POST", f"/chat/findContacts/{self.instance}", {}, timeout=60)
        return [item for item in data or [] if isinstance(item, dict)]

    def send_text(self, number: str, text: str) -> dict:
        return self._call(
            "POST", f"/message/sendText/{self.instance}", {"number": number, "text": text}
        )

    def send_media(
        self,
        number: str,
        base64: str,
        mime: str,
        name: str,
        caption: str = "",
        kind: str = "document",
    ) -> dict:
        return self._call(
            "POST",
            f"/message/sendMedia/{self.instance}",
            {
                "number": number,
                "mediatype": kind,
                "mimetype": mime,
                "media": base64,
                "fileName": name,
                "caption": caption,
            },
            timeout=90,
        )

    def send_voice(self, number: str, base64: str, ready: bool) -> dict:
        """Áudio de voz. `ready`: já está em OGG/Opus; se não, a Evolution converte."""
        return self._call(
            "POST",
            f"/message/sendWhatsAppAudio/{self.instance}",
            {"number": number, "audio": base64, "encoding": not ready},
            timeout=90,
        )

    def media(self, message_id: str) -> dict:
        """O arquivo de uma mensagem de mídia: {base64, mimetype, fileName}."""
        return self._call(
            "POST",
            f"/chat/getBase64FromMediaMessage/{self.instance}",
            {"message": {"key": {"id": message_id}}, "convertToMp4": False},
            timeout=90,
        )
