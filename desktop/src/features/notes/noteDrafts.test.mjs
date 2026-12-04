// Rodar: cd desktop && node --test src/features/notes/noteDrafts.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { clearDraft, getDraft, setDraft } from "./noteDrafts.ts";

test("C44: rascunho de anotação por conversa", () => {
  setDraft("s1", "abc");
  assert.equal(getDraft("s1"), "abc");
  assert.equal(getDraft("s2"), "");

  clearDraft("s1");
  assert.equal(getDraft("s1"), "");

  setDraft("s1", "abc");
  setDraft("s1", "");
  assert.equal(getDraft("s1"), "");
});
