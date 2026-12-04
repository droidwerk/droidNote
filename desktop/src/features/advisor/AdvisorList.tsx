import { useRef, useState } from "react";

import type { AdvisorComment, AdvisorSource } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock, formatDay } from "../../shared/lib/format";
import { openExternal } from "../../shared/lib/openExternal";
import { sourceLabel, sourceLink } from "./advisorRules";

export type OpenSource = (sessionId: string, atMs?: number) => void;

/** Linha da reunião de origem, em uma linha: as reticências cortam o título, a data fica sempre à vista.
 *  "Abrir reunião" só na janela principal (quem passa `onOpen`). */
export function SourceLine({ source, onOpen }: { source: AdvisorSource | null | undefined; onOpen?: OpenSource }) {
  const t = useT();
  const sessionId = source?.session_id;
  if (!source || !sessionId) return null;
  const title = source.title ?? "";
  const date = source.started_at ? formatDay(source.started_at) : "";
  const withDate = Boolean(date) && sourceLabel(title, date) !== title;
  return (
    <p className="advisor-source">
      <span className="advisor-source-title">{title}</span>
      {withDate ? <span className="advisor-source-date">· {date}</span> : null}
      {onOpen ? (
        <button
          type="button"
          className="mini-link"
          aria-label={t("advisor.openSourceNamed", { title })}
          onClick={() => onOpen(sessionId, source.ms ?? undefined)}
        >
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

/** Lista dos comentários do Conselheiro. Texto puro sempre (nada de links nem HTML).
 *  `compact`: sem o botão de apagar. `note`: false quando outra lista do mesmo painel já mostra o aviso.
 *  `onEmpty`: a lista apagou o último e desmontou; o pai põe o foco num alvo que continua na tela. */
export function AdvisorList({
  comments,
  compact = false,
  note = true,
  onSeek,
  onDelete,
  onOpenSource,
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
    const index = comments.findIndex((item) => item.id === id);
    const next = comments[index + 1] ?? comments[index - 1];
    try {
      await onDelete?.(id);
    } catch {
      setFailed(true);
      return;
    }
    // A linha some: o foco vai para a vizinha, ou para a lista. Lista vazia desmonta: o pai recebe o foco.
    requestAnimationFrame(() => {
      const target = next ? root.current?.querySelector<HTMLElement>(`[data-id="${next.id}"] button`) : null;
      const el = target ?? root.current;
      if (el) el.focus();
      else onEmpty?.();
    });
  };

  return (
    <div ref={root} tabIndex={-1} className={compact ? "advisor-list is-compact" : "advisor-list"}>
      {note ? <p className="advisor-may-err">{t("advisor.mayErr")}</p> : null}
      <ul>
        {comments.map((item) => (
          <li key={item.id} data-id={item.id}>
            <p className="advisor-meta">
              <span className="advisor-time">{formatClock(item.at_ms)}</span>
              <span>{t(`advisor.kind_${item.kind}`)}</span>
            </p>
            <p className="advisor-text">{item.text}</p>
            <SourceLine source={item.source} onOpen={onOpenSource} />
            <WebSource source={item.source} />
            {(item.seek_ms !== null && onSeek) || (!compact && onDelete) ? (
              <p className="advisor-acts">
                {item.seek_ms !== null && onSeek ? (
                  <button type="button" className="mini-link" onClick={() => onSeek(item.seek_ms ?? item.at_ms)}>
                    {t("advisor.goTo")}
                  </button>
                ) : null}
                {!compact && onDelete ? (
                  <button type="button" className="mini-link is-danger" onClick={() => void remove(item.id)}>
                    {t("advisor.delete")}
                  </button>
                ) : null}
              </p>
            ) : null}
          </li>
        ))}
      </ul>
      {failed ? (
        <p className="field-help field-warn" role="alert">
          {t("archive.deleteFail")}
        </p>
      ) : null}
    </div>
  );
}
