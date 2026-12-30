"""Pacotes do Marketplace: propor, instalar, desligar e remover.

Tudo entra primeiro como proposta (`draft`), venha de um arquivo, do chat ou da pasta do
gestão. Só a tela instala, depois de mostrar o que o pacote traz e o que ele alcança: as
instruções dele vão para a IA, então quem decide é a pessoa, nunca o próprio agente.

Desligar tira as listas do menu e da IA e guarda os registros. Remover apaga tudo.

As telas que o gestão sempre teve (`SCREENS`: Contatos, Comunicações, Drive) já vêm
instaladas: sem linha no banco, estão ligadas. Tirar uma só a esconde, nunca apaga dados.
"""

from __future__ import annotations

import json
from datetime import UTC
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from gestao.domain import collections
from gestao.domain.packages import SCREENS, PackageError, collections_of, parse
from gestao.domain.packages import slug as slug_of
from gestao.i18n import Ui
from gestao.models import Change, Package, PackageRecord
from gestao.services import app_keys, icon_words, social_store

_FOLDER = Path(__file__).resolve().parents[1] / "packages"
# O que este processo já pôs em `COLLECTIONS`: chave do pacote → o arquivo dele.
_loaded: dict[str, dict[str, Any]] = {}
_off: set[str] = set()  # as telas do gestão (`SCREENS`) que a pessoa tirou

HOW_TO = (
    "Formato (JSON): "
    '{"chave": "conteudo", "nome": "Conteúdo", "versao": "1.0", "icone": nome Lucide, '
    '"descricao": "uma frase", "autor": "", "listas": [{"chave", "nome": "Conteúdos", '
    '"singular": "conteúdo", "novo": "Novo conteúdo", "icone", "titulo": como o título '
    'aparece na lista, "campos": [{"nome": "Canal", "tipo": "opcao", "opcoes": [{"nome": '
    '"Instagram", "cor": "rosa"}]}], "visoes": [{"nome", "tipo": "tabela" | "quadro" | '
    '"prazo", "agrupar": campo, "filtros": {campo: opção}, "esconder": {campo: opção}, '
    '"ordem": campo ou "-campo"}], "concluido": opção do status que encerra}], '
    '"instrucoes": como a IA deve usar as listas}. Tipos de campo: texto, opcao, status, '
    "data, hora, dinheiro, numero, progresso (0 a 100), link, projeto, contato, etiquetas "
    "(status, projeto, contato e etiquetas: um de cada por lista). Título, ícone e anotações "
    "já vêm em toda lista, não os repita em campos. Projeto e contato ligam a um registro do "
    "gestão, não são texto livre. Sem status que encerre, omita concluido. "
    "Cores: azul, roxo, rosa, laranja, amarelo, verde, marrom, "
    "vermelho, cinza. Visão prazo agrupa por data; quadro, por status ou opcao."
)

# Sai por `pacotes(guia="tela")`: junto do outro, a descrição da ferramenta passaria do
# tamanho em que o Claude Code corta, e a IA montaria uma lista por não saber da tela.
PAGE_HOW_TO = (
    "Um pacote pode ter listas, tela ou os dois; só com tela, omita “listas”. A tela entra "
    'no JSON do pacote assim: "pagina": {"nome", "icone", "html": o corpo da tela, '
    "com <style> e <script> dentro, "
    '"ler": [coleções do gestão que ela lê], "escrever": [as que ela também muda]}. Peça só '
    "o que usa; as listas do pacote já são dela. A tela roda isolada, sem internet e sem "
    "confirm/alert. No script (use type=module para o await): await "
    'gestao.listar("tarefas", {abertos: true, texto: ""}) → {campos: [{chave, nome, opcoes: '
    "[{valor, nome, cor}]}], registros: [{id, titulo, criado, valores: {chave: bruto}, "
    "textos: {chave: legível}}]}; gestao.criar(lista, {campo: valor}) e gestao.editar(lista, "
    "id, {campo: valor}) devolvem o registro; gestao.abrir(lista, id) abre a ficha; "
    "gestao.avisar(texto); gestao.aoMudar(função) quando os dados mudam. As chaves dos "
    "campos são as mesmas da ferramenta `criar` (title, status, due_on, project_id…). Já vêm "
    "prontos: as cores do gestão no claro e no escuro (var(--text), --text-2, --text-3, --bg, "
    "--bg-hover, --line, --accent, --link, --danger, --dot-blue…), h1, h2, button, "
    "button.principal, input, select, ul.linhas, .nota, .etiqueta.cor-blue e <i data-icone="
    '"play"></i> com um nome Lucide. localStorage funciona e '
    "fica só neste aparelho. Escreva textos da tela com textContent, nunca innerHTML. "
    "Para usar um serviço da internet, o pacote declara “chaves”: [{chave, nome, segredo, "
    "opcional, ajuda, onde: link para criar a chave}], “passos”: [{texto, link}] e “api”: "
    "{endereco: https://api.exemplo.com/v1, envio: {onde: cabecalho ou parametro, nome: "
    "Authorization, valor: Bearer {token}}, escrever: true só se manda dados}. A pessoa "
    "cola a chave em Integrações e a tela nunca a vê: await gestao.chamar(caminho, "
    "{parametros, metodo, corpo}) devolve {status, "
    "dados}. Nunca escreva uma chave no pacote. "
    "Barra ou caixa com altura precisa de display: block: um span ignora a altura. "
    'Mande também "exemplos": {lista: [{chave do campo: valor}]}, uns 6 registros inventados '
    'com datas relativas ("+2", "-5"): é com eles que a pessoa experimenta antes de instalar.'
)


@cache
def bundled() -> dict[str, dict[str, Any]]:
    """Os pacotes que vêm com o gestão, já conferidos."""
    found = []
    for path in _FOLDER.glob("*.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        # A tela própria mora ao lado, num .html de verdade, fácil de editar.
        if raw.get("pagina") and not {"endereco", "nativa", "tela"} & set(raw["pagina"]):
            raw["pagina"]["html"] = path.with_suffix(".html").read_text(encoding="utf-8")
        found.append(parse(raw, ours=True))
    return {spec["chave"]: spec for spec in sorted(found, key=lambda s: s["nome"])}


def _slugs(spec: dict[str, Any] | None) -> list[str]:
    return [item["chave"] for item in (spec or {}).get("listas", [])]


def load(session: Session) -> None:
    """Deixa as listas em memória iguais ao banco. O app e o servidor MCP são processos
    separados, então cada um confere aqui; sem mudança, custa uma consulta."""
    rows = session.scalars(select(Package).order_by(Package.key)).all()
    _off.clear()
    _off.update(row.key for row in rows if row.key in SCREENS and not row.enabled)
    wanted = {
        row.key: row.spec for row in rows if row.spec and row.enabled and row.key not in SCREENS
    }
    for key in [k for k, spec in _loaded.items() if wanted.get(k) != spec]:
        for slug in _slugs(_loaded.pop(key)):
            collections.unregister(slug)
    for key, spec in wanted.items():
        if key not in _loaded:
            for collection in collections_of(spec):
                collections.register(collection)
            _loaded[key] = spec


def instructions() -> str:
    """O índice dos pacotes ligados, para as instruções do servidor MCP. É curto porque o
    Claude Code corta essas instruções perto de 2 mil letras; as regras de cada pacote vão
    junto das listas (`rules`)."""
    parts = []
    for spec in _loaded.values():
        brings = [f"{x['nome']} (`{x['chave']}`)" for x in spec["listas"]]
        if "pagina" in spec:
            brings.append(f"a tela “{spec['pagina']['nome']}”")
        parts.append(f"- `{spec['chave']}`: {', '.join(brings)}")
    if not parts:
        return ""
    return (
        "\n\nPacotes ligados no Marketplace: listas, que funcionam com as mesmas ferramentas, e "
        "telas. Um pacote não mora em arquivos: para mudar, leia com `pacotes` "
        "(pela chave) e mande a versão nova inteira por `pacote_propor`.\n" + "\n".join(parts)
    )


def rules(slug: str) -> str:
    """Como a IA deve usar uma lista de pacote, nas palavras dele. Vazio nas do gestão."""
    for spec in _loaded.values():
        if slug in _slugs(spec):
            return spec["instrucoes"]
    return ""


def ours_on(key: str) -> bool:
    """Uma tela do gestão que é um app (`SCREENS`) e está na barra."""
    return key in SCREENS and key not in _off


def href(spec: dict[str, Any]) -> str:
    """Onde o app abre."""
    if "pagina" not in spec:
        return f"/c/{spec['listas'][0]['chave']}"
    return SCREENS.get(spec["pagina"].get("tela", ""), f"/pagina/{spec['chave']}")


def _row(session: Session, key: str) -> Package:
    row = session.get(Package, key)
    if row is None and key in SCREENS:
        row = Package(key=key, spec=bundled()[key], enabled=True)
        session.add(row)
    if row is None:
        raise PackageError("Este pacote não está mais aqui. Recarregue a página.")
    return row


def propose(session: Session, raw: Any, author: str | None = None) -> dict[str, Any]:
    """Guarda um pacote (ou a versão nova de um instalado) à espera do sim da pessoa."""
    spec = parse(raw)
    if spec["chave"] in SCREENS:
        raise PackageError(f"“{spec['chave']}” já é um app do gestão. Escolha outra “chave”.")
    screen = [spec["pagina"]] if "pagina" in spec else []
    for part in (spec, *spec["listas"], *screen):  # ícone que a biblioteca não tem apareceria vazio
        part["icone"] = icon_words.resolve(part["icone"], part["nome"]) or "package"
    _no_clash(session, spec)
    row = session.get(Package, spec["chave"])
    if row is None:
        row = Package(key=spec["chave"])
        session.add(row)
    if row.spec == spec:
        raise PackageError(f"O pacote {spec['nome']} já está instalado e é igual a este.")
    row.draft, row.draft_from = spec, author
    session.commit()
    return spec


def free_key(session: Session, name: str) -> str:
    """Uma chave que nenhum pacote usa: trazer uma página nunca troca um app que já existe."""
    base = slug_of(name)[:26].strip("-") or "app"
    taken = {*session.scalars(select(Package.key)), *bundled()}
    return next(k for n in range(1, 1000) if (k := base if n == 1 else f"{base}-{n}") not in taken)


def _no_clash(session: Session, spec: dict[str, Any]) -> None:
    for other in session.scalars(select(Package).where(Package.key != spec["chave"])):
        if same := set(_slugs(other.spec)) & set(_slugs(spec)):
            raise PackageError(
                f"A lista “{min(same)}” já é do pacote {other.spec['nome']}. "
                "Dê outra “chave” para ela."
            )


def install(session: Session, key: str) -> dict[str, Any]:
    """Instala a proposta; sem proposta, o pacote que vem com o gestão."""
    row = session.get(Package, key)
    spec = (row.draft if row else None) or bundled().get(key)
    if spec is None:
        raise PackageError("Não há nada para instalar com esse nome.")
    _no_clash(session, spec)
    if row is None:
        row = Package(key=key)
        session.add(row)
    for slug in set(_slugs(row.spec)) - set(_slugs(spec)):
        if count := _count(session, [slug]):
            raise PackageError(
                f"A versão nova não tem a lista “{slug}”, que está com {count} registro(s). "
                "Exclua os registros dela antes de atualizar."
            )
        _wipe(session, [slug])
    # A chave foi dada para um endereço. Se a versão nova fala com outro, ela pede de novo.
    if (row.spec or {}).get("api", {}).get("endereco") != spec.get("api", {}).get("endereco"):
        app_keys.forget(session, key)
    row.spec, row.draft, row.draft_from, row.enabled = spec, None, None, True
    session.commit()
    load(session)
    return spec


def discard(session: Session, key: str) -> str:
    """Joga fora a proposta. O que já estava instalado continua."""
    row = _row(session, key)
    name = (row.draft or row.spec or {}).get("nome", key)
    if row.spec is None:
        session.delete(row)
    else:
        row.draft = row.draft_from = None
    session.commit()
    return name


def switch(session: Session, key: str, on: bool) -> dict[str, Any]:
    row = _row(session, key)
    if row.spec is None:
        raise PackageError("Instale o pacote primeiro.")
    row.enabled = on
    session.commit()
    load(session)
    return row.spec


def remove(session: Session, key: str) -> str:
    """Apaga o pacote, os registros das listas dele e o histórico deles."""
    row = _row(session, key)
    name = (row.spec or row.draft or {}).get("nome", key)
    if key in SCREENS:  # a linha fica, vazia: é ela que diz que a pessoa tirou
        row.spec, row.enabled = None, False
        session.commit()
        load(session)
        return bundled()[key]["nome"]
    _wipe(session, _slugs(row.spec))
    app_keys.forget(session, key)
    if native := (row.spec or {}).get("pagina", {}).get("nativa"):
        social_store.wipe_app(session, native)
    session.delete(row)
    session.commit()
    load(session)
    return name


def _wipe(session: Session, slugs: list[str]) -> None:
    table = PackageRecord.__table__
    session.execute(delete(table).where(table.c.list_slug.in_(slugs)))
    session.execute(delete(Change).where(Change.entity.in_(slugs)))


def _count(session: Session, slugs: list[str]) -> int:
    table = PackageRecord.__table__
    alive = table.c.list_slug.in_(slugs) & table.c.deleted_at.is_(None)
    return session.scalar(select(func.count()).select_from(table).where(alive)) or 0


def get(session: Session, key: str) -> dict[str, Any]:
    """O arquivo de um pacote, para baixar, copiar ou editar."""
    row = session.get(Package, key)
    spec = ((row.spec or row.draft) if row else None) or bundled().get(key)
    if spec is None:
        raise PackageError(f"Não há pacote “{key}”.")
    return spec


def installed(session: Session, key: str) -> dict[str, Any] | None:
    """O pacote instalado e ligado, com ou sem tela."""
    if key in SCREENS:
        return bundled()[key] if ours_on(key) else None
    row = session.get(Package, key)
    return row.spec if row and row.enabled else None


def with_keys(session: Session) -> list[dict[str, Any]]:
    """Os apps ligados que pedem chaves, para Integrações."""
    rows = session.scalars(select(Package).where(Package.enabled).order_by(Package.key))
    return [app_keys.sheet(session, row.spec) for row in rows if (row.spec or {}).get("chaves")]


def _waiting(row: Package) -> dict[str, Any] | None:
    """O que espera o sim da pessoa: a proposta, ou a versão mais nova de um app nosso."""
    spec, ours = row.spec, bundled().get(row.key)
    if row.draft is None and spec and ours and ours != spec and ours["autor"] == spec["autor"]:
        return ours
    return row.draft


def on_show(session: Session, key: str) -> dict[str, Any] | None:
    """O pacote como o Marketplace mostra: a proposta que espera, o instalado ou o nosso."""
    row = session.get(Package, key)
    return ((_waiting(row) or row.spec) if row else None) or bundled().get(key)


@cache
def showcase() -> dict[str, Any]:
    """A arrumação da vitrine: os destaques e as seções, na ordem."""
    plan = json.loads((_FOLDER / "vitrine" / "vitrine.json").read_text(encoding="utf-8"))
    for section in plan["secoes"]:
        section.update(nome=Ui(section["nome"]), frase=Ui(section["frase"]))
    return plan


def listing(session: Session) -> list[dict[str, Any]]:
    """Todos os pacotes para a página: propostas primeiro, depois os instalados e, por
    fim, os que vêm com o gestão e ainda não foram instalados. Os `escondidos` da vitrine
    só aparecem para quem já os tem."""
    shown, hidden = [], {*showcase()["escondidos"], *SCREENS}
    rows = {row.key: row for row in session.scalars(select(Package).order_by(Package.key))}
    for key in SCREENS:
        row, spec = rows.pop(key, None), bundled()[key]
        shown.append(
            {
                "key": key, "spec": spec, "installed": row is None or row.spec is not None,
                "on": row is None or row.enabled, "at": None, "waiting": False, "own_draft": False,
                "from": None, "count": 0, "access": [], "href": href(spec),
            }
        )  # fmt: skip
    for key, row in rows.items():
        spec, draft = row.spec, _waiting(row)
        shown.append(
            {
                "key": key,
                "spec": draft or spec,
                "installed": spec is not None,
                "on": bool(spec) and row.enabled,
                "at": row.updated_at.replace(tzinfo=UTC).astimezone(),
                "waiting": draft is not None,
                "own_draft": row.draft is not None,
                "from": row.draft_from,
                "count": _count(session, _slugs(spec)),
                "access": access(draft or spec, spec),
                "href": href(draft or spec),
            }
        )
    shown += [
        {
            "key": key, "spec": spec, "installed": False, "on": False, "waiting": False,
            "own_draft": False, "from": None, "count": 0, "access": access(spec),
            "href": href(spec),
        }
        for key, spec in bundled().items()
        if key not in rows and key not in hidden
    ]  # fmt: skip
    return sorted(shown, key=lambda p: (not p["waiting"], not p["installed"], p["spec"]["nome"]))


def access(spec: dict[str, Any], installed: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """O que a tela do pacote alcança fora das listas dele, para a pessoa ler antes de
    instalar. `new`: a versão instalada ainda não podia."""
    page, before = spec.get("pagina") or {}, (installed or {}).get("pagina") or {}
    found = []
    if site := urlsplit(page.get("endereco", "")).hostname:
        had = urlsplit(before.get("endereco", "")).hostname
        found.append({"site": site, "new": installed is not None and site != had})
    if api := spec.get("api"):
        host, had = urlsplit(api["endereco"]).hostname, (installed or {}).get("api") or {}
        same = urlsplit(had.get("endereco", "")).hostname == host
        new = installed is not None and not (same and had["escrever"] >= api["escrever"])
        found.append({"api": host, "write": api["escrever"], "new": new})
    for part, had in (("escrever", ("escrever",)), ("ler", ("escrever", "ler"))):
        known = [slug for name in had for slug in before.get(name, ())]
        found += [
            {
                "list": collections.COLLECTIONS[slug],
                "write": part == "escrever",
                "new": installed is not None and slug not in known,
            }
            for slug in page.get(part, ())
        ]
    return found


def page_of(key: str) -> dict[str, Any] | None:
    """O pacote ligado que tem tela própria, pela chave."""
    spec = _loaded.get(key)
    return spec if spec and "pagina" in spec else None


def pages() -> list[dict[str, str]]:
    """As telas dos pacotes ligados, para a barra lateral."""
    return [
        {"key": key, "nome": spec["pagina"]["nome"], "icone": spec["pagina"]["icone"]}
        for key, spec in _loaded.items()
        if "pagina" in spec
    ]


def menu() -> list[collections.Collection]:
    """As listas para a barra lateral. As de um app com tela própria ficam fora: a entrada
    dele é a tela, e a tabela por trás dela pareceria outro app com o mesmo nome."""
    lists = [c for c in collections.COLLECTIONS.values() if c.package]
    return [c for c in lists if screen_of(c.slug) is None]


def screen_of(slug: str) -> dict[str, str] | None:
    """A tela do app dono desta lista, se ele tem uma."""
    for key, spec in _loaded.items():
        if "pagina" in spec and slug in _slugs(spec):
            return {"key": key, "nome": spec["pagina"]["nome"]}
    return None
