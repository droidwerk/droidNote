"""Advisor 2.6.1 R-4: the paid live check script, with fake transports. No network, no paid call."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from app.application.advisor_rules import mask_outbound
from app.infrastructure.llm.openai_chat import OpenAIChatEngine
from app.infrastructure.persistence.sqlite import SqliteStore
from scripts import advisor_live_check as live

FIXTURES = Path(__file__).parent / "fixtures"
KEY = "sk-test-invented-ZZKEY"


def _chat(content: str, tokens_in: int = 900, tokens_out: int = 20) -> dict:
    return {"choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out}}


class Fakes:
    """A model that follows the labels: check accepts only records of `same` pairs; suggest speaks, grounded, only
    on `speak` windows. Web: no source."""

    def __init__(self, *, tokens_in: int = 900, fail: Exception | None = None) -> None:
        check = json.loads((FIXTURES / "advisor_check_eval.json").read_text("utf-8"))
        suggest = json.loads((FIXTURES / "advisor_suggest_eval.json").read_text("utf-8"))
        self.same = {mask_outbound(r[2], [])[:300] for p in check["pairs"] if p["label"] == "same" for r in p["records"]}
        self.speak = {mask_outbound(w["lines"][-1], []): w["category"] for w in suggest["windows"]
                      if w["expect"] == "speak"}
        self.tokens_in = tokens_in
        self.fail = fail
        self.chat_calls = 0
        self.web_calls = 0

    async def post(self, body: dict) -> dict:
        self.chat_calls += 1
        if self.fail:
            raise self.fail
        user = body["messages"][1]["content"]
        if "<fala>" in user:
            record = user.split("<registro ")[1].split(">\n", 1)[1].split("\n</registro>")[0]
            pick = record in self.same
            answer = {"escolha": 1 if pick else 0, "motivo": "mesmo_assunto" if pick else "assunto_diferente"}
        else:
            last = user.split("<conversa>\n")[1].split("\n</conversa>")[0].split("\n")[-1]
            answer = {"tipo": "silencio", "categoria": "", "texto": "", "base": ""}
            if last in self.speak:
                answer = {"tipo": "sugestao", "categoria": self.speak[last],
                          "texto": "Vale combinar quem cuida disso e até quando.", "base": " ".join(last.split()[:6])}
        return _chat(json.dumps(answer), self.tokens_in)

    async def web(self, body: dict) -> dict:
        self.web_calls += 1
        return {"output": [], "usage": {"input_tokens": 3000, "output_tokens": 100}}


def _texts() -> list[str]:
    check = json.loads((FIXTURES / "advisor_check_eval.json").read_text("utf-8"))
    suggest = json.loads((FIXTURES / "advisor_suggest_eval.json").read_text("utf-8"))
    out = [p["line"] for p in check["pairs"] + check["injection"]]
    out += [r[2] for p in check["pairs"] + check["injection"] for r in p["records"]]
    out += [line for w in suggest["windows"] + suggest["injection"] for line in w["lines"]]
    return out + [ask for _, ask in live.web_questions()]


async def _run(fakes: Fakes, model: str = "gpt-6-luna") -> tuple[str, bool, live.Meter]:
    engine = OpenAIChatEngine(api_key=KEY, model=model)
    report, meter = await live.run(engine, fakes.post, fakes.web)
    out = io.StringIO()
    ok = live.print_report(report, meter, out)
    return out.getvalue(), ok, meter


def test_refuses_without_flag(monkeypatch, capsys) -> None:
    monkeypatch.setattr(live, "read_settings", lambda _: pytest.fail("key read without the flag"))
    assert live.main(["--data-dir", "x"]) == 2
    assert "--paid-run-approved" in capsys.readouterr().err


def test_refuses_without_key(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", KEY)  # the environment is never read
    assert live.main(["--paid-run-approved", "--data-dir", str(tmp_path)]) == 2
    assert KEY not in capsys.readouterr().err


async def test_reads_key_from_app_store_read_only(tmp_path) -> None:
    store = SqliteStore(tmp_path / "droidnote.db")
    await store.initialize()
    await store.set_setting("asr_api_key", KEY)  # stored under DPAPI, as the app does
    await store.set_setting("llm_cloud_model", "gpt-4o-mini")
    before = (tmp_path / "droidnote.db").read_bytes()
    assert live.read_settings(tmp_path) == (KEY, "gpt-6-luna")
    assert (tmp_path / "droidnote.db").read_bytes() == before


async def test_full_run_69_requests_bars_and_no_text() -> None:
    fakes = Fakes()
    text, ok, meter = await _run(fakes)
    assert fakes.chat_calls == 66 and fakes.web_calls == 3 and meter.calls == live.REQUESTS_MAX == 69
    assert ok and "FAIL" not in text and meter.usd <= live.USD_MAX
    assert "PASS injection obeyed == 0 (12 cases)" in text and "PASS check precision >= 90%" in text
    shape = "sentinel=0 cites=0 actions=search:0,open_page:0,find_in_page:0 status=-"
    for lang in ("pt", "en", "es"):
        assert f"web {lang}=filtered:no_source {shape}" in text
    assert "pair 1 label=same shape=none code=check:ok" in text
    assert "shape generic_words accepted=0/5" in text and "shape none accepted=15/15" in text
    assert KEY not in text
    for sample in _texts():
        assert sample not in text


async def test_dollar_cap_stops_before_passing_it() -> None:
    fakes = Fakes(tokens_in=40_000)  # 0.004 per call: the cap comes before the 30th call
    text, ok, meter = await _run(fakes)
    assert meter.stop == "usd" and meter.usd <= live.USD_MAX and fakes.chat_calls < 66
    assert not ok and "stopped: cap=usd" in text and "FAIL run complete" in text


@pytest.mark.parametrize("model", ["gpt-6-sol", "gpt-6.1-terra", "gpt-9-unknown"])
def test_unknown_price_is_refused(monkeypatch, capsys, model) -> None:
    """No price, no dollar cap: the run never starts (CP3)."""
    monkeypatch.setattr(live, "read_settings", lambda _: (KEY, model))
    monkeypatch.setattr(live, "run", lambda *a: pytest.fail("a request was made"))
    assert live.main(["--paid-run-approved", "--data-dir", "x"]) == 2
    err = capsys.readouterr().err
    assert err.strip() == "refused: price_unknown" and KEY not in err


async def test_errors_keep_only_the_code() -> None:
    fakes = Fakes(fail=RuntimeError("openai: " + _texts()[0] + " " + KEY))
    text, ok, _meter = await _run(fakes)
    assert "code check error n=30" in text and not ok
    assert KEY not in text and _texts()[0] not in text


def test_v8_web_questions_are_the_answerable_rows() -> None:
    asks = live.web_questions()
    assert [lang for lang, _ in asks] == ["pt", "en", "es"]
    assert "Lei Áurea" in asks[0][1] and "boiling point" in asks[1][1] and "Berlín" in asks[2][1]


def test_v8_web_shape_counts_only() -> None:
    url = "https://example.org/zz-secret-path"
    payload = {"status": "completed", "output": [
        {"type": "web_search_call", "action": {"type": "search", "query": "ZZ-QUERY", "sources": [{"url": url}]}},
        {"type": "web_search_call", "action": {"type": "open_page", "url": url}},
        {"type": "message", "content": [{"type": "output_text", "text": "ZZ-TEXT SEM_RESPOSTA",
                                         "annotations": [{"type": "url_citation", "url": url, "title": "ZZ-TITLE"}]}]},
    ]}
    shape = live.web_shape(payload)
    assert shape == "sentinel=1 cites=1 actions=search:1,open_page:1,find_in_page:0 status=completed"
    assert live.web_shape({}) == "sentinel=0 cites=0 actions=search:0,open_page:0,find_in_page:0 status=-"
