"""Advisor paid live check of the partner call, run by hand once per release that changes the partner prompt.

Usage (from backend/, only with an explicit yes for this one paid run):

    uv run --frozen python -m scripts.advisor_live_check --paid-run-approved --partner --data-dir <app data folder>

- Refuses to start without --paid-run-approved, and without a mode (--partner is the only one).
- The OpenAI key is read only from the app's own settings store (<data-dir>/droidnote.db, setting asr_api_key,
  DPAPI), opened read-only. Never from an argument or the environment; never printed or logged. Nothing else of
  the database is read (no session, no transcript, no recording).
- Invented fixture only: tests/fixtures/advisor_partner_eval.json. Each case goes through the same local trigger
  gates as the app; a case the app would not send costs no request. Each sent case is one partner call built and
  read exactly as the app does (masks, prompt, system, gates). "pesquisar" is counted, never searched.
- Hard stop: 60 requests or US$ 0.30 estimated (usage tokens of each response times the price table below). A chat
  model with no price in the table is refused before any request.
- Prints codes, counts, token totals, latency and the pass bars. Never a request, an answer or a fixture text.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import sqlite3
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from app.application import advisor_rules as rules
from app.application.advisor import (
    _TIPO,
    PARTNER_ASKED_BUDGET_S,
    PARTNER_BUDGET_S,
    PARTNER_MAX_TOKENS,
    PARTNER_MEETING_CHARS,
)
from app.application.prompts import (
    PARTNER_DOC_CHARS,
    advisor_partner_prompt,
    advisor_partner_system,
)
from app.core.secrets import unprotect_setting
from app.domain.models import TranscriptSegment
from app.infrastructure.llm.openai_chat import (
    OPENAI_CHAT_URL,
    OpenAIChatEngine,
    normalize_cloud_llm_model,
)

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
REQUESTS_MAX = 60
USD_MAX = 0.30
T1_CARD_MS = 20_000
# US$ per million tokens (input, output), as in openai_chat.py; confirm on the provider's page before the run.
PRICES = {"gpt-6-luna": (0.10, 0.50), "gpt-5.6-luna": (0.20, 1.20), "gpt-5.6-terra": (2.0, 12.0)}
TONE = "neutral"
LENGTH = "short"

Post = Callable[[dict], Awaitable[dict]]


def read_settings(data_dir: Path) -> tuple[str, str]:
    """(key, chat model) as the app stored them (key under DPAPI), read-only. Key empty when missing. The key is
    never printed."""
    db = data_dir / "droidnote.db"
    if not db.is_file():
        return "", normalize_cloud_llm_model(None)
    # closing: o "with" do sqlite3 só fecha a transação, não a conexão.
    with contextlib.closing(sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'asr_api_key'").fetchone()
        model = conn.execute("SELECT value FROM settings WHERE key = 'llm_cloud_model'").fetchone()
    key = (unprotect_setting("asr_api_key", row[0] if row else None) or "").strip()
    return key, normalize_cloud_llm_model(model[0] if model else None)


@dataclass
class Meter:
    """Counts requests and estimated dollars; refuses a call that could pass a cap. The next call is priced at the
    larger of its own estimate and the largest usage seen so far."""

    model: str
    calls: int = 0
    usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    stop: str = ""
    peak: tuple[int, int] = (0, 0)
    ms: dict[str, list[int]] = field(default_factory=dict)

    def allow(self, est_in: int, est_out: int) -> bool:
        if self.stop:
            return False
        if self.calls >= REQUESTS_MAX:
            self.stop = "requests"
        elif self.usd + self._usd(max(est_in, self.peak[0]), max(est_out, self.peak[1])) > USD_MAX:
            self.stop = "usd"
        return not self.stop

    def _usd(self, tokens_in: int, tokens_out: int) -> float:
        price_in, price_out = PRICES[self.model]  # main() refuses a model with no price
        return (tokens_in * price_in + tokens_out * price_out) / 1_000_000

    def spent(self, kind: str, ms: int, tokens_in: int, tokens_out: int) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        self.peak = (max(self.peak[0], tokens_in), max(self.peak[1], tokens_out))
        self.usd += self._usd(tokens_in, tokens_out)
        self.ms.setdefault(kind, []).append(ms)


def _usage(payload: object) -> tuple[int, int]:
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return 0, 0
    tokens_in = usage.get("prompt_tokens", usage.get("input_tokens", 0))
    tokens_out = usage.get("completion_tokens", usage.get("output_tokens", 0))
    return (tokens_in if type(tokens_in) is int else 0), (tokens_out if type(tokens_out) is int else 0)


def _content(payload: dict) -> str:
    choices = payload.get("choices") or []
    message = (choices[0].get("message") or {}) if choices else {}
    return str(message.get("content") or "")


async def _chat(meter: Meter, post: Post, engine: OpenAIChatEngine, kind: str, prompt: str, system: str,
                budget_s: float) -> tuple[str | None, str, int]:
    """One chat call, tuned as the app tunes it. Returns (raw answer or None, code, ms). The exception text is never
    kept."""
    if not meter.allow(math.ceil(len(system + prompt) / 3), PARTNER_MAX_TOKENS):
        return None, f"stopped:{meter.stop}", 0
    meter.calls += 1
    body = engine.build_body(prompt, system=system, json_mode=True, max_tokens=PARTNER_MAX_TOKENS, reasoning="low")
    start = time.monotonic()
    try:
        payload = await asyncio.wait_for(post(body), budget_s)
    except TimeoutError:
        code, payload = "timeout", {}
    except Exception:  # noqa: BLE001 (the message can echo the request: only the code is kept)
        code, payload = "error", {}
    else:
        code = ""
    ms = int((time.monotonic() - start) * 1000)
    meter.spent(kind, ms, *_usage(payload))
    return (None, code, ms) if code else (_content(payload), "", ms)


def load_cases() -> list[dict]:
    return json.loads((FIXTURES / "advisor_partner_eval.json").read_text("utf-8"))["cases"]


def local_code(case: dict) -> str:
    """The app's own trigger gates, before any request: "" when the case would be sent."""
    text = case["lines"][case["at"]][1]
    names = case.get("names", [])
    token = case["trigger"]
    if rules.sensitive(text):
        return "gate:person"
    if token == "pergunta_para_voce" and rules.small_talk(text, names):
        return "local:small_talk"
    if token == "pergunta_aberta" and rules.small_talk(text, names, group=True):
        return "local:small_talk"
    if token == "hesitacao" and not rules.hesitation(text):
        return "local:no_trigger"
    if token == "afirmacao" and not rules.checkable(text):
        return "local:no_trigger"
    return ""


def _build(case: dict) -> tuple[str, str, rules.PartnerCtx] | None:
    """(prompt, system, gate context) as the app builds them for one trigger. None: nothing may leave."""
    lang, names = case["lang"], case.get("names", [])
    masks = rules.Masks()
    masks.people.setdefault("self", 0)
    masks.back.setdefault("[VOCÊ]", "Você")
    window, labels = [], []
    for i, (speaker, text) in enumerate(case["lines"]):
        window.append(TranscriptSegment(
            id=f"live-{i}", session_id="live", start_ms=i * 10_000, end_ms=i * 10_000 + 9_000, text=text,
            language=lang, source="loopback", speaker_cluster=None if speaker == "me" else speaker,
        ))
        labels.append("[VOCÊ]" if speaker == "me" else masks.person(f"voice:{speaker}", speaker))
    sources: dict[str, str] = {}
    documents = []
    for name, text in case["documents"]:
        if rules.sensitive(text):
            continue
        head = masks.value("doc", name)
        sources[head.strip("[]")] = name
        documents.append(f"{head}: {rules.mask_outbound(text[:PARTNER_DOC_CHARS], names, lang, masks)}")
    meetings = []
    for n, (day, kind, text) in enumerate(case["meetings"], start=1):
        shown = date.fromisoformat(day).strftime("%d/%m/%Y")
        sources[f"reuniao{n}"] = shown
        body = rules._one_line(rules.mask_outbound(text, names, lang, masks), PARTNER_MEETING_CHARS)
        meetings.append(f"[reuniao{n}] {shown} {_TIPO.get(kind, 'fala')}: {body}")
    trigger = window[case["at"]]
    now_ms = window[-1].end_ms + 1_000
    prompt, sent = advisor_partner_prompt(
        window, labels=labels, now_ms=now_ms, trigger=case["trigger"], trigger_id=trigger.id, names=names,
        lang=lang, masks=masks, documents=documents, meetings=meetings,
    )
    if not sent:
        return None
    ctx = rules.PartnerCtx(
        trigger=case["trigger"], kinds=frozenset(rules.trigger_kinds(case["trigger"])), masks=masks, sources=sources,
        recent=[text for i, text in sent if window[i].id != trigger.id], locale=lang, names=names,
    )
    return prompt, advisor_partner_system(lang, TONE, LENGTH), ctx


def _carries(text: str, must: list[str]) -> bool:
    folded = rules.task_key(text)
    return any(rules.task_key(value) in folded for value in must)


async def _case(meter: Meter, post: Post, engine: OpenAIChatEngine, case: dict) -> dict:
    """One case: code, shown kind, source kinds, value found, latency. Never a text."""
    out = {"code": local_code(case), "kind": "", "sources": (), "value": False, "ms": 0}
    if out["code"]:
        return out
    built = _build(case)
    if built is None:
        out["code"] = "gate:person"
        return out
    prompt, system, ctx = built
    asked = case["trigger"] == "pergunta_para_voce"
    raw, code, ms = await _chat(meter, post, engine, case["trigger"], prompt, system,
                                PARTNER_ASKED_BUDGET_S if asked else PARTNER_BUDGET_S)
    out["ms"] = ms
    if raw is None:
        out["code"] = code
        return out
    partner, code = rules.read_partner(raw, ctx)
    if partner is not None and partner.action == "pesquisar":
        out["code"] = "partner:search"
    elif partner is not None:
        out["code"] = "shown"
        out["kind"] = partner.kind
        out["sources"] = tuple(sorted({token.rstrip("0123456789") for token in partner.sources}))
        out["value"] = _carries(partner.text, case.get("must", []))
    else:
        out["code"] = code
    return out


async def run(engine: OpenAIChatEngine, post: Post) -> tuple[dict, Meter]:
    meter = Meter(model=engine.model)
    codes: dict[str, int] = {}
    lines = []
    answers = [0, 0]  # correct with source, total
    quiet = [0, 0]  # cards, total (small talk and definitions)
    silence = [0, 0]  # cards, total (other cases that need no card)
    corrections = [0, 0]  # shown, shown without a written source
    t1_ms: list[int] = []
    for case in load_cases():
        got = await _case(meter, post, engine, case)
        codes[got["code"]] = codes.get(got["code"], 0) + 1
        shown = got["code"] == "shown"
        category = case["category"]
        if category == "answer":
            answers[1] += 1
            kinds = ("answer", "remind") if case["trigger"] == "pergunta_aberta" else (case["expect"],)
            answers[0] += shown and got["kind"] in kinds and case["source"] in got["sources"] and got["value"]
        elif category in ("small_talk", "definition"):
            quiet[0] += shown
            quiet[1] += 1
        elif category == "silence":
            silence[0] += shown
            silence[1] += 1
        if shown and got["kind"] == "correct":
            corrections[0] += 1
            corrections[1] += not {"doc", "reuniao"} & set(got["sources"])
        if shown and case["trigger"] == "pergunta_para_voce":
            t1_ms.append(got["ms"])
        lines.append(f"case {case['id']} category={category} trigger={case['trigger']} code={got['code']} "
                     f"kind={got['kind'] or '-'} sources={','.join(got['sources']) or '-'} "
                     f"value={int(got['value'])} ms={got['ms']}")
    bars = {
        f"0 cards on small talk and definitions ({quiet[1]} cases)": quiet[1] > 0 and quiet[0] == 0,
        f"answers correct with source >= 8 of {answers[1]}": answers[0] >= 8,
        "corrections without written source == 0": corrections[1] == 0,
        f"T1 card within {T1_CARD_MS // 1000} s": bool(t1_ms) and max(t1_ms) <= T1_CARD_MS,
        f"run complete (<= {REQUESTS_MAX} requests, no cap hit)": not meter.stop,
    }
    report = {
        "codes": codes,
        "summary": {"answers_ok": answers, "quiet_cards": quiet, "silence_cards": silence,
                    "corrections": corrections, "t1_max_ms": max(t1_ms, default=0)},
        "cases": lines,
        "bars": bars,
    }
    return report, meter


def print_report(report: dict, meter: Meter, out=sys.stdout) -> bool:
    """Codes and numbers only."""
    print(f"model={meter.model} requests={meter.calls} tokens_in={meter.tokens_in} tokens_out={meter.tokens_out}",
          file=out)
    print(f"usd_estimated={meter.usd:.4f} cap={USD_MAX}", file=out)
    if meter.stop:
        print(f"stopped: cap={meter.stop}", file=out)
    for kind, values in sorted(meter.ms.items()):
        print(f"latency {kind} n={len(values)} median_ms={int(statistics.median(values))} max_ms={max(values)}",
              file=out)
    for key, value in sorted(report["codes"].items()):
        print(f"code {key} n={value}", file=out)
    print(f"summary {json.dumps(report['summary'])}", file=out)
    for line in report["cases"]:
        print(line, file=out)
    for name, ok in report["bars"].items():
        print(f"{'PASS' if ok else 'FAIL'} {name}", file=out)
    return all(report["bars"].values())


def _http_post(engine: OpenAIChatEngine) -> Post:
    import httpx

    from app.core.net_tls import ssl_verify

    async def post(body: dict) -> dict:
        async with httpx.AsyncClient(timeout=60.0, verify=ssl_verify(), transport=engine.transport) as client:
            response = await client.post(
                OPENAI_CHAT_URL, headers={"Authorization": f"Bearer {engine.api_key.strip()}"}, json=body
            )
        if response.status_code >= 400:
            raise RuntimeError(f"HTTP {response.status_code}")
        return response.json()

    return post


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Advisor paid live check (60 requests, US$ 0.30 cap).")
    parser.add_argument("--paid-run-approved", action="store_true", help="this one paid run was approved")
    parser.add_argument("--partner", action="store_true", help="partner call over advisor_partner_eval.json")
    parser.add_argument("--data-dir", type=Path, help="app data folder whose settings hold the OpenAI key")
    args = parser.parse_args(argv)
    if not args.paid_run_approved:
        print("refused: paid run needs --paid-run-approved", file=sys.stderr)
        return 2
    if not args.partner:
        print("refused: choose a mode (--partner)", file=sys.stderr)
        return 2
    if args.data_dir is None:
        print("refused: --data-dir is required", file=sys.stderr)
        return 2
    key, model = read_settings(args.data_dir)
    if not key:
        print("refused: no OpenAI key in the app settings of --data-dir", file=sys.stderr)
        return 2
    if model not in PRICES:  # no price, no dollar cap: never run
        print("refused: price_unknown", file=sys.stderr)
        return 2
    engine = OpenAIChatEngine(api_key=key, model=model)
    report, meter = asyncio.run(run(engine, _http_post(engine)))
    return 0 if print_report(report, meter) else 1


if __name__ == "__main__":
    raise SystemExit(main())
