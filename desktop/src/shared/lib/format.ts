import { bcp47 } from "../i18n/locales";
import { currentUiLanguage } from "../i18n/runtime";

/** Tempo gravado de fato: o relógio de parede menos as pausas (do usuário ou automática). Pausado, congela. */
export function activeElapsedMs(
  startedAt: string | null | undefined,
  pausedMs = 0,
  pausedAt: string | null = null,
  now = Date.now(),
): number {
  const origin = startedAt ? Date.parse(startedAt) : NaN;
  if (!Number.isFinite(origin)) return 0;
  const since = pausedAt ? Date.parse(pausedAt) : NaN;
  const running = Number.isFinite(since) ? Math.max(0, now - since) : 0;
  return Math.max(0, now - origin - pausedMs - running);
}

export function formatClock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) {
    return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  }
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

// As regras de data no título moram num arquivo sem imports, para as regras puras testadas em node.
export { titleHasDate, withoutTrailingDate } from "./titleDate";

export function formatDate(iso: string): string {
  const date = new Date(iso);
  return date.toLocaleString(bcp47(currentUiLanguage()), {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Só o dia, com o ano: "27/11/2026" em pt. */
export function formatDay(iso: string): string {
  return new Date(iso).toLocaleDateString(bcp47(currentUiLanguage()), { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function highlight(text: string, query: string): string[] {
  const needle = query.trim();
  if (!needle) return [text];
  const parts = text.split(new RegExp(`(${escapeRegExp(needle)})`, "ig"));
  return parts.filter((part) => part.length > 0);
}

export function copyToClipboard(text: string): Promise<boolean> {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).then(
      () => true,
      () => fallbackCopy(text),
    );
  }
  return Promise.resolve(fallbackCopy(text));
}

function fallbackCopy(text: string): boolean {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.left = "-9999px";
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  return ok;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
