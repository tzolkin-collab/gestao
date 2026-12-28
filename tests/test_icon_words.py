"""Ícone pelo assunto: o dicionário em português e o ícone automático dos agentes."""

from sqlalchemy import select
from tests.test_writes import call, gestao  # noqa: F401 (fixture)

from gestao.models import Goal, Project, Task
from gestao.services import explain, icon_words


def test_every_rule_points_to_an_icon_the_library_has():
    assert {icon for _keys, icon, _weight in icon_words.RULES} <= icon_words.names()


def test_the_subject_wins_over_the_verb():
    cases = {
        "Enviar a versão final da proposta ao César": "file-pen",
        "Cobrar novamente o retorno do Cezar pelo WhatsApp": "message-circle",
        "Ligar a Clarity ao painel da Aurora": "chart-line",
        "Ligar para o contador": "phone",
        "Subir a API no EasyPanel": "plug",
        "Montar o funil de vendas com recuperação": "funnel",
        "Reunião de alinhamento com a Aurora": "calendar",
        "Tirar o noindex do artigo do blog": "search",
        "Revisar tudo": "list-checks",
        "Comprar um macbook": "shopping-cart",
    }
    assert {title: icon_words.pick(title) for title in cases} == cases
    assert icon_words.pick("Ok") is None
    # A palavra precisa começar a palavra do título: "sombra" não é "som".
    assert icon_words.pick("Ajustar a sombra") == "wrench"


def test_an_icon_asked_in_portuguese_becomes_a_library_name():
    assert icon_words.resolve("reunião") == "calendar"
    assert icon_words.resolve("rocket") == "rocket"
    assert icon_words.resolve("Circle Check") == "circle-check"
    assert icon_words.resolve("xyz", "Subir o site novo") == "globe"
    assert icon_words.resolve("xyz") is None
    assert "reuniao" in icon_words.words_by_icon()["calendar"]


def test_agents_get_an_icon_by_subject_and_never_replace_one(gestao):  # noqa: F811
    out, error = call(
        gestao, "criar", colecao="tarefas", campos={"Tarefa": "Subir a campanha de tráfego"}
    )
    assert not error, out
    assert "Ícone: megaphone" in out  # o agente sabe qual ficou
    # Um ícone que não existe: o assunto escolhe; sem assunto, o agente ouve o porquê.
    out, error = call(
        gestao, "criar", colecao="tarefas", campos={"Tarefa": "Oi", "Ícone": "foguete"}
    )
    assert error and "Não conheço o ícone" in out
    call(
        gestao,
        "criar",
        colecao="tarefas",
        campos={"Tarefa": "Assinar o acordo", "Ícone": "foguete"},
    )
    out, _ = call(
        gestao,
        "criar",
        colecao="tarefas",
        campos={"Tarefa": "Mandar o contrato", "Ícone": "rocket"},
    )
    out, _ = call(gestao, "criar", colecao="metas", campos={"Meta": "Ler 1 livro por mês"})
    call(gestao, "criar", colecao="projetos", campos={"Projeto": "Site institucional"})
    call(
        gestao,
        "criar",
        colecao="tarefas",
        campos={"Tarefa": "Passo do site", "Subtarefa de": "Subir a campanha de tráfego"},
    )
    with gestao.db.session() as session:
        tasks = {t.title: t.icon for t in session.scalars(select(Task))}
        assert tasks["Subir a campanha de tráfego"] == "megaphone"
        assert tasks["Mandar o contrato"] == "rocket"  # quem pediu um ícone fica com ele
        assert tasks["Assinar o acordo"] == "signature"
        assert tasks["Passo do site"] is None  # subtarefa mantém a seta de passo
        assert session.scalars(select(Goal)).one().icon == "book"
        assert {p.name: p.icon for p in session.scalars(select(Project))}[
            "Site institucional"
        ] == "globe"
    # Editar um registro sem ícone dá um; com ícone, nunca troca.
    call(gestao, "editar", colecao="projetos", registro="Aurora", campos={"Status": "Ativo"})
    call(
        gestao,
        "editar",
        colecao="tarefas",
        registro="Mandar o contrato",
        campos={"Tarefa": "Reunião do contrato"},
    )
    with gestao.db.session() as session:
        assert {p.name: p.icon for p in session.scalars(select(Project))}["Aurora"] is None
        assert (
            session.scalars(select(Task).where(Task.title == "Reunião do contrato")).one().icon
            == "rocket"
        )


def test_a_card_with_an_unknown_icon_gets_one_by_subject():
    answer = (
        '{"titulo": "x", "caixas": [{"id": "a", "titulo": "Contrato assinado", '
        '"icone": "assinatura-x"}, {"id": "b", "titulo": "Zzz", "icone": "nada"}]}'
    )
    boxes = explain.parse(answer, set(icon_words.names()))["caixas"]
    assert [b["icone"] for b in boxes] == ["signature", "circle-dot"]


def test_old_records_without_icon_get_one_and_the_rest_stay(gestao):  # noqa: F811
    from gestao.domain.collections import COLLECTIONS
    from gestao.services import writes
    from gestao.services.records import RecordService

    with gestao.db.session() as session:
        records = RecordService(session)
        records.create(COLLECTIONS["tarefas"], {"title": "Pagar o boleto do servidor"})
        records.create(COLLECTIONS["tarefas"], {"title": "Ok"})
        records.create(COLLECTIONS["tarefas"], {"title": "Reunião", "icon": "rocket"})
        session.commit()
        preview = writes.fill_icons(session, None, dry_run=True)
        assert {i["titulo"]: i["icone"] for i in preview} == {
            "Pagar o boleto do servidor": "credit-card"
        }
        assert (
            session.scalars(select(Task).where(Task.title == "Pagar o boleto do servidor"))
            .one()
            .icon
            is None
        )
        writes.fill_icons(session, "claude")
        icons = {t.title: t.icon for t in session.scalars(select(Task))}
    assert icons == {"Pagar o boleto do servidor": "credit-card", "Ok": None, "Reunião": "rocket"}
