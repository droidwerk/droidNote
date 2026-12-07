"""Checagens pagas do Conselheiro na OpenAI (spec docs/specs/advisor.md, S5). Fora da suíte padrão.

- C72, portão G5: DROIDNOTE_LIVE_OPENAI_WEB=1 OPENAI_API_KEY=... pytest tests/test_live_openai.py -k advisor_web
  Exatamente três pedidos de pesquisa, perguntas públicas inventadas. Rodou uma vez em 2026-12-04 com o sim do
  CEO; outra rodada precisa de um sim novo. O teste imprime o corpo de cada pedido.
- C74, resposta simples na nuvem: DROIDNOTE_LIVE_OPENAI=1 DROIDNOTE_LIVE_OLLAMA=1 OPENAI_API_KEY=...
  pytest tests/test_live_openai.py -k advisor_outside. NÃO aprovado (Decisões, pergunta 2): não rodar sem o sim.

A chave vem só da variável de ambiente e nunca é impressa.
"""

from __future__ import annotations

import json
import os
import time

import pytest

from app.application import advisor_web as web
from app.application.prompts import advisor_style
from app.infrastructure.llm.openai_chat import OpenAIChatEngine

QUESTIONS = (
    "Qual é o tamanho máximo de um anexo enviado pelo Gmail?",
    "Em que ano foi assinada a Lei Áurea no Brasil?",
    "Qual é o limite de caracteres de uma postagem comum no Bluesky?",
)


def _engine() -> OpenAIChatEngine:
    return OpenAIChatEngine(api_key=os.environ["OPENAI_API_KEY"])


@pytest.mark.skipif(
    os.environ.get("DROIDNOTE_LIVE_OPENAI_WEB") != "1" or not os.environ.get("OPENAI_API_KEY"),
    reason="paid web search (gate G5): set DROIDNOTE_LIVE_OPENAI_WEB=1 and OPENAI_API_KEY",
)
async def test_advisor_web_three_requests() -> None:
    engine = _engine()
    style = advisor_style("pt", "neutral", "normal")
    answered = 0
    for question in QUESTIONS:  # exatamente três pedidos, contados antes de cada um
        body = web.build_request(question, model=engine.model, **style)
        print("body:", json.dumps(body, ensure_ascii=False))
        start = time.perf_counter()
        payload = await engine.responses(body)
        items = [o for o in payload.get("output", []) if isinstance(o, dict) and o.get("type") == "web_search_call"]
        usage = payload.get("usage") or {}
        got = web.read_answer(payload, locale="pt", names=[])
        print(json.dumps({"s": round(time.perf_counter() - start, 2), "searches": len(items),
                          "billed": ((payload.get("tool_usage") or {}).get("web_search") or {}).get("num_requests"),
                          "usage": {k: usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens")},
                          "answer": got.text if got else None, "url": got.url if got else None}, ensure_ascii=False))
        assert len(items) <= web.WEB_REQUEST_SEARCHES_MAX
        assert (usage.get("total_tokens") or 0) <= web.WEB_REQUEST_TOKENS_MAX
        answered += got is not None
    assert answered >= 2


@pytest.mark.skipif(
    os.environ.get("DROIDNOTE_LIVE_OPENAI") != "1" or not os.environ.get("OPENAI_API_KEY"),
    reason="paid OpenAI check (C74, not approved): set DROIDNOTE_LIVE_OPENAI=1 and OPENAI_API_KEY",
)
async def test_advisor_outside_eval_openai() -> None:
    from tests.test_live_ollama import advisor_outside_eval

    engine = _engine()
    await advisor_outside_eval(engine, engine.model)
