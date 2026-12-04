// Rodar: cd desktop && node --test src/features/advisor/advisorRules.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { consentText, modeFrom, noticeKey, refusedAsk, settingsTabFrom, shownMode } from "./advisorRules.ts";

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
