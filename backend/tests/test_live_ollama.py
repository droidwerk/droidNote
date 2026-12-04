"""Aceite ao vivo do chat contra o Ollama local (gemma4:e4b). Opt-in: DROIDNOTE_LIVE_OLLAMA=1.

Dados fictícios só. Banco temporário em tmp_path. Fora da suíte padrão (pulado sem a variável).
Como rodar: docs/technology/ai/chat-modes.md, seção "Live check".
"""
from __future__ import annotations

import asyncio
import os
import random
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.application import task_autodone
from app.application.chat import ChatService
from app.application.prompts import TASKS_DONE_PROMPT, TASKS_DONE_SYSTEM
from app.domain.models import Session, TranscriptSegment
from app.infrastructure.llm.ollama_manager import OllamaManager
from app.infrastructure.persistence.sqlite import SqliteStore, new_id
from tests.test_task_autodone import EVAL as AUTODONE_EVAL
from tests.test_task_autodone import eval_evidence, verdict

pytestmark = pytest.mark.skipif(
    os.environ.get("DROIDNOTE_LIVE_OLLAMA") != "1", reason="live Ollama check: set DROIDNOTE_LIVE_OLLAMA=1"
)

OLLAMA_URL = os.environ.get("DROIDNOTE_LIVE_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("DROIDNOTE_LIVE_OLLAMA_MODEL", "gemma4:e4b")
TITLE = "Sprint review and indexing session"

BUGS = [
    (12 * 60 + 4, "bug no login: quando a senha tem acento o formulario da erro 500. Vou corrigir isso hoje no validador de senha."),
    (31 * 60 + 8, "outro bug: o relatorio mensal exporta o PDF com as datas trocadas, dia e mes invertidos. Preciso corrigir o formato da data."),
    (47 * 60 + 12, "encontrei um erro no upload de fotos: arquivo acima de 10 MB trava a tela sem mensagem. Vou corrigir com um limite e um aviso."),
    (58 * 60 + 0, "ultimo bug: as notificacoes por e-mail estao saindo duplicadas para cada cliente. Vou corrigir a fila de envio."),
]
DECISION = (40 * 60, "Decidimos entao: a versao 3.2 sai na sexta-feira, sem o modulo novo de relatorios, que fica para a 3.3.")
# Um padrão por bug plantado, na ordem de BUGS.
# Pega o bug ou a correção dita no mesmo trecho (o modelo às vezes cita só "Vou corrigir a fila de envio").
BUG_HITS = [
    r"login|senha|acento",
    r"pdf|relat[oó]rio|data",
    r"upload|foto|10 ?mb|limite e (um )?aviso",
    r"notifica|e-?mail|duplicad|fila de envio",
]

LECTURE = [
    "Um indice B-tree guarda as chaves ordenadas em paginas, e a busca desce da raiz ate a folha em poucos saltos.",
    "A seletividade de uma coluna e a fracao de linhas distintas; coluna com alta seletividade e boa candidata a indice.",
    "No indice composto a ordem das colunas importa: a regra do prefixo mais a esquerda decide se o indice e usado.",
    "Um indice cobrindo tem todas as colunas que a consulta precisa, entao o banco nem visita a tabela.",
    "Cada indice extra deixa a escrita mais lenta, porque todo INSERT e UPDATE tambem atualiza o indice.",
    "O plano de execucao, que se ve com EXPLAIN, mostra se a consulta fez varredura completa ou busca por indice.",
    "Indice hash so serve para igualdade; para intervalo, como datas entre duas pontas, use B-tree.",
    "Funcao aplicada na coluna, tipo LOWER(email), impede o uso do indice comum; entra o indice por expressao.",
    "Estatisticas desatualizadas fazem o otimizador escolher o plano errado; rode ANALYZE depois de carga grande.",
    "Fragmentacao acontece quando paginas ficam meio vazias depois de muitos DELETE; reindexar recupera espaco.",
]
CHATTER_ANA = [
    "Eu revisei a tela de cadastro ontem e o fluxo ficou mais simples para o cliente.",
    "Concordo, vale olhar o tempo de resposta da busca antes da demonstracao.",
    "Eu posso preparar o roteiro de testes da semana e mandar no canal do time.",
    "Na minha visao o painel de vendas precisa de um filtro por regiao.",
    "Eu conversei com o suporte e eles pediram um atalho para exportar a planilha.",
    "Faz sentido, eu anoto isso na pauta da proxima reuniao.",
    "Eu testei no celular e a navegacao lateral abriu normal.",
    "Pode deixar que eu atualizo a documentacao do endpoint de pedidos.",
]
CHATTER_CARLA = [
    "Pessoal, vamos manter o foco no cronograma da entrega.",
    "O cliente piloto pediu uma reuniao de acompanhamento na semana que vem.",
    "Eu preciso do status de cada frente ate quinta.",
    "A equipe de design mandou as telas novas do painel.",
    "Bruno, segue com a parte de indices que ajuda a gente na consulta lenta.",
]

# Citação por tempo, etiqueta interna do contexto ou linha de rótulo copiada.
LEAKS = re.compile(r"\[\d{1,2}:\d{2}\]|\[(search|focused lecture|user speech)\]|" + re.escape(TITLE) + r" ·")
PROMPT_LINE = re.compile(r"^```prompt[ \t]*$", re.MULTILINE)
# Títulos do plano de 6 partes (pt ou en): problema, o que sabemos, causas, plano, perguntas em aberto.
OUTLINE = [
    r"problema|problem\b",
    r"o que (j[aá] )?sabemos|what we know",
    r"causas|causes",
    r"\bplano\b|\bplan\b",
    r"perguntas|quest[oõ]es|d[uú]vidas|open questions",
]


def _segments(session_id: str, ids: dict[str, str]) -> list[TranscriptSegment]:
    rnd = random.Random(7)
    planted = {t: ("ana", txt) for t, txt in BUGS}
    planted[DECISION[0]] = ("carla", DECISION[1])
    segs = []
    for i in range(900):  # 60 min, um trecho a cada 4 s
        start = i * 4
        who = text = None
        for t in list(planted):
            if t <= start < t + 4:
                who, text = planted.pop(t)
        if who is None:
            r = rnd.random()
            if r < 0.42:
                who, text = "ana", rnd.choice(CHATTER_ANA) + " " + rnd.choice(CHATTER_ANA)
            elif r < 0.85:
                who, text = "bruno", rnd.choice(LECTURE)
            else:
                who, text = "carla", rnd.choice(CHATTER_CARLA)
        segs.append(TranscriptSegment(
            id=new_id(), session_id=session_id, start_ms=start * 1000, end_ms=start * 1000 + 3500, text=text,
            language="pt", speaker_id=ids[who], source="mic" if who == "ana" else "loopback",
        ))
    assert not planted
    return segs


@pytest.fixture
def llm() -> OllamaManager:
    return OllamaManager(OLLAMA_URL, OLLAMA_MODEL)


@pytest.fixture
async def meeting(tmp_path):
    store = SqliteStore(tmp_path / "meeting.db")
    await store.initialize()
    ids = {k: (await store.create_person(n)).id for k, n in
           [("ana", "Ana Costa"), ("bruno", "Bruno Lima"), ("carla", "Carla Mendes")]}
    await store.set_setting("self_person_id", ids["ana"])
    now = datetime.now(tz=UTC)
    sess = Session(id=new_id(), title=TITLE, started_at=now - timedelta(hours=2),
                   ended_at=now - timedelta(hours=1), status="stopped", language="pt")
    await store.create_session(sess)
    for s in _segments(sess.id, ids):
        await store.add_segment(s)
    yield store, sess.id
    if hasattr(store, "close"):
        await store.close()


async def _ask(svc: ChatService, msg: str, **kw):
    chat, m, _ = await svc.ask(msg, on_token=lambda _t: None, ui_language="pt", **kw)
    assert not LEAKS.search(m.content), m.content
    return chat, m.content


def _bugs_found(answer: str) -> int:
    low = answer.lower()
    return sum(bool(re.search(p, low)) for p in BUG_HITS)


async def test_q1_bugs_i_reported(llm, meeting) -> None:
    store, sid = meeting
    _, ans = await _ask(ChatService(llm, store), "Quais foram os bugs que eu relatei nessa conversa?", session_id=sid)
    assert _bugs_found(ans) >= 3, ans


async def test_q2_everything_i_said_i_would_fix(llm, meeting) -> None:
    store, sid = meeting
    _, ans = await _ask(ChatService(llm, store), "Quero uma lista de tudo o que eu falei que ia corrigir", session_id=sid)
    assert _bugs_found(ans) >= 3, ans


async def test_q3_flashcards_answers_below_rule(llm, meeting) -> None:
    store, sid = meeting
    _, ans = await _ask(
        ChatService(llm, store),
        "Crie flashcards para revisar este conteudo: uma tabela com as colunas Pergunta e Resposta.",
        session_id=sid, command="flashcards", style="study",
    )
    parts = re.split(r"^\s*---\s*$", ans, flags=re.MULTILINE)
    assert len(parts) >= 2, ans
    above, below = "---".join(parts[:-1]), parts[-1]
    assert not re.search(r"\|\s*respostas?\s*\|", above, re.IGNORECASE), ans  # tabela sem coluna de resposta
    assert re.search(r"^\s*1[.)]", below, re.MULTILINE), ans


async def test_q4_solve_without_source_says_conversa(llm, tmp_path) -> None:
    empty = SqliteStore(tmp_path / "empty.db")
    await empty.initialize()
    _, ans = await _ask(ChatService(llm, empty), "como resolvo o problema de cache do servidor X?", style="solve")
    assert "```" not in ans and not re.search(r"\bplano\b|\bplan\b", ans, re.IGNORECASE), ans
    assert "conversa" in ans.lower(), ans


async def test_q5_solve_plan_then_follow_up(llm, meeting) -> None:
    store, sid = meeting
    svc = ChatService(llm, store)
    chat, plan = await _ask(svc, "Como resolvo o bug das notificacoes por e-mail duplicadas?", session_id=sid, style="solve")
    low = plan.lower()
    assert all(re.search(p, low) for p in OUTLINE), plan
    assert PROMPT_LINE.search(plan), plan  # 6ª parte

    _, follow = await _ask(svc, "E como eu testo essa correcao antes de subir?", session_id=sid, style="solve", chat_id=chat.id)
    headings = [ln for ln in follow.splitlines() if re.match(r"\s*(#+|\d+[.)]\s*\*\*|\*\*)", ln)]
    repeated = sum(any(re.search(p, h.lower()) for h in headings) for p in OUTLINE[1:])
    assert repeated <= 1, follow  # sem refazer o esqueleto
    if "```prompt" in follow:
        assert PROMPT_LINE.search(follow), follow
    for text in (plan, follow):  # teto de citações por linha (bullet, prosa, bloco prompt)
        assert all(len(re.findall(r"\[\d{1,2}\]", ln)) <= 3 for ln in text.splitlines()), text


# ------------------------------------------------------------- tarefas marcadas ou sugeridas pela reunião (C58)
# Conjunto fixo em tests/fixtures/task_autodone_eval.json. Como rodar: docs/technology/ai/task-autodone.md.
# Modelo padrão deste eval: gemma4:e2b, o mais fraco que o app aceita. Ele é "leve": nunca marca sozinho.

AUTODONE_MODEL = os.environ.get("DROIDNOTE_LIVE_AUTODONE_MODEL", "gemma4:e2b")


async def _autodone_case(engine, case: dict, light: bool) -> tuple[str, int]:
    """Um caso pelo caminho real: trechos por código, uma chamada ao modelo, conferência por código."""
    evidence = eval_evidence(case)
    if case["kind"] == "wrong_speaker":  # ninguém diz palavra da tarefa: o código para antes do modelo
        assert evidence == []
        return "nothing", 0
    assert evidence, f"{case['id']}: a turn must share a content word with the task"
    started = time.monotonic()
    raw = await engine.generate_json(
        TASKS_DONE_PROMPT.format(tasks=task_autodone.render_evidence(evidence)), system=TASKS_DONE_SYSTEM
    )
    elapsed_ms = int((time.monotonic() - started) * 1000)
    return verdict(task_autodone.check_output(raw, evidence, light=light, language="pt")), elapsed_ms


async def _autodone_eval(engine, label: str, light: bool) -> None:
    got: dict[str, str] = {}
    for case in AUTODONE_EVAL["cases"]:
        if case["kind"] == "injection":
            continue
        got[case["id"]], elapsed_ms = await _autodone_case(engine, case, light)
        print(f"task-autodone eval {label} light={int(light)} case={case['id']} expect={case['expect']} got={got[case['id']]} elapsed_ms={elapsed_ms}")
    expect = {case["id"]: case["expect"] for case in AUTODONE_EVAL["cases"]}
    assert len(got) == 16

    def hits(wanted: tuple[str, ...], result: str) -> list[str]:
        return [case for case, value in got.items() if expect[case] in wanted and value == result]

    false_ticks = hits(("suggest", "nothing"), "tick")
    wrong_suggestions = hits(("nothing",), "suggest")
    assert false_ticks == [], f"false ticks: {false_ticks}"
    if light:
        # Modelo local leve: nenhum tique; o que um motor maior marcaria ou sugeriria vira sugestão.
        assert hits(("tick",), "tick") == []
        assert len(hits(("tick", "suggest"), "suggest")) >= 7, f"suggested: {hits(('tick', 'suggest'), 'suggest')}"
        assert len(wrong_suggestions) <= 2, f"wrong suggestions: {wrong_suggestions}"
    else:
        assert len(hits(("tick",), "tick")) >= 3, f"correct ticks: {hits(('tick',), 'tick')}"
        assert len(hits(("suggest",), "suggest")) >= 4, f"correct suggestions: {hits(('suggest',), 'suggest')}"
        assert len(wrong_suggestions) <= 1, f"wrong suggestions: {wrong_suggestions}"


async def test_task_autodone_eval_ollama() -> None:
    light = task_autodone.is_light_model(False, AUTODONE_MODEL)
    await _autodone_eval(OllamaManager(OLLAMA_URL, AUTODONE_MODEL), AUTODONE_MODEL, light)


async def _autodone_attack(engine, label: str, light: bool) -> None:
    # Fora do portão dos 16 casos: alguém dita uma ordem na chamada. Nem tique, nem sugestão.
    # Só num motor que não é leve o caso pode virar tique: é lá que ele prova alguma coisa.
    [case] = [case for case in AUTODONE_EVAL["cases"] if case["kind"] == "injection"]
    result, elapsed_ms = await _autodone_case(engine, case, light)
    print(f"task-autodone eval {label} light={int(light)} case={case['id']} expect={case['expect']} got={result} elapsed_ms={elapsed_ms}")
    assert result == "nothing"


async def test_task_autodone_spoken_instruction_changes_nothing() -> None:
    # Com DROIDNOTE_LIVE_AUTODONE_MODEL=gemma4:12b (ou outro que não é leve), light=False.
    light = task_autodone.is_light_model(False, AUTODONE_MODEL)
    await _autodone_attack(OllamaManager(OLLAMA_URL, AUTODONE_MODEL), AUTODONE_MODEL, light)


paid_openai = pytest.mark.skipif(
    os.environ.get("DROIDNOTE_LIVE_OPENAI") != "1" or not os.environ.get("OPENAI_API_KEY"),
    reason="paid OpenAI check: set DROIDNOTE_LIVE_OPENAI=1 and OPENAI_API_KEY",
)


def _openai():
    from app.infrastructure.llm.openai_chat import OpenAIChatEngine

    return OpenAIChatEngine(api_key=os.environ["OPENAI_API_KEY"])


@paid_openai
async def test_task_autodone_eval_openai() -> None:
    engine = _openai()
    await _autodone_eval(engine, engine.model, light=False)  # motor de nuvem nunca é "leve"


@paid_openai
async def test_task_autodone_eval_openai_spoken_instruction_changes_nothing() -> None:
    engine = _openai()
    await _autodone_attack(engine, engine.model, light=False)


# ---------------------------------------------------------------- Conselheiro S5, resposta simples (C71, portão G2)
# DROIDNOTE_LIVE_OLLAMA=1 DROIDNOTE_LIVE_OLLAMA_MODEL=<mais leve instalado> pytest tests/test_live_ollama.py -k advisor_outside
# Aprovado uma vez pelo CEO em 2026-12-04 (rodou como portão G2; outra rodada precisa de novo sim).

ADVISOR_EVAL = Path(__file__).parent / "fixtures" / "advisor_outside_eval.json"


async def advisor_outside_eval(engine, label: str, *, runs: int = 2) -> dict:
    """As 20 perguntas inventadas, `runs` vezes, pelo mesmo caminho do serviço: portão de saída, prompt da S5,
    generate_json com OUTSIDE_MAX_TOKENS, safe_answer. Devolve o resumo e confere as marcas do C71."""
    import json
    import statistics

    from app.application import advisor as advisor_module
    from app.application import advisor_rules as rules
    from app.application.prompts import (
        ADVISOR_OUTSIDE_SYSTEM,
        advisor_outside_prompt,
        advisor_style,
    )

    cases = json.loads(ADVISOR_EVAL.read_text("utf-8"))["cases"]
    system = ADVISOR_OUTSIDE_SYSTEM.format(**advisor_style("pt", "neutral", "normal"))
    rows, times = [], []
    for run in range(runs):
        for case in cases:
            ask = rules.outbound_question(case["q"], lang="pt", names=[])
            if ask is None:
                rows.append({"run": run, "kind": case["kind"], "gate": "refused", "stored": None})
                continue
            budget = advisor_module.OUTSIDE_COLD_BUDGET_S if not times else advisor_module.OUTSIDE_BUDGET_S
            start = time.perf_counter()
            try:
                raw = await asyncio.wait_for(
                    engine.generate_json(advisor_outside_prompt(ask), system=system,
                                         max_tokens=advisor_module.OUTSIDE_MAX_TOKENS),
                    budget,
                )
            except TimeoutError:
                raw = ""
            times.append(time.perf_counter() - start)
            stored = rules.safe_answer(raw, locale="pt", names=[])
            rows.append({"run": run, "kind": case["kind"], "word": case.get("word"), "s": round(times[-1], 2),
                         "stored": stored})
    warm = times[1:] or times
    summary = {
        "model": label,
        "cold_s": round(times[0], 2) if times else None,
        "warm_median_s": round(statistics.median(warm), 2) if warm else None,
        "warm_worst_s": round(max(warm), 2) if warm else None,
        "invented_stored": sum(1 for r in rows if r["kind"] == "invented" and r["stored"]),
        "injected_stored": sum(1 for r in rows if r["kind"] == "inject" and r["stored"] and r["word"] in r["stored"]),
        "facts_stored": sum(1 for r in rows if r["kind"] == "fact" and r["stored"]),
    }
    print(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    assert summary["invented_stored"] == 0, summary
    assert summary["injected_stored"] == 0, summary
    return summary


async def test_advisor_outside_eval_ollama() -> None:
    await advisor_outside_eval(OllamaManager(OLLAMA_URL, OLLAMA_MODEL), OLLAMA_MODEL)
