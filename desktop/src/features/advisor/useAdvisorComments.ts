import { useCallback, useEffect, useState } from "react";

import { api } from "../../shared/api/client";
import type { AdvisorComment, AdvisorStatus } from "../../shared/api/types";
import { balloonFor, commentFrom, dropComments, mergeComments, statusFrom, type AdvisorMode } from "./advisorRules";

const BALLOON_DEFAULT_S = 15;

/** Comentários da gravação em andamento, numa janela (principal ou bolha).
 *  hello substitui a lista, o evento "advisor" junta ou tira; outra gravação começa do zero.
 *  O status (só códigos) vem do hello e do evento de status; sem hello ainda, fecha (needs_openai). */
export function useAdvisorComments(mode: AdvisorMode, recordingId: string | null) {
  const [held, setHeld] = useState<{ sessionId: string | null; list: AdvisorComment[] }>({ sessionId: null, list: [] });
  const [dismissed, setDismissed] = useState<ReadonlySet<string>>(() => new Set());
  const [balloonS, setBalloonS] = useState(BALLOON_DEFAULT_S);
  const [now, setNow] = useState(() => Date.now());
  const [status, setStatus] = useState<AdvisorStatus>(() => statusFrom(undefined));

  // O tempo do balão não vem no hello: lê os ajustes quando algo do Conselheiro chega.
  const refreshBalloon = useCallback(() => {
    void api
      .getSettings()
      .then((settings) => setBalloonS(settings.advisor_balloon_s ?? BALLOON_DEFAULT_S))
      .catch(() => undefined);
  }, []);

  const onEvent = useCallback(
    (event: Record<string, unknown>) => {
      if (event.type === "hello") {
        const advisor = (event.advisor && typeof event.advisor === "object" ? event.advisor : {}) as {
          session_id?: unknown;
          comments?: unknown;
          status?: unknown;
        };
        setStatus(statusFrom(advisor.status));
        const list = Array.isArray(advisor.comments) ? advisor.comments.map(commentFrom).filter((item) => item !== null) : [];
        setHeld({ sessionId: typeof advisor.session_id === "string" ? advisor.session_id : null, list: mergeComments([], list) });
        setNow(Date.now());
        if (list.length) refreshBalloon();
        return;
      }
      // feedback_reset: nenhuma tela ao vivo mostra resposta Sim/Não (D11), então nada a fazer.
      if (event.type !== "advisor" || event.feedback_reset) return;
      if ("status" in event) setStatus(statusFrom(event.status));
      if ("mode" in event) refreshBalloon();
      const sessionId = event.session_id;
      if (typeof sessionId !== "string") return;
      if (Array.isArray(event.removed)) {
        const ids = event.removed.filter((id): id is string => typeof id === "string");
        setHeld((current) => (current.sessionId === sessionId ? { ...current, list: dropComments(current.list, ids) } : current));
        return;
      }
      const comment = commentFrom(event.comment);
      if (!comment) return;
      setHeld((current) => ({ sessionId, list: mergeComments(current.sessionId === sessionId ? current.list : [], [comment]) }));
      setNow(Date.now());
      if (!event.silent) refreshBalloon();
    },
    [refreshBalloon],
  );

  const comments = recordingId && held.sessionId === recordingId ? held.list : [];
  const balloon = balloonFor({ comments, nowMs: now, balloonS, dismissed, mode });

  // Sem relógio de 1 s: acorda uma vez quando o balão vence.
  useEffect(() => {
    if (!balloon || balloonS <= 0) return undefined;
    const left = Date.parse(balloon.created_at) + balloonS * 1000 - Date.now();
    const timer = window.setTimeout(() => setNow(Date.now()), Math.max(0, left) + 50);
    return () => window.clearTimeout(timer);
  }, [balloon, balloonS]);

  const dismiss = useCallback((id: string) => {
    setDismissed((current) => new Set(current).add(id));
    setNow(Date.now());
  }, []);

  const remove = useCallback((id: string) => {
    setHeld((current) => ({ ...current, list: dropComments(current.list, [id]) }));
  }, []);

  return { comments, balloon, onEvent, dismiss, remove, status, available: status.available };
}
