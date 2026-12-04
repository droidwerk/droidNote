// Regras puras de "Recentes por série" na barra lateral (sem React).
// Imports de valor com extensão, para rodar em `node --test` sem framework.
import { withoutTrailingDate } from "../../shared/lib/titleDate.ts";

type Row = { id: string; title: string; started_at: string };

export const MAX_SERIES = 5;
export const FLAT_ROWS = 6;
export const GROUP_ROWS = 3;
/** Key of the "Avulsas" group. */
export const ONE_OFF = "__one_off__";

// Palavras que não dizem de que reunião se trata. As 6 primeiras linhas são a cópia de GENERIC em
// backend/app/application/brief.py; as outras são as palavras dos títulos padrão de
// backend/app/core/i18n.py (title_session, title_meeting, title_lecture, title_dictation), sem acento.
const GENERIC = new Set([
  "reuniao", "meeting", "call", "chamada", "sync", "weekly", "semanal",
  "zoom", "teams", "microsoft", "meet", "google", "slack", "discord", "whatsapp",
  "webex", "skype", "telegram", "navegador", "browser", "chrome", "edge", "firefox",
  "gravacao", "recording", "ditado", "dictation", "aula", "lecture", "nova", "new",
  "de", "da", "do", "das", "dos", "com", "e", "a", "o", "the", "with", "and", "for",
  "para", "por", "em", "on", "of", "y", "con", "und", "mit", "et", "avec", "di", "per",
  "sessao", "session", "sesion", "sessione", "sitzung", "сессия",
  "reunion", "riunione", "besprechung", "встреча",
  "clase", "lezione", "unterricht", "cours", "лекция",
  "dictado", "dettatura", "diktat", "dictee", "диктовка",
]);

/** Same meeting, same key. Empty when the title says nothing (default titles, app names). */
export function seriesKey(title: string): string {
  const folded = title
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "")
    .replace(/\d{1,2}[/.-]\d{1,2}([/.-]\d{2,4})?/g, " ")
    .replace(/\d{1,2}[:h]\d{2}/g, " ");
  const tokens = folded.match(/[a-zЀ-ӿ][a-z0-9Ѐ-ӿ]+/g) ?? [];
  return [...new Set(tokens.filter((token) => !GENERIC.has(token)))].join(" ");
}

/** sessions: newest first, all of them. */
export interface RecentGroup<S> {
  key: string;
  kind: "series" | "oneOff";
  title: string;
  sessions: S[];
}

/** sessions = the active list, newest first. */
export function recentModel<S extends Row>(sessions: S[]): { flat: S[] | null; groups: RecentGroup<S>[] } {
  const keyed = sessions.map((session) => ({ session, key: seriesKey(session.title) }));
  const count = new Map<string, number>();
  for (const { key } of keyed) if (key) count.set(key, (count.get(key) ?? 0) + 1);

  // A lista vem da mais nova para a mais antiga: a ordem de chegada das séries já é a da sessão mais nova.
  const series = new Map<string, RecentGroup<S>>();
  const oneOff: S[] = [];
  for (const { session, key } of keyed) {
    const group = series.get(key);
    if ((count.get(key) ?? 0) < 2) oneOff.push(session);
    else if (group) group.sessions.push(session);
    else series.set(key, { key, kind: "series", title: withoutTrailingDate(session.title), sessions: [session] });
  }

  if (series.size === 0) return { flat: sessions.slice(0, FLAT_ROWS), groups: [] };
  const groups = [...series.values()].slice(0, MAX_SERIES);
  if (oneOff.length > 0) groups.push({ key: ONE_OFF, kind: "oneOff", title: "", sessions: oneOff });
  return { flat: null, groups };
}

/** Which group is open: the one with activeId, else the one with the newest session, else null. */
export function openGroupKey<S extends Row>(groups: RecentGroup<S>[], activeId: string | null): string | null {
  const active = activeId ? groups.find((group) => group.sessions.some((session) => session.id === activeId)) : undefined;
  if (active) return active.key;
  const newestAt = (group: RecentGroup<S>) => Date.parse(group.sessions[0]?.started_at ?? "");
  let newest: RecentGroup<S> | null = null;
  for (const group of groups) {
    if (!newest || newestAt(group) > newestAt(newest)) newest = group;
  }
  return newest ? newest.key : null;
}

/** Day of a date against now, in local time. */
export function dayKind(startedAt: string, nowMs: number): "today" | "yesterday" | "older" {
  const day = new Date(nowMs);
  day.setHours(0, 0, 0, 0);
  const at = Date.parse(startedAt);
  if (at >= day.getTime()) return "today";
  day.setDate(day.getDate() - 1);
  return at >= day.getTime() ? "yesterday" : "older";
}
