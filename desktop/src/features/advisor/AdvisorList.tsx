import { useRef, useState } from "react";

import type { AdvisorComment, AdvisorSource } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock, formatDay } from "../../shared/lib/format";
import { openExternal } from "../../shared/lib/openExternal";
import { focusAfterDelete, sourceLabel, sourceLink } from "./advisorRules";
import { KindLabel } from "./KindLabel";

export type OpenSource = (sessionId: string, atMs?: number) => void;

/** Reunião de origem como texto: "Da reunião {título · data}", ou "Registro usado: ..." para fato e tarefa.
 *  O título quebra a linha inteiro, sem corte. `onOpen` só no balão da gravação (até a barra nova, FE-5b). */
export function SourceLine({ source, kind, onOpen }: { source: AdvisorSource | null | undefined; kind?: string; onOpen?: OpenSource }) {
  const t = useT();
  const sessionId = source?.session_id;
  if (!source || !sessionId) return null;
  const title = source.title ?? "";
  const label = source.started_at ? sourceLabel(title, formatDay(source.started_at)) : title;
  return (
    <p className="advisor-source">
      <span>{t(kind === "fact" || kind === "task" ? "advisor.fromRecord" : "advisor.fromMeeting", { title: label })}</span>
      {onOpen ? (
        <button type="button" className="advisor-btn" onClick={() => onOpen(sessionId, source.ms ?? undefined)}>
          {t("advisor.openSource")}
        </button>
      ) : null}
    </p>
  );
}

/** Fonte da web: botão de texto, nunca âncora. Só abre o que passou por `sourceLink`; sem ele, nada aparece.
 *  O nome do site aparece inteiro (quebra a linha, sem reticências). */
export function WebSource({ source }: { source: AdvisorSource | null | undefined }) {
  const t = useT();
  const link = sourceLink(source);
  if (!link) return null;
  return (
    <p className="advisor-source is-web">
      <button
        type="button"
        className="mini-link"
        aria-label={t("advisor.sourceWebOpen", { host: link.host })}
        onClick={() => void openExternal(link.href).catch(() => undefined)}
      >
        {t("advisor.sourceWeb", { host: link.host })}
      </button>
    </p>
  );
}

/** Lista dos comentários do Conselheiro, na grade única `.advisor-row` (hora, ícone, corpo).
 *  Texto puro e inteiro sempre. Cada linha tem no máximo um controle: a hora vira "Ir para o trecho"
 *  quando há trecho e `onSeek`. `note`: false quando outra lista do mesmo painel já mostra o aviso.
 *  `onDelete`/`onEmpty`: só a aba da reunião, até o leitor novo (FE-6a). `onOpenSource` não é mais lido. */
export function AdvisorList({
  comments,
  compact = false,
  note = true,
  onSeek,
  onDelete,
  onEmpty,
}: {
  comments: AdvisorComment[];
  compact?: boolean;
  note?: boolean;
  onSeek?: (ms: number) => void;
  onDelete?: (id: string) => Promise<void>;
  onOpenSource?: OpenSource;
  onEmpty?: () => void;
}) {
  const t = useT();
  const [failed, setFailed] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  const remove = async (id: string) => {
    setFailed(false);
    const next = focusAfterDelete(
      comments.map((item) => item.id),
      id,
    );
    try {
      await onDelete?.(id);
    } catch {
      setFailed(true);
      return;
    }
    // A linha some: o foco vai para a vizinha. Era a última: o pai recebe o foco já, sem esperar
    // a lista desmontar (o rAF pode rodar antes do render do pai e o foco cairia no body).
    requestAnimationFrame(() => {
      if (!next) {
        if (onEmpty) onEmpty();
        else root.current?.focus();
        return;
      }
      const target = root.current?.querySelector<HTMLElement>(`[data-id="${next}"] button`);
      (target ?? root.current)?.focus();
    });
  };

  return (
    <div ref={root} tabIndex={-1} className={compact ? "advisor-list is-compact" : "advisor-list"}>
      {note ? <p className="advisor-may-err">{t("advisor.mayErr")}</p> : null}
      <ul>
        {comments.map((item) => {
          const time = formatClock(item.at_ms);
          return (
            <li key={item.id} data-id={item.id} className="advisor-row">
              {item.seek_ms !== null && onSeek ? (
                <button
                  type="button"
                  className="advisor-time advisor-btn"
                  aria-label={t("advisor.goToAt", { time })}
                  onClick={() => onSeek(item.seek_ms ?? item.at_ms)}
                >
                  {time}
                </button>
              ) : (
                <span className="advisor-time">{time}</span>
              )}
              <KindLabel kind={item.kind} />
              <p className="advisor-text">{item.text}</p>
              <SourceLine source={item.source} kind={item.kind} />
              <WebSource source={item.source} />
              {!compact && onDelete ? (
                <p className="advisor-acts">
                  <button type="button" className="advisor-btn is-danger" onClick={() => void remove(item.id)}>
                    {t("advisor.delete")}
                  </button>
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
      {failed ? (
        <p className="field-help field-warn" role="alert">
          {t("archive.deleteFail")}
        </p>
      ) : null}
    </div>
  );
}
