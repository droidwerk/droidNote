// Rodar: cd desktop && node --test src/features/brief/briefRules.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { canOpenUpcomingRow, showBriefDot } from "./briefRules.ts";

test("C27: a linha de Próximas reuniões só abre com pendência", () => {
  assert.equal(canOpenUpcomingRow(0), false);
  assert.equal(canOpenUpcomingRow(1), true);
  assert.equal(canOpenUpcomingRow(4), true);
});

test("C30: ponto na aba Memória só gravando, com reunião anterior e ainda não vista", () => {
  assert.equal(showBriefDot({ recording: true, relatedCount: 1, seen: false }), true);
  assert.equal(showBriefDot({ recording: false, relatedCount: 1, seen: false }), false);
  assert.equal(showBriefDot({ recording: true, relatedCount: 0, seen: false }), false);
  assert.equal(showBriefDot({ recording: true, relatedCount: 1, seen: true }), false);
});
