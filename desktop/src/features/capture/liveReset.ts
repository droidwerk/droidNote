export interface LiveCaptureEvent {
  recording: boolean;
  session_id: string | null;
}

/** De onde veio o estado da captura. */
export type LiveSource = "boot" | "hello" | "capture" | "stopReply";

export interface LiveInput {
  source: LiveSource;
  event: LiveCaptureEvent;
  /** Id que o Ao vivo mostrava antes deste evento. */
  previousLiveId: string | null;
  /** Tela da janela principal neste momento. */
  view: string;
}

export interface LiveOutcome {
  /** O que o Ao vivo mostra daqui em diante. */
  liveId: string | null;
  /** true: esvaziar os trechos ao vivo e os participantes da próxima gravação. */
  cleared: boolean;
  /** Conversa a abrir, ou null. */
  open: string | null;
}

/** O Ao vivo só guarda um id enquanto grava; ao parar, limpa e abre a conversa se o usuário estava nele. */
export function liveAfter({ source, event, previousLiveId, view }: LiveInput): LiveOutcome {
  if (event.recording) {
    return { liveId: event.session_id ?? previousLiveId, cleared: false, open: null };
  }
  const stopped = source === "capture" || source === "stopReply";
  return {
    liveId: null,
    cleared: previousLiveId !== null,
    open: stopped && previousLiveId !== null && view === "live" ? (event.session_id ?? previousLiveId) : null,
  };
}

/** Faixa "Há uma transcrição ativa". */
export function showLiveBanner({ view, recording }: { view: string; recording: boolean }): boolean {
  return view !== "live" && recording;
}

/** Evento depois do qual a conversa aberta recarrega: o fim do escoamento da fila. */
export function reloadsOpenSession(event: Record<string, unknown>): boolean {
  return event.type === "speakers" && event.status === "done";
}
