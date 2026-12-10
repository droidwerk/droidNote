// Rodar: cd desktop && node --test src/pages/settingsDraft.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { mergeDraft } from "./settingsDraft.ts";

const saved = { whisper_model: "small", ollama_model: "gemma4:e4b", mic_only_default: false, language: "pt" };

test("2.6.2-A: escolha não salva sobrevive a Atualizar lista", () => {
  const current = { ...saved, whisper_model: "large-v3-turbo", mic_only_default: true };
  const out = mergeDraft(saved, saved, current);
  assert.equal(out.whisper_model, "large-v3-turbo");
  assert.equal(out.mic_only_default, true);
});

test("2.6.2-A: sem rascunho vale o servidor", () => {
  const server = { ...saved, whisper_model: "medium" };
  assert.deepEqual(mergeDraft(server, saved, { ...saved }), server);
});

test("2.6.2-A: sem baseline (primeira carga) vale o servidor", () => {
  const server = { ...saved, whisper_model: "medium" };
  assert.deepEqual(mergeDraft(server, null, null), server);
  assert.deepEqual(mergeDraft(server, null, { ...saved, ollama_model: "x" }), server);
});

test("2.6.2-A: servidor muda campo sem rascunho e o rascunho de outro campo fica", () => {
  const server = { ...saved, language: "en" };
  const current = { ...saved, ollama_model: "qwen2.5:3b" };
  const out = mergeDraft(server, saved, current);
  assert.equal(out.language, "en");
  assert.equal(out.ollama_model, "qwen2.5:3b");
});
