/** Uma linha de "Próximas reuniões" só abre quando o evento tem pendências. */
export function canOpenUpcomingRow(pendingCount: number): boolean {
  return pendingCount > 0;
}

/** Ponto na aba "Memória" do Ao vivo: há reunião anterior e a aba ainda não foi aberta nesta gravação. */
export function showBriefDot(input: { recording: boolean; relatedCount: number; seen: boolean }): boolean {
  return input.recording && input.relatedCount > 0 && !input.seen;
}
