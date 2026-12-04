// Regras puras da tela "Hoje" (sem React).
// Imports de valor com extensão, para rodar em `node --test` sem framework.
import type { CaptureMode, TaskItem } from "../../shared/api/types";
import { defaultPerson, isMine, splitOwners } from "../tasks/personFilter.ts";

export const SOON_MS = 15 * 60_000;

/** First event (input order) that "Gravar agora" adopts. The caller passes Date.now() at the click. */
export function soonEvent<E extends { title: string; start: string; end: string }>(events: E[], nowMs: number): E | null {
  return (
    events.find((event) => {
      if (event.title.trim() === "") return false;
      const start = Date.parse(event.start);
      if (Number.isNaN(start) || start - nowMs > SOON_MS) return false;
      const end = Date.parse(event.end);
      // Sem fim legível: vale por uma hora depois do início.
      return Number.isNaN(end) ? start > nowMs - 3_600_000 : end > nowMs;
    }) ?? null
  );
}

/** Argument for App.toggle. Only a meeting adopts the event. */
export function recordStart(
  mode: CaptureMode,
  soon: { title: string; end: string } | null,
): { mode: CaptureMode; title?: string; planned_end?: string } {
  return mode === "meeting" && soon ? { mode, title: soon.title, planned_end: soon.end || undefined } : { mode };
}

type TaskRow = Pick<TaskItem, "id" | "owner" | "done" | "created_at">;

/** Tasks panel. openTasks = result of GET /tasks?status=open. */
export function todayTasks<T extends TaskRow>(
  openTasks: T[],
  micName: string | null,
  youLabel: string,
  limit = 5,
): { mine: boolean; total: number; items: T[] } {
  const ownerNames = openTasks.flatMap((task) => splitOwners(task.owner));
  const mine = defaultPerson(openTasks, micName, youLabel) === "self";
  const scope = openTasks.filter((task) => !task.done && (!mine || isMine(task.owner, micName, youLabel, ownerNames)));
  const items = [...scope]
    .sort((a, b) => (a.created_at === b.created_at ? (a.id < b.id ? -1 : a.id > b.id ? 1 : 0) : a.created_at < b.created_at ? 1 : -1))
    .slice(0, limit);
  return { mine, total: scope.length, items };
}

/** Which panels "Hoje" renders. taskTotal = todayTasks(...).total, or null while loading or after a failed request. */
export function todayPanels(sessionCount: number, taskTotal: number | null): { tasks: boolean; recent: boolean } {
  const recent = sessionCount > 0;
  return { tasks: recent || (taskTotal ?? 0) > 0, recent };
}

/** Input order kept (the list is newest first); the session being recorded is left out. */
export function lastConversations<S extends { id: string }>(sessions: S[], liveId: string | null, limit = 3): S[] {
  return sessions.filter((session) => session.id !== liveId).slice(0, limit);
}
