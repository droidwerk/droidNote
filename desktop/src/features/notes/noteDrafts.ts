// Anotação digitada e ainda não salva, por conversa. Vive até o app fechar; não vai para o disco.
const drafts = new Map<string, string>();

export function getDraft(sessionId: string): string {
  return drafts.get(sessionId) ?? "";
}

/** Texto vazio remove a entrada. */
export function setDraft(sessionId: string, text: string): void {
  if (text) drafts.set(sessionId, text);
  else drafts.delete(sessionId);
}

export function clearDraft(sessionId: string): void {
  drafts.delete(sessionId);
}
