// Rodar: cd desktop && node --test src/features/transcript/menuPlacement.test.mjs
// Protege o menu de nomes da etiqueta de voz: rolar a lista ou a transcrição não fecha o menu,
// e o menu cabe na janela mesmo com a etiqueta perto da borda de baixo.
import assert from "node:assert/strict";
import { test } from "node:test";

import { menuPlacement, scrollDecision, shouldAutoScroll } from "./menuPlacement.ts";

test("rolar dentro do menu não fecha nem move o menu", () => {
  assert.equal(scrollDecision(true, true), "ignore");
});

test("rolar a transcrição (inclusive a rolagem automática ao vivo) só reposiciona", () => {
  assert.equal(scrollDecision(false, true), "reposition");
});

test("etiqueta saiu da área visível da transcrição ou foi desmontada: fecha", () => {
  assert.equal(scrollDecision(false, false), "close");
});

const view = { width: 1200, height: 800 };

test("etiqueta no meio da tela abre para baixo com altura cheia", () => {
  const place = menuPlacement({ top: 300, bottom: 324, left: 100 }, view);
  assert.equal(place.top, 332);
  assert.equal(place.bottom, undefined);
  assert.equal(place.maxHeight, 360);
  assert.equal(place.left, 100);
});

test("etiqueta perto da borda de baixo abre para cima e cabe na janela", () => {
  const place = menuPlacement({ top: 656, bottom: 680, left: 100 }, view);
  assert.equal(place.top, undefined);
  assert.equal(place.bottom, 800 - 656 + 8);
  assert.equal(place.maxHeight, 360);
});

test("janela baixa: a altura do menu encolhe para caber, a lista rola por dentro", () => {
  const place = menuPlacement({ top: 100, bottom: 124, left: 100 }, { width: 1200, height: 400 });
  assert.equal(place.top, 132);
  assert.ok(place.top + place.maxHeight <= 400 - 8, "menu passa da borda de baixo");
});

test("etiqueta na borda direita: o menu não sai da janela", () => {
  const place = menuPlacement({ top: 300, bottom: 324, left: 1180 }, view);
  assert.ok(place.left + 250 <= 1200 - 8, "menu passa da borda direita");
});

test("menu aberto pausa a rolagem automática ao vivo", () => {
  assert.equal(shouldAutoScroll(true, true, true), false);
  assert.equal(shouldAutoScroll(true, true, false), true);
});

test("sem gravação ou com a pessoa lendo acima, não rola sozinho", () => {
  assert.equal(shouldAutoScroll(true, false, false), false);
  assert.equal(shouldAutoScroll(false, true, false), false);
});
