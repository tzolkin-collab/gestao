"""O que a aba Automação mostra: por onde cada regra passou, quem ela atendeu e o que ela
responderia a um comentário. Só leitura, a não ser copiar uma regra para outra conta."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gestao.i18n import Ui
from gestao.models import SocialComment, SocialMedia, SocialRule
from gestao.services import social

WINDOW = timedelta(days=30)
_RECENT = 6
_HANDLE = Ui("O gestão te avisa e guarda o perfil em Comentários, para você chamar por lá.")
_COPIED = (
    "name",
    "words",
    "public_text",
    "dm_text",
    "ask_follow",
    "reply_words",
    "link_text",
    "remind_text",
    "remind_button",
)


def _rules(session: Session, network: str) -> list[SocialRule]:
    asked = select(SocialRule).where(SocialRule.network == network).order_by(SocialRule.id)
    return list(session.scalars(asked))


def _steps(rule: SocialRule, seen: Counter[str]) -> list[dict[str, Any]]:
    """O caminho da pessoa, com quantas chegaram a cada passo e o campo que o muda."""
    first = {"key": "asked", "field": "words", "text": rule.words, "count": seen["asked"]}
    if social.kind(rule.network) == "youtube":
        return [
            first,
            {
                "key": "public",
                "field": "public_text",
                "text": rule.public_text,
                "count": seen["public"],
            },
            *(
                [
                    {
                        "key": "handle",
                        "field": "public_text",
                        "text": _HANDLE,
                        "count": seen["handle"],
                    }
                ]
                if social.says(rule.public_text, ["instagram", "insta"]) or seen["handle"]
                else []
            ),
        ]
    steps = [first]
    if rule.dm_text:
        steps.append(
            {"key": "dm", "field": "dm_text", "text": rule.dm_text, "count": seen["dm"]}
            | {"also": rule.public_text}
        )
    else:
        steps.append(
            {"key": "public", "field": "public_text", "text": rule.public_text}
            | {"count": seen["public"]}
        )
    if rule.ask_follow:
        steps += [
            {
                "key": "answer",
                "field": "reply_words",
                "text": rule.reply_words,
                "count": seen["answer"],
            },
            {
                "key": "link",
                "field": "link_text",
                "text": rule.link_text,
                "count": seen["link"],
                "also": rule.remind_text,
            },
        ]
    return steps


def board(session: Session, network: str, now: datetime | None = None) -> list[dict[str, Any]]:
    """Cada regra com os números dos últimos 30 dias e as últimas pessoas."""
    since = (now or datetime.now(UTC)) - WINDOW
    rules = _rules(session, network)
    people: dict[int, list[SocialComment]] = {rule.id: [] for rule in rules}
    asked = (
        select(SocialComment)
        .where(
            SocialComment.network == network,
            SocialComment.rule_id.is_not(None),
            SocialComment.at >= since,
        )
        .order_by(SocialComment.at.desc())
    )
    for comment in session.scalars(asked):
        if comment.rule_id in people:
            people[comment.rule_id].append(comment)
    out, taken = [], {}
    for rule in rules:
        mine = people[rule.id]
        seen: Counter[str] = Counter()
        for comment in mine:
            seen["asked"] += 1
            seen.update(comment.sent or [])
            seen["answer"] += bool(comment.last_message) or "link" in (comment.sent or [])
            seen["handle"] += bool(social.handle(comment.last_message))
            seen[f"is:{comment.state}"] += 1
        words = social.words_of(rule.words)
        # Duas regras ligadas com a mesma palavra: só a mais antiga responde.
        clash = next((taken[w] for w in words if w in taken), None) if rule.active else None
        if rule.active:
            taken = {**dict.fromkeys(words, rule.name), **taken}
        out.append(
            {
                "rule": rule,
                "steps": _steps(rule, seen),
                "waiting": seen["is:pending"],
                "failed": seen["is:failed"] + seen["is:unsure"],
                "last": mine[0].at if mine else None,
                "people": mine[:_RECENT],
                "more": len(mine) > _RECENT,
                "clash": clash,
            }
        )
    return out


def rehearse(session: Session, network: str, text: str) -> dict[str, Any]:
    """O que aconteceria com este comentário. Não grava nem envia nada."""
    if not text.strip():
        raise social.SocialProblem("Escreva um comentário para testar.")
    match = [r for r in _rules(session, network) if social.says(text, social.words_of(r.words))]
    rule = next((r for r in match if r.active), None) or (match[0] if match else None)
    if rule is None:
        return {"message": "Nenhuma regra responde a esse comentário.", "steps": []}
    media = session.scalar(select(SocialMedia.id).where(SocialMedia.network == network).limit(1))
    who = SocialComment(author="maria", media_id=media or "VIDEO")
    said = [("Mensagem privada", rule.dm_text), ("No comentário", rule.public_text)]
    if rule.ask_follow:
        said += [
            (f"Quando responder “{rule.reply_words}” e seguir", rule.link_text),
            ("Se ainda não segue", rule.remind_text),
        ]
    if not rule.active:
        head = f"“{rule.name}” responderia, mas está desligada."
    elif rule.auto:
        head = f"“{rule.name}” responde sozinha."
    else:
        head = f"“{rule.name}” prepara a resposta e espera o seu sim."
    steps = [{"label": label, "text": social.fill(body, who)} for label, body in said if body]
    return {"message": head, "steps": steps, "rule": rule.id}


def copy(session: Session, rule: SocialRule, target: str) -> SocialRule:
    """A mesma regra em outra conta da rede, desligada e pedindo aprovação."""
    if social.kind(target) != social.kind(rule.network) or target == rule.network:
        raise social.SocialProblem("Escolha outra conta da mesma rede.")
    return social.save_rule(session, target, {name: getattr(rule, name) for name in _COPIED})
