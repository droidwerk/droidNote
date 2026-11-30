// Rodar: cd desktop && node --test src/shared/lib/platform.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { latestMacRelease, pickDownloadUrl } from "./appUpdate.ts";
import { digitKey, isMacUserAgent, macText } from "./platform.ts";
import { mac } from "../i18n/catalogs/mac.ts";
import { pt } from "../i18n/catalogs/pt.ts";

test("detects macOS only from the Mac WebView", () => {
  assert.equal(isMacUserAgent("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15"), true);
  assert.equal(isMacUserAgent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/120"), false);
});

test("swaps PC and Ctrl for the Mac words", () => {
  assert.equal(macText("neste PC, PCs simples, Ctrl K"), "neste Mac, Macs simples, ⌘ K");
  assert.equal(macText("на этом ПК · Strg V · PCM"), "на этом Mac · ⌘ V · PCM");
});

test("every Mac override points to a real message and never mentions Windows", () => {
  for (const [locale, entries] of Object.entries(mac)) {
    for (const [path, text] of Object.entries(entries)) {
      const original = path.split(".").reduce((node, part) => node?.[part], pt);
      assert.equal(typeof original, "string", path);
      assert.doesNotMatch(text, /Windows|APPDATA/, `${locale} ${path}`);
    }
  }
});

test("Option+digit uses the physical key on Mac only", () => {
  const optionOne = { key: "¡", code: "Digit1", altKey: true };
  assert.equal(digitKey(optionOne, true), 1);
  assert.equal(digitKey(optionOne, false), null);
  assert.equal(digitKey({ key: "3", code: "Digit3", altKey: false }, true), 3);
});

test("update download picks the installer of the platform", () => {
  const asset = (name) => ({ name, browser_download_url: `u/${name}` });
  const release = { tag_name: "v9", html_url: "page", assets: [asset("DroidNote-Setup.exe"), asset("DroidNote_9_universal.dmg")] };
  assert.equal(pickDownloadUrl(release, true), "u/DroidNote_9_universal.dmg");
  assert.equal(pickDownloadUrl(release, false), "u/DroidNote-Setup.exe");
  assert.equal(pickDownloadUrl({ ...release, assets: [asset("DroidNote_9_x64.dmg")] }, true), null);
});

test("Mac updates come only from published macos-v releases", () => {
  const release = (tag_name, extra = {}) => ({ tag_name, html_url: "page", assets: [], ...extra });
  const list = [
    release("v9.0.0"),
    release("macos-v2.5.9"),
    release("macos-v2.5.10"),
    release("macos-v3.0.0", { prerelease: true }),
    release("macos-v4.0.0", { draft: true }),
  ];
  assert.equal(latestMacRelease(list).tag_name, "2.5.10");
  assert.equal(latestMacRelease([release("v9.0.0")]), null);
  assert.equal(latestMacRelease({ message: "rate limit" }), null);
});
