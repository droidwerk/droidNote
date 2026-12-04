// Rodar: cd desktop && node --test src/features/tasks/autoDone.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { autoDoneBlock, autoDoneToastCount, matchesQuery, suggestedBlock, suggestedToastCount } from "./autoDone.ts";

const NOW = Date.parse("2026-12-04T12:00:00Z");
const DAY = 86_400_000;
const ago = (days) => new Date(NOW - days * DAY).toISOString();
const task = (id, extra = {}) => ({
  id,
  text: `Tarefa ${id}`,
  owner: "Bruno",
  done: true,
  done_at: ago(1),
  done_auto: true,
  session_title: "Reunião de vendas",
  ...extra,
});

test("autoDoneToastCount conta só o evento de tarefas com auto_done", () => {
  assert.equal(autoDoneToastCount({ type: "tasks", session_id: "s", auto_done: ["a", "b"] }), 2);
  assert.equal(autoDoneToastCount({ type: "tasks" }), 0);
  assert.equal(autoDoneToastCount({ type: "tasks", session_id: "s" }), 0);
  assert.equal(autoDoneToastCount({ type: "tasks", auto_done: [] }), 0);
  assert.equal(autoDoneToastCount({ type: "tasks", auto_done: "a" }), 0);
  assert.equal(autoDoneToastCount({ type: "summary", auto_done: ["a"] }), 0);
  // Só entradas de texto contam.
  assert.equal(autoDoneToastCount({ type: "tasks", auto_done: ["a", 1, null] }), 1);
});

test("autoDoneBlock: tarefa marcada pela reunião, de qualquer dono", () => {
  const tasks = [task("a", { owner: "Bruno" }), task("b", { owner: "Ana Souza" }), task("c", { owner: null })];
  assert.deepEqual(autoDoneBlock(tasks, NOW, "").map((item) => item.id), ["a", "b", "c"]);
});

test("autoDoneBlock deixa de fora o que não é marca recente da reunião", () => {
  const tasks = [
    task("usuario", { done_auto: false }),
    task("sem-campo", { done_auto: undefined }),
    task("aberta", { done: false, done_at: null }),
    task("velha", { done_at: ago(8) }),
    task("sem-data", { done_at: null }),
    task("limite", { done_at: ago(6.9) }),
  ];
  assert.deepEqual(autoDoneBlock(tasks, NOW, "").map((item) => item.id), ["limite"]);
});

test("autoDoneBlock aplica o texto da busca, como a página", () => {
  const tasks = [task("a", { text: "Enviar a proposta" }), task("b", { text: "Revisar o contrato", owner: "Carla" })];
  assert.deepEqual(autoDoneBlock(tasks, NOW, "  PROPOSTA ").map((item) => item.id), ["a"]);
  assert.deepEqual(autoDoneBlock(tasks, NOW, "carla").map((item) => item.id), ["b"]);
  assert.deepEqual(autoDoneBlock(tasks, NOW, "vendas").map((item) => item.id), ["a", "b"]);
  assert.deepEqual(autoDoneBlock(tasks, NOW, "nada disso"), []);
});

test("matchesQuery: busca vazia casa com tudo", () => {
  assert.equal(matchesQuery(task("a"), ""), true);
  assert.equal(matchesQuery(task("a", { owner: null, session_title: null }), "tarefa a"), true);
});

// S1c, C59.
test("suggestedBlock: tarefa aberta com sugestão, de qualquer dono, seguindo a busca", () => {
  const open = (id, extra = {}) => task(id, { done: false, done_at: null, done_auto: false, done_suggested: true, ...extra });
  const tasks = [
    open("outra-pessoa", { owner: "Carla" }),
    open("sem-dono", { owner: null }),
    open("feita", { done: true }),
    open("sem-sugestao", { done_suggested: false }),
    open("sem-campo", { done_suggested: undefined }),
  ];
  assert.deepEqual(suggestedBlock(tasks, "").map((item) => item.id), ["outra-pessoa", "sem-dono"]);
  assert.deepEqual(suggestedBlock(tasks, " carla ").map((item) => item.id), ["outra-pessoa"]);
  assert.deepEqual(suggestedBlock(tasks, "nada disso"), []);
});

test("suggestedToastCount conta só quando a reunião não marcou nada sozinha", () => {
  assert.equal(suggestedToastCount({ type: "tasks", session_id: "s", auto_done: [], suggested: ["a", "b"] }), 2);
  assert.equal(suggestedToastCount({ type: "tasks" }), 0);
  assert.equal(suggestedToastCount({ type: "tasks", suggested: [] }), 0);
  assert.equal(suggestedToastCount({ type: "tasks", suggested: "a" }), 0);
  assert.equal(suggestedToastCount({ type: "summary", suggested: ["a"] }), 0);
  const both = { type: "tasks", auto_done: ["x"], suggested: ["a"] };
  assert.equal(suggestedToastCount(both), 0);
  assert.equal(autoDoneToastCount(both), 1);
  // Só entradas de texto contam.
  assert.equal(suggestedToastCount({ type: "tasks", suggested: ["a", 1, null] }), 1);
});
