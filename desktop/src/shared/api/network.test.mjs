// Rodar: cd desktop && node --test src/shared/api/network.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { fetchOrOffline, readOrOffline } from "./network.ts";

const offline = () => "sem motor";
const realFetch = globalThis.fetch;

function stubFetch(results) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push(init.method ?? "GET");
    const next = results.shift();
    if (next instanceof Error) throw next;
    return next;
  };
  return calls;
}

test.afterEach(() => {
  globalThis.fetch = realFetch;
});

test("GET que cai uma vez tenta de novo e devolve a resposta", async () => {
  const ok = new Response("{}");
  const calls = stubFetch([new TypeError("Failed to fetch"), ok]);
  assert.equal(await fetchOrOffline("u", {}, offline, 1), ok);
  assert.deepEqual(calls, ["GET", "GET"]);
});

test("GET que cai duas vezes vira o aviso amigável, ainda TypeError", async () => {
  const calls = stubFetch([new TypeError("Failed to fetch"), new TypeError("Failed to fetch")]);
  await assert.rejects(fetchOrOffline("u", {}, offline, 1), (err) => err instanceof TypeError && err.message === "sem motor");
  assert.equal(calls.length, 2);
});

test("escrita nunca repete", async () => {
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
    const calls = stubFetch([new TypeError("Failed to fetch"), new Response("{}")]);
    await assert.rejects(fetchOrOffline("u", { method }, offline, 1), { message: "sem motor" });
    assert.deepEqual(calls, [method], method);
  }
});

test("abort passa intacto e não repete", async () => {
  const abort = new DOMException("aborted", "AbortError");
  const calls = stubFetch([abort, new Response("{}")]);
  await assert.rejects(fetchOrOffline("u", {}, offline, 1), (err) => err === abort);
  assert.equal(calls.length, 1);
});

test("corte na leitura do corpo vira o aviso; outros erros passam", async () => {
  await assert.rejects(readOrOffline(() => Promise.reject(new TypeError("network error")), offline), { message: "sem motor" });
  const bad = new SyntaxError("json");
  await assert.rejects(readOrOffline(() => Promise.reject(bad), offline), (err) => err === bad);
  assert.equal(await readOrOffline(() => Promise.resolve(7), offline), 7);
});
