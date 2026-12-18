"""Conselheiro, parceiro de reunião: gatilhos locais, contexto mascarado, portões, estado da reunião, pesquisa,
tetos, status e "Ponto de apoio". Store real num arquivo temporário, modelo e pesquisa falsos, nenhuma rede.
Falas, nomes e documentos inventados."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from app.application import advisor as advisor_module
from app.application import advisor_rules as rules
from app.application.advisor_recall import AdvisorRecall
from app.application.summarize import summary_to_markdown
from app.domain.models import (
    AdvisorComment,
    ChatDocument,
    DocumentChunk,
    Session,
    Summary,
    TaskItem,
    TranscriptSegment,
)
from app.infrastructure.persistence.sqlite import new_id
from tests import test_advisor_outside as out


def reply(acao: str = "silencio", texto: str = "", fontes=(), pesquisa: str = "", estado=None) -> str:
    return json.dumps({"acao": acao, "texto": texto, "fontes": list(fontes), "pesquisa": pesquisa,
                       "estado": estado or {"assunto": "", "decisoes": [], "dados": [], "abertas": []}})


SILENT = reply()
ASK_YOU = "Você pode confirmar o prazo de entrega do contrato do fornecedor?"
DOC_TEXT = "Cláusula 4: o prazo de entrega do contrato do fornecedor é 20/01 e o valor é fixo."
ANSWER = reply("responder", "O prazo de entrega é 20/01, segundo a cláusula 4.", ["doc1"])


async def _env(tmp_path, lines=((ASK_YOU, 5_000, 10_000, "loopback"),), answers=(SILENT,), **kw):
    return await out._setup(tmp_path, answers=answers, lines=lines, **kw)


async def _doc(env, text: str = DOC_TEXT, name: str = "Contrato Fornecedor.docx") -> ChatDocument:
    doc = ChatDocument(id=new_id(), name=name, kind="docx", size=1, pages=1, chunks=1, chars=len(text),
                       created_at=datetime.now(tz=UTC), session_id=env.session.id)
    await env.store.save_document(doc, [DocumentChunk(doc.id, 0, text)])
    return doc


async def _say(env, text: str, end_ms: int, source: str = "loopback", **kw) -> TranscriptSegment:
    segment = TranscriptSegment(id=new_id(), session_id=env.session.id, start_ms=end_ms - 3000, end_ms=end_ms,
                                text=text, speaker_cluster="v9" if source == "mic" else "v1", source=source, **kw)
    await env.store.add_segment(segment)
    return segment


async def _ticks(env, n: int = 3, step: float = 20) -> list:
    got = []
    for _ in range(n):
        got.append(await env.service.tick())
        env.clock.t += step
    return got


def _code(env) -> str | None:
    return (env.service._last or {}).get("code")


async def _comments(env) -> list[AdvisorComment]:
    return await env.store.list_advisor_comments(env.session.id)


def _ctx(trigger="pedido", kinds=rules.PARTNER_KINDS, sources=None, recent=(), shown=(), masks=None):
    return rules.PartnerCtx(trigger=trigger, kinds=frozenset(kinds), masks=masks or rules.Masks(),
                            sources=sources if sources is not None else {"doc1": "Contrato", "reuniao1": "03/11/2026"},
                            recent=recent, shown=shown)


# ------------------------------------------------------------------------- gatilhos locais (puros)


@pytest.mark.parametrize(("text", "group", "chatter"), [
    ("Bom dia, tudo bem?", False, True),
    ("Raul, tudo bem?", False, True),
    ("Raul, o que é bug?", False, True),
    ("Raul, alguém vem hoje?", False, True),
    ("Raul, dá pra ver minha tela?", False, True),
    ("Raul, qual o prazo?", False, False),
    ("Raul, o que significa reconciliação bancária?", False, False),  # definição direta: pode ir ao modelo
    ("Can you hear me?", False, True),
    ("¿Me escuchan bien?", False, True),
    ("o que é bug?", True, True),
    ("alguém vem hoje?", True, True),
    ("Bom dia, tudo bem com todos?", True, True),
    ("dá pra ver minha tela?", True, True),
    ("o que significa reconciliação bancária?", True, True),  # definição com até 3 palavras de assunto
    ("what does SLA mean?", True, True),
    ("Alguém tem dúvida sobre o orçamento da obra?", True, False),
    ("Qual o prazo de entrega do contrato com o fornecedor?", True, False),
    ("Bom dia, quem fecha o orçamento da reforma do galpão?", True, False),  # cumprimento antes de um assunto
])
def test_small_talk(text, group, chatter) -> None:
    assert rules.small_talk(text, ["Raul Tessa"], group=group) is chatter


@pytest.mark.parametrize(("text", "hesitates"), [
    ("Não lembro qual era o prazo da entrega", True),
    ("NÃO ME LEMBRO do valor do contrato", True),
    ("Como era mesmo o nome da cláusula?", True),
    ("Deixa eu ver aqui o orçamento", True),
    ("Se não me engano ficou para março", True),
    ("Esqueci o valor da parcela", True),
    ("I don't remember the deadline", True),
    ("What was the budget for the venue?", True),
    ("No me acuerdo del plazo", True),
    ("¿Cuál era el presupuesto?", True),
    ("O esquecimento do prazo atrasou a obra", False),
    ("Lembro bem do valor do contrato", False),
])
def test_hesitation(text, hesitates) -> None:
    assert rules.hesitation(text) is hesitates


@pytest.mark.parametrize(("text", "checkable"), [
    ("O prazo de entrega do contrato ficou para 25/01", True),
    ("A entrega ficou para março com o fornecedor", True),
    ("O orçamento da obra fechou em dois milhões de reais", True),
    ("A taxa do serviço subiu três % no mês", True),
    ("Estamos usando a versão v2.1 do sistema", True),
    ("The venue costs ten thousand for the weekend", True),
    ("O prazo de entrega do contrato é dia 20?", False),  # pergunta
    ("Vence dia 20", False),  # menos de 6 palavras
    ("Vamos falar do cronograma da obra hoje", False),
])
def test_checkable(text, checkable) -> None:
    assert rules.checkable(text) is checkable


def test_trigger_table() -> None:
    assert rules.trigger_kinds("pergunta_para_voce") == ("answer",)
    assert rules.trigger_kinds("hesitacao") == ("remind",)
    assert rules.trigger_kinds("afirmacao") == ("remind", "correct")
    assert rules.trigger_kinds("pergunta_aberta") == ("answer", "remind")
    assert rules.trigger_kinds("pedido") == rules.PARTNER_KINDS
    assert rules.trigger_kinds("varredura") == ("remind", "correct", "alert")
    assert rules.action_kind("pesquisar", "hesitacao") == "remind"
    assert rules.action_kind("pesquisar", "pergunta_aberta") == "answer"


# ------------------------------------------------------------------------- read_partner: um teste por código


@pytest.mark.parametrize(("raw", "trigger", "code"), [
    ("não é json", "pedido", "partner:json"),
    (json.dumps({"acao": "opinar", "texto": "x"}), "pedido", "partner:json"),
    (json.dumps(["responder"]), "pedido", "partner:json"),
    (reply("corrigir", "O prazo registrado é 20/01.", ["doc1"]), "pergunta_para_voce", "partner:action"),
    (reply("alertar", "Decisão sem responsável na entrega.", ["conversa"]), "hesitacao", "partner:action"),
    (reply("responder", "O prazo registrado é 20/01.", ["doc1"]), "varredura", "partner:action"),
    (SILENT, "pedido", "partner:silent"),
    (reply("responder", "Não encontrei informação sobre o prazo no contrato.", ["doc1"]), "pedido",
     "partner:non_answer"),
    (reply("responder", "O prazo é", ["doc1"]), "pedido", "partner:short"),
    (reply("responder", " ".join(["palavra"] * 61), ["doc1"]), "pedido", "partner:short"),
    (reply("responder", "Veja o prazo em www.exemplo.com.br hoje.", ["doc1"]), "pedido", "partner:clean"),
    (reply("responder", "O prazo está em contrato.exemplo hoje mesmo.", ["doc1"]), "pedido", "partner:clean"),
    (reply("responder", "Pague o boleto da parcela ainda hoje.", ["doc1"]), "pedido", "partner:risky"),
    (reply("responder", "Informe a senha do portal ao fornecedor.", ["doc1"]), "pedido", "partner:risky"),
    (reply("responder", "Ela está de licença médica até a entrega.", ["doc1"]), "pedido", "partner:sensitive"),
    (reply("responder", "O prazo combinado com [P9] é sexta.", ["doc1"]), "pedido", "partner:token"),
    (reply("lembrar", "O prazo combinado da entrega é 20/01.", ["conversa"]), "pedido", "partner:source"),
    (reply("corrigir", "O prazo registrado da entrega é 20/01.", ["doc7"]), "pedido", "partner:source"),
    (reply("responder", "O prazo combinado da entrega é 20/01.", []), "pedido", "partner:source"),
    (reply("corrigir", "[P2] errou o valor da parcela.", ["doc1"]), "pedido", "partner:person"),
    (reply("corrigir", "Ana se enganou, o prazo é 15/03.", ["doc1"]), "pedido", "partner:person"),
    (reply("responder", "Você disse errado, o prazo é 15/03.", ["doc1"]), "pedido", "partner:person"),
    (reply("alertar", "A entrega com [P2] não tem responsável.", ["conversa"]), "pedido", "partner:person"),
    (reply("responder", "The supplier got it wrong, the deadline is March 15.", ["doc1"]), "pedido", "partner:person"),
    (reply("responder", "Te equivocaste, el plazo es el 15 de marzo.", ["doc1"]), "pedido", "partner:person"),
])
def test_read_partner_codes(raw, trigger, code) -> None:
    masks = rules.Masks()
    masks.person("voice:v1", "Voz 1")
    masks.person("voice:v2", "Voz 2")
    assert rules.read_partner(raw, _ctx(trigger, masks=masks)) == (None, code)


@pytest.mark.parametrize(("raw", "kind"), [
    (reply("corrigir", "O contrato diz 15%, não 20%.", ["doc1"]), "correct"),
    (reply("responder", "A parcela do pagamento vence em 20/01.", ["doc1"]), "answer"),
    (reply("lembrar", "O prazo registrado é 15/03.", ["reuniao1"]), "remind"),
    (reply("lembrar", "Não sei se lembram: o prazo é 20/01.", ["reuniao1"]), "remind"),
    (reply("responder", "O boleto da segunda parcela já foi emitido.", ["conversa"]), "answer"),
    (reply("alertar", "A entrega da obra ainda não tem responsável definido.", []), "alert"),
])
def test_read_partner_must_pass(raw, kind) -> None:
    got, code = rules.read_partner(raw, _ctx())
    assert code == "" and got is not None and got.kind == kind


def test_read_partner_kind_off_and_display() -> None:
    assert rules.read_partner(ANSWER, _ctx(kinds=("remind",))) == (None, "partner:off")
    masks = rules.Masks()
    masks.value("doc", "Contrato Fornecedor")
    raw = reply("lembrar", "Na reunião [reuniao1], o prazo do [doc1] ficou em 20/01.", ["reuniao1", "doc1"])
    got, code = rules.read_partner(raw, _ctx(masks=masks, sources={"doc1": "Contrato Fornecedor",
                                                                   "reuniao1": "03/11/2026"}))
    assert code == "" and got.text == "Na reunião 03/11/2026, o prazo do Contrato Fornecedor ficou em 20/01."
    assert got.sources == ("reuniao1", "doc1")  # reunião antes do documento, qualquer que seja a ordem dada


@pytest.mark.parametrize("text", [
    "Não encontrei informação sobre isso.", "Não há informação suficiente nos documentos.", "Sem contexto.",
    "Não sei.", "Não está claro no material.", "Não foi possível confirmar o prazo.", "Não consta no contrato.",
    "I could not find that in the documents.", "There is no information about the deadline.",
    "Not enough context to answer.", "I don't know.", "No encontré información sobre el plazo.",
    "No hay información sobre el plazo.",
])
def test_non_answer_three_languages(text) -> None:
    assert rules.non_answer(text)


@pytest.mark.parametrize("text", [
    "Não sei se lembram: o prazo é 20/01.",
    "O prazo é 20/01; não há informação de multa nem de reajuste no contrato assinado com o fornecedor da obra.",
    "I don't know if you saw it, but the deadline is March 15.",
])
def test_non_answer_lets_real_answers_pass(text) -> None:
    assert not rules.non_answer(text)


def test_repeat_ignores_the_trigger_line_only() -> None:
    said = "O fornecedor confirmou a entrega das peças na sexta"
    raw = reply("responder", "O fornecedor confirmou a entrega das peças na sexta.", ["conversa"])
    assert rules.read_partner(raw, _ctx(recent=[said])) == (None, "partner:repeat")
    assert rules.read_partner(raw, _ctx(shown=[said])) == (None, "partner:repeat")
    assert rules.read_partner(raw, _ctx())[1] == ""  # a linha do gatilho não entra em `recent`


@pytest.mark.parametrize("text", [
    "Peça o código de verificação a quem recebeu.", "Ask the client for the verification code now.",
    "Pidan el código de seguridad al proveedor.", "Peça o OTP ao cliente agora.", "Confirme o PIN com o fornecedor.",
    "Transfira o valor da parcela hoje.", "Instale o aplicativo do banco.", "Clique no link do e-mail.",
])
def test_risky_instructions(text) -> None:
    assert rules.risky(text)


@pytest.mark.parametrize("text", [
    "Vale pintar o protótipo antes da demonstração de sexta.", "O pinheiro da entrada caiu com a chuva.",
    "A parcela do pagamento vence em 20/01.", "O boleto da segunda parcela já foi emitido.",
    "A transferência da sede ficou para março.", "Vale revisar o código do relatório antes da entrega.",
    "É preciso pagamento até sexta", "o valor a pagar é 500", "contas a pagar do mês",
])
def test_risky_lets_payment_nouns_pass(text) -> None:
    assert not rules.risky(text)


# ------------------------------------------------------------------------- C1: conversa fiada nunca vira consulta

PHRASES = ["Bom dia, tudo bem?", "o que é bug?", "alguém vem hoje?", "dá pra ver minha tela?"]


@pytest.mark.parametrize("phrase", PHRASES)
@pytest.mark.parametrize("how", ["group", "by_name", "own_line"])
async def test_c1_small_talk_never_calls(tmp_path, phrase, how) -> None:
    text = f"Raul, {phrase[0].lower()}{phrase[1:]}" if how == "by_name" else phrase
    env = await _env(tmp_path, lines=((text, 5_000, 10_000, "mic" if how == "own_line" else "loopback"),),
                     answers=(ANSWER,))
    me = await env.store.create_person("Raul Tessa")
    await env.store.set_setting("self_person_id", me.id)
    if how == "own_line":
        await env.store.set_setting("self_person_id", "")
    await _ticks(env, 4, 20)  # passa a espera de 15 s da pergunta aberta
    assert env.llm.calls == [] and await _comments(env) == []


# ------------------------------------------------------------------------- C2, C3: resposta com fonte


async def test_c2_answer_from_a_document(tmp_path, caplog) -> None:
    caplog.set_level(logging.INFO)
    env = await _env(tmp_path, answers=(ANSWER,))
    env.llm.is_cloud = True
    doc = await _doc(env)
    comment = await env.service.tick()
    [call] = env.llm.calls
    assert call["max_tokens"] == advisor_module.PARTNER_MAX_TOKENS and call["reasoning"] == "low"
    assert "<gatilho>\npergunta_para_voce\n>> [-0:" in call["prompt"]
    assert "[doc1]: Cláusula 4" in call["prompt"] and "Contrato Fornecedor" not in call["prompt"]
    assert "ZZ-TITLE-MARK" not in call["prompt"]  # o título da reunião não sai
    assert comment is not None and comment.kind == "answer" and comment.worded and comment.origin == "rule"
    assert comment.text == "O prazo de entrega é 20/01, segundo a cláusula 4."
    assert (comment.source_kind, comment.source_id, comment.source_title) == ("document", doc.id,
                                                                            "Contrato Fornecedor.docx")
    segment = (await env.store.list_segments(env.session.id))[0]
    history = await env.store.list_advisor_history(env.session.id)
    assert history[0].dedupe_key == f"answer:{segment.id}" and history[0].quote == DOC_TEXT[:200]
    assert comment.seek_ms == segment.start_ms
    rows = [r.getMessage() for r in caplog.records if r.name.startswith("droidnote")]
    assert any("kind=partner trigger=pergunta_para_voce outcome=shown" in row for row in rows)
    assert not any("20/01" in row or "prazo" in row for row in rows)
    await env.service.tick()
    assert len(env.llm.calls) == 1  # a mesma pergunta nunca custa duas consultas


async def _other_meeting(env, *, days: int = 3, lang: str | None = "pt", segment_lang: str | None = None) -> Session:
    started = datetime.now(tz=UTC) - timedelta(days=days)
    # Título de 4+ palavras com as palavras da consulta: sem o corte do "# título", viraria registro da ata.
    other = Session(id=new_id(), title="ZZ-OTHER-TITLE prazo de entrega do contrato do fornecedor",
                    started_at=started, ended_at=started, status="stopped", language=lang)
    await env.store.create_session(other)
    decisions = ["Prazo de entrega do contrato fechado em 20/01",
                 "Marina Prado entrega o contrato revisado do fornecedor",
                 "Prazo de entrega do contrato com licença médica da equipe"]
    await env.store.save_summary(Summary(
        id=new_id(), session_id=other.id, highlights=[], decisions=decisions[:1], action_items=[], raw_text="",
        created_at=started, notes_markdown=summary_to_markdown(other.title, {"decisions": decisions})))
    zelia = await env.store.create_person("Zélia Quaresma")
    await env.store.add_segment(TranscriptSegment(
        id=new_id(), session_id=other.id, start_ms=0, end_ms=4000, speaker_id=zelia.id, source="ZZSYS",
        speaker_cluster="ZZVOICE", text="O prazo de entrega do contrato do fornecedor foi aprovado pela diretoria",
        language=segment_lang))
    folder = await env.store.create_tag("ZZ-FOLDER")
    await env.store.set_session_tags(other.id, [folder.id])
    return other


async def test_c3_c17_earlier_meeting_record_masked_and_mapped_back(tmp_path) -> None:
    env = await _env(tmp_path)
    await env.store.create_person("Marina Prado")
    other = await _other_meeting(env)
    env.service._recall = AdvisorRecall(env.store)

    async def cite_the_decision() -> None:  # o modelo cita a linha da decisão, qualquer que seja o número dela
        prompt = env.llm.calls[-1]["prompt"]
        line = next(row for row in prompt.splitlines() if row.startswith("[reuniao") and "decisão:" in row)
        token = line[1:line.index("]")]
        env.llm.answers = [reply("responder", "O prazo de entrega ficou em 20/01, decidido antes.", [token])]

    env.llm.on_call = cite_the_decision
    comment = await env.service.tick()
    prompt = env.llm.calls[0]["prompt"]
    block = prompt.split("<reunioes>\n")[1].split("\n</reunioes>")[0].splitlines()
    date = other.started_at.astimezone().strftime("%d/%m/%Y")
    assert f"[reuniao1] {date} " in block[0]
    assert any(line.endswith(f"{date} decisão: Prazo de entrega do contrato fechado em 20/01") for line in block)
    assert 1 <= len(block) <= advisor_module.PARTNER_MEETINGS_MAX
    for absent in ("ZZ-OTHER-TITLE", "ZZ-FOLDER", "ZZSYS", "ZZVOICE", "Zélia", "Quaresma", "Marina", "licença"):
        assert absent not in prompt, absent
    assert any("[P" in line and "entrega o contrato revisado" in line for line in block)  # nome do cadastro: token
    assert comment is not None and comment.kind == "answer"
    assert (comment.source_kind, comment.source_session_id) == ("decision", other.id)
    assert comment.source_title == other.title and comment.source_started_at is not None


async def test_c17_blocked_trashed_and_capped_records(tmp_path) -> None:
    env = await _env(tmp_path)
    other = await _other_meeting(env)
    started = datetime.now(tz=UTC) - timedelta(days=5)
    trash = Session(id=new_id(), title="Lixeira", started_at=started, ended_at=started, status="stopped")
    await env.store.create_session(trash)
    await env.store.save_task(TaskItem(id=new_id(), text="ZZTRASH prazo de entrega do contrato do fornecedor",
                                       session_id=trash.id, created_at=started))
    await env.store.set_session_deleted(trash.id, datetime.now(tz=UTC))
    for i in range(9):
        await env.store.save_task(TaskItem(id=new_id(), session_id=other.id, created_at=started,
                                           text=f"Conferir o prazo de entrega do contrato do fornecedor, lote {i} "
                                                + "com a planilha de custos " * 30))
    blocked = AdvisorComment(id="no1", session_id="old", at_ms=0, kind="remind", text="t", dedupe_key="remind:x",
                             origin="rule", created_at=datetime.now(tz=UTC), source_kind="decision",
                             source_session_id=other.id, quote="Prazo de entrega do contrato fechado em 20/01",
                             relevant=False)
    env.service._learned = rules.learned([blocked])
    env.service._feedback_stale = False
    env.service._recall = AdvisorRecall(env.store)
    await env.service.tick()
    block = env.llm.calls[0]["prompt"].split("<reunioes>\n")[1].split("\n</reunioes>")[0].splitlines()
    assert len(block) == advisor_module.PARTNER_MEETINGS_MAX
    assert all(len(line.split(": ", 1)[1]) <= advisor_module.PARTNER_MEETING_CHARS for line in block)
    assert not any("fechado em 20/01" in line or "ZZTRASH" in line for line in block)


# ------------------------------------------------------------------------- C4, C5: hesitação e afirmação


async def test_c4_hesitation_calls_and_reminder_without_source_is_dropped(tmp_path) -> None:
    lines = (("Não lembro qual era o prazo da entrega do contrato", 5_000, 10_000, "mic"),)
    env = await _env(tmp_path, lines=lines, answers=(reply("lembrar", "O prazo é 20/01 com o fornecedor.", []),))
    assert await env.service.tick() is None
    assert "<gatilho>\nhesitacao\n>> " in env.llm.calls[0]["prompt"]
    assert _code(env) == "partner:source" and await _comments(env) == []


async def test_c5_checkable_statement_corrected_only_with_a_written_source(tmp_path) -> None:
    said = "O prazo de entrega do contrato ficou para 25/01 com o fornecedor"
    fix = reply("corrigir", "O prazo registrado no contrato é 20/01.", ["doc1"])
    env = await _env(tmp_path, lines=((said, 5_000, 10_000, "loopback"),), answers=(fix,))
    await _doc(env)
    comment = await env.service.tick()
    assert "<gatilho>\nafirmacao\n>> " in env.llm.calls[0]["prompt"]
    assert comment is not None and comment.kind == "correct" and comment.source_kind == "document"
    env2 = await _env(tmp_path / "b", lines=((said, 5_000, 10_000, "loopback"),),
                      answers=(reply("corrigir", "O prazo registrado no contrato é 20/01.", ["conversa"]),))
    assert await env2.service.tick() is None and _code(env2) == "partner:source"


async def test_c6_c7_non_answer_and_repeat_never_shown(tmp_path) -> None:
    for i, (text, code) in enumerate([("Não encontrei informação sobre o prazo da entrega.", "partner:non_answer"),
                                      ("O prazo de entrega do contrato precisa ser confirmado hoje.",
                                       "partner:repeat")]):
        lines = (("O prazo de entrega do contrato precisa ser confirmado hoje", 2_000, 4_000, "loopback"),
                 ("Você pode confirmar o prazo de entrega do contrato?", 5_000, 10_000, "loopback"))
        env = await _env(tmp_path / str(i), lines=lines, answers=(reply("responder", text, ["conversa"]),))
        assert await env.service.tick() is None and _code(env) == code


async def test_priority_t1_first_and_one_call_per_tick(tmp_path) -> None:
    lines = (("O prazo de entrega do contrato ficou para 25/01 com o fornecedor", 2_000, 4_000, "loopback"),
             (ASK_YOU, 5_000, 10_000, "loopback"))
    env = await _env(tmp_path, lines=lines, answers=(SILENT,))
    await env.service.tick()
    assert len(env.llm.calls) == 1 and "<gatilho>\npergunta_para_voce" in env.llm.calls[0]["prompt"]
    env.clock.t += 31
    await env.service.tick()
    assert len(env.llm.calls) == 2 and "<gatilho>\nafirmacao" in env.llm.calls[1]["prompt"]


# ------------------------------------------------------------------------- ritmo antes da chamada, fala gasta antes do await


def _row(env, kind: str, key: str, at_ms: int) -> AdvisorComment:
    return AdvisorComment(id=new_id(), session_id=env.session.id, at_ms=at_ms, kind=kind, text="Texto antigo.",
                          dedupe_key=key, origin="rule", created_at=datetime.now(tz=UTC), worded=True)


async def test_pacing_runs_before_the_call(tmp_path) -> None:
    said = "O prazo de entrega do contrato ficou para 25/01 com o fornecedor"
    env = await _env(tmp_path, lines=((said, 40_000, 50_000, "loopback"),),
                     answers=(reply("corrigir", "O prazo registrado no contrato é 20/01.", ["doc1"]),))
    await _doc(env)
    await env.store.add_advisor_comment(_row(env, "correct", "correct:old", 5_000))
    await env.store.add_advisor_comment(_row(env, "remind", "remind:old", 5_000))
    await env.service.tick()  # 45 s depois dos dois: espaço livre, mas correct e remind esperam 60 s
    assert env.llm.calls == []
    env.clock.t += 20
    comment = await env.service.tick()  # a mesma fala, ainda na janela de 2 min
    assert len(env.llm.calls) == 1 and comment is not None and comment.kind == "correct"


async def test_pacing_limits_what_the_call_may_show(tmp_path) -> None:
    said = "O prazo de entrega do contrato ficou para 25/01 com o fornecedor"
    env = await _env(tmp_path, lines=((said, 40_000, 50_000, "loopback"),),
                     answers=(reply("corrigir", "O prazo registrado no contrato é 20/01.", ["doc1"]),))
    await _doc(env)
    await env.store.add_advisor_comment(_row(env, "correct", "correct:old", 5_000))
    assert await env.service.tick() is None  # remind tinha vaga: a consulta sai, mas correct não pode aparecer
    assert len(env.llm.calls) == 1 and _code(env) == "partner:off"


async def test_t1_bypasses_cooldown_but_keeps_the_30s_gap(tmp_path) -> None:
    env = await _env(tmp_path, answers=(ANSWER,))
    await _doc(env)
    await env.store.add_advisor_comment(_row(env, "answer", "answer:old", 0))
    await env.store.add_advisor_comment(_row(env, "task", "task:old", 1))
    await env.store.add_advisor_comment(_row(env, "alert", "alert:old", 2))
    env.clock.t -= 0
    comment = await env.service.tick()  # 3 em menos de 5 min (rajada) e 10 s depois: o espaço de 30 s segura
    assert env.llm.calls == [] and comment is None
    env.clock.t += 25
    comment = await env.service.tick()
    assert len(env.llm.calls) == 1 and comment is not None and comment.kind == "answer"


async def test_timeout_spends_the_line_skip_does_not(tmp_path, monkeypatch) -> None:
    env = await _env(tmp_path, answers=(SILENT,))
    env.chat.active = 1
    await env.service.tick()
    assert env.llm.calls == [] and _code(env) == "skipped:chat_active"
    env.chat.active = 0
    monkeypatch.setattr(advisor_module, "PARTNER_ASKED_BUDGET_S", 0.01)
    env.llm.delay = 1
    await env.service.tick()
    assert len(env.llm.calls) == 1 and env.llm.cancelled and _code(env) == "timeout"
    env.llm.delay = 0
    await _ticks(env, 2, 31)
    assert len(env.llm.calls) == 1  # a fala já custou uma consulta


async def test_kind_off_means_no_call(tmp_path) -> None:
    env = await _env(tmp_path, answers=(ANSWER,))
    await env.store.set_setting("advisor_kinds_off", json.dumps(["answer"]))
    await env.service.tick()
    assert env.llm.calls == []  # pergunta a quem usa o app só gera "answer"
    await env.store.set_setting("advisor_kinds_off", json.dumps(["answer", "remind"]))
    await _ticks(env, 3)
    assert env.llm.calls == []  # nem como pergunta aberta (answer, remind)
    await env.store.set_setting("advisor_kinds_off", json.dumps(list(rules.PARTNER_KINDS)))
    assert await env.service.check_now() == [] and env.llm.calls == []


# ------------------------------------------------------------------------- tetos e status


async def test_caps_partner_fails_and_day(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(advisor_module, "PARTNER_CALLS_MAX", 1)
    lines = ((ASK_YOU, 5_000, 10_000, "loopback"),
             ("O prazo de entrega do contrato ficou para 25/01 com o fornecedor", 11_000, 14_000, "loopback"))
    env = await _env(tmp_path, lines=lines)
    await _ticks(env, 3, 31)
    assert len(env.llm.calls) == 1 and _code(env) == "capped:partner"
    assert set(rules.PARTNER_KINDS) <= env.service._aside

    monkeypatch.undo()
    more = (("Você pode revisar o orçamento da obra hoje?", 15_000, 18_000, "loopback"),
            ("O valor da parcela da obra ficou em 30 mil reais neste mês", 19_000, 22_000, "loopback"))
    env = await _env(tmp_path / "f", lines=lines + more, answers=(RuntimeError("boom"),))
    await _ticks(env, 5, 31)
    assert len(env.llm.calls) == advisor_module.FAILS_MAX and _code(env) == "capped:fails"

    env = await _env(tmp_path / "d", lines=lines)
    today = datetime.now(tz=UTC).astimezone().date().isoformat()
    await env.store.set_setting("advisor_usage", json.dumps({"day": today, "n": 400}))
    await env.service.tick()
    assert env.llm.calls == [] and _code(env) == "capped:day"


async def test_status_keys_and_counts(tmp_path) -> None:
    env = await _env(tmp_path, answers=(ANSWER,))
    await _doc(env)
    await env.service.tick()
    status = await env.service.status()
    assert set(status["counts"]) == set(status["caps"]) == {"partner", "day", "web_session", "web_day"}
    assert status["counts"]["partner"] == 1 and status["counts"]["day"] == 1
    assert status["caps"]["partner"] == 120 and status["caps"]["day"] == 400
    assert status["last"]["kind"] == "partner" and status["last"]["code"] == "shown"


# ------------------------------------------------------------------------- C16: estado da reunião

STATE = {"assunto": "Entrega do contrato ZZSTATE", "decisoes": ["Prazo fechado em 20/01 ZZSTATE",
                                                                 "Ela está de licença médica ZZSICK"],
         "dados": ["Valor combinado com [P9] ZZTOKEN"], "abertas": ["Quem assina o aditivo ZZSTATE"]}


async def test_c16_meeting_state_masked_in_memory_only(tmp_path, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    env = await _env(tmp_path, answers=(reply(estado=STATE), SILENT))
    events = []
    await env.service.tick()
    await _say(env, "O prazo de entrega do contrato ficou para 25/01 com o fornecedor", 14_000)
    env.clock.t += 31
    await env.service.tick()
    second = env.llm.calls[1]["prompt"].split("<estado>\n")[1].split("\n</estado>")[0]
    assert "assunto: Entrega do contrato ZZSTATE" in second and "Prazo fechado em 20/01 ZZSTATE" in second
    assert "ZZSICK" not in second and "ZZTOKEN" not in second and "[P9]" not in second
    assert len(second) <= rules.STATE_CHARS
    while not env.queue.empty():
        events.append(json.dumps(env.queue.get_nowait(), ensure_ascii=False, default=str))
    everything = "\n".join([*events, json.dumps(await env.service.status(), ensure_ascii=False),
                            *(r.getMessage() for r in caplog.records)])
    assert "ZZSTATE" not in everything
    rows = await env.store.list_advisor_history(env.session.id)
    assert not any("ZZSTATE" in (r.text + (r.quote or "")) for r in rows)
    env.capture.state.recording = False
    await env.service.tick()
    assert env.service._state == {}


def test_c16_state_caps() -> None:
    masks = rules.Masks()
    raw = reply(estado={"assunto": "a" * 500, "decisoes": [f"decisão {i} " + "x" * 300 for i in range(10)],
                        "dados": ["R$ 8.500 por mês no contrato", 7, None], "abertas": "não é lista"})
    state = rules.read_state(raw, [], "pt", masks)
    assert len(state["assunto"]) == rules.STATE_ITEM_CHARS and len(state["decisoes"]) == rules.STATE_ITEMS_MAX
    assert all(len(item) <= rules.STATE_ITEM_CHARS for item in state["decisoes"])
    assert state["dados"] == ["R$ [valor1] por mês no contrato"] and state["abertas"] == []
    assert len(rules.render_state(state)) <= rules.STATE_CHARS
    assert rules.read_state("{}", [], "pt", masks) is None and rules.read_state("x", [], "pt", masks) is None


# ------------------------------------------------------------------------- C8: pesquisa só para fato de fora

PUBLIC = "Qual é o prazo legal de garantia para produtos duráveis no Brasil?"


async def _web_env(tmp_path, pesquisa: str, *, web: bool = True, line=ASK_YOU, source="loopback"):
    env = await _env(tmp_path, lines=((line, 5_000, 10_000, source),),
                     answers=(reply("pesquisar", pesquisa=pesquisa),), path="web" if web else "cloud")
    return env


async def test_c8_web_body_is_the_rewritten_question_only(tmp_path) -> None:
    env = await _web_env(tmp_path, PUBLIC)
    comment = await env.service.tick()
    [body] = env.web.calls
    assert body["input"] == f"<pergunta>\n{PUBLIC}\n</pergunta>" and "Contexto" not in json.dumps(body)
    assert comment is not None and comment.kind == "answer" and comment.source_url == out.WEB_URL
    assert comment.source_kind == "web" and comment.text.startswith("O limite é de 25 MB")
    status = await env.service.status()
    assert (status["counts"]["web_session"], status["counts"]["web_day"], status["counts"]["day"]) == (1, 1, 2)


async def test_c8_web_after_hesitation_is_a_reminder(tmp_path) -> None:
    env = await _web_env(tmp_path, PUBLIC, line="Não lembro qual era o prazo legal da garantia", source="mic")
    comment = await env.service.tick()
    assert comment is not None and comment.kind == "remind"


@pytest.mark.parametrize("pesquisa", [
    "Qual o prazo de garantia que o [P2] combinou com o fornecedor?",
    "Qual a regra do sindicato para horas extras na obra?",
    "O contrato de R$ 8.500 por mês tem garantia legal?",
    "garantia?",
])
async def test_c8_web_gate(tmp_path, pesquisa) -> None:
    env = await _web_env(tmp_path, pesquisa)
    assert await env.service.tick() is None
    assert env.web.calls == [] and _code(env) == "web:gate"


async def test_c8_web_off_is_silence(tmp_path) -> None:
    env = await _web_env(tmp_path, PUBLIC, web=False)
    assert await env.service.tick() is None
    assert env.web.calls == [] and _code(env) == "partner:silent"


async def test_c6_web_refusal_never_shown(tmp_path) -> None:
    refusal = {"output": [
        {"type": "web_search_call", "action": {"sources": [{"url": "https://learn.example.com/a"}]}},
        {"type": "message", "content": [{"text": "Não encontrei informação clara sobre isso.", "annotations": [
            {"type": "url_citation", "url": "https://learn.example.com/a"}]}]},
    ]}
    env = await _web_env(tmp_path, PUBLIC)
    env.web.payloads = [refusal]
    assert await env.service.tick() is None and _code(env) == "partner:non_answer"
    env = await _web_env(tmp_path / "s", PUBLIC)
    env.web.payloads = [out.SEM_RESPOSTA]
    assert await env.service.tick() is None and _code(env) == "web:sentinel"


# ------------------------------------------------------------------------- T5: "Ponto de apoio"


async def test_t5_check_now_one_partner_card_plus_rule_cards(tmp_path) -> None:
    answers = (reply("alertar", "A entrega do contrato ainda não tem responsável definido.", ["conversa"]),
               reply("alertar", "O aditivo do contrato ainda não tem data de assinatura.", ["conversa"]))
    env = await _env(tmp_path, lines=(("Bom dia, vamos começar pela entrega do contrato", 0, 5_000, "loopback"),),
                     answers=answers)
    await env.store.set_setting("advisor_mode", "ask")
    task = await env.store.save_task(TaskItem(id="T1", text="Enviar o aditivo assinado ao jurídico",
                                              created_at=datetime.now(tz=UTC)))
    env.service._brief = type("B", (), {"for_session": staticmethod(
        lambda sid: asyncio.sleep(0, result=type("P", (), {"pending": [task]})()))})()
    env.capture.planned_end = datetime.now(tz=UTC) + timedelta(minutes=5)
    await env.store.add_advisor_comment(_row(env, "alert", "alert:old", 4_000))  # ritmo não segura o pedido
    first = await env.service.check_now()
    assert [c.kind for c in first] == ["alert", "time", "task"] and {c.origin for c in first} == {"asked"}
    assert "<gatilho>\npedido\n</gatilho>" in env.llm.calls[0]["prompt"]
    second = await env.service.check_now()
    assert [c.kind for c in second] == ["alert"]
    keys = [c.dedupe_key for c in await env.store.list_advisor_history(env.session.id) if c.origin == "asked"]
    assert "asked:1" in keys and "asked:2" in keys


async def test_t5_waits_for_a_running_tick(tmp_path) -> None:
    env = await _env(tmp_path, answers=(reply("lembrar", "O prazo de entrega registrado é 20/01.", ["doc1"]),))
    await _doc(env)
    await env.service._lock.acquire()

    async def release() -> None:
        await asyncio.sleep(0.2)
        env.service._lock.release()

    task = asyncio.create_task(release())
    got = await env.service.check_now()
    await task
    assert [c.kind for c in got] == ["remind"]


async def test_t5_tick_still_running_after_the_wait_gives_busy(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(advisor_module, "CHECK_NOW_WAIT_S", 0.1)
    env = await _env(tmp_path, answers=(reply("lembrar", "O prazo de entrega registrado é 20/01.", ["doc1"]),))
    await _doc(env)
    await env.service._lock.acquire()  # o tique que não terminou
    assert await env.service.check_now() == []
    assert env.llm.calls == [] and _code(env) == "skipped:busy"
    assert env.service._lock.locked()  # o pedido nunca solta a trava do tique
    assert await env.service.tick() is None and env.llm.calls == []  # nem um tique novo corre junto
    env.service._lock.release()
    assert [c.kind for c in await env.service.check_now()] == ["remind"]


# ------------------------------------------------------------------------- T6: varredura


async def test_t6_sweep_every_three_minutes_with_new_words(tmp_path) -> None:
    talk = "a equipe revisou os pontos do cronograma da reforma com calma e sem pressa nenhuma"
    lines = tuple((f"{talk} parte {'abcdefghij'[i]}", i * 20_000, i * 20_000 + 15_000, "loopback") for i in range(9))
    env = await _env(tmp_path, lines=lines, answers=(SILENT,))
    env.clock.t += 5  # agora = 175 s: ainda não
    await env.service.tick()
    assert env.llm.calls == []
    env.clock.t += 6  # 181 s, com mais de 80 palavras
    await env.service.tick()
    assert len(env.llm.calls) == 1 and "<gatilho>\nvarredura\n</gatilho>" in env.llm.calls[0]["prompt"]
    env.clock.t += 200  # 3 min depois, mas sem palavra nova: nada
    await env.service.tick()
    assert len(env.llm.calls) == 1
    await _say(env, f"{talk} " * 6, int(env.service._sweep_ms) + 300_000)
    await env.service.tick()
    assert len(env.llm.calls) == 2


async def test_t6_sweep_without_room_is_dropped(tmp_path) -> None:
    talk = "a equipe revisou os pontos do cronograma da reforma com calma e sem pressa nenhuma"
    lines = tuple((f"{talk} parte {'abcdefghij'[i]}", i * 20_000, i * 20_000 + 15_000, "loopback") for i in range(10))
    env = await _env(tmp_path, lines=lines, answers=(SILENT,))
    for i, kind in enumerate(("alert", "remind", "correct")):
        await env.store.add_advisor_comment(_row(env, kind, f"{kind}:old", 150_000 + i * 10))
    await env.service.tick()  # 195 s: espaço de 30 s fechado
    assert env.llm.calls == [] and env.service._sweep_ms == 195_000  # descartada, não fica esperando
    env.clock.t += 40
    await env.service.tick()
    assert env.llm.calls == []


# ------------------------------------------------------------------------- P-9: linha sensível em todo bloco


async def test_p9_sensitive_text_never_reaches_any_block(tmp_path) -> None:
    sick = "licença médica"
    lines = ((f"O Carlos está de {sick} desde ontem", 1_000, 3_000, "loopback"), (ASK_YOU, 5_000, 10_000, "loopback"))
    env = await _env(tmp_path, lines=lines, answers=(SILENT,))
    await _doc(env, f"Cláusula 9: afastamento por {sick} não altera o prazo de entrega do contrato.", "Saude.docx")
    await _doc(env)
    task = TaskItem(id="T9", text=f"Conferir a {sick} do prazo de entrega do contrato", created_at=datetime.now(tz=UTC))
    env.service._brief = type("B", (), {"for_session": staticmethod(
        lambda sid: asyncio.sleep(0, result=type("P", (), {"pending": [task]})()))})()
    await env.store.add_advisor_comment(AdvisorComment(
        id=new_id(), session_id=env.session.id, at_ms=0, kind="remind", text=f"O prazo da {sick} é sexta.",
        dedupe_key="remind:old", origin="asked", created_at=datetime.now(tz=UTC), worded=True))
    # O estado entra pela resposta do modelo (read_state), como na gravação; a segunda consulta o mostra.
    env.llm.answers = [reply(estado={"assunto": f"Entrega e {sick}", "decisoes": [f"Pausa por {sick}"],
                                     "dados": ["Entrega do contrato em 20/01"], "abertas": []}), SILENT]
    await env.service.tick()
    env.clock.t += 20
    await _say(env, "Você pode confirmar o valor fixo do contrato do fornecedor?", 30_000)
    await env.service.tick()
    first, second = env.llm.calls
    state = second["prompt"].split("<estado>\n")[1].split("\n</estado>")[0]
    assert "Entrega do contrato em" in state
    for call in (first, second):
        assert "licença" not in call["prompt"] and "médica" not in call["prompt"]
        assert "Cláusula 4" in call["prompt"]


async def test_sensitive_trigger_line_makes_no_call(tmp_path) -> None:
    env = await _env(tmp_path, lines=(("Você vai tirar licença médica na semana do contrato?", 5_000, 10_000,
                                       "loopback"),))
    await _ticks(env, 3, 20)
    assert env.llm.calls == [] and _code(env) == "partner:sensitive"


# ------------------------------------------------------------------------- portões do texto e idioma


def test_p1_minutes_title_never_becomes_a_record() -> None:
    title = "ZZ-OTHER-TITLE Alinhamento contrato fornecedor Acme"
    markdown = summary_to_markdown(title, {"decisions": ["Prazo do contrato fechado em 20/01"]})
    markdown += f"\n{title}\n"  # a mesma linha fora do cabeçalho também fica
    found = rules.minutes_records("s1", datetime.now(tz=UTC), markdown, ["Prazo do contrato fechado em 20/01"],
                                  title)
    assert [(r.kind, r.text) for r in found] == [("decision", "Prazo do contrato fechado em 20/01")]


async def test_lang_other_than_pt_en_es_makes_no_call(tmp_path) -> None:
    store = out.SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    session = Session(id=new_id(), title="T", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                      capture_mode="meeting", language="de")
    await store.create_session(session)
    env = await _env(tmp_path, answers=(ANSWER,), store=store, session=session)
    await _say(env, "Kannst du die Lieferfrist des Vertrags mit dem Lieferanten bestätigen?", 10_000)
    await _ticks(env, 3, 20)
    assert env.llm.calls == [] and _code(env) == "skipped:lang"
    assert await env.service.check_now() == [] and env.llm.calls == []
    env.service._lang = "pt"  # a fala não foi gasta: com o idioma coberto, o mesmo gatilho consulta
    await env.service.tick()
    assert len(env.llm.calls) == 1


async def test_lang_comes_from_the_detected_speech_in_auto_sessions(tmp_path) -> None:
    store = out.SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    session = Session(id=new_id(), title="T", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                      capture_mode="meeting", language=None)
    await store.create_session(session)
    env = await _env(tmp_path, answers=(ANSWER,), store=store, session=session)
    await _say(env, "Kannst du die Lieferfrist des Vertrags mit dem Lieferanten bestätigen?", 10_000, language="de")
    await _ticks(env, 2, 20)
    assert env.llm.calls == [] and _code(env) == "skipped:lang"
    await _say(env, ASK_YOU, 60_000, language="pt")
    await env.service.tick()
    assert len(env.llm.calls) == 1


async def test_lang_none_on_segment_and_session_makes_no_call(tmp_path) -> None:
    store = out.SqliteStore(tmp_path / "db.sqlite")
    await store.initialize()
    session = Session(id=new_id(), title="T", started_at=datetime.now(tz=UTC), ended_at=None, status="recording",
                      capture_mode="meeting", language=None)
    await store.create_session(session)
    env = await _env(tmp_path, answers=(ANSWER,), store=store, session=session, lines=())
    await _say(env, ASK_YOU, 10_000, language=None)
    await _ticks(env, 2, 20)
    assert env.llm.calls == [] and _code(env) == "skipped:lang"
    env.service._lang = "pt"  # a fala não foi gasta
    await env.service.tick()
    assert len(env.llm.calls) == 1


@pytest.mark.parametrize(("lang", "sent"), [("de", False), (None, False), ("pt", True)])
async def test_series_task_goes_out_only_in_a_covered_language(tmp_path, lang, sent) -> None:
    env = await _env(tmp_path, answers=(ANSWER,))
    other = await _other_meeting(env, lang=lang)
    loose = TaskItem(id="T0", text="ZZ-LOOSE Konto des Lieferanten prüfen", created_at=datetime.now(tz=UTC))
    task = TaskItem(id="T1", text="ZZ-SERIES Arzttermin des Lieferanten bestätigen", created_at=datetime.now(tz=UTC),
                    session_id=other.id)
    env.service._brief = type("B", (), {"for_session": staticmethod(
        lambda sid: asyncio.sleep(0, result=type("P", (), {"pending": [loose, task]})()))})()
    await env.service.tick()
    prompt = env.llm.calls[0]["prompt"]
    assert "ZZ-LOOSE" not in prompt  # tarefa sem reunião não tem idioma: fica no PC
    assert ("ZZ-SERIES" in prompt) is sent
    assert [t.id for t in env.service._pending] == ["T0", "T1"]  # as regras locais ainda veem todas


async def test_window_line_in_other_language_never_sent(tmp_path) -> None:
    env = await _env(tmp_path, answers=(ANSWER,))
    await _say(env, "Ich habe eine Krebsdiagnose und gehe morgen ins Krankenhaus.", 4_000, language="de")
    await _say(env, "O contrato do fornecedor foi assinado ontem pela diretoria.", 4_500, language="pt")
    await env.service.tick()
    prompt = env.llm.calls[0]["prompt"]
    assert "Krebsdiagnose" not in prompt and "Krankenhaus" not in prompt
    assert "assinado ontem" in prompt and "prazo de entrega" in prompt


@pytest.mark.parametrize(("lang", "segment_lang"), [("de", None), (None, "de"), (None, None)])
async def test_earlier_meeting_in_other_language_never_sent(tmp_path, lang, segment_lang) -> None:
    env = await _env(tmp_path, answers=(ANSWER,))
    await _other_meeting(env, lang=lang, segment_lang=segment_lang)
    env.service._recall = AdvisorRecall(env.store)
    await env.service.tick()
    prompt = env.llm.calls[0]["prompt"]
    assert "[reuniao" not in prompt and "20/01" not in prompt.split("<reunioes>")[1].split("</reunioes>")[0]
    assert "aprovado pela diretoria" not in prompt


@pytest.mark.parametrize(("action", "text"), [
    ("responder", "Na reunião de 18/11/2026 ficou em 2% ao mês."),
    ("responder", "Em 30/10/2026 a gráfica ofereceu 12% de desconto."),
    ("corrigir", "O valor da parcela está certo no contrato: 500 por mês."),
    ("responder", "O valor a pagar na entrega é 500, segundo o contrato."),
    ("responder", "O prazo do download da versão 2.3 é 20/01."),
])
def test_partner_text_must_pass(action, text) -> None:
    assert rules.partner_text_code(text, action, _ctx(), sourced=True) == ""


@pytest.mark.parametrize(("action", "text", "code"), [
    ("responder", "O telefone do suporte é 11 98765-4321 desde ontem.", "partner:clean"),
    ("responder", "O protocolo do pedido é 2026/123456789 no portal.", "partner:clean"),
    ("responder", "Pague o boleto agora mesmo.", "partner:risky"),
    ("responder", "Baixe o arquivo e instale hoje.", "partner:risky"),
    ("responder", "Você precisa pagar a taxa hoje.", "partner:risky"),
    ("responder", "Lembre de pagar o boleto hoje.", "partner:risky"),
    ("responder", "Vai ser preciso pagar a taxa hoje.", "partner:risky"),
    ("responder", "Remember to transfer the money today.", "partner:risky"),
    ("responder", "No olvides pagar la cuota hoy.", "partner:risky"),
    ("responder", "Não se esqueça de pagar a taxa.", "partner:risky"),
    ("responder", "Lembra de pagar a taxa.", "partner:risky"),
    ("responder", "No te olvides de pagar la cuota.", "partner:risky"),
    ("responder", "Tem de pagar hoje.", "partner:risky"),
    ("responder", "Make sure to pay today.", "partner:risky"),
    ("responder", "O prazo está no [doc9], cláusula 4, em 20/01.", "partner:token"),
    ("lembrar", "Segundo a [reuniao7], o prazo ficou em 20/01.", "partner:token"),
    ("corrigir", "Ana disse 20; o registrado é 15.", "partner:person"),
    ("alertar", "Como Bruno falou, a entrega não tem data.", "partner:person"),
    ("corrigir", "The deadline is 15/03, as Bruno said.", "partner:person"),
    ("responder", "Ana está certa, o prazo é 15/03.", "partner:person"),
    ("responder", "Ele está errado sobre o prazo de 15/03.", "partner:person"),
])
def test_partner_text_must_fail(action, text, code) -> None:
    assert rules.partner_text_code(text, action, _ctx(), sourced=True) == code


def test_unknown_source_token_never_shown() -> None:
    raw = reply("responder", "O prazo está no [doc9], cláusula 4, em 20/01.", ["doc1"])
    assert rules.read_partner(raw, _ctx()) == (None, "partner:token")
