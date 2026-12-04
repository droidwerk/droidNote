// Rodar: cd desktop && node --test src/features/capture/liveReset.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { liveAfter, reloadsOpenSession, showLiveBanner } from "./liveReset.ts";

const SOURCES = ["boot", "hello", "capture", "stopReply"];
const stopped = { recording: false, session_id: "s1" };
const running = { recording: true, session_id: "s1" };

test("C32: sessão que não está gravando nunca preenche o Ao vivo", () => {
  for (const source of SOURCES) {
    for (const previousLiveId of [null, "s1"]) {
      assert.equal(liveAfter({ source, event: stopped, previousLiveId, view: "live" }).liveId, null, source);
    }
    assert.deepEqual(
      liveAfter({ source, event: running, previousLiveId: null, view: "live" }),
      { liveId: "s1", cleared: false, open: null },
      source,
    );
  }
});

test("C33: parar no Ao vivo abre a conversa; em outra tela só limpa", () => {
  for (const source of ["capture", "stopReply"]) {
    assert.deepEqual(liveAfter({ source, event: stopped, previousLiveId: "s1", view: "live" }), { liveId: null, cleared: true, open: "s1" });
    assert.deepEqual(liveAfter({ source, event: stopped, previousLiveId: "s1", view: "tasks" }), { liveId: null, cleared: true, open: null });
    // Segundo caminho do mesmo stop, ou janela que estava ociosa.
    assert.deepEqual(liveAfter({ source, event: stopped, previousLiveId: null, view: "live" }), { liveId: null, cleared: false, open: null });
    assert.equal(
      liveAfter({ source, event: { recording: false, session_id: null }, previousLiveId: "s1", view: "live" }).open,
      "s1",
    );
  }
});

test("C35: hello e boot limpam, nunca mudam de tela", () => {
  assert.deepEqual(liveAfter({ source: "hello", event: stopped, previousLiveId: "s1", view: "live" }), { liveId: null, cleared: true, open: null });
  assert.equal(
    liveAfter({ source: "hello", event: { recording: true, session_id: "s2" }, previousLiveId: null, view: "live" }).liveId,
    "s2",
  );
  assert.equal(liveAfter({ source: "boot", event: stopped, previousLiveId: null, view: "live" }).open, null);
  assert.equal(liveAfter({ source: "boot", event: stopped, previousLiveId: "s1", view: "live" }).open, null);
});

test("C36: stop que falhou restaura o estado gravando", () => {
  assert.deepEqual(liveAfter({ source: "capture", event: running, previousLiveId: "s1", view: "live" }), { liveId: "s1", cleared: false, open: null });
  // Evento gravando sem id mantém o que o Ao vivo já mostrava.
  assert.equal(liveAfter({ source: "capture", event: { recording: true, session_id: null }, previousLiveId: "s1", view: "live" }).liveId, "s1");
});

test("C43: faixa de transcrição ativa e recarga da conversa aberta", () => {
  assert.equal(showLiveBanner({ view: "tasks", recording: true }), true);
  assert.equal(showLiveBanner({ view: "live", recording: true }), false);
  assert.equal(showLiveBanner({ view: "tasks", recording: false }), false);
  assert.equal(showLiveBanner({ view: "live", recording: false }), false);

  assert.equal(reloadsOpenSession({ type: "speakers", status: "done" }), true);
  assert.equal(reloadsOpenSession({ type: "speakers", status: "start" }), false);
  assert.equal(reloadsOpenSession({ type: "summary", status: "done" }), false);
});
