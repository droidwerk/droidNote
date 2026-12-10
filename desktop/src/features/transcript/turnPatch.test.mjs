// Rodar: cd desktop && node --test src/features/transcript/turnPatch.test.mjs
// Protege o "Aplicar à voz inteira" do menu de nomes: o valor da caixa chega à API.
import assert from "node:assert/strict";
import { test } from "node:test";

import { turnPatches } from "./turnPatch.ts";

const voice = [
  { id: "a", speaker_cluster: "c1" },
  { id: "b", speaker_cluster: "c1" },
];
const plain = [{ id: "x" }, { id: "y" }];

test("caixa marcada numa voz: uma chamada com apply_forward true nomeia a voz inteira", () => {
  assert.deepEqual(turnPatches(voice, { speaker_id: "p1", apply_forward: true }), [
    ["a", { speaker_id: "p1", apply_forward: true }],
  ]);
  assert.deepEqual(turnPatches(voice, { name: "Ana", apply_forward: true }), [
    ["a", { name: "Ana", apply_forward: true }],
  ]);
});

test("caixa desmarcada: só os trechos do turno, cada um com apply_forward false", () => {
  assert.deepEqual(turnPatches(voice, { speaker_id: "p1", apply_forward: false }), [
    ["a", { speaker_id: "p1", apply_forward: false }],
    ["b", { speaker_id: "p1", apply_forward: false }],
  ]);
  assert.deepEqual(turnPatches(voice, { speaker_id: "p1" }), [
    ["a", { speaker_id: "p1", apply_forward: false }],
    ["b", { speaker_id: "p1", apply_forward: false }],
  ]);
});

test("sem voz e caixa marcada: turno travado e só o último trecho preenche daqui pra frente", () => {
  assert.deepEqual(turnPatches(plain, { speaker_id: "p1", apply_forward: true }), [
    ["x", { speaker_id: "p1", apply_forward: false }],
    ["y", { speaker_id: "p1", apply_forward: true }],
  ]);
});

test("Sem falante nunca espalha", () => {
  assert.deepEqual(turnPatches(voice, { speaker_id: null, apply_forward: false }), [
    ["a", { speaker_id: null, apply_forward: false }],
    ["b", { speaker_id: null, apply_forward: false }],
  ]);
});
