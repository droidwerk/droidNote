// Rodar: cd desktop && node --test src/features/advisor/advisorRules.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  balloonFor,
  commentFrom,
  consentText,
  dropComments,
  mergeComments,
  modeFrom,
  noticeKey,
  refusedAsk,
  settingsTabFrom,
  shownMode,
  unseenCount,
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
  assert.deepEqual(commentFrom(ok), ok);
  assert.equal(commentFrom({ ...ok, seek_ms: undefined }).seek_ms, null);
  for (const bad of [null, "x", { ...ok, id: 1 }, { ...ok, text: null }, { ...ok, at_ms: "1" }, { ...ok, created_at: 5 }, { ...ok, kind: undefined }]) {
    assert.equal(commentFrom(bad), null, JSON.stringify(bad));
  }
});
