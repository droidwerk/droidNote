// Regras puras das tarefas marcadas pela reunião (sem React).
// Imports só de tipo, para rodar em `node --test` sem framework.
import type { TaskItem } from "../../shared/api/types";

const BLOCK_DAYS = 7;

type Searchable = Pick<TaskItem, "text" | "owner" | "session_title">;

/** A busca da página de tarefas: texto, responsável e título da conversa. */
export function matchesQuery(task: Searchable, query: string): boolean {
  const needle = query.trim().toLowerCase();
  return !needle || `${task.text} ${task.owner ?? ""} ${task.session_title ?? ""}`.toLowerCase().includes(needle);
}

/** Number of tasks to announce in the toast; 0 means no toast. */
export function autoDoneToastCount(event: Record<string, unknown>): number {
  if (event.type !== "tasks" || !Array.isArray(event.auto_done)) return 0;
  return event.auto_done.filter((id) => typeof id === "string").length;
}

/** Tasks of the "Marcadas pela reunião" block. Takes no person filter, by design. */
export function autoDoneBlock<T extends Searchable & Pick<TaskItem, "done" | "done_at" | "done_auto">>(
  tasks: T[],
  nowMs: number,
  query: string,
): T[] {
  return tasks.filter((task) => {
    if (!task.done || !task.done_auto || !task.done_at) return false;
    const age = nowMs - Date.parse(task.done_at);
    // Data inválida vira NaN e cai fora.
    return age <= BLOCK_DAYS * 86_400_000 && matchesQuery(task, query);
  });
}

/** Tasks of the "Para confirmar" block. Takes no person filter, by design. */
export function suggestedBlock<T extends Searchable & Pick<TaskItem, "done" | "done_suggested">>(tasks: T[], query: string): T[] {
  return tasks.filter((task) => !task.done && task.done_suggested === true && matchesQuery(task, query));
}

/** Number of suggestions to announce; 0 means no toast. */
export function suggestedToastCount(event: Record<string, unknown>): number {
  // Com tarefa marcada sozinha, vale o aviso dela.
  if (event.type !== "tasks" || autoDoneToastCount(event) || !Array.isArray(event.suggested)) return 0;
  return event.suggested.filter((id) => typeof id === "string").length;
}
