// Rodar: cd desktop && node --test src/features/advisor/advisorRules.test.mjs
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  ADVISOR_KINDS,
  advisorEventEffect,
  DEFAULT_KINDS,
  NEED_LINE,
  availableFrom,
  balloonFor,
  capsuleComments,
  capsuleText,
  commentActions,
  commentFrom,
  consentText,
  dropComments,
  focusAfterDelete,
  kindMeta,
  liveAskBody,
  liveChatKey,
  QUICK_ASKS,
  readLiveChat,
  saveLiveChat,
  mergeComments,
  modeFrom,
  noticeKey,
  otherMeeting,
  refusedAsk,
  settingsTabFrom,
  shownMode,
  sourceLabel,
  sourceLine,
  sourceTitle,
  inCapsule,
  leadParagraphs,
  sourceLink,
  statusFrom,
  unseenCount,
  whyLine,
  withRelevant,
} from "./advisorRules.ts";

const t = (key) => key;

const LANGS = ["pt", "en", "es", "de", "fr", "it", "ru"];
const CATALOGS = Object.fromEntries(
  await Promise.all(LANGS.map(async (l) => [l, (await import(`../../shared/i18n/catalogs/${l}.ts`))[l]])),
);
const at = (obj, path) => path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
const flat = (obj, prefix = "") =>
  Object.entries(obj ?? {}).flatMap(([k, v]) => (typeof v === "string" ? [[prefix + k, v]] : flat(v, `${prefix}${k}.`)));

test("C6 / F-62 noticeKey: só com o código ok; nunca consent.advisor", () => {
  for (const mode of ["ask", "quiet", "auto"]) assert.equal(noticeKey(mode, "ok"), "consent.advisorCloud", mode);
  assert.equal(noticeKey("quiet", "ok", true), "consent.advisorCloudWeb");
  assert.equal(noticeKey("auto", "ok", true), "consent.advisorCloudWeb");
  assert.equal(noticeKey("ask", "ok", true), "consent.advisorCloud");
  assert.equal(noticeKey("off", "ok"), null);
  assert.equal(noticeKey("off", "ok", true), null);
  for (const mode of ["off", "ask", "quiet", "auto"]) {
    for (const code of ["needs_openai", "needs_key", "needs_notice", undefined, null, "openai", "OK"]) {
      for (const web of [false, true]) assert.equal(noticeKey(mode, code, web), null, `${mode} ${code} ${web}`);
    }
  }
  // Aviso próprio com a frase do Conselheiro no fim (consentText não mudou).
  assert.equal(consentText("Meu aviso.", t, true, noticeKey("quiet", "ok")), "Meu aviso. consent.advisorCloud");
});

test("C7 consentText: linha do Conselheiro depois do aviso, também do aviso próprio", () => {
  assert.equal(consentText("", t, false, null), "consent.default");
  assert.equal(consentText("", t, false, "consent.advisor"), "consent.default consent.advisor");
  assert.equal(consentText("Meu aviso.", t, false, "consent.advisor"), "Meu aviso. consent.advisor");
  assert.equal(consentText("Meu aviso.", t, true, "consent.advisorCloud"), "Meu aviso. consent.advisorCloud");
  assert.equal(consentText("  ", t, true), "consent.defaultCloud", "aviso em branco usa o padrão");
  assert.equal(consentText(null, t), "consent.default");
});

test("C43 settingsTabFrom: só um id de aba conhecido", () => {
  const tabs = ["general", "advisor"];
  assert.equal(settingsTabFrom("advisor", tabs), "advisor");
  for (const payload of ["x", "", null, undefined, 5, {}, ["advisor"]]) {
    assert.equal(settingsTabFrom(payload, tabs), null, JSON.stringify(payload));
  }
});

test("C43 shownMode: antes da S2 auto e quiet aparecem como ask", () => {
  assert.equal(shownMode("auto", false), "ask");
  assert.equal(shownMode("quiet", false), "ask");
  assert.equal(shownMode("off", false), "off");
  assert.equal(shownMode("ask", false), "ask");
  assert.equal(shownMode("auto", true), "auto");
  assert.equal(shownMode("quiet", true), "quiet");
});

test("modeFrom: campo ausente ou estranho vale desligado", () => {
  assert.equal(modeFrom("ask"), "ask");
  assert.equal(modeFrom("quiet"), "quiet");
  for (const value of [undefined, null, "", "loud", 1, {}]) assert.equal(modeFrom(value), "off", String(value));
});

test("refusedAsk: 409 devolve a resposta anterior e só guarda a pergunta digitada", () => {
  const busy = Object.assign(new Error("busy"), { status: 409 });
  assert.deepEqual(refusedAsk(busy, "antes", "E o prazo?", true), { answer: "antes", question: "E o prazo?" });
  assert.deepEqual(refusedAsk(busy, "", "O que foi decidido?", false), { answer: "", question: "" }, "atalho não fica na caixa");
  assert.equal(refusedAsk(Object.assign(new Error("x"), { status: 500 }), "antes", "q", true), null);
  assert.equal(refusedAsk(new Error("rede"), "antes", "q", true), null);
  assert.equal(refusedAsk(null, "antes", "q", true), null);
});

const NOW = Date.parse("2026-12-04T15:00:00Z");
const ago = (s) => new Date(NOW - s * 1000).toISOString();
const c = (id, s, extra = {}) => ({ id, session_id: "s1", at_ms: 1000 * s, seek_ms: null, kind: "question", text: id, origin: "rule", created_at: ago(s), ...extra });
const none = new Set();

test("C32 balloonFor: o mais novo da regra, dentro do tempo, só em auto", () => {
  const fresh = c("a", 5);
  assert.equal(balloonFor({ comments: [fresh], nowMs: NOW, balloonS: 15, dismissed: none, mode: "auto" }), fresh);
  assert.equal(balloonFor({ comments: [c("a", 15)], nowMs: NOW, balloonS: 15, dismissed: none, mode: "auto" }), null);
  const old = c("old", 600);
  assert.equal(balloonFor({ comments: [old], nowMs: NOW, balloonS: 0, dismissed: none, mode: "auto" }), old, "0 = até fechar");
  // Dispensado: o próximo mais novo não volta se já passou do tempo.
  const list = [c("b", 30), c("a", 5)];
  assert.equal(balloonFor({ comments: list, nowMs: NOW, balloonS: 15, dismissed: new Set(["a"]), mode: "auto" }), null);
  assert.equal(balloonFor({ comments: list, nowMs: NOW, balloonS: 0, dismissed: new Set(["a"]), mode: "auto" }).id, "b");
  for (const mode of ["quiet", "ask", "off"]) {
    assert.equal(balloonFor({ comments: [fresh], nowMs: NOW, balloonS: 15, dismissed: none, mode }), null, mode);
  }
  assert.equal(balloonFor({ comments: [c("a", 5, { origin: "asked" })], nowMs: NOW, balloonS: 15, dismissed: none, mode: "auto" }), null);
  assert.equal(balloonFor({ comments: [c("a", 5, { created_at: undefined })], nowMs: NOW, balloonS: 15, dismissed: none, mode: "auto" }), null);
  assert.equal(balloonFor({ comments: [c("a", 5, { created_at: "ontem" })], nowMs: NOW, balloonS: 0, dismissed: none, mode: "auto" }), null);
  // Mais novo por created_at, não pela ordem da lista.
  assert.equal(balloonFor({ comments: [c("new", 2), c("older", 8)], nowMs: NOW, balloonS: 15, dismissed: none, mode: "auto" }).id, "new");
});

test("C32 mergeComments e dropComments", () => {
  const merged = mergeComments([c("b", 1, { at_ms: 2000 }), c("a", 1, { at_ms: 9000 })], [c("a", 1, { at_ms: 9000, text: "novo" }), c("z", 1, { at_ms: 500 })]);
  assert.deepEqual(merged.map((x) => x.id), ["z", "b", "a"]);
  assert.equal(merged.find((x) => x.id === "a").text, "novo");
  const list = [c("a", 1), c("b", 2)];
  assert.deepEqual(dropComments(list, ["a"]).map((x) => x.id), ["b"]);
  assert.deepEqual(dropComments(list, ["x"]), list);
});

test("C32 unseenCount: só da regra, depois do visto, em auto", () => {
  const seen = NOW - 60_000;
  const list = [c("a", 10), c("b", 20)];
  assert.equal(unseenCount({ comments: list, seenAtMs: seen, mode: "auto" }), 2);
  assert.equal(unseenCount({ comments: [c("x", 120)], seenAtMs: seen, mode: "auto" }), 0);
  assert.equal(unseenCount({ comments: [c("a", 10, { origin: "asked" })], seenAtMs: seen, mode: "auto" }), 0);
  for (const mode of ["quiet", "ask", "off"]) assert.equal(unseenCount({ comments: list, seenAtMs: seen, mode }), 0, mode);
});

test("commentFrom: só aceita a forma do backend", () => {
  const ok = c("a", 1);
  assert.deepEqual(commentFrom(ok), { ...ok, source: null, relevant: null });
  assert.equal(commentFrom({ ...ok, relevant: true }).relevant, true);
  assert.equal(commentFrom({ ...ok, relevant: false }).relevant, false);
  for (const odd of [1, "true", {}, undefined]) assert.equal(commentFrom({ ...ok, relevant: odd }).relevant, null, String(odd));
  assert.equal(commentFrom({ ...ok, seek_ms: undefined }).seek_ms, null);
  for (const bad of [null, "x", { ...ok, id: 1 }, { ...ok, text: null }, { ...ok, at_ms: "1" }, { ...ok, created_at: 5 }, { ...ok, kind: undefined }]) {
    assert.equal(commentFrom(bad), null, JSON.stringify(bad));
  }
});

// S4: fonte de outra reunião.
const recall = {
  id: "r1",
  session_id: "b",
  at_ms: 1000,
  seek_ms: 1000,
  kind: "recall",
  text: "Tarefa registrada em outra reunião: “Reservar o auditório”",
  origin: "rule",
  created_at: "2026-12-04T10:00:00Z",
  source: { kind: "task", session_id: "a", title: "Kickoff", started_at: "2026-11-27T13:00:00Z", ms: null, url: null },
};
const plain = { ...recall, id: "q1", kind: "question", text: "Uma pergunta ficou sem resposta.", source: null };
const web = { ...recall, id: "w1", kind: "outside", text: "Resposta", source: { kind: "web", url: "https://learn.example.com/a" } };
const doc = {
  ...recall,
  id: "d1",
  kind: "answer",
  text: "O prazo de entrega é 20/01.",
  source: { kind: "document", session_id: "b", title: "Proposta comercial.pdf", started_at: null, ms: null, url: null },
};

test("C61 (e) sourceLabel: título com a data fica sozinho", () => {
  assert.equal(sourceLabel("Reunião 27/11/2026 14:00", "27/11/2026"), "Reunião 27/11/2026 14:00");
  assert.equal(sourceLabel("Kickoff", "27/11/2026"), "Kickoff\u00a0·\u00a027/11/2026");
  assert.equal(sourceLabel("Kickoff", "27 de nov."), "Kickoff\u00a0·\u00a027\u00a0de\u00a0nov.");
});

test("C61 (e) capsuleText: outra reunião vira o aviso fixo, também curta", () => {
  assert.equal(capsuleText(recall, t), "advisor.capsuleOther");
  assert.equal(capsuleText({ ...recall, text: "Oi" }, t), "advisor.capsuleOther");
  assert.equal(capsuleText({ ...recall, kind: "fact" }, t), "advisor.capsuleOther");
  assert.equal(capsuleText(plain, t), plain.text);
  assert.equal(capsuleText(web, t), "Resposta", "fonte da web mostra o texto");
  assert.equal(capsuleText({ ...plain, source: undefined }, t), plain.text);
  // Ponto de apoio e balão na bolha: "Confira este dado" aponta a janela principal (nunca repete o nome do tipo);
  // documento desta gravação mostra o texto.
  assert.equal(capsuleText({ ...plain, kind: "correct", text: "O contrato diz 15%." }, t), "advisor.capsuleCorrect");
  for (const lang of LANGS) {
    const tl = (key) => at(CATALOGS[lang], key);
    assert.notEqual(capsuleText({ ...plain, kind: "correct" }, tl), tl("advisor.kind_correct"), lang);
  }
  assert.equal(capsuleText({ ...recall, kind: "remind" }, t), "advisor.capsuleOther");
  assert.equal(capsuleText({ ...recall, kind: "answer" }, t), "advisor.capsuleOther");
  assert.equal(capsuleText(doc, t), doc.text);
});

test("2.8 fonte documento: nome, ou Fonte removida; nunca abre reunião", () => {
  const day = () => "27/11/2026";
  const tt = (key, vars) => (vars ? `${key} ${JSON.stringify(vars)}` : key);
  assert.equal(sourceTitle(doc.source, day), "Proposta comercial.pdf");
  assert.equal(sourceTitle({ ...doc.source, title: null }, day), null);
  assert.equal(sourceLine(doc.source, "answer", tt, day), 'advisor.fromDocument {"name":"Proposta comercial.pdf"}');
  assert.equal(sourceLine({ ...doc.source, title: null }, "remind", tt, day), "advisor.sourceGone");
  assert.equal(sourceLine(recall.source, "remind", tt, day), 'advisor.fromMeeting {"title":"Kickoff\u00a0·\u00a027/11/2026"}');
  assert.equal(sourceLine(recall.source, "task", tt, day), 'advisor.fromRecord {"title":"Kickoff\u00a0·\u00a027/11/2026"}');
  assert.equal(sourceLine(recall.source, "correct", tt, day), 'advisor.fromRecord {"title":"Kickoff\u00a0·\u00a027/11/2026"}');
  assert.equal(sourceLine(null, "answer", tt, day), null);
  assert.equal(sourceLine(web.source, "answer", tt, day), null, "a web tem a própria linha");
  assert.equal(otherMeeting(doc.source), false);
  assert.equal(otherMeeting(recall.source), true);
  assert.deepEqual(commentActions(doc, "main"), { primary: "goTo", more: ["delete"] });
  assert.deepEqual(commentActions({ ...doc, seek_ms: null }, "main"), { primary: null, more: ["delete"] });
  assert.equal(commentFrom(doc).source.kind, "document");
  for (const lang of LANGS) {
    assert.ok(at(CATALOGS[lang], "advisor.fromDocument").includes("{name}"), lang);
    assert.ok(at(CATALOGS[lang], "advisor.sourceGone").length > 0, lang);
  }
  assert.equal(CATALOGS.pt.advisor.sourceGone, "Fonte removida");
});

test("S4 commentFrom guarda a fonte e descarta forma estranha", () => {
  assert.deepEqual(commentFrom(recall).source, recall.source);
  const base = { ...recall };
  delete base.source;
  assert.equal(commentFrom(base).source, null);
  assert.equal(commentFrom({ ...recall, source: "x" }).source, null);
  assert.equal(commentFrom({ ...recall, source: { kind: 3 } }).source, null);
});

// Tipos antigos: só em comentários guardados (lista, leitor, exportação), nunca nas Preferências.
const OLD_KINDS = ["question", "recall", "fact", "outside", "suggestion"];

test("2.8 sete tipos na ordem das Preferências; tempo de fala desligado; antigos fora da lista", () => {
  assert.deepEqual(ADVISOR_KINDS, ["answer", "remind", "correct", "alert", "task", "time", "talk_time"]);
  assert.deepEqual(DEFAULT_KINDS, ["answer", "remind", "correct", "alert", "task", "time"]);
  for (const kind of OLD_KINDS) assert.ok(!ADVISOR_KINDS.includes(kind), kind);
  for (const lang of LANGS) {
    for (const kind of [...ADVISOR_KINDS, ...OLD_KINDS]) assert.ok(at(CATALOGS[lang], `advisor.kind_${kind}`)?.length > 0, `${lang} ${kind}`);
    for (const kind of ADVISOR_KINDS) assert.ok(at(CATALOGS[lang], `advisor.kindHelp_${kind}`)?.length > 0, `${lang} help ${kind}`);
  }
  assert.deepEqual(
    ["answer", "remind", "correct", "alert"].map((k) => CATALOGS.pt.advisor[`kind_${k}`]),
    ["Resposta para você", "Você pode precisar disto", "Confira este dado", "Ponto de atenção"],
  );
});

const TOKENS = ["--ok", "--accent-text", "--warn", "--text-soft", "--info", "--danger"];

test("F-42 kindMeta: ícone e token para os 12 tipos; desconhecido = pergunta neutra", () => {
  for (const kind of [...ADVISOR_KINDS, ...OLD_KINDS]) {
    const meta = kindMeta(kind);
    assert.ok(meta.icon, kind);
    assert.ok(TOKENS.includes(meta.color), kind);
  }
  assert.deepEqual(kindMeta("suggestion"), { icon: "spark", color: "--accent-text" });
  assert.deepEqual(kindMeta("nova"), { icon: "help", color: "--text-soft" });
  assert.deepEqual(kindMeta("toString"), { icon: "help", color: "--text-soft" });
  const css = readFileSync(new URL("../../shared/styles/tokens.css", import.meta.url), "utf8");
  for (const token of TOKENS) assert.match(css, new RegExp(`${token}:`), token);
});

test("F-42 kindMeta: o ícone existe em Icon.tsx", () => {
  const icons = readFileSync(new URL("../../shared/ui/Icon.tsx", import.meta.url), "utf8");
  for (const kind of [...ADVISOR_KINDS, ...OLD_KINDS]) assert.match(icons, new RegExp(`\\n  ${kindMeta(kind).icon}: `), kind);
});

const SPACING = /^(0|auto|2px|18px|var\(--s-[1-6]\))$/;

/** Regras com `.advisor-` no seletor: devolve o que fere F-22 (corte, reticências, espaço fora dos tokens). */
function advisorCssFaults(css) {
  const faults = [];
  for (const [, selector, body] of css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (!selector.includes(".advisor-")) continue;
    const where = selector.trim().replace(/\s+/g, " ");
    if (/line-clamp/.test(body)) faults.push(`${where}: line-clamp`);
    if (/text-overflow\s*:\s*ellipsis/.test(body)) faults.push(`${where}: ellipsis`);
    for (const [, prop, value] of body.matchAll(/(?:^|;)\s*((?:padding|margin)[\w-]*|gap|row-gap|column-gap)\s*:\s*([^;]+)/g)) {
      for (const part of value.trim().split(/\s+/)) if (!SPACING.test(part)) faults.push(`${where}: ${prop} ${value.trim()}`);
    }
  }
  return faults;
}

test("F-22 CSS do Conselheiro: sem corte, sem reticências, espaços só dos tokens", () => {
  for (const file of ["assist.css", "workflow.css"]) {
    assert.deepEqual(advisorCssFaults(readFileSync(new URL(`../../shared/styles/${file}`, import.meta.url), "utf8")), [], file);
  }
  const planted = ".advisor-x { padding: 10px var(--s-2); -webkit-line-clamp: 3; }\n.advisor-y { text-overflow: ellipsis; gap: var(--s-8); }";
  assert.equal(advisorCssFaults(planted).length, 4);
});

test("F-36 availableFrom: os quatro códigos passam; o resto vale needs_openai", () => {
  for (const code of ["ok", "needs_openai", "needs_key", "needs_notice"]) assert.equal(availableFrom(code), code);
  for (const odd of [undefined, null, 1, "", "OK", {}, "needs_x"]) assert.equal(availableFrom(odd), "needs_openai", String(odd));
  assert.deepEqual(NEED_LINE, { needs_openai: "advisor.need_openai", needs_key: "advisor.need_key", needs_notice: "advisor.need_notice" });
});

const status = (over = {}) => ({ available: "ok", web: "on", last: null, counts: {}, caps: {}, ...over });
const lastCode = (code) => status({ last: { kind: "partner", code, at_ms: 767000 } });

test("F-38 whyLine: um código por linha da tabela; fora dela, nada", () => {
  const table = {
    "skipped:asr_busy": "busy", "skipped:chat_active": "busy", "skipped:lang": "lang", "gate:lang": "lang",
    "capped:calls": "capMeeting", "check:capped": "capMeeting", "capped:suggest": "capSuggest", "capped:day": "capDay",
    "capped:web_session": "capWebMeeting", "capped:web_day": "capWebDay", "capped:fails": "fails",
    "gate:short": "gateSize", "gate:long": "gateSize", "gate:name": "gateName", "gate:inside": "gateInside",
    "gate:link": "gateData", "gate:digits": "gateData", "gate:money": "gateData",
    timeout: "timeout", "check:timeout": "timeout", error: "error", "check:error": "error",
    "filtered:no_source": "noSource", "filtered:no_cite": "noSource",
    "filtered:no_text": "refused", "filtered:sentinel": "refused", "filtered:clean": "refused", "filtered:json": "refused",
    "filtered:declined": "refused", "check:json": "refused", "suggest:json": "refused", "suggest:clean": "refused",
    "suggest:ungrounded": "refused", stale: "stale", "suggest:stale": "stale",
    "check:different": "otherSubject", "check:generic": "otherSubject", "check:not_useful": "otherSubject", "check:none": "otherSubject",
    "check:person": "person", "gate:person": "person", "suggest:silence": "noSuggestion", "suggest:repeat": "repeat",
    "partner:json": "refused", "partner:action": "refused", "partner:silent": "noSuggestion", "partner:non_answer": "refused",
    "partner:short": "refused", "partner:clean": "refused", "partner:risky": "refused", "partner:sensitive": "person",
    "partner:token": "refused", "partner:source": "refused", "partner:repeat": "repeat", "partner:person": "refused",
    "partner:off": "kindOff", "web:gate": "webGate", "capped:partner": "capMeeting",
    "skipped:busy": "busyRetry", "partner:empty": "noSuggestion",
  };
  for (const [code, key] of Object.entries(table)) {
    assert.deepEqual(whyLine(lastCode(code), "auto", ["answer"]), { key: `advisor.why.${key}`, atMs: 767000 }, code);
    assert.equal(typeof at(CATALOGS.pt, `advisor.why.${key}`), "string", key);
  }
  for (const code of ["shown", "check:ok", "gate:generic", "gate:no_match", "novo:codigo", "Pergunta sobre o contrato do cliente", "toString"]) {
    assert.equal(whyLine(lastCode(code), "auto", ["answer"]), null, code);
  }
  const webOff = { key: "advisor.why.webOff", atMs: null };
  assert.deepEqual(whyLine(status({ web: "off" }), "auto", ["answer"]), webOff);
  assert.deepEqual(whyLine(status({ web: "off" }), "quiet", ["answer"]), webOff);
  assert.equal(whyLine(status({ web: "off" }), "ask", ["answer"]), null);
  assert.equal(whyLine(status({ web: "off" }), "auto", ["question"]), null);
  assert.deepEqual(whyLine(status({ web: "off", last: { kind: "partner", code: "shown", at_ms: 1 } }), "auto", ["answer"]), webOff);
  assert.equal(whyLine(status({ web: "off" }), "auto", ["outside"]), null, "o tipo antigo não liga a linha");
});

test("F-39 statusFrom: só as chaves de S5.6, só códigos e números", () => {
  const raw = {
    available: "ok",
    web: "on",
    last: { kind: "partner", code: "partner:source", at_ms: 5, question: "Qual o prazo do contrato?" },
    counts: { partner: 2, check: 1, suggest: 1, day: 9, person: 3, note: "texto" },
    caps: { partner: 120, check: 40, web_day: 20, extra: 1 },
    title: "Reunião com cliente",
    answer: "texto da resposta",
  };
  const out = statusFrom(raw);
  assert.deepEqual(out, {
    available: "ok",
    web: "on",
    last: { kind: "partner", code: "partner:source", at_ms: 5 },
    counts: { partner: 2, day: 9 },
    caps: { partner: 120, web_day: 20 },
  });
  const json = JSON.stringify(out);
  for (const leak of ["contrato", "cliente", "texto", "person", "extra", "check", "suggest"]) assert.ok(!json.includes(leak), leak);
  assert.equal(statusFrom({ last: { kind: "outside", code: "gate:name", at_ms: 1 } }).last, null, "tipo antigo fora");
  assert.deepEqual(statusFrom(undefined), { available: "needs_openai", web: "off", last: null, counts: {}, caps: {} });
  assert.equal(statusFrom({ last: { kind: "x", code: "c", at_ms: 1 } }).last, null);
  assert.equal(statusFrom({ last: { kind: "recall", code: 5, at_ms: 1 } }).last, null);
});

test("F-27 withRelevant: muda só a linha do id", () => {
  const list = [c("a", 1), c("b", 2)];
  for (const value of [true, false, null]) {
    const next = withRelevant(list, "a", value);
    assert.equal(next[0].relevant, value);
    assert.equal(next[1], list[1], "as outras linhas são os mesmos objetos");
    assert.equal(list[0].relevant, undefined, "a lista de entrada não muda");
  }
  assert.equal(withRelevant(list, "x", true), list);
});

test("2.8 capsuleComments: resposta, lembrete, conferir, tarefa e tempo; na mesma ordem", () => {
  const kinds = ["answer", "alert", "remind", "talk_time", "correct", "suggestion", "task", "recall", "time", "outside", "question", "fact"];
  const list = kinds.map((kind, i) => c(kind, i, { kind }));
  assert.deepEqual(capsuleComments(list).map((x) => x.id), ["answer", "remind", "correct", "task", "time"]);
  const plainList = [c("a", 1, { kind: "answer" }), c("b", 2, { kind: "task" })];
  assert.equal(capsuleComments(plainList), plainList);
  for (const kind of ["alert", "talk_time", ...OLD_KINDS]) assert.equal(inCapsule(kind), false, kind);
  // Na bolha, "Confira este dado" não abre a fonte da web.
  const correctWeb = { ...web, kind: "correct" };
  assert.deepEqual(commentActions(correctWeb, "capsule"), { primary: null, more: [] });
  assert.deepEqual(commentActions(correctWeb, "main"), { primary: "sourceWeb", more: ["delete"] });
});

test("F-3 commentActions: no máximo uma ação principal; o resto em Mais", () => {
  const sugg = { ...plain, id: "s1", kind: "suggestion", seek_ms: 4000 };
  const rows = [
    [plain, "main", { primary: "goTo", more: ["delete"] }],
    [{ ...plain, seek_ms: null }, "main", { primary: null, more: ["delete"] }],
    [plain, "capsule", { primary: null, more: [] }],
    [recall, "main", { primary: "goTo", more: ["openSource", "delete"] }],
    [{ ...recall, seek_ms: null }, "main", { primary: "openSource", more: ["delete"] }],
    [recall, "capsule", { primary: null, more: [] }],
    [web, "main", { primary: "sourceWeb", more: ["delete"] }],
    [web, "capsule", { primary: "sourceWeb", more: [] }],
    [{ ...web, source: { kind: "web", url: "http://inseguro.example.com" } }, "main", { primary: "goTo", more: ["delete"] }],
    [sugg, "main", { primary: "goTo", more: ["delete"] }],
  ];
  for (const [comment, where, expected] of rows) assert.deepEqual(commentActions(comment, where), expected, `${comment.id} ${where}`);
});

test("C61 (d) sourceLink concorda com safe_url em cada linha do fixture", () => {
  const url = new URL("../../../../backend/tests/fixtures/advisor_urls.json", import.meta.url);
  const { rows } = JSON.parse(readFileSync(url, "utf8"));
  assert.ok(rows.length >= 25);
  for (const row of rows) {
    const link = sourceLink({ kind: "web", url: row.url });
    assert.deepEqual(link, row.ok ? { href: row.href, host: row.host } : null, JSON.stringify(row.url));
  }
  assert.equal(sourceLink({ kind: "web" }), null);
  assert.equal(sourceLink({ kind: "web", url: null }), null);
  assert.equal(sourceLink({ kind: "decision", url: "https://learn.example.com/a" }), null);
  assert.equal(sourceLink(null), null);
  assert.equal(sourceLink(undefined), null);
});

test("sourceLink: casos fora do fixture, mais estritos que o URL do navegador", () => {
  for (const bad of [
    "https:example.com/a",
    "https:///example.com/a",
    "https://@example.com/a",
    "https://%61.com/a",
    "https://example.com./a",
    "https://example.com:0/a",
  ]) {
    assert.equal(sourceLink({ kind: "web", url: bad }), null, bad);
  }
  assert.deepEqual(sourceLink({ kind: "web", url: "https://example.com" }), { href: "https://example.com/", host: "example.com" });
  assert.deepEqual(sourceLink({ kind: "web", url: "https://example.com/a?q=a%20b&utm_x=1" }), {
    href: "https://example.com/a?q=a+b",
    host: "example.com",
  });
});

test("polish: anel do switch aria-disabled sem opacidade", () => {
  const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
  assert.match(read("../../shared/styles/tokens.css"), /input\[aria-disabled="true"\]:focus-visible \+ \.check-box \{\s*opacity: 1;/);
});

test("polish 2: apagar a última linha devolve null (foco no pai), senão a vizinha de baixo ou de cima", () => {
  assert.equal(focusAfterDelete(["a"], "a"), null);
  assert.equal(focusAfterDelete(["a", "b", "c"], "b"), "c");
  assert.equal(focusAfterDelete(["a", "b", "c"], "c"), "b");
  assert.equal(focusAfterDelete(["a", "b"], "x"), null);
});

// Textos dos catálogos, carregados no topo do arquivo.
// Fonte do texto pt: frontend.md F6, F8, F9 (caractere por caractere).
const PT = {
  "advisor.kind_suggestion": "Sugestão para esta conversa",
  "advisor.barSummary": "Comentários: {count}. Mais recente: {kind}, {time}.",
  "advisor.barNone": "Nenhum comentário ainda.",
  "advisor.seeAll": "Ver todos",
  "advisor.collapse": "Recolher",
  "advisor.goToAt": "Ir para o trecho, {time}",
  "advisor.fromMeeting": "Da reunião {title}",
  "advisor.fromRecord": "Registro usado: {title}",
  "advisor.timelineAria": "Comentários por horário",
  "advisor.readerTextAria": "Texto do comentário",
  "advisor.position": "{index} de {count}",
  "advisor.more": "Mais",
  "advisor.deleted": "Comentário apagado.",
  "advisor.relevantAsk": "Comentário relevante?",
  "advisor.relevantYes": "Sim",
  "advisor.relevantNo": "Não",
  "advisor.relevantUndo": "Desfazer",
  "advisor.relevantNoLine": "Marcado como não relevante. O Conselheiro vai evitar comentários parecidos.",
  "advisor.markYes": "Relevante",
  "advisor.markNo": "Não relevante",
  "advisor.relevantFail": "Não foi possível salvar a resposta. Tente de novo.",
  "advisor.need_openai": "O Conselheiro funciona com o motor OpenAI. Troque o motor em Preferências, Transcrição.",
  "advisor.need_key": "Falta a chave da OpenAI. Informe a chave em Preferências, Transcrição.",
  "advisor.need_notice": "Falta aceitar o aviso da OpenAI em Preferências, Transcrição.",
  "advisor.openEngine": "Abrir Preferências",
  "advisor.why.busy": "O Conselheiro estava ocupado. Ele tenta de novo.",
  "advisor.why.lang": "Não comentou: ainda não funciona neste idioma.",
  "advisor.why.capMeeting": "Limite de consultas desta reunião atingido.",
  "advisor.why.capSuggest": "Sugestões desta reunião chegaram ao limite.",
  "advisor.why.capDay": "Limite de consultas de hoje atingido.",
  "advisor.why.capWebMeeting": "Limite de pesquisas desta reunião atingido.",
  "advisor.why.capWebDay": "Limite de pesquisas de hoje atingido.",
  "advisor.why.fails": "Depois de falhas seguidas, o Conselheiro parou de consultar a OpenAI nesta reunião.",
  "advisor.why.gateSize": "Pergunta não enviada: curta ou longa demais.",
  "advisor.why.gateName": "Pergunta não enviada: cita uma pessoa do seu cadastro.",
  "advisor.why.gateInside": "Pergunta não enviada: fala de quem está na reunião.",
  "advisor.why.gateData": "Pergunta não enviada: tem link, número longo ou valor em dinheiro.",
  "advisor.why.timeout": "A OpenAI demorou para responder.",
  "advisor.why.error": "A consulta à OpenAI falhou.",
  "advisor.why.noSource": "A pesquisa não trouxe fonte confiável.",
  "advisor.why.refused": "A resposta não passou na conferência e não foi mostrada.",
  "advisor.why.stale": "A conversa já tinha seguido adiante. Nada foi mostrado.",
  "advisor.why.otherSubject": "Havia registros de outras reuniões, mas não eram do mesmo assunto.",
  "advisor.why.person": "Não comentou: a fala ou o registro tinha assunto pessoal ou sensível.",
  "advisor.why.noSuggestion": "Leu a conversa e não viu nada que valesse um comentário.",
  "advisor.why.repeat": "O comentário seria repetido. Nada foi mostrado.",
  "advisor.why.webOff": "Pesquisa na internet desligada.",
  "advisor.forget": "Esquecer o que o Conselheiro aprendeu",
  "advisor.forgetHint": "Apaga as respostas Sim e Não deste computador. Os comentários continuam nas reuniões.",
  "advisor.forgetTitle": "Esquecer o que o Conselheiro aprendeu?",
  "advisor.forgetBody":
    "As respostas Sim e Não de todos os comentários são apagadas deste computador. Os comentários continuam nas reuniões. Não dá para desfazer.",
  "advisor.forgetConfirm": "Esquecer",
  "advisor.forgetDone": "Pronto. As respostas Sim e Não foram apagadas deste computador.",
  "advisor.modeHint_auto":
    "Mostra o comentário novo na barra do Conselheiro, embaixo da tela da gravação, e na bolha. Se o DroidNote estiver atrás de outra janela, minimize para ver na bolha. Se você estiver compartilhando a tela, os outros podem ver o comentário. “Ponto de atenção” aparece só na janela principal; na bolha, “Confira este dado” aparece sem o texto.",
  "advisor.balloonLabel": "Tempo do comentário novo na tela",
  "consent.advisorCloud":
    "Um assistente de IA acompanha a conversa, consulta minhas reuniões anteriores e me dá sugestões. Para isso, durante a reunião, trechos do texto desta conversa, um resumo curto dela e até 6 trechos de reuniões anteriores, com a data e com os nomes cadastrados e os valores trocados por códigos, são enviados à OpenAI, fora do Brasil. Trechos desta conversa também podem ser consultados assim em reuniões futuras.",
  "consent.advisorCloudWeb":
    "Um assistente de IA acompanha a conversa, consulta minhas reuniões anteriores e me dá sugestões. Para isso, durante a reunião, trechos do texto desta conversa, um resumo curto dela e até 6 trechos de reuniões anteriores, com a data e com os nomes cadastrados e os valores trocados por códigos, são enviados à OpenAI, fora do Brasil. Trechos desta conversa também podem ser consultados assim em reuniões futuras. Só fatos públicos, como lei ou norma, podem ser pesquisados na internet.",
  "advisor.lead":
    "Comentários curtos durante a gravação, só quando há algo útil. Quando alguém pergunta algo a você, ele mostra uma resposta pronta; traz o dado que você esqueceu, de documentos e reuniões anteriores; e aponta um número, data ou valor que não bate com uma fonte escrita, sempre com a fonte. Funciona com o motor OpenAI: durante a reunião, em cada consulta, envia à OpenAI, fora do Brasil, os últimos minutos do texto da conversa (até 8), com quem falou trocado por códigos ([VOCÊ], [P1]...), um resumo curto desta reunião, que fica só na memória durante a gravação, até 4 trechos dos documentos desta gravação, até 6 trechos de reuniões anteriores, também das gravadas com modelos locais, com o tipo do trecho e a data da reunião, sem o título e sem quem falou, até 5 tarefas abertas da série, sem o responsável, os últimos 4 comentários que ele mostrou, e o seu tom e as suas instruções. Nomes do seu cadastro de pessoas são trocados por códigos ([P1], [P2]...), e valores e números longos por [valor1], [número1]...; o mapa de volta fica neste computador; um nome que não está no cadastro pode ir junto. Consulta a OpenAI até 120 vezes por reunião. Avise os participantes antes: o aviso fica em Preferências, Reuniões. Ele foi feito para não escrever sobre pessoas e não lê emoção nem tom de voz; pode mostrar um trecho das suas reuniões do jeito que está registrado.",
  "about.controlHint":
    "No modo Modelos locais, áudio e texto não deixam a máquina. Com a API OpenAI ligada, vão para a OpenAI, fora do Brasil: o áudio da transcrição, mesmo sem salvar o WAV; trechos de transcrições e atas desta e de outras reuniões, com os nomes de quem fala, o título e a data; as tarefas abertas, com o nome do responsável; as suas anotações e o que você escreve no Chat e, durante uma gravação, os últimos 10 minutos da conversa e os últimos comentários do Conselheiro; trechos dos documentos que você juntou; o título e os tópicos do mapa mental, quando você pede para reorganizar; e nomes do seu cadastro de pessoas, quando o app usa o texto para descobrir quem falou. Com o Conselheiro ligado, também vão, durante a reunião, em cada consulta: os últimos minutos do texto da conversa (até 8), com quem falou trocado por códigos ([VOCÊ], [P1]...); um resumo curto desta reunião, escrito pelo Conselheiro e guardado só na memória durante a gravação; até 4 trechos dos documentos desta gravação; até 6 trechos de reuniões anteriores, com o tipo do trecho e a data da reunião, sem o título, a pasta e quem falou; até 5 tarefas abertas da série, sem o responsável; os últimos 4 comentários que ele mostrou; o seu tom e as suas instruções do Conselheiro; e, com a pesquisa na internet ligada, uma pergunta curta sobre um fato público, escrita pelo Conselheiro. No Conselheiro, nomes do seu cadastro de pessoas são trocados por códigos ([P1], [P2]...), e valores e números longos por [valor1], [número1]...; o mapa de volta fica neste computador; um nome fora do cadastro pode ir junto. Outras reuniões e reuniões anteriores incluem também as gravadas com modelos locais.",
  "privacy.openaiBody":
    "Se você ligar a API OpenAI, saem deste computador e vão para a OpenAI, fora do Brasil: o áudio da transcrição, mesmo sem salvar o WAV; trechos de transcrições e atas desta e de outras reuniões, com os nomes de quem fala, o título e a data; as tarefas abertas, com o nome do responsável; as suas anotações e o que você escreve no Chat e, durante uma gravação, os últimos 10 minutos da conversa e os últimos comentários do Conselheiro; trechos dos documentos que você juntou; o título e os tópicos do mapa mental, quando você pede para reorganizar; e nomes do seu cadastro de pessoas, quando o app usa o texto para descobrir quem falou. Com o Conselheiro ligado, também vão, durante a reunião, em cada consulta: os últimos minutos do texto da conversa (até 8), com quem falou trocado por códigos ([VOCÊ], [P1]...); um resumo curto desta reunião, escrito pelo Conselheiro e guardado só na memória durante a gravação; até 4 trechos dos documentos desta gravação; até 6 trechos de reuniões anteriores, com o tipo do trecho e a data da reunião, sem o título, a pasta e quem falou; até 5 tarefas abertas da série, sem o responsável; os últimos 4 comentários que ele mostrou; o seu tom e as suas instruções do Conselheiro; e, com a pesquisa na internet ligada, uma pergunta curta sobre um fato público, escrita pelo Conselheiro. No Conselheiro, nomes do seu cadastro de pessoas são trocados por códigos ([P1], [P2]...), e valores e números longos por [valor1], [número1]...; o mapa de volta fica neste computador; um nome fora do cadastro pode ir junto. Outras reuniões e reuniões anteriores incluem também as gravadas com modelos locais. O DroidNote não é o provedor do modelo. Vale a política de privacidade e os termos da OpenAI. Apagar algo no DroidNote não apaga o que já foi enviado.",
  "privacy.localBody":
    "Áudio, transcrição e notas permanecem neste computador. O arquivo WAV é opcional e pode ser desligado em Preferências. Se depois você ligar a API OpenAI, textos dessas reuniões podem ir para a OpenAI quando o app os consulta: no Chat, na ata, na conferência de tarefas e, com o Conselheiro ligado, como linhas de reuniões anteriores.",
  "advisor.webHint":
    "Só pesquisa fatos públicos de fora das suas reuniões, como lei, norma ou versão de produto. Ele escreve a pergunta e só ela é enviada à OpenAI, que pesquisa na internet e mostra a fonte. A pergunta não é enviada se tiver nome do seu cadastro, código de pessoa, valor em dinheiro, número longo, link ou palavra de assunto sensível. O DroidNote não sabe se o assunto é interno: nome de empresa, cliente ou projeto pode ir junto. Avise os participantes antes: o aviso fica em Preferências, Reuniões. Custa cerca de US$ 0,02 por pesquisa na sua conta da OpenAI, já contando o texto das páginas lidas, até {session} pesquisas por reunião e {max} por dia.",
  "whatsNew.items.today":
    "Nova tela inicial, Hoje: suas próximas reuniões, as tarefas abertas, as últimas conversas e um botão Gravar agora.",
  "whatsNew.items.tasksAuto":
    "Tarefas que se marcam sozinhas: quando alguém diz na reunião que uma tarefa antiga já foi feita, o DroidNote marca como concluída e mostra a frase que foi dita. Dá para desfazer.",
  "whatsNew.items.previousMeeting":
    "Reunião anterior: a aba Memória mostra o resumo e as decisões da última conversa parecida.",
  "whatsNew.items.advisor":
    "Conselheiro: comentários curtos durante a gravação, como uma pergunta que ficou sem resposta ou um assunto já tratado em outra reunião. Vem desligado. Ligue em Preferências, Conselheiro. Funciona com o motor OpenAI.",
  "whatsNew.items.advisorBar":
    "O Conselheiro agora fica numa barra embaixo da tela da gravação, sem cobrir nada, e mostra o texto inteiro de cada comentário. Depois da reunião, a aba Conselheiro traz uma linha do tempo e um comentário por vez.",
  "whatsNew.items.advisorRelevant":
    "\"Comentário relevante?\" Depois da reunião, responda Sim ou Não em cada comentário. Com um Não, o Conselheiro evita comentários parecidos nas próximas reuniões.",
  "whatsNew.items.advisorSuggest":
    "O Conselheiro só lembra de outra reunião quando o assunto é o mesmo, e agora também sugere o que fazer a partir da conversa em andamento. Para isso, com ele ligado, os últimos minutos do texto da conversa, o título da reunião e algumas linhas de reuniões anteriores, inclusive das gravadas com modelos locais, vão para a OpenAI, fora do Brasil, durante a reunião. Para desligar: Preferências, Conselheiro.",
  "help.faq.advisor.a":
    "Ele acompanha o texto da conversa e faz comentários curtos, como uma resposta quando perguntam algo a você ou um dado que você esqueceu.\nEle também lembra o que já foi dito em outras reuniões e nos documentos, mostra de onde veio e aponta um dado que não bate com uma fonte escrita. Funciona só com o motor da OpenAI: durante a reunião, trechos desta conversa, até 6 trechos de reuniões anteriores com a data da reunião, inclusive das gravadas com modelos locais, com os nomes cadastrados e os valores trocados por códigos, e um resumo curto desta reunião vão para a OpenAI, fora do Brasil. A pesquisa na internet, se ligada, é só para fatos públicos de fora. A lista completa está na Política de uso e privacidade. Funciona em conversas em português, inglês e espanhol.\nVem desligado. Ligue em Preferências, na aba Conselheiro.\nEle fala só da conversa. Não serve para avaliar pessoas, como em entrevista de emprego ou avaliação de desempenho.",
  "help.faq.advisorWeb.a":
    "Quando alguém pergunta algo a você, o Conselheiro mostra uma resposta pronta, a partir da conversa, dos documentos e das reuniões anteriores, com a fonte. Para isso usa o modelo da OpenAI, com as suas instruções do Conselheiro; vão junto até 6 trechos de reuniões anteriores, com a data e com os nomes cadastrados e os valores trocados por códigos, e um resumo curto desta reunião.\nVocê também pode ligar “Pesquisar na internet”. Vem desligado. Ele só pesquisa fatos públicos de fora das suas reuniões, como lei, norma ou versão de produto. Ele escreve a pergunta e só ela é enviada. Nomes do seu cadastro de pessoas, códigos e valores barram o envio; nome de empresa, cliente ou projeto pode ir junto. Avise os participantes antes.\nCada pesquisa custa cerca de US$ 0,02 na sua conta da OpenAI, com limite por reunião e por dia.\nComo todo comentário automático, a resposta pode errar.",
  "advisor.why.kindOff": "Achou algo, mas esse tipo de comentário está desligado.",
  "advisor.why.webGate": "Pesquisa não enviada: a pergunta tinha um nome, um código ou um dado da reunião.",
  "whatsNew.items.advisorData": "O que vai para a OpenAI agora: com o Conselheiro ligado, além dos últimos minutos da conversa e dos trechos dos documentos, vão até 6 trechos de reuniões anteriores (decisões, atas, tarefas e falas, também das gravadas com modelos locais), com a data da reunião, sem o título e sem quem falou, e um resumo curto desta reunião, que fica só na memória durante a gravação. Nomes do seu cadastro e valores viram códigos; um nome fora do cadastro pode ir junto. Ele consulta a OpenAI mais vezes, até 120 por reunião. A pesquisa na internet, se ligada, é só para fatos públicos de fora, como lei, norma ou versão de produto. Tudo vai para a OpenAI, fora do Brasil. Para desligar: Preferências, Conselheiro.",
  "whatsNew.items.advisorPartner": "O Conselheiro agora trabalha como seu parceiro na reunião: quando alguém pergunta algo a você, mostra uma resposta pronta; quando você esquece um dado, traz o que está nos documentos e nas reuniões anteriores; quando alguém diz um número, data ou valor que não bate com uma fonte escrita, mostra o dado certo e a fonte. Fora disso, fica quieto: não comenta cumprimentos nem conversa à toa.",
  "whatsNew.items.advisorSupport": "Ponto de apoio: novo atalho em Perguntar, na bolha e na tela da gravação. Clique e o Conselheiro lê a conversa e mostra o que ajuda agora, com a fonte. Substitui “O que eu falo agora?”.",
  "advisor.fromDocument": "Do documento {name}",
  "advisor.sourceGone": "Fonte removida",
  "mini.askLabel_support": "Ponto de apoio",
  "mini.askHint_support": "O Conselheiro lê a conversa agora e mostra o que pode ajudar.",
  "advisor.capsuleCorrect": "Veja o dado e a fonte na janela principal.",
  "advisor.why.busyRetry": "O Conselheiro estava ocupado. Tente de novo em instantes.",
};
const NEW_KEYS = Object.keys(PT).filter(
  (k) => !["advisor.modeHint_auto", "advisor.balloonLabel", "advisor.webHint", "advisor.lead"].includes(k) && !/^(consent|about|privacy)\./.test(k),
);
const REMOVED = [
  "limitsLabel", "maxLabel", "heavy", "webLocal", "outsideLocal", "outsideWeak", "outsideNoKey", "openSourceNamed",
  "checkNow", "outsideWeb", "outsideCloud", "outsideLang",
];

test("F-45 / F-43 chaves novas nos 7 catálogos (25 why, 10 novidades, kind_suggestion)", () => {
  assert.equal(NEW_KEYS.filter((k) => k.startsWith("advisor.why.")).length, 25);
  assert.equal(NEW_KEYS.filter((k) => k.startsWith("whatsNew.items.")).length, 10);
  for (const lang of LANGS) {
    for (const key of NEW_KEYS) assert.equal(typeof at(CATALOGS[lang], key), "string", `${lang} ${key}`);
    assert.ok(at(CATALOGS[lang], "advisor.kind_suggestion").length > 0, lang);
  }
});

test("F-45 chaves removidas fora dos 7 catálogos", () => {
  for (const lang of LANGS) for (const key of REMOVED) assert.equal(CATALOGS[lang].advisor[key], undefined, `${lang} ${key}`);
  for (const lang of LANGS) for (const key of ["askLabel_suggest", "ask_suggest"]) assert.equal(CATALOGS[lang].mini[key], undefined, `${lang} ${key}`);
});

test("FE-6d lead em 3 parágrafos, as mesmas palavras, nos 7 catálogos", () => {
  for (const lang of LANGS) {
    const lead = CATALOGS[lang].advisor.lead;
    const parts = leadParagraphs(lead);
    assert.equal(parts.length, 3, lang);
    assert.equal(parts.join(" "), lead, lang);
  }
});

test("F-46 textos pt iguais às tabelas da spec", () => {
  for (const [key, text] of Object.entries(PT)) assert.equal(at(CATALOGS.pt, key), text, key);
});

test("F-47 C11: nenhum nome de recurso de concorrente", () => {
  const C11 = /\b(live assist|facilitador|coach|feed|hub|coming up|briefs|scratchpad)\b/i;
  for (const lang of LANGS) {
    const c = CATALOGS[lang];
    const blocks = [["advisor", c.advisor], ["consent", c.consent], ["tour.ch.preferencias", c.tour.ch.preferencias], ["help.faq.advisor", c.help.faq.advisor]];
    for (const [name, block] of blocks) {
      for (const [key, text] of typeof block === "string" ? [["", block]] : flat(block)) assert.doesNotMatch(text, C11, `${lang} ${name}.${key}`);
    }
  }
});

// sha256 (12 hex) do texto 2.6.0 de cada catálogo: consent.advisorCloud, consent.advisorCloudWeb, advisor.lead,
// advisor.webHint, about.controlHint, privacy.openaiBody, privacy.localBody.
const OLD_HASH = {
  pt: ["7186a10bf999", "98c7cd09714b", "60cffe5daa2b", "69e4256dcbf5", "b1e8c3f2043d", "e44075cd6721", "6c77be425294"],
  en: ["b6e0479366cf", "7cbae7ffcae8", "7dde5e3d2eb4", "6189add787a9", "ffce39d7d05a", "692a6a669757", "4fdf6ae9f301"],
  es: ["5442962e0280", "70c976523b8e", "096344acab06", "4399e3daa566", "66c2af824452", "2a9f0af6b22e", "505d0d96eb18"],
  de: ["12fb3082c431", "bd4a623dd9d0", "c7fc1c761d84", "c472e41cd9fd", "eb782176c8cf", "f0b594268ac5", "e30aa9e17d85"],
  fr: ["c193232a14b7", "ff825b35d879", "47aa3a7ed42f", "45affdba4607", "14a13469f1b8", "9e28322ae9ba", "26643c92a04d"],
  it: ["5ecf68fb496b", "e336c3c2eb56", "d462f86c9dc3", "bf02187862eb", "4028c92071ce", "fe9681cb7efd", "a46f48ece52f"],
  ru: ["d4918dbe68f6", "18aa7d2542d9", "19eb40397b93", "c8033ab0f28c", "e3d05faa44d9", "12d9fe0819c6", "bb083e57fadd"],
};
const LEGAL = ["consent.advisorCloud", "consent.advisorCloudWeb", "advisor.lead", "advisor.webHint", "about.controlHint", "privacy.openaiBody", "privacy.localBody"];
const sha = (text) => createHash("sha256").update(text).digest("hex").slice(0, 12);

test("F-59 textos legais mudaram desde a 2.6.0 e citam a OpenAI, nos 7 catálogos", () => {
  for (const lang of LANGS) {
    LEGAL.forEach((key, i) => {
      const text = at(CATALOGS[lang], key);
      assert.notEqual(sha(text), OLD_HASH[lang][i], `${lang} ${key} ainda é o texto 2.6.0`);
      assert.match(text, /OpenAI/, `${lang} ${key}`);
    });
    assert.match(at(CATALOGS[lang], "whatsNew.items.advisorSuggest"), /OpenAI/, lang);
  }
  const pt = CATALOGS.pt;
  assert.ok(pt.advisor.webHint.startsWith("Só pesquisa fatos públicos de fora das suas reuniões"));
  assert.ok(pt.advisor.webHint.includes("Ele escreve a pergunta e só ela é enviada"));
  for (const key of ["advisor.lead", "about.controlHint", "privacy.openaiBody"]) assert.ok(at(pt, key).includes("gravadas com modelos locais"), key);
});

// O aviso de gravação diz que a conversa pode ser consultada em reuniões futuras; as chaves do Conselheiro dizem
// os 3 dados novos: até 6 trechos de reuniões anteriores com a data, o resumo da reunião e a web só para fato público.
const FUTURE = {
  pt: "Trechos desta conversa também podem ser consultados assim em reuniões futuras.",
  en: "Excerpts of this conversation may also be used this way in future meetings.",
};
test("2.8 avisos: frase de reuniões futuras, 6 trechos, resumo e web só para fato público", () => {
  for (const [lang, line] of Object.entries(FUTURE)) {
    assert.ok(CATALOGS[lang].consent.advisorCloud.endsWith(line), lang);
    const web = CATALOGS[lang].consent.advisorCloudWeb;
    assert.ok(web.indexOf(line) > 0 && web.indexOf(line) < web.length - line.length, `${lang}: antes da frase da internet`);
  }
  for (const lang of LANGS) {
    for (const key of ["consent.advisorCloud", "consent.advisorCloudWeb", "help.faq.advisor.a", "help.faq.advisorWeb.a", "whatsNew.items.advisorData", "advisor.lead"]) {
      const text = at(CATALOGS[lang], key);
      assert.match(text, /OpenAI/, `${lang} ${key}`);
      assert.match(text, /\b6\b/, `${lang} ${key}: até 6 trechos`);
      // Só o preço por pesquisa (medido) fica; nenhum custo por hora de reunião.
      if (key !== "help.faq.advisorWeb.a") assert.doesNotMatch(text, /US\$/, `${lang} ${key}: sem valor de custo`);
    }
    for (const key of ["advisor.lead", "whatsNew.items.advisorData"]) assert.match(at(CATALOGS[lang], key), /\b120\b/, `${lang} ${key}`);
  }
  const pt = CATALOGS.pt;
  for (const key of ["consent.advisorCloud", "help.faq.advisor.a", "whatsNew.items.advisorData", "advisor.lead"]) assert.match(at(pt, key), /resumo curto/, key);
  for (const key of ["consent.advisorCloudWeb", "help.faq.advisor.a", "help.faq.advisorWeb.a", "whatsNew.items.advisorData", "advisor.webHint"]) {
    assert.match(at(pt, key), /fatos? públicos?/, key);
  }
  for (const key of ["advisor.lead", "about.controlHint", "privacy.openaiBody"]) {
    assert.doesNotMatch(at(pt, key), /título da reunião;|até 3 sugestões/, key);
    assert.match(at(pt, key), /sem o título/, key);
  }
});

// Uma lista só: A-63 + F-60 + B-42.
const FORBIDDEN = [
  "anônim", "anonim", "não treina", "nao treina", "retenção", "30 dias", "conformidade",
  "anonym", "not train", "retention", "30 days", "complian",
  "anónim", "no entrena", "retención", "30 días", "conformidad", "cumplimiento",
];
function forbiddenHits(catalog) {
  const hits = [];
  for (const block of ["advisor", "consent"]) {
    for (const [key, text] of flat(catalog[block], `${block}.`)) {
      const low = text.toLowerCase();
      for (const word of FORBIDDEN) if (low.includes(word)) hits.push(`${key}: ${word}`);
    }
  }
  for (const [key, text] of flat(catalog.whatsNew.items, "whatsNew.items.")) {
    const low = text.toLowerCase();
    for (const word of FORBIDDEN) if (low.includes(word)) hits.push(`${key}: ${word}`);
  }
  return hits;
}

test("F-60 / A-63 nenhuma palavra proibida nos 7 catálogos; a busca acha uma palavra plantada", () => {
  for (const lang of LANGS) assert.deepEqual(forbiddenHits(CATALOGS[lang]), [], lang);
  const planted = structuredClone(CATALOGS.pt);
  planted.advisor.lead += " Dados anonimizados.";
  assert.equal(forbiddenHits(planted).length, 1);
  const plantedEs = structuredClone(CATALOGS.es);
  plantedEs.whatsNew.items.advisor += " Sin retención.";
  assert.equal(forbiddenHits(plantedEs).length, 1);
});

test("F-61 pt: frase sobre pessoas e textos curtos de Esquecer", () => {
  const a = CATALOGS.pt.advisor;
  assert.ok(a.lead.includes("foi feito para não escrever sobre pessoas"));
  assert.ok(!a.lead.includes("Ele não escreve sobre pessoas"));
  for (const [key, text] of Object.entries(a).filter(([k]) => k.startsWith("forget"))) {
    assert.doesNotMatch(text, /OpenAI|esqueceu/, key);
  }
});

test("F-63 advisorSuggest: pt exato com OpenAI, fora do Brasil e onde desligar", () => {
  const text = CATALOGS.pt.whatsNew.items.advisorSuggest;
  for (const part of ["OpenAI", "fora do Brasil", "Preferências, Conselheiro"]) assert.ok(text.includes(part), part);
});

test("F-66 evento do WS: o que cada um pede à tela ao vivo", () => {
  const row = { id: "c1", session_id: "s1", at_ms: 1000, kind: "question", text: "Antes", origin: "rule", created_at: "2026-12-08T10:00:00Z" };
  const held = [commentFrom(row)];
  // (a) silent com id conhecido: troca a linha, não abre como novo
  const silent = advisorEventEffect({ type: "advisor", session_id: "s1", silent: true, comment: { ...row, text: "Depois" } });
  assert.equal(silent.ignore, false);
  assert.equal(silent.openNew, false);
  const merged = mergeComments(held, [silent.comment]);
  assert.deepEqual(merged.map((c) => [c.id, c.text]), [["c1", "Depois"]]);
  // (b) feedback_reset: nada
  assert.equal(advisorEventEffect({ type: "advisor", session_id: "s1", feedback_reset: true, comment: row }).ignore, true);
  // (c) comentário normal: abre como novo
  const fresh = advisorEventEffect({ type: "advisor", session_id: "s1", comment: { ...row, id: "c2" } });
  assert.equal(fresh.openNew, true);
  assert.equal(fresh.comment?.id, "c2");
  // (d) só status (do tick): atualiza o status, não toca a lista
  const status = advisorEventEffect({ type: "advisor", session_id: "s1", status: { available: "ok", web: "off", last: null, counts: {}, caps: {} } });
  assert.equal(status.ignore, false);
  assert.equal(status.status?.available, "ok");
  assert.equal(status.comment, null);
  assert.equal(status.removed, null);
  assert.equal(status.openNew, false);
  const statusNoSession = advisorEventEffect({ type: "advisor", session_id: null, status: {} });
  assert.equal(statusNoSession.comment, null);
  assert.notEqual(statusNoSession.status, null);
  // removed tira; outro tipo é ignorado
  assert.deepEqual(advisorEventEffect({ type: "advisor", session_id: "s1", removed: ["c1", 3] }).removed, ["c1"]);
  assert.equal(advisorEventEffect({ type: "hello" }).ignore, true);
});

test("live ask: style live, one chat per recording, still 4 quick asks", () => {
  assert.deepEqual([...QUICK_ASKS], ["sofar", "decided", "missed", "support"]);
  assert.equal(liveAskBody("o que eu falo agora?", null, "s1", "pt").style, "live");
  const items = new Map();
  const storage = { getItem: (k) => items.get(k) ?? null, setItem: (k, v) => items.set(k, v) };
  assert.equal(readLiveChat(storage, "s1"), null);
  saveLiveChat(storage, "s1", "chat-a");
  // Bolha fechada e aberta de novo (remount): a mesma conversa.
  assert.equal(liveAskBody("e agora?", readLiveChat(storage, "s1"), "s1", "pt").chat_id, "chat-a");
  assert.equal(readLiveChat(storage, "s2"), null);
  assert.equal(liveChatKey("s1"), "liveask:s1");
  assert.equal(readLiveChat(undefined, "s1"), null);
  const broken = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("full"); } };
  assert.equal(readLiveChat(broken, "s1"), null);
  saveLiveChat(broken, "s1", "x");
  // "Ponto de apoio" não é pergunta ao Chat: só o rótulo, sem "?" e sem texto de pergunta.
  assert.equal(CATALOGS.pt.mini.askLabel_support, "Ponto de apoio");
  for (const lang of LANGS) {
    const label = CATALOGS[lang].mini.askLabel_support;
    assert.ok(label.length > 0 && !label.includes("?"), lang);
    assert.equal(CATALOGS[lang].mini.ask_support, undefined, lang);
    for (const id of QUICK_ASKS.filter((x) => x !== "support")) assert.ok(CATALOGS[lang].mini[`ask_${id}`], `${lang} ${id}`);
  }
});

test("2.8 Ponto de apoio: clique (não toque), três lugares, dica do atalho e nomes do cadastro nos avisos", () => {
  const TOUCH = /\b(toque|tap|tócalo|touchez|toccalo|tippen)\b|нажмите/i;
  for (const lang of LANGS) {
    const c = CATALOGS[lang];
    assert.doesNotMatch(c.whatsNew.items.advisorSupport, TOUCH, lang);
    assert.ok(c.whatsNew.items.advisorSupport.startsWith(c.mini.askLabel_support), lang);
    assert.ok(c.whatsNew.items.advisorSupport.includes(c.mini.pane_ask), `${lang}: cita a aba Perguntar`);
    assert.ok(c.mini.askHint_support.length > 0, lang);
    assert.ok(c.advisor.why.busyRetry.length > 0, lang);
  }
  assert.equal(CATALOGS.en.mini.askLabel_support, "Quick help");
  assert.doesNotMatch(JSON.stringify(CATALOGS.en), /Support point/);
  assert.doesNotMatch(JSON.stringify(CATALOGS.fr), /Point d'appui/);
  for (const key of ["consent.advisorCloud", "consent.advisorCloudWeb", "help.faq.advisor.a"]) {
    assert.match(at(CATALOGS.pt, key), /com os nomes cadastrados e os valores trocados por códigos/, key);
  }
  for (const key of ["advisor.lead", "about.controlHint", "privacy.openaiBody"]) {
    assert.doesNotMatch(at(CATALOGS.pt, key), /não como nomes/, key);
    assert.doesNotMatch(at(CATALOGS.ru, key), /а не именами/, key);
    for (const lang of ["en", "es", "fr", "it"]) {
      assert.doesNotMatch(at(CATALOGS[lang], key), /not names|no como nombres|pas de noms|non come nomi/, `${lang} ${key}`);
    }
  }
});
