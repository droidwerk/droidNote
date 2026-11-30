import { IS_MAC } from "./platform.ts";
import { isNewerVersion, normalizeVersion } from "./semver.ts";

const RELEASES_URL = "https://api.github.com/repos/droidwerk/droidNote/releases/latest";
// As releases do Mac têm tag macos-vX.Y.Z e nunca são a "latest", que é a do Windows.
// shortcut: só as 100 releases mais recentes; paginar se o Windows publicar 100 sem uma do Mac.
const MAC_RELEASES_URL = "https://api.github.com/repos/droidwerk/droidNote/releases?per_page=100";
const MAC_TAG = "macos-v";
const SKIPPED_KEY = "droidnote.skipped_update";
const SETUP_NAME = "droidnote-setup.exe";
/** Mesma linha do README e do docs/INSTALL_WITH_AI.md: atualiza por cima sem baixar o .exe à mão. */
export const UPDATE_COMMAND =
  "irm https://github.com/droidwerk/droidNote/releases/latest/download/install.ps1 | iex";

export interface AppUpdateNotice {
  version: string;
  current: string;
  downloadUrl: string;
}

interface GithubAsset {
  name: string;
  browser_download_url: string;
}

interface GithubRelease {
  tag_name: string;
  html_url: string;
  assets: GithubAsset[];
}

function readSkipped(): string | null {
  try {
    return window.localStorage.getItem(SKIPPED_KEY);
  } catch {
    return null;
  }
}

export function rememberSkippedUpdate(version: string): void {
  try {
    window.localStorage.setItem(SKIPPED_KEY, normalizeVersion(version));
  } catch {
    /* private mode */
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseRelease(value: unknown): GithubRelease | null {
  if (!isRecord(value)) return null;
  if (typeof value.tag_name !== "string" || typeof value.html_url !== "string") return null;
  if (!Array.isArray(value.assets)) return null;
  const assets: GithubAsset[] = [];
  for (const item of value.assets) {
    if (!isRecord(item)) continue;
    if (typeof item.name !== "string" || typeof item.browser_download_url !== "string") continue;
    assets.push({ name: item.name, browser_download_url: item.browser_download_url });
  }
  return { tag_name: value.tag_name, html_url: value.html_url, assets };
}

/** Maior release publicada do Mac, já com a versão sem o prefixo da tag. */
export function latestMacRelease(releases: unknown): GithubRelease | null {
  if (!Array.isArray(releases)) return null;
  let best: GithubRelease | null = null;
  for (const item of releases) {
    if (!isRecord(item) || item.draft === true || item.prerelease === true) continue;
    const release = parseRelease(item);
    if (!release?.tag_name.startsWith(MAC_TAG)) continue;
    const found = { ...release, tag_name: release.tag_name.slice(MAC_TAG.length) };
    if (!best || isNewerVersion(found.tag_name, best.tag_name)) best = found;
  }
  return best;
}

/** null = a release não serve para esta plataforma: não há o que avisar. */
export function pickDownloadUrl(release: GithubRelease, mac: boolean): string | null {
  if (mac) {
    // Só o universal serve Intel e Apple Silicon; sem ele a release é só do Windows.
    const dmg = release.assets.find((asset) => /universal.*\.dmg$/i.test(asset.name));
    return dmg?.browser_download_url ?? null;
  }
  const setup = release.assets.find((asset) => asset.name.toLowerCase() === SETUP_NAME);
  if (setup) return setup.browser_download_url;
  const nsis = release.assets.find((asset) => asset.name.toLowerCase().endsWith("-setup.exe"));
  if (nsis) return nsis.browser_download_url;
  return release.html_url;
}

export async function findAppUpdate(currentRaw: string): Promise<AppUpdateNotice | null> {
  if (import.meta.env.DEV) return null;
  const current = normalizeVersion(currentRaw);
  const skipped = readSkipped();
  let response: Response;
  try {
    response = await fetch(IS_MAC ? MAC_RELEASES_URL : RELEASES_URL, {
      headers: { Accept: "application/vnd.github+json" },
    });
  } catch {
    return null;
  }
  if (!response.ok) return null;
  let payload: unknown;
  try {
    payload = await response.json();
  } catch {
    return null;
  }
  const release = IS_MAC ? latestMacRelease(payload) : parseRelease(payload);
  if (!release) return null;
  const version = normalizeVersion(release.tag_name);
  if (!isNewerVersion(version, current)) return null;
  if (skipped && skipped === version) return null;
  const downloadUrl = pickDownloadUrl(release, IS_MAC);
  if (!downloadUrl) return null;
  return { version, current, downloadUrl };
}
