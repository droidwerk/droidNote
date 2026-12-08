// Rodar: cd desktop && node --test src/shared/lib/whatsNew.test.mjs
// Na release roda depois de "Subir a versão": sem a chave exata da versão nova, o instalador não sai.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { WHATS_NEW, newsBetween, whatsNewFor } from "./whatsNew.ts";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const versionOf = (path) => JSON.parse(read(path)).version;

test("a versão do app tem a sua própria chave em WHATS_NEW", () => {
  const app = versionOf("../../../package.json");
  const tauri = versionOf("../../../src-tauri/tauri.conf.json");
  assert.equal(app, tauri, "package.json e tauri.conf.json com versões diferentes");
  assert.ok(Object.hasOwn(WHATS_NEW, app), `WHATS_NEW sem a chave exata "${app}" (o "major.minor" não basta)`);
});

test("teria parado a 2.5.0 e a 2.6.0; a 2.6.1 mostra as 7 novidades com o aviso de envio primeiro", () => {
  const shipped260 = { "2.3": ["x"], "2.3.1": ["x"], "2.4": ["x"] };
  assert.equal(Object.hasOwn(shipped260, "2.5.0"), false);
  assert.equal(Object.hasOwn(shipped260, "2.6.0"), false);
  const seven = ["advisorSuggest", "today", "tasksAuto", "previousMeeting", "advisor", "advisorBar", "advisorRelevant"];
  assert.deepEqual(newsBetween("2.6.0", "2.6.1"), seven);
  assert.deepEqual(newsBetween("2.5.0", "2.6.1"), seven);
  assert.deepEqual(newsBetween("2.5.0", "2.6.0"), ["today", "tasksAuto", "previousMeeting", "advisor"]);
  assert.equal(WHATS_NEW["2.6"][0], "advisorSuggest");
});

test("lista vazia = sem novidade de propósito; quem pula versões vê o major.minor", () => {
  const table = { "2.6": ["a"], "2.6.2": [] };
  assert.deepEqual(newsBetween("2.6.1", "2.6.2", table), []);
  assert.deepEqual(newsBetween("2.5.0", "2.6.2", table), ["a"]);
  assert.deepEqual(whatsNewFor("2.6.2", table), ["a"]);
});

test("todo id de WHATS_NEW tem texto whatsNew.items nos 7 catálogos", () => {
  const ids = [...new Set(Object.values(WHATS_NEW).flat())];
  for (const lang of ["pt", "en", "es", "de", "fr", "it", "ru"]) {
    const src = read(`../i18n/catalogs/${lang}.ts`);
    const items = src.slice(src.indexOf("\n  whatsNew: {"), src.indexOf("\n  tour: {"));
    for (const id of ids) assert.match(items, new RegExp(`\\n      ${id}: `), `${lang} sem whatsNew.items.${id}`);
  }
});
