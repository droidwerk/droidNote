// Rodar: cd desktop && node --test src/app/shellRules.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { collapseFlag, navItems, recordControl, sidebarCollapsed, viewAfterBoot } from "./shellRules.ts";

test("C12 viewAfterBoot: só uma captura em curso troca a tela", () => {
  assert.equal(viewAfterBoot("today", false), "today");
  assert.equal(viewAfterBoot("tasks", false), "tasks");
  assert.equal(viewAfterBoot("today", true), "live");
  assert.equal(viewAfterBoot("tasks", true), "live");
});

test("C12 navItems: Gravando só existe durante a gravação", () => {
  assert.deepEqual(navItems(false), ["today", "library", "tasks", "chat"]);
  assert.deepEqual(navItems(true), ["recording", "today", "library", "tasks", "chat"]);
});

test("C12 recordControl", () => {
  assert.equal(recordControl({ recording: false, busy: false, pending: null }), "ready");
  assert.equal(recordControl({ recording: false, busy: true, pending: null }), "disabled");
  assert.equal(recordControl({ recording: false, busy: false, pending: "start" }), "disabled");
  for (const busy of [false, true]) {
    for (const pending of [null, "stop"]) {
      assert.equal(recordControl({ recording: true, busy, pending }), "go");
    }
  }
});

test("C22 sidebarCollapsed e collapseFlag", () => {
  assert.equal(sidebarCollapsed({ view: "library", stored: false, libraryOpen: false, narrow: false }), true);
  assert.equal(sidebarCollapsed({ view: "library", stored: false, libraryOpen: true, narrow: false }), false);
  assert.equal(sidebarCollapsed({ view: "tasks", stored: false, libraryOpen: false, narrow: false }), false);
  assert.equal(sidebarCollapsed({ view: "tasks", stored: true, libraryOpen: true, narrow: false }), true);
  for (const view of ["library", "tasks", "today"]) {
    for (const stored of [false, true]) {
      for (const libraryOpen of [false, true]) {
        assert.equal(sidebarCollapsed({ view, stored, libraryOpen, narrow: true }), true);
      }
    }
  }
  assert.equal(collapseFlag("library"), "libraryOpen");
  assert.equal(collapseFlag("today"), "stored");
});
