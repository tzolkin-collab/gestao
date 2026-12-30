"""As chaves que um app do Marketplace pede (`chaves` no pacote) e os pedidos feitos com elas.

A pessoa cola cada chave uma vez, em Integrações › Apps. Elas ficam no banco deste computador e
não voltam: nem para a tela do gestão, que mostra só o final, nem para a tela do app, que é
código de fora. Quando o app declara um serviço (`api`), quem fala com ele é este módulo: a tela
pede um caminho, o servidor põe a chave e só vai ao endereço que a pessoa viu ao instalar.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy.orm import Session

from gestao.models import Credential

_MAX_KEY = 4000
_MAX_ANSWER = 2_000_000
_TIMEOUT = 20


class KeyProblem(ValueError):
    """A chave falta ou o pedido não vale; a mensagem diz o quê."""


def _provider(key: str) -> str:
    return f"app:{key}"


def values(session: Session, key: str) -> dict[str, str]:
    row = session.get(Credential, _provider(key))
    return dict(row.data) if row else {}


def save(session: Session, spec: Mapping[str, Any], given: Mapping[str, Any]) -> None:
    """Guarda o que veio preenchido. Campo vazio mantém a chave que já estava."""
    kept = values(session, spec["chave"])
    for field in spec.get("chaves", ()):
        value = given.get(field["chave"])
        if value is None or value == "":
            continue
        if not isinstance(value, str) or len(value) > _MAX_KEY:
            raise KeyProblem(f"“{field['nome']}” precisa ser um texto.")
        value = value.strip()
        if any(ord(char) < 32 for char in value):
            raise KeyProblem(f"“{field['nome']}” veio com quebra de linha. Copie de novo.")
        kept[field["chave"]] = value
    if lacking := missing(spec, kept):
        raise KeyProblem(f"Falta preencher: {', '.join(lacking)}.")
    session.merge(Credential(provider=_provider(spec["chave"]), data=kept))


def missing(spec: Mapping[str, Any], kept: Mapping[str, str]) -> list[str]:
    return [
        f["nome"] for f in spec.get("chaves", ()) if not f["opcional"] and not kept.get(f["chave"])
    ]


def forget(session: Session, key: str) -> None:
    if row := session.get(Credential, _provider(key)):
        session.delete(row)


def sheet(session: Session, spec: Mapping[str, Any]) -> dict[str, Any]:
    """O que a tela mostra: os campos, se há algo guardado e só o final de cada chave."""
    kept = values(session, spec["chave"])
    fields = []
    for field in spec.get("chaves", ()):
        value = kept.get(field["chave"], "")
        # Uma chave curta apareceria quase inteira pelo final.
        shown = value if not field["segredo"] else value[-4:] if len(value) >= 12 else ""
        fields.append({**field, "guardada": bool(value), "final": shown})
    return {
        "key": spec["chave"],
        "nome": spec["nome"],
        "icone": spec["icone"],
        "passos": spec.get("passos", []),
        "campos": fields,
        "alguma": any(f["guardada"] for f in fields),
        "pronta": not missing(spec, kept),
        "api": urlsplit(spec["api"]["endereco"]).hostname if "api" in spec else "",
    }


# -- pedidos ao serviço do app ----------------------------------------------------------


def _public(host: str) -> None:
    """Recusa um nome que leva para dentro de casa (o roteador, o próprio gestão)."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise KeyProblem(f"Não encontrei {host}. Confira a internet.") from None
    if not all(ipaddress.ip_address(address).is_global for address in found):
        raise KeyProblem(f"{host} não é um endereço da internet.")


def _filled(text: str, kept: Mapping[str, str]) -> str:
    for name, value in kept.items():
        text = text.replace("{" + name + "}", value)
    return text


def request(
    session: Session,
    spec: Mapping[str, Any],
    ask: Mapping[str, Any],
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Um pedido da tela ao serviço do app: `{caminho, parametros, metodo, corpo}`."""
    service = spec.get("api")
    if not service:
        raise KeyProblem(f"O pacote {spec['nome']} não declarou um serviço em “api”.")
    kept = values(session, spec["chave"])
    if lacking := missing(spec, kept):
        raise KeyProblem(f"Falta a chave {lacking[0]}. Cole em Integrações › Apps.")
    method = str(ask.get("metodo") or "GET").upper()
    if method != "GET" and not (service["escrever"] and method in ("POST", "PUT", "PATCH")):
        raise KeyProblem(f"O pacote {spec['nome']} não tem permissão para {method}.")
    path, params = str(ask.get("caminho") or ""), ask.get("parametros") or {}
    base = httpx.URL(service["endereco"])
    plain = path.replace("%2e", ".").replace("%2E", ".")
    if "//" in path or "\\" in path or "?" in path or "#" in path or ".." in plain.split("/"):
        raise KeyProblem("O caminho precisa ser só o fim do endereço, como `clima/hoje`.")
    if not isinstance(params, Mapping):
        raise KeyProblem("“parametros” precisa ser um objeto.")
    query = {str(k): str(v) for k, v in params.items() if v is not None}
    headers = {"Accept": "application/json"}
    send = service["envio"]
    if send:
        (headers if send["onde"] == "cabecalho" else query)[send["nome"]] = _filled(
            send["valor"], kept
        )
    url = base.copy_with(path=base.path.rstrip("/") + "/" + path.lstrip("/"))
    if url.host != base.host:
        raise KeyProblem("O pedido sairia do endereço do serviço.")
    if transport is None:
        _public(base.host)
    body = ask.get("corpo")
    try:
        with (
            httpx.Client(transport=transport, timeout=_TIMEOUT, follow_redirects=False) as http,
            http.stream(
                method, url, params=query, headers=headers, json=body if method != "GET" else None
            ) as answer,
        ):
            raw = b""
            for part in answer.iter_bytes():
                raw += part
                if len(raw) > _MAX_ANSWER:
                    raise KeyProblem("A resposta do serviço é grande demais.")
            status = answer.status_code
    except (
        httpx.HTTPError,
        UnicodeError,
    ):  # o texto do erro traz o endereço, e a chave pode estar nele
        raise KeyProblem(f"{base.host} não respondeu.") from None
    if status in (401, 403):
        raise KeyProblem(f"{base.host} recusou a chave. Confira em Integrações › Apps.")
    text = raw.decode("utf-8", "replace")
    for field in spec.get("chaves", ()):  # um serviço que repete o pedido devolveria a chave
        value = kept.get(field["chave"], "")
        if field["segredo"] and len(value) >= 6:
            text = text.replace(value, "•••")
    try:
        return {"status": status, "dados": json.loads(text)}
    except ValueError:
        return {"status": status, "dados": text}
