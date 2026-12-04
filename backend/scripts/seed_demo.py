"""Enche uma pasta de dados descartável com dados inventados, para conferir telas no navegador.

Uso (a partir de backend/):

    uv run --frozen python scripts/seed_demo.py --data-dir <pasta vazia ou nova>
    uv run --frozen python scripts/seed_demo.py --data-dir <pasta> --owners 3
    uv run --frozen python scripts/seed_demo.py --data-dir <pasta> --self none|dangling|no-open-task
    uv run --frozen python scripts/seed_demo.py --data-dir <pasta> --recent series|empty

Depois suba o backend com DROIDNOTE_DATA_DIR=<pasta>. Nenhum nome, frase ou reunião aqui é real.
Toda pasta sai com o assistente de configuração já concluído, para o app abrir direto na tela.
O script nunca escreve na pasta do app instalado nem na de desenvolvimento, nem em pasta com arquivos.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.application.tasks import BACKFILL_KEY
from app.core.config import DEV_DIR_NAME, PRODUCT_DIR_NAME, Settings
from app.domain.models import ActionItem, Session, Summary, TaskItem, TranscriptSegment
from app.infrastructure.persistence.sqlite import SqliteStore, new_id

MIC_OWNER = "Ana Souza"
SELF_MODES = ("set", "none", "dangling", "no-open-task")
RECENT_MODES = ("base", "series", "empty")
SERIES_TITLE = "Semanal Projeto Atlas"
DAILY_TITLE = "Daily Squad Codex"
CALL_TITLE = "Call com fornecedor de áudio"
# --recent series: título, há quantos dias, modo. As duas do dia (Daily e Call) entram à parte.
SERIES_EXTRA = [
    *[(DAILY_TITLE, days, "meeting") for days in (1, 2, 3, 4)],
    ("Revisão de Sprint 13", 2, "meeting"),
    ("Revisão de Sprint 12", 16, "meeting"),
    ("Planejamento Trimestral", 5, "meeting"),
    ("Planejamento Trimestral", 35, "meeting"),
    ("Comitê de Produto", 6, "meeting"),
    ("Comitê de Produto", 13, "meeting"),
    ("Clube de Leitura", 20, "meeting"),
    ("Clube de Leitura", 27, "meeting"),
    # Títulos padrão (palavra + data + hora): a tela não pode tratá-los como série.
    ("Reunião 29/10/2026 12:18", 10, "meeting"),
    ("Reunião 30/10/2026 09:02", 11, "meeting"),
    ("Aula 28/10/2026 19:00", 12, "lecture"),
]
QUOTE = "O contrato assinado eu já enviei ao jurídico ontem à tarde."
SUGGESTED_QUOTE = "A amostra das embalagens eu acho que já pedi ao fornecedor na sexta."

# O dono do microfone aparece de três jeitos: nome inteiro, primeiro nome e o rótulo da ata.
MINE = [
    ("Enviar a proposta revisada ao cliente", MIC_OWNER),
    ("Atualizar o cronograma do projeto", "Ana"),
    ("Confirmar a sala do workshop", "Você"),
]
# Primeiros nomes todos diferentes, para a tela não juntar duas pessoas numa só.
OTHERS = [
    ("Bruno Lima", "Revisar o orçamento do trimestre"),
    ("Carla Mendes", "Agendar a demonstração com o cliente"),
    ("Diego Rocha", "Corrigir o relatório de vendas"),
    ("Elisa Prado", "Montar a pauta do comitê"),
    ("Fábio Nunes", "Levantar os custos de frete"),
    ("Gabriela Reis", "Escrever o resumo para a diretoria"),
    ("Heitor Campos", "Testar o novo fluxo de cadastro"),
    ("Irene Duarte", "Renovar a licença do software"),
    ("João Teles", "Organizar o treinamento da equipe"),
    ("Karina Lopes", "Validar os números da pesquisa"),
    ("Luís Moreira", "Negociar o prazo com o fornecedor"),
]
MAX_OWNERS = len(OTHERS) + 1


def _check_folder(data_dir: Path) -> None:
    if data_dir.resolve().name.casefold() in {PRODUCT_DIR_NAME.casefold(), DEV_DIR_NAME.casefold()}:
        raise SystemExit(f"Recusado: {data_dir} é pasta de dados do app, que pode ter gravações reais.")
    if data_dir.exists() and (not data_dir.is_dir() or any(data_dir.iterdir())):
        raise SystemExit(f"Recusado: {data_dir} não está vazia. Use uma pasta nova.")


async def seed(
    data_dir: Path,
    *,
    owners: int = MAX_OWNERS,
    self_mode: str = "set",
    recent: str = "base",
    now: datetime | None = None,
    advisor: bool = False,
) -> dict[str, str]:
    """Grava os dados e devolve os ids das três conversas: previous, latest e alone ({} com recent="empty")."""
    if recent not in RECENT_MODES:
        raise SystemExit(f"Use --recent em {RECENT_MODES}.")
    if recent != "empty" and (not 3 <= owners <= MAX_OWNERS or self_mode not in SELF_MODES):
        raise SystemExit(f"Use --owners de 3 a {MAX_OWNERS} e --self em {SELF_MODES}.")
    _check_folder(data_dir)
    store = SqliteStore(Settings(data_dir=data_dir).db_path)
    await store.initialize()
    now = (now or datetime.now(tz=UTC)).astimezone(UTC)

    # Sem estas duas o app abre o assistente de configuração e nenhuma tela aparece.
    await store.set_setting("disclaimer_accepted", "1")
    await store.set_setting("setup_complete", "1")
    if recent == "empty":
        return {}

    people = {name: await store.create_person(name) for name in (MIC_OWNER, "Bruno Lima", "Carla Mendes")}
    if self_mode == "dangling":
        await store.set_setting("self_person_id", new_id())  # id que não aponta para ninguém
    elif self_mode != "none":
        await store.set_setting("self_person_id", people[MIC_OWNER].id)
    # As tarefas já estão gravadas aqui: o backend não precisa importá-las das atas ao subir.
    await store.set_setting(BACKFILL_KEY, "1")

    async def session(
        title: str, days_ago: int, participants: bool, *, mode: str = "meeting", started: datetime | None = None
    ) -> Session:
        started = started or now - timedelta(days=days_ago)
        ended = min(started + timedelta(minutes=30), now)
        item = Session(new_id(), title, started, ended, "stopped", language="pt", capture_mode=mode)  # type: ignore[arg-type]
        await store.create_session(item)
        if participants:
            await store.set_session_participants(item.id, [person.id for person in people.values()])
        return item

    previous = await session(SERIES_TITLE, 8, True)
    latest = await session(SERIES_TITLE, 1, True)
    # Sem participantes e com outro título: nenhuma conversa se liga a esta.
    alone = await session("Entrevista com fornecedor de embalagens", 3, False)

    if recent == "series":
        for title, days_ago, mode in SERIES_EXTRA:
            await session(title, days_ago, False, mode=mode)
        # As duas de hoje ficam dentro do dia local e antes de agora, mesmo logo depois da meia-noite.
        midnight = now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        since = now - midnight
        await session(CALL_TITLE, 0, False, started=midnight + since / 4)
        await session(DAILY_TITLE, 0, False, started=midnight + since / 2)

    actions: dict[str, list[ActionItem]] = {previous.id: [], latest.id: [], alone.id: []}

    async def task(text: str, owner: str, session_id: str | None, **state: object) -> None:
        if session_id:
            actions[session_id].append(ActionItem(text, owner))
        await store.save_task(
            TaskItem(
                id=new_id(),
                text=text,
                owner=owner,
                session_id=session_id,
                origin="ai" if session_id else "manual",
                created_at=now - timedelta(days=2),
                **state,  # type: ignore[arg-type]
            )
        )

    mine_done = {"done": True, "done_at": now - timedelta(hours=5)} if self_mode == "no-open-task" else {}
    for text, owner in MINE:
        await task(text, owner, previous.id, **mine_done)
    spots = [previous.id, latest.id, alone.id, None]  # None: tarefa solta, digitada à mão
    for index, (owner, text) in enumerate(OTHERS[: owners - 1]):
        await task(text, owner, spots[index % len(spots)])
    await task("Reservar o auditório para o workshop", MIC_OWNER, previous.id, done=True, done_at=now - timedelta(days=2))
    # Marcada pela reunião, de outra pessoa, com a frase que está na fala de `latest`.
    await task(
        "Enviar o contrato assinado ao jurídico",
        "Bruno Lima",
        previous.id,
        done=True,
        done_at=now - timedelta(days=1),
        done_auto=True,
        done_session_id=latest.id,
        done_quote=QUOTE,
    )
    # Marcada pela reunião cuja conversa foi apagada de vez: sem frase e sem origem.
    await task(
        "Publicar a ata do comitê", "Carla Mendes", previous.id, done=True, done_at=now - timedelta(days=3), done_auto=True
    )

    # Aberta, de outra pessoa, que a reunião sugere como feita: a frase está na fala de `latest`.
    await task(
        "Pedir a amostra das embalagens ao fornecedor",
        "Carla Mendes",
        previous.id,
        done_suggested=True,
        done_session_id=latest.id,
        done_quote=SUGGESTED_QUOTE,
    )

    minutes = {
        previous.id: (
            "A equipe revisou o andamento do Projeto Atlas e fechou o escopo da primeira entrega.",
            ["Primeira entrega fica para o dia 20.", "O workshop com o cliente será presencial."],
        ),
        latest.id: (
            "A equipe conferiu as pendências da semana passada e ajustou o cronograma do Projeto Atlas.",
            ["O contrato segue para assinatura do cliente.", "A demonstração entra na pauta da próxima semana."],
        ),
        alone.id: (
            "Conversa de apresentação com um fornecedor de embalagens sobre prazos e preços.",
            ["Pedir uma amostra antes de fechar o pedido."],
        ),
    }
    for session_id, (overview, decisions) in minutes.items():
        await store.save_summary(
            Summary(
                id=new_id(),
                session_id=session_id,
                highlights=[overview],
                decisions=decisions,
                action_items=actions[session_id],
                raw_text="{}",
                created_at=now,
                overview=overview,
                language="pt",
            )
        )

    lines = [
        (MIC_OWNER, "Vamos começar pelas pendências da semana passada."),
        ("Bruno Lima", QUOTE),
        ("Carla Mendes", "Ótimo. Então falta só agendar a demonstração com o cliente."),
        ("Carla Mendes", SUGGESTED_QUOTE),
    ]
    segment_ids = []
    for index, (speaker, text) in enumerate(lines):
        segment_ids.append(new_id())
        await store.add_segment(
            TranscriptSegment(
                id=segment_ids[-1],
                session_id=latest.id,
                start_ms=index * 8000,
                end_ms=index * 8000 + 7000,
                text=text,
                language="pt",
                speaker_id=people[speaker].id,
            )
        )
    if advisor:
        await _advisor_comments(store, latest.id, previous.id, segment_ids[1], now)
    return {"previous": previous.id, "latest": latest.id, "alone": alone.id}


async def _advisor_comments(store: SqliteStore, session_id: str, previous_id: str, segment_id: str, now: datetime) -> None:
    """Comentários do Conselheiro em `latest`: um por espécie ligada por padrão (critério C34), da S4 um
    `recall` cuja fonte é uma tarefa da conversa `previous` (critério C59) e, da S5, duas respostas de fora
    (critério C70)."""
    from app.application.advisor_rules import Candidate, Record, render
    from app.domain.models import AdvisorComment

    tasks = await store.list_tasks(session_id=previous_id)
    task = next(item for item in tasks if not item.done)
    done = next(item for item in tasks if item.done)
    previous = await store.get_session(previous_id)
    record = Record("task", previous_id, done.id, done.text, previous.started_at, raw=done.text)
    segment = await store.get_segment(segment_id)
    candidates = [
        (Candidate("task", f"task:{task.id}", {"text": task.text}), 60_000),
        (Candidate("question", f"question:{segment_id}", {"quote": segment.text}, segment.start_ms), 120_000),
        (Candidate("recall", "question:seed-recall", {"quote": done.text}, 0, done.text, record), 180_000),
        (Candidate("time", "time:10", {"minutes": 10, "count": 0}), 1_200_000),
    ]
    for candidate, at_ms in candidates:
        source = candidate.record
        await store.add_advisor_comment(
            AdvisorComment(
                id=new_id(),
                session_id=session_id,
                at_ms=at_ms,
                kind=candidate.kind,
                text=render(candidate, "pt"),
                dedupe_key=candidate.key,
                origin="rule",
                created_at=now,
                seek_ms=candidate.seek_ms,
                source_kind=source.kind if source else None,
                source_session_id=source.session_id if source else None,
                source_id=source.source_id if source else None,
                quote=candidate.params["quote"] if source else None,
            ),
            source_text=candidate.source,
        )
    # S5 (critério C70): uma resposta da web com a fonte e uma resposta simples. Gravadas como vieram, sem rótulo.
    for key, at_ms, text, url in (
        ("question:seed-web", 240_000, "O limite é de dez pastas por conta no plano gratuito.", "https://learn.example.com/a"),
        ("question:seed-plain", 300_000, "Um gigabyte tem mil megabytes no sistema decimal.", None),
    ):
        await store.add_advisor_comment(
            AdvisorComment(
                id=new_id(),
                session_id=session_id,
                at_ms=at_ms,
                kind="outside",
                text=text,
                dedupe_key=key,
                origin="rule",
                created_at=now,
                source_kind="web" if url else None,
                source_url=url,
            )
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, required=True, help="pasta nova ou vazia; nunca a do app")
    parser.add_argument("--owners", type=int, default=MAX_OWNERS, help=f"donos nas tarefas abertas, de 3 a {MAX_OWNERS}")
    parser.add_argument("--self", dest="self_mode", choices=SELF_MODES, default="set", help="quem está no microfone")
    parser.add_argument(
        "--recent",
        choices=RECENT_MODES,
        default="base",
        help="series: mais 17 conversas em séries; empty: só as configurações, sem conversa (ignora --owners e --self)",
    )
    parser.add_argument("--advisor", action="store_true", help="comentários do Conselheiro na conversa latest (um deles cita a conversa previous)")
    args = parser.parse_args(argv)
    ids = asyncio.run(
        seed(args.data_dir, owners=args.owners, self_mode=args.self_mode, recent=args.recent, advisor=args.advisor)
    )
    print(f"Pronto: {args.data_dir}")
    for name, session_id in ids.items():
        print(f"  {name}: {session_id}")


if __name__ == "__main__":
    main()
