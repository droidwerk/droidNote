// Rodar: cd desktop && node --test src/features/tasks/personFilter.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { defaultPerson, foldName, isMine, showPersonSearch, splitOwners } from "./personFilter.ts";

const MIC = "Ana Souza";
const task = (owner, done = false) => ({ id: owner ?? "-", text: "t", owner, done });

test("foldName ignora caixa, acento e espaço nas pontas", () => {
  assert.equal(foldName("  Aná SOUZA "), "ana souza");
  assert.equal(foldName("Você"), "voce");
});

test("splitOwners separa várias pessoas", () => {
  assert.deepEqual(splitOwners("Bruno e Ana Souza"), ["Bruno", "Ana Souza"]);
  assert.deepEqual(splitOwners("Ana, Bruno; Caio & Dani / Eva"), ["Ana", "Bruno", "Caio", "Dani", "Eva"]);
  assert.deepEqual(splitOwners(null), []);
});

test("isMine: nome do microfone em qualquer caixa e acento", () => {
  for (const owner of ["Ana Souza", "ana souza", "ANA SOUZA", "Aná Souza"]) {
    assert.equal(isMine(owner, MIC, "Você", [owner]), true, owner);
  }
});

test("isMine: Você e o rótulo do idioma", () => {
  assert.equal(isMine("Você", MIC, "Você", []), true);
  assert.equal(isMine("você", MIC, "Você", []), true);
  assert.equal(isMine("You", MIC, "You", []), true);
  assert.equal(isMine("You", MIC, "Você", []), false);
});

test("isMine: primeiro nome sozinho e dono com várias pessoas", () => {
  assert.equal(isMine("Ana", MIC, "Você", ["Ana", "Bruno"]), true);
  assert.equal(isMine("Bruno e Ana Souza", MIC, "Você", ["Bruno", "Ana Souza"]), true);
});

test("isMine: primeiro nome ambíguo não é meu", () => {
  assert.equal(isMine("Ana", MIC, "Você", ["Ana", "Ana Lima", "Ana Souza"]), false);
  // O próprio nome do microfone na lista não torna o primeiro nome ambíguo.
  assert.equal(isMine("Ana", MIC, "Você", ["Ana", "ana souza"]), true);
});

test("isMine: outra pessoa e dono vazio", () => {
  assert.equal(isMine("Bruno", MIC, "Você", ["Bruno"]), false);
  assert.equal(isMine(null, MIC, "Você", []), false);
  assert.equal(isMine("Anabela", MIC, "Você", ["Anabela"]), false);
});

test("isMine: sem dono do microfone, só Você e o rótulo do idioma", () => {
  assert.equal(isMine("Você", null, "You", []), true);
  assert.equal(isMine("You", null, "You", []), true);
  assert.equal(isMine("Ana Souza", null, "You", ["Ana Souza"]), false);
  assert.equal(isMine("Ana", null, "You", ["Ana"]), false);
});

test("defaultPerson", () => {
  assert.equal(defaultPerson([task("Bruno"), task("Ana")], MIC, "Você"), "self");
  assert.equal(defaultPerson([task("Você")], null, "Você"), "all");
  assert.equal(defaultPerson([task("Ana Souza", true), task("Bruno")], MIC, "Você"), "all");
  assert.equal(defaultPerson([], MIC, "Você"), "all");
  // Com "Ana Lima" na lista, "Ana" sozinha não conta como minha.
  assert.equal(defaultPerson([task("Ana"), task("Ana Lima")], MIC, "Você"), "all");
});

test("showPersonSearch: mais de 8 pessoas", () => {
  assert.equal(showPersonSearch(8), false);
  assert.equal(showPersonSearch(9), true);
});
