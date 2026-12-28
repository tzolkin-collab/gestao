"""Chave da API do Gemini: guardar, testar e esquecer.

A chave fica só neste computador, na tabela de credenciais (como o token do
Google). Ela vai no cabeçalho `x-goog-api-key`, nunca no endereço, e a tela só
vê os 4 últimos caracteres.

O teste lista os modelos da chave: prova que ela vale e que a API está ligada no
projeto. Se o projeto tem faturamento a API não diz; por isso a pessoa confirma
que ligou, e só então a chave conta como paga. No plano grátis o Google usa o que
é enviado para melhorar os produtos, e a gestão só manda dados para chave paga.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from sqlalchemy import delete
from sqlalchemy.orm import Session

from gestao.models import Credential

PROVIDER = "gemini"
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"
KEY_PAGE = "https://aistudio.google.com/apikey"
BILLING_PAGE = "https://console.cloud.google.com/billing"


@dataclass(frozen=True)
class Check:
    ok: bool
    message: str
    models: tuple[str, ...] = ()


def check(key: str, transport: httpx.BaseTransport | None = None) -> Check:
    """Pergunta ao Google quais modelos a chave alcança. Não gasta cota de geração."""
    try:
        with httpx.Client(transport=transport, timeout=15) as client:
            response = client.get(
                MODELS_URL, params={"pageSize": 200}, headers={"x-goog-api-key": key}
            )
    except httpx.HTTPError:
        return Check(False, "Não deu para falar com o Google agora. Confira a internet.")
    if response.status_code != 200:
        return Check(False, _refusal(response))
    names = tuple(
        model["name"].removeprefix("models/")
        for model in response.json().get("models", [])
        if "generateContent" in model.get("supportedGenerationMethods", [])
    )
    if not names:
        return Check(False, "A chave vale, mas não alcança nenhum modelo de texto.")
    return Check(True, f"Chave válida: {len(names)} modelos disponíveis.", names)


def _refusal(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
    except ValueError:
        error = {}
    reason = " ".join(
        str(detail.get("reason", ""))
        for detail in error.get("details", [])
        if isinstance(detail, dict)
    )
    status = error.get("status", "")
    if "API_KEY_INVALID" in reason or response.status_code == 400:
        return "O Google recusou a chave. Confira se copiou inteira."
    if "SERVICE_DISABLED" in reason or status == "PERMISSION_DENIED":
        return "A chave existe, mas a API do Gemini não está ligada no projeto dela."
    if response.status_code == 429:
        return "A chave vale, mas a cota acabou por agora. Tente mais tarde."
    return f"O Google respondeu {response.status_code}. Tente de novo em instantes."


def save(session: Session, key: str, paid: bool, models: tuple[str, ...]) -> None:
    session.merge(
        Credential(
            provider=PROVIDER,
            data={
                "key": key,
                "paid": paid,
                "models": list(models),
                "checked_at": datetime.now(UTC).isoformat(),
            },
        )
    )


def key_of(session: Session) -> str | None:
    credential = session.get(Credential, PROVIDER)
    return credential.data.get("key") if credential else None


def forget(session: Session) -> None:
    session.execute(delete(Credential).where(Credential.provider == PROVIDER))


def status(session: Session) -> dict | None:
    """O que a tela mostra: nunca a chave, só o final dela."""
    credential = session.get(Credential, PROVIDER)
    if credential is None:
        return None
    data = credential.data
    checked = data.get("checked_at")
    return {
        "ending": str(data.get("key", ""))[-4:],
        "paid": bool(data.get("paid")),
        "models": len(data.get("models", [])),
        "flash": _flash(data.get("models", [])),
        "checked_at": datetime.fromisoformat(checked) if checked else None,
    }


def quota(session: Session) -> dict:
    """O Gemini no painel de cota. Com faturamento não há limite fixo que renova,
    como no Claude: paga-se por token, e o Google não diz por API quanto já foi
    gasto. A gestão mostra o estado da chave e aponta onde ver o gasto; o que ela
    mesma gastar passa a ser somado quando as rotinas usarem o Gemini."""
    info = status(session)
    if info is None:
        return {"state": "sem-chave", "label": "Sem chave", "note": "Cole a chave em Integrações."}
    if not info["paid"]:
        return {
            "state": "perto",
            "label": "Falta o faturamento",
            "note": "Sem faturamento a gestão não usa a chave.",
        }
    return {
        "state": "ok",
        "label": "Pago por uso",
        "note": "Sem limite que renova: paga por token. O gasto aparece no Google Cloud; "
        "a gestão ainda não usa o Gemini.",
        "billing": BILLING_PAGE,
        "ending": info["ending"],
    }


def mark_paid(session: Session) -> bool:
    credential = session.get(Credential, PROVIDER)
    if credential is None:
        return False
    credential.data = {**credential.data, "paid": True}
    return True


# Só "gemini-<versão>-flash": fora ficam voz (tts), imagem, lite, preview e as famílias
# à parte (omni), que a lista da chave também traz.
_PLAIN_FLASH = re.compile(r"gemini-(\d+(?:\.\d+)?)-flash")


def _flash(models: list[str]) -> str | None:
    """O modelo flash de texto mais novo, para a tela dizer qual a chave alcança."""
    found = [(m, _PLAIN_FLASH.fullmatch(m)) for m in models]
    versions = [(tuple(int(p) for p in hit[1].split(".")), m) for m, hit in found if hit]
    return max(versions)[1] if versions else None


def mark_checked(session: Session, models: tuple[str, ...]) -> None:
    credential = session.get(Credential, PROVIDER)
    if credential is None:
        return
    credential.data = {
        **credential.data,
        "models": list(models),
        "checked_at": datetime.now(UTC).isoformat(),
    }


# -- a chave na nuvem ------------------------------------------------------------
# O chat "Gemini (nuvem)" do celular, com o PC desligado, chama o Google pela nuvem.
# Ela recebe a chave daqui (só a paga) e a guarda cifrada; apagar aqui apaga lá.

CLOUD_MODEL = "gemini-3.8-flash"  # se a lista da chave não trouxer nenhum flash


def share(session: Session, remote) -> str:
    """Deixa a nuvem igual a este PC: chave paga vai, chave grátis ou nenhuma sai.
    Devolve a frase para a tela; sem nuvem configurada, frase vazia."""
    if remote is None:
        return ""
    from gestao.sync.http import RemoteError

    credential = session.get(Credential, PROVIDER)
    data = credential.data if credential else {}
    try:
        if not data.get("key") or not data.get("paid"):
            remote.ai_forget()
            return "A nuvem ficou sem chave." if credential is None else ""
        model = _flash(data.get("models", [])) or CLOUD_MODEL
        remote.ai_key(data["key"], model)
    except RemoteError as error:
        return f"Não foi para a nuvem: {error}"
    return f"Mandada também para a nuvem, para o celular usar com o PC desligado ({model})."


def reconcile(session: Session, remote) -> bool:
    """Confere se a nuvem tem a mesma chave deste PC e, se não tiver, manda (ou tira).

    A chave só ia no clique de salvar ou testar: se a nuvem não estava pronta nessa
    hora, ou perdeu a chave depois, o chat de lá ficava desligado para sempre. Devolve
    se a nuvem ficou igual ao PC; `False` é para tentar de novo mais tarde."""
    if remote is None:
        return True
    from gestao.sync.http import RemoteError

    try:
        info = remote.ai_status()
    except RemoteError:
        return False
    credential = session.get(Credential, PROVIDER)
    data = credential.data if credential else {}
    key = data.get("key") if data.get("paid") else None
    ending = info.get("ending")
    if key is None:
        if ending is None:
            return True
    elif ending is not None and key.endswith(ending) and info.get("key_opens") is not False:
        # `key_opens` falso: a chave está lá, mas foi cifrada com outro SECRET_KEY.
        return True
    return not share(session, remote).startswith("Não foi para a nuvem")


def cloud_status(remote) -> dict:
    """O estado do chat na nuvem, para Integrações: pronto ou o motivo."""
    if remote is None:
        return {"ready": False, "reason": "Este PC não está ligado a uma nuvem."}
    from gestao.sync.http import RemoteError

    try:
        info = remote.ai_status()
    except RemoteError as error:
        return {"ready": False, "reason": str(error)}
    return {
        "ready": bool(info.get("ready")),
        "reason": info.get("reason"),
        "ending": info.get("ending"),
        "model": info.get("model"),
    }
