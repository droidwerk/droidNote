// Rodar: cd desktop && node --test src/features/session/recentSeries.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { FLAT_ROWS, MAX_SERIES, ONE_OFF, dayKind, openGroupKey, recentModel, seriesKey } from "./recentSeries.ts";

test("C19 seriesKey", () => {
  assert.equal(seriesKey("Semanal Projeto Atlas"), "projeto atlas");
  assert.equal(seriesKey("Daily / Stand-Up Squad CODEX"), "daily stand up squad codex");
  assert.equal(seriesKey("Revisão de Sprint 12"), "revisao sprint");
  assert.equal(seriesKey("Revisão de Sprint 13 - 04/12/2026 10:00"), "revisao sprint");
  assert.equal(seriesKey("1:1 Ana e Bruno"), "ana bruno");
  assert.equal(seriesKey("Zoom · 04/12, 10:00"), "");
  assert.equal(seriesKey(""), "");
  assert.equal(seriesKey("Atlas e Atlas"), "atlas", "token repetido entra uma vez");
});

test("C19 seriesKey: todo título padrão dos 7 idiomas fica sem chave", () => {
  // Copiado de backend/app/core/i18n.py: title_session, title_meeting, title_lecture, title_dictation.
  const words = [
    "Sessão", "Reunião", "Aula", "Ditado",
    "Session", "Meeting", "Lecture", "Dictation",
    "Sesión", "Reunión", "Clase", "Dictado",
    "Sessione", "Riunione", "Lezione", "Dettatura",
    "Sitzung", "Besprechung", "Unterricht", "Diktat",
    "Session", "Réunion", "Cours", "Dictée",
    "Сессия", "Встреча", "Лекция", "Диктовка",
  ];
  assert.equal(words.length, 28);
  for (const word of words) assert.equal(seriesKey(`${word} 29/10/2026 12:18`), "", word);
});

/** Lista mais nova primeiro: o índice 0 é o mais recente. */
const list = (titles) =>
  titles.map((title, i) => ({ id: `s${i}`, title, started_at: new Date(Date.UTC(2026, 11, 4, 12) - i * 3_600_000).toISOString() }));

test("C20 recentModel: sem série, lista plana", () => {
  assert.deepEqual(recentModel([]), { flat: [], groups: [] });

  const one = list(["Entrevista X"]);
  assert.deepEqual(recentModel(one), { flat: one, groups: [] });

  const defaults = list(["Reunião 29/10/2026 12:18", "Entrevista X", "Reunião 30/10/2026 09:02"]);
  assert.deepEqual(recentModel(defaults), { flat: defaults, groups: [] });

  const unique = list(["Alfa", "Bravo", "Charlie", "Delta", "Eco", "Foxtrote", "Golfe", "Hotel"]);
  const model = recentModel(unique);
  assert.equal(model.flat.length, FLAT_ROWS);
  assert.deepEqual(model.flat, unique.slice(0, 6));
  assert.deepEqual(model.groups, []);
});

test("C20 recentModel: série e avulsas", () => {
  const sessions = list(["Daily Codex 04/12/2026 10:00", "Entrevista X", "Daily Codex"]);
  const { flat, groups } = recentModel(sessions);
  assert.equal(flat, null);
  assert.equal(groups.length, 2);
  assert.deepEqual({ ...groups[0], sessions: groups[0].sessions.map((s) => s.id) }, {
    key: "daily codex", kind: "series", title: "Daily Codex", sessions: ["s0", "s2"],
  });
  assert.deepEqual({ ...groups[1], sessions: groups[1].sessions.map((s) => s.id) }, {
    key: ONE_OFF, kind: "oneOff", title: "", sessions: ["s1"],
  });
});

test("C20 recentModel: no máximo 5 séries, pela mais nova", () => {
  const names = ["Alfa", "Bravo", "Charlie", "Delta", "Eco", "Foxtrote", "Golfe"];
  const seven = recentModel(list([...names, ...names]));
  assert.equal(seven.groups.length, MAX_SERIES);
  assert.deepEqual(seven.groups.map((g) => g.title), names.slice(0, 5));
  assert.ok(seven.groups.every((g) => g.kind === "series"), "sem avulsa, sem grupo Avulsas");

  const withOne = recentModel(list([...names, "Entrevista X", ...names]));
  assert.equal(withOne.groups.length, 6);
  assert.equal(withOne.groups[5].kind, "oneOff");
  assert.equal(withOne.groups[5].sessions.length, 1);
});

test("C20 recentModel: a contagem vai além das 14 mais novas", () => {
  const titles = [...Array.from({ length: 20 }, (_, i) => `Único ${String.fromCharCode(97 + i)}x`), "Daily Codex", "Daily Codex", "Daily Codex"];
  const { groups } = recentModel(list(titles));
  assert.equal(groups[0].kind, "series");
  assert.equal(groups[0].sessions.length, 3);
  assert.equal(groups[1].sessions.length, 20);
});

test("C20 recentModel: 300 sessões", () => {
  const series = Array.from({ length: 12 }, (_, i) => `Série ${String.fromCharCode(97 + i)}${String.fromCharCode(97 + i)}`);
  const titles = [];
  // Misturadas: a série 0 aparece primeiro em cada volta, então é a de sessão mais nova.
  for (let round = 0; round < 20; round += 1) {
    for (const name of series) titles.push(name);
    for (let k = 0; k < 3; k += 1) titles.push(`Avulsa ${String.fromCharCode(97 + round)}${String.fromCharCode(97 + k)}q`);
  }
  assert.equal(titles.length, 300);
  const { flat, groups } = recentModel(list(titles));
  assert.equal(flat, null);
  assert.equal(groups.length, 6);
  assert.deepEqual(groups.map((g) => g.kind), ["series", "series", "series", "series", "series", "oneOff"]);
  assert.deepEqual(groups.slice(0, 5).map((g) => g.title), series.slice(0, 5));
  for (const group of groups.slice(0, 5)) assert.equal(group.sessions.length, 20);
  assert.equal(groups[5].sessions.length, 60);
});

test("C21 openGroupKey", () => {
  const { groups } = recentModel(list(["Entrevista X", "Daily Codex", "Atlas Semanal", "Daily Codex", "Atlas Semanal"]));
  assert.deepEqual(groups.map((g) => g.key), ["daily codex", "atlas", ONE_OFF]);
  assert.equal(openGroupKey(groups, "s4"), "atlas");
  assert.equal(openGroupKey(groups, "s0"), ONE_OFF);
  assert.equal(openGroupKey(groups, null), ONE_OFF, "a avulsa s0 é a sessão mais nova");
  assert.equal(openGroupKey(groups, "fora"), ONE_OFF);
  assert.equal(openGroupKey(groups.slice(0, 2), null), "daily codex");
  assert.equal(openGroupKey([], null), null);
});

test("C21 dayKind: hoje, ontem e mais antigo, em hora local", () => {
  const now = new Date(2026, 11, 4, 0, 10).getTime();
  assert.equal(dayKind(new Date(2026, 11, 4, 0, 5).toISOString(), now), "today");
  assert.equal(dayKind(new Date(2026, 11, 3, 23, 59).toISOString(), now), "yesterday");
  assert.equal(dayKind(new Date(2026, 11, 3, 0, 0).toISOString(), now), "yesterday");
  assert.equal(dayKind(new Date(2026, 11, 2, 23, 59).toISOString(), now), "older");
  const firstOfMonth = new Date(2026, 11, 1, 9, 0).getTime();
  assert.equal(dayKind(new Date(2026, 10, 30, 18, 0).toISOString(), firstOfMonth), "yesterday");
  assert.equal(dayKind(new Date(2026, 10, 29, 18, 0).toISOString(), firstOfMonth), "older");
});
