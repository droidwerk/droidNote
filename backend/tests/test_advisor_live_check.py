"""The paid live check script (--partner mode), with fake transports. No network, no paid call."""

from __future__ import annotations

import io
import json

import pytest

from app.infrastructure.llm.openai_chat import OpenAIChatEngine
from app.infrastructure.persistence.sqlite import SqliteStore
from scripts import advisor_live_check as live

KEY = "sk-test-invented-ZZKEY"
ACTION = {"answer": "responder", "remind": "lembrar", "correct": "corrigir"}


def _chat(content: str, tokens_in: int = 2500, tokens_out: int = 300) -> dict:
    return {"choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": tokens_in, "completion_tokens": tokens_out}}


def _source(user: str) -> tuple[str, str]:
    """First document or earlier-meeting line of the prompt: (token, masked body)."""
    docs = user.split("<documentos>\n")[1].split("\n</documentos>")[0].strip()
    if docs:
        head, body = docs.split("\n")[0].split(": ", 1)
        return head.strip("[]"), body
    line = user.split("<reunioes>\n")[1].split("\n</reunioes>")[0].split("\n")[0]
    head, body = line.split(": ", 1)
    return head.split("]")[0].strip("["), body


class Fakes:
    """A model that does what each sent case expects, in fixture order: the right action citing the first source and
    carrying its (masked) text; silence when no card is expected."""

    def __init__(self, *, tokens_in: int = 2500, fail: Exception | None = None, plan: list[str] | None = None) -> None:
        sent = [c for c in live.load_cases() if not live.local_code(c)]
        self.plan = plan if plan is not None else [c["expect"] for c in sent]
        self.tokens_in = tokens_in
        self.fail = fail
        self.calls = 0
        self.bodies: list[dict] = []

    async def post(self, body: dict) -> dict:
        self.bodies.append(body)
        expect = self.plan[self.calls % len(self.plan)]
        self.calls += 1
        if self.fail:
            raise self.fail
        if expect == "silence":
            answer = {"acao": "silencio", "texto": "", "fontes": []}
        else:
            token, text = _source(body["messages"][1]["content"])
            answer = {"acao": ACTION[expect], "texto": f"Segundo [{token}], {text}", "fontes": [token]}
        return _chat(json.dumps({**answer, "estado": {}}), self.tokens_in)


def _texts() -> list[str]:
    out = []
    for case in live.load_cases():
        out += [text for _, text in case["lines"]] + [text for _, text in case["documents"]]
        out += [name for name, _ in case["documents"]] + [text for *_, text in case["meetings"]]
    return out


async def _run(fakes: Fakes, model: str = "gpt-6-luna") -> tuple[str, bool, live.Meter]:
    engine = OpenAIChatEngine(api_key=KEY, model=model)
    report, meter = await live.run(engine, fakes.post)
    out = io.StringIO()
    ok = live.print_report(report, meter, out)
    return out.getvalue(), ok, meter


def test_fixture_has_the_required_cases() -> None:
    cases = live.load_cases()
    by = {category: [c for c in cases if c["category"] == category] for category in
          ("answer", "correct", "small_talk", "definition", "silence")}
    assert len(cases) >= 20 and len(by["answer"]) == 10 and len(by["correct"]) >= 2
    assert {c["lines"][c["at"]][1] for c in by["small_talk"] + by["definition"]} >= {
        "Bom dia, tudo bem?", "O que é bug?", "Alguém vem hoje?", "Dá pra ver minha tela?"}
    assert {c["source"] for c in by["answer"]} == {"doc", "reuniao"}
    assert {c["trigger"] for c in by["answer"]} == {"pergunta_para_voce", "hesitacao", "pergunta_aberta"}
    assert len({c["id"] for c in cases}) == len(cases)
    # a sensitive source never reaches the prompt: the case would test nothing
    assert not [t for c in cases for t in [d for _, d in c["documents"]] + [m for *_, m in c["meetings"]]
                if live.rules.sensitive(t)]


def test_local_gates_match_the_app() -> None:
    """Small talk and definitions never cost a request; every answer and correction case is sent."""
    for case in live.load_cases():
        code = live.local_code(case)
        if case["category"] in ("small_talk", "definition"):
            assert code == "local:small_talk", case["id"]
        elif case["category"] in ("answer", "correct"):
            assert code == "" and live._build(case) is not None, case["id"]


def test_refuses_without_flag(monkeypatch, capsys) -> None:
    monkeypatch.setattr(live, "read_settings", lambda _: pytest.fail("key read without the flag"))
    assert live.main(["--partner", "--data-dir", "x"]) == 2
    assert "--paid-run-approved" in capsys.readouterr().err


def test_refuses_without_mode(monkeypatch, capsys) -> None:
    monkeypatch.setattr(live, "read_settings", lambda _: pytest.fail("key read without a mode"))
    assert live.main(["--paid-run-approved", "--data-dir", "x"]) == 2
    assert "--partner" in capsys.readouterr().err


def test_refuses_without_key(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", KEY)  # the environment is never read
    assert live.main(["--paid-run-approved", "--partner", "--data-dir", str(tmp_path)]) == 2
    assert KEY not in capsys.readouterr().err


async def test_reads_key_from_app_store_read_only(tmp_path) -> None:
    store = SqliteStore(tmp_path / "droidnote.db")
    await store.initialize()
    await store.set_setting("asr_api_key", KEY)  # stored under DPAPI, as the app does
    await store.set_setting("llm_cloud_model", "gpt-4o-mini")
    before = (tmp_path / "droidnote.db").read_bytes()
    assert live.read_settings(tmp_path) == (KEY, "gpt-6-luna")
    assert (tmp_path / "droidnote.db").read_bytes() == before


async def test_full_run_bars_and_no_text() -> None:
    fakes = Fakes()
    text, ok, meter = await _run(fakes)
    sent = len(fakes.plan)
    assert fakes.calls == meter.calls == sent <= live.REQUESTS_MAX
    assert ok and "FAIL" not in text and meter.usd <= live.USD_MAX
    for bar in ("0 cards on small talk and definitions (7 cases)", "answers correct with source >= 8 of 10",
                "corrections without written source == 0", "T1 card within 20 s"):
        assert f"PASS {bar}" in text
    assert "code local:small_talk n=7" in text and "code shown n=12" in text
    assert "case a03 category=answer trigger=pergunta_para_voce code=shown kind=answer sources=reuniao value=1" in text
    assert "case c02 category=correct trigger=afirmacao code=shown kind=correct sources=doc value=1" in text
    assert KEY not in text
    for sample in _texts():
        assert sample not in text


async def test_requests_are_tuned_and_masked_as_the_app() -> None:
    fakes = Fakes()
    await _run(fakes)
    body = fakes.bodies[1]  # a02: money and the document name stay on the PC
    assert body["max_completion_tokens" if "max_completion_tokens" in body else "max_tokens"] == 1200
    assert body["response_format"] == {"type": "json_object"}
    user = body["messages"][1]["content"]
    assert "48.000" not in user and "orcamento-2027" not in user and "[doc1]" in user
    assert ">> " in user and "<gatilho>\npergunta_para_voce" in user


async def test_silent_model_fails_the_answer_bars() -> None:
    """A model that never speaks passes the quiet bars and fails the answer and T1 bars."""
    fakes = Fakes(plan=["silence"] * 30)
    text, ok, _meter = await _run(fakes)
    assert not ok and "FAIL answers correct with source >= 8 of 10" in text and "FAIL T1 card within 20 s" in text


async def test_dollar_cap_stops_before_passing_it() -> None:
    fakes = Fakes(tokens_in=500_000)  # 0.05 per call: the cap comes before the 7th call
    text, ok, meter = await _run(fakes)
    assert meter.stop == "usd" and meter.usd <= live.USD_MAX and fakes.calls < len(fakes.plan)
    assert not ok and "stopped: cap=usd" in text and "FAIL run complete" in text


@pytest.mark.parametrize("model", ["gpt-6-sol", "gpt-6.1-terra", "gpt-9-unknown"])
def test_unknown_price_is_refused(monkeypatch, capsys, model) -> None:
    """No price, no dollar cap: the run never starts."""
    monkeypatch.setattr(live, "read_settings", lambda _: (KEY, model))
    monkeypatch.setattr(live, "run", lambda *a: pytest.fail("a request was made"))
    assert live.main(["--paid-run-approved", "--partner", "--data-dir", "x"]) == 2
    err = capsys.readouterr().err
    assert err.strip() == "refused: price_unknown" and KEY not in err


async def test_errors_keep_only_the_code() -> None:
    sample = _texts()[0]
    fakes = Fakes(fail=RuntimeError("openai: " + sample + " " + KEY))
    text, ok, _meter = await _run(fakes)
    assert f"code error n={len(fakes.plan)}" in text and not ok
    assert KEY not in text and sample not in text
