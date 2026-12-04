// Regras puras do filtro de pessoa das tarefas (sem React).
// Imports só de tipo, para rodar em `node --test` sem framework.
import type { TaskItem } from "../../shared/api/types";

/** "Bufon e Giovanna" vira duas pessoas no filtro. */
export function splitOwners(owner: string | null): string[] {
  if (!owner) return [];
  return owner
    .split(/\s*(?:,|;|&|\/|\s(?:e|and|y|et|und|и)\s)\s*/i)
    .map((name) => name.trim())
    .filter(Boolean);
}

/** Comparação de nomes: sem caixa, sem acento, sem espaço nas pontas. */
export function foldName(value: string): string {
  return value
    .trim()
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{M}/gu, "");
}

/** True when the owner text belongs to the mic owner. ownerNames = every owner part in the task list. */
export function isMine(owner: string | null, micName: string | null, youLabel: string, ownerNames: string[]): boolean {
  const mic = micName ? foldName(micName) : "";
  const you = new Set([foldName("Você"), foldName(youLabel)]);
  return splitOwners(owner).some((part) => {
    const name = foldName(part);
    if (you.has(name)) return true;
    if (!mic) return false;
    if (name === mic) return true;
    // Primeiro nome sozinho: só é meu quando nenhuma outra pessoa da lista começa com ele.
    if (name.includes(" ") || name !== mic.split(" ")[0]) return false;
    return !ownerNames.some((other) => {
      const folded = foldName(other);
      return folded !== mic && folded.startsWith(`${name} `);
    });
  });
}

/** Filter the page opens with: "self" only when the mic owner is known and has an open task. */
export function defaultPerson(tasks: Pick<TaskItem, "owner" | "done">[], micName: string | null, youLabel: string): "self" | "all" {
  if (!micName) return "all";
  const ownerNames = tasks.flatMap((task) => splitOwners(task.owner));
  return tasks.some((task) => !task.done && isMine(task.owner, micName, youLabel, ownerNames)) ? "self" : "all";
}

/** Search field rule: personEntries counts `Você` and the other owners, never `Todos`. */
export function showPersonSearch(personEntries: number): boolean {
  return personEntries > 8;
}
