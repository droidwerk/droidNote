// Rodar: cd desktop && node --test src/features/today/todayRules.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { lastConversations, recordStart, soonEvent, todayPanels, todayTasks } from "./todayRules.ts";

const at = (hhmm, ms = 0) => new Date(`2026-12-04T${hhmm}:00.000`).getTime() + ms;
const iso = (hhmm, ms = 0) => new Date(at(hhmm, ms)).toISOString();
const NOW = at("10:00");
const event = (start, end, title = "Semanal") => ({ title, start, end });

test("C1 soonEvent: janela de 15 minutos", () => {
  assert.equal(soonEvent([event(iso("10:10"), iso("11:00"))], NOW)?.start, iso("10:10"));
  assert.ok(soonEvent([event(iso("10:15"), iso("11:00"))], NOW), "exatamente 10:15:00.000");
  assert.equal(soonEvent([event(iso("10:15", 1), iso("11:00"))], NOW), null, "10:15:00.001");
  assert.ok(soonEvent([event(iso("09:50"), iso("10:30"))], NOW), "em andamento");
  assert.equal(soonEvent([event(iso("10:20"), iso("11:00"))], NOW), null);
  assert.equal(soonEvent([event(iso("09:00"), iso("09:55"))], NOW), null, "já acabou");
  assert.equal(soonEvent([event(iso("10:10"), iso("11:00"), "  ")], NOW), null, "título vazio");
  assert.equal(soonEvent([], NOW), null);
});

test("C1 soonEvent: o primeiro válido, e fim inválido", () => {
  const first = event(iso("10:05"), iso("10:30"), "A");
  const second = event(iso("10:10"), iso("10:40"), "B");
  assert.equal(soonEvent([event(iso("10:40"), iso("11:00"), "tarde"), first, second], NOW), first);
  assert.ok(soonEvent([event(iso("09:30"), "")], NOW), "começou há 30 min, sem fim");
  assert.equal(soonEvent([event(iso("08:30"), "nada")], NOW), null, "começou há 90 min, sem fim");
  assert.equal(soonEvent([event("nada", iso("10:30"))], NOW), null, "início inválido");
});

test("C2 recordStart: só reunião adota o evento", () => {
  const soon = { title: "Semanal", end: "E" };
  assert.deepEqual(recordStart("meeting", soon), { mode: "meeting", title: "Semanal", planned_end: "E" });
  assert.equal(recordStart("meeting", { title: "Semanal", end: "" }).planned_end, undefined);
  assert.equal(recordStart("meeting", { title: "Semanal", end: "" }).title, "Semanal");
  assert.deepEqual(recordStart("lecture", soon), { mode: "lecture" });
  assert.deepEqual(recordStart("meeting", null), { mode: "meeting" });
});

const task = (id, owner, extra = {}) => ({ id, text: id, owner, done: false, created_at: "2026-12-01T10:00:00Z", ...extra });
const FOUR = [task("1", "Ana Souza"), task("2", "Ana"), task("3", "Você"), task("4", "Bruno Lima")];

test("C3 todayTasks: regra de pessoa", () => {
  const mine = todayTasks(FOUR, "Ana Souza", "Você");
  assert.equal(mine.mine, true);
  assert.equal(mine.total, 3);
  assert.deepEqual(mine.items.map((item) => item.id), ["1", "2", "3"]);

  const noMic = todayTasks(FOUR, null, "Você");
  assert.equal(noMic.mine, false);
  assert.equal(noMic.total, 4);

  const none = todayTasks([task("4", "Bruno Lima"), task("5", null)], "Ana Souza", "Você");
  assert.equal(none.mine, false);
  assert.equal(none.total, 2);
});

test("C3 todayTasks: feita nunca entra, limite e ordem", () => {
  const withDone = todayTasks([...FOUR, task("9", "Ana Souza", { done: true })], "Ana Souza", "Você");
  assert.equal(withDone.total, 3);
  assert.ok(!withDone.items.some((item) => item.id === "9"));
  assert.equal(todayTasks([task("9", "Bruno", { done: true })], null, "Você").total, 0);

  const seven = Array.from({ length: 7 }, (_, i) => task(`t${i}`, null, { created_at: `2026-12-0${i + 1}T10:00:00Z` }));
  const result = todayTasks(seven, null, "Você");
  assert.equal(result.total, 7);
  assert.deepEqual(result.items.map((item) => item.id), ["t6", "t5", "t4", "t3", "t2"]);
  assert.equal(todayTasks(seven, null, "Você", 2).items.length, 2);

  const ties = ["g", "a", "c", "f", "b", "e", "d"].map((id) => task(id, null));
  assert.deepEqual(todayTasks(ties, null, "Você").items.map((item) => item.id), ["a", "b", "c", "d", "e"]);
});

test("C3b todayPanels: primeira abertura", () => {
  assert.deepEqual(todayPanels(0, 0), { tasks: false, recent: false });
  assert.deepEqual(todayPanels(0, null), { tasks: false, recent: false });
  assert.deepEqual(todayPanels(0, 2), { tasks: true, recent: false });
  assert.deepEqual(todayPanels(1, 0), { tasks: true, recent: true });
  assert.deepEqual(todayPanels(1, null), { tasks: true, recent: true });
});

test("C4 lastConversations", () => {
  const sessions = ["a", "b", "c", "d", "e"].map((id) => ({ id }));
  assert.deepEqual(lastConversations(sessions, null).map((s) => s.id), ["a", "b", "c"]);
  assert.deepEqual(lastConversations(sessions, "a").map((s) => s.id), ["b", "c", "d"]);
  assert.deepEqual(lastConversations(sessions, null, 1).map((s) => s.id), ["a"]);
});
