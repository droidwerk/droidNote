// Rodar: cd desktop && node --test src/features/setup/pcRules.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import { isWeakPc } from "./pcRules.ts";

test("isWeakPc: limites de RAM livre e placa NVIDIA", () => {
  assert.equal(isWeakPc({ free_ram_gb: 7.9, vram_gb: 4 }), true);
  assert.equal(isWeakPc({ free_ram_gb: 8, vram_gb: 4 }), false);
  assert.equal(isWeakPc({ free_ram_gb: 0, vram_gb: 4 }), false); // RAM não medida
  assert.equal(isWeakPc({ free_ram_gb: 20, vram_gb: 0 }), true);
  assert.equal(isWeakPc({ free_ram_gb: 20, vram_gb: undefined }), true);
});
