// Rodar: cd desktop && node --test src/features/advisor/advisorRules.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  ADVISOR_KINDS,
  DEFAULT_KINDS,
  balloonActions,
  balloonFor,
  capsuleText,
  commentFrom,
  consentText,
  dropComments,
  focusAfterDelete,
  mergeComments,
  modeFrom,
  noticeKey,
  outsideNote,
  refusedAsk,
  settingsTabFrom,
  shownMode,
  sourceLabel,
  sourceLink,
  unseenCount,
  webSwitch,
} from "./advisorRules.ts";

const t = (key) => key;

test("C6 noticeKey: desligado não acrescenta nada; nuvem com OpenAI", () => {
  assert.equal(noticeKey("off", "neste_pc"), null);
  assert.equal(noticeKey("off", "openai"), null);
  assert.equal(noticeKey("ask", "neste_pc"), "consent.advisor");
  assert.equal(noticeKey("ask", "openai"), "consent.advisorCloud");
  assert.equal(noticeKey("auto", "openai"), "consent.advisorCloud");
  assert.equal(noticeKey("quiet", "openai"), "consent.advisorCloud");
  assert.equal(noticeKey("auto", undefined), "consent.advisor", "sem motor conhecido: local");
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
  assert.deepEqual(commentFrom(ok), { ...ok, source: null });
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

test("C61 (e) sourceLabel: título com a data fica sozinho", () => {
  assert.equal(sourceLabel("Reunião 27/11/2026 14:00", "27/11/2026"), "Reunião 27/11/2026 14:00");
  assert.equal(sourceLabel("Kickoff", "27/11/2026"), "Kickoff · 27/11/2026");
});

test("C61 (e) capsuleText: outra reunião vira o aviso fixo, também curta", () => {
  assert.equal(capsuleText(recall, t), "advisor.capsuleOther");
  assert.equal(capsuleText({ ...recall, text: "Oi" }, t), "advisor.capsuleOther");
  assert.equal(capsuleText({ ...recall, kind: "fact" }, t), "advisor.capsuleOther");
  assert.equal(capsuleText(plain, t), plain.text);
  assert.equal(capsuleText(web, t), "Resposta", "fonte da web mostra o texto");
  assert.equal(capsuleText({ ...plain, source: undefined }, t), plain.text);
});

test("C61 (e) balloonActions: uma ação de fonte, nunca Ir para o trecho com fonte", () => {
  assert.deepEqual(balloonActions(plain, "main"), ["goTo", "dismiss"]);
  assert.deepEqual(balloonActions({ ...plain, seek_ms: null }, "main"), ["dismiss"]);
  assert.deepEqual(balloonActions(plain, "capsule"), ["dismiss"]);
  assert.deepEqual(balloonActions(recall, "main"), ["openSource", "dismiss"]);
  assert.deepEqual(balloonActions(recall, "capsule"), ["dismiss"]);
  assert.deepEqual(balloonActions(web, "main"), ["sourceWeb", "dismiss"]);
  assert.deepEqual(balloonActions(web, "capsule"), ["sourceWeb", "dismiss"]);
});

test("S4 commentFrom guarda a fonte e descarta forma estranha", () => {
  assert.deepEqual(commentFrom(recall).source, recall.source);
  const base = { ...recall };
  delete base.source;
  assert.equal(commentFrom(base).source, null);
  assert.equal(commentFrom({ ...recall, source: "x" }).source, null);
  assert.equal(commentFrom({ ...recall, source: { kind: 3 } }).source, null);
});

test("C34 sete tipos na S5: resposta de fora ligada por padrão", () => {
  assert.deepEqual(ADVISOR_KINDS, ["task", "time", "question", "talk_time", "recall", "fact", "outside"]);
  assert.deepEqual(DEFAULT_KINDS, ["task", "time", "question", "recall", "fact", "outside"]);
});

test("C61 (a) outsideNote: as seis linhas da tabela de outside_path", () => {
  const base = { provider: "openai", cloudOk: true, web: false, heavy: false, lang: "pt" };
  assert.equal(outsideNote({ ...base, lang: "de" }), "advisor.outsideLang");
  assert.equal(outsideNote({ ...base, cloudOk: false, web: true }), "advisor.outsideNoKey");
  assert.equal(outsideNote({ ...base, web: true, heavy: true }), "advisor.outsideWeb");
  assert.equal(outsideNote({ ...base, heavy: true }), "advisor.outsideCloud");
  assert.equal(outsideNote({ ...base, provider: "neste_pc", cloudOk: false, web: true }), "advisor.outsideLocal");
  assert.equal(outsideNote({ ...base, provider: "neste_pc", heavy: true }), "advisor.outsideWeak");
  assert.equal(outsideNote({ ...base, lang: "en" }), "advisor.outsideCloud");
  assert.equal(outsideNote({ ...base, lang: "es", provider: "neste_pc" }), "advisor.outsideLocal");
});

test("C61 (b) webSwitch: local, OpenAI sem chave ou aviso, pronto", () => {
  assert.equal(webSwitch("neste_pc", true), "local");
  assert.equal(webSwitch("openai", true), "ready");
  assert.equal(webSwitch("openai", false), "noKey");
  assert.equal(webSwitch(undefined, false), "local");
});

test("C61 (c) noticeKey com a pesquisa: só OpenAI, só auto e quiet", () => {
  assert.equal(noticeKey("auto", "openai", true), "consent.advisorCloudWeb");
  assert.equal(noticeKey("quiet", "openai", true), "consent.advisorCloudWeb");
  assert.equal(noticeKey("ask", "openai", true), "consent.advisorCloud");
  assert.equal(noticeKey("auto", "neste_pc", true), "consent.advisor");
  assert.equal(noticeKey("off", "openai", true), null);
  assert.equal(noticeKey("auto", "openai", false), "consent.advisorCloud");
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

test("polish: lista vazia devolve o foco ao pai; anel do switch aria-disabled sem opacidade", () => {
  const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
  assert.match(read("./AdvisorList.tsx"), /if \(!next\) \{\s*if \(onEmpty\) onEmpty\(\);/);
  assert.match(read("./AdvisorStrip.tsx"), /onEmpty=\{\(\) => askButton\.current\?\.focus\(\)\}/);
  assert.match(read("../../pages/SessionPage.tsx"), /onEmpty=\{\(\) => document\.getElementById\(tabId\("side", "doc"\)\)\?\.focus\(\)\}/);
  assert.match(read("../../shared/styles/tokens.css"), /input\[aria-disabled="true"\]:focus-visible \+ \.check-box \{\s*opacity: 1;/);
});

test("polish 2: apagar a última linha devolve null (foco no pai), senão a vizinha de baixo ou de cima", () => {
  assert.equal(focusAfterDelete(["a"], "a"), null);
  assert.equal(focusAfterDelete(["a", "b", "c"], "b"), "c");
  assert.equal(focusAfterDelete(["a", "b", "c"], "c"), "b");
  assert.equal(focusAfterDelete(["a", "b"], "x"), null);
});
