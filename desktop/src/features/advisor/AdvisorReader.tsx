import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock, formatDay } from "../../shared/lib/format";
import { openExternal } from "../../shared/lib/openExternal";
import { commentActions, sourceLabel, sourceLink } from "./advisorRules";
import { KindLabel } from "./KindLabel";

type OpenSession = (sessionId: string, atMs?: number) => void;

/** Reunião de origem ("título · data") ou o site de uma fonte da web; o texto inteiro, sem corte. */
function sourceText(comment: AdvisorComment): string | null {
  const source = comment.source;
  if (source?.session_id) return source.started_at ? sourceLabel(source.title ?? "", formatDay(source.started_at)) : (source.title ?? "");
  return sourceLink(source)?.host ?? null;
}

/** Aba "Conselheiro" depois da reunião (F3): linha do tempo à esquerda, leitor do comentário escolhido à direita.
 *  A linha do tempo é uma parada de Tab (tabindex móvel); o leitor mostra o texto inteiro e uma ação principal. */
export function AdvisorReader({
  comments,
  onSeek,
  onOpenSession,
}: {
  comments: AdvisorComment[];
  onSeek?: (ms: number) => void;
  onOpenSession?: OpenSession;
  /** Apagar pelo menu "Mais" (FE-6b). */
  onDelete?: (id: string) => Promise<void>;
}) {
  const t = useT();
  const list = [...comments].sort((a, b) => a.at_ms - b.at_ms);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const timeline = useRef<HTMLOListElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [scrolls, setScrolls] = useState(false);

  const index = Math.max(
    0,
    list.findIndex((item) => item.id === selectedId),
  );
  const selected = list[index];

  // A região do texto só vira parada de Tab (com nome) quando rola.
  useEffect(() => {
    const node = textRef.current;
    if (!node) return undefined;
    const measure = () => setScrolls(node.scrollHeight > node.clientHeight + 1);
    measure();
    node.scrollTop = 0;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [selected?.id]);

  if (!selected) return null;

  const pick = (to: number) => {
    const next = list[Math.min(list.length - 1, Math.max(0, to))];
    if (!next) return;
    setSelectedId(next.id);
    timeline.current?.querySelector<HTMLElement>(`[data-id="${next.id}"]`)?.focus();
  };
  const onTimelineKey = (event: KeyboardEvent) => {
    const to = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: list.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    pick(to);
  };

  const { primary } = commentActions(selected, "main");
  const link = sourceLink(selected.source);
  const meetingId = selected.source?.session_id;
  const time = formatClock(selected.at_ms);
  const kind = selected.kind;
  const sourceLine = selected.source?.session_id
    ? t(kind === "fact" || kind === "task" ? "advisor.fromRecord" : "advisor.fromMeeting", { title: sourceText(selected) ?? "" })
    : link
      ? t("advisor.sourceWeb", { host: link.host })
      : null;

  let primaryButton = null;
  if (primary === "sourceWeb" && link) {
    primaryButton = (
      <button type="button" className="advisor-btn is-primary" onClick={() => void openExternal(link.href).catch(() => undefined)}>
        {t("advisor.sourceWebOpen", { host: link.host })}
      </button>
    );
  } else if (primary === "goTo" && onSeek) {
    primaryButton = (
      <button
        type="button"
        className="advisor-btn is-primary"
        aria-label={t("advisor.goToAt", { time })}
        onClick={() => onSeek(selected.seek_ms ?? selected.at_ms)}
      >
        {t("advisor.goTo")}
      </button>
    );
  } else if (primary === "openSource" && meetingId && onOpenSession) {
    primaryButton = (
      <button type="button" className="advisor-btn is-primary" onClick={() => onOpenSession(meetingId, selected.source?.ms ?? undefined)}>
        {t("advisor.openSource")}
      </button>
    );
  }

  return (
    <div className="advisor-reader-wrap">
      <p className="advisor-may-err">{t("advisor.mayErr")}</p>
      <div className="advisor-split">
        <nav className="advisor-timeline" aria-label={t("advisor.timelineAria")}>
          <ol ref={timeline} onKeyDown={onTimelineKey}>
            {list.map((item, at) => {
              const current = at === index;
              const from = sourceText(item);
              const sameAsPrev = at > 0 && Boolean(item.source?.session_id) && list[at - 1]?.source?.session_id === item.source?.session_id;
              const sameAsNext =
                at < list.length - 1 && Boolean(item.source?.session_id) && list[at + 1]?.source?.session_id === item.source?.session_id;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    data-id={item.id}
                    className={`advisor-row advisor-tl-row${sameAsPrev || sameAsNext ? " is-same" : ""}${item.relevant === false ? " is-no" : ""}`}
                    aria-current={current ? "true" : undefined}
                    tabIndex={current ? 0 : -1}
                    onClick={() => setSelectedId(item.id)}
                  >
                    <span className="advisor-time">{formatClock(item.at_ms)}</span>
                    <KindLabel kind={item.kind} />
                    {from ? <span className="advisor-tl-from">{from}</span> : null}
                    {item.relevant === true || item.relevant === false ? (
                      <span className="advisor-tl-state">{t(item.relevant ? "advisor.markYes" : "advisor.markNo")}</span>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ol>
        </nav>
        <article className={`advisor-reader${selected.relevant === false ? " is-no" : ""}`}>
          <p className="advisor-reader-head">
            <KindLabel kind={kind} />
            <span className="advisor-time">{time}</span>
            <span className="advisor-reader-pos">{t("advisor.position", { index: index + 1, count: list.length })}</span>
          </p>
          <div
            ref={textRef}
            className="advisor-reader-text"
            tabIndex={scrolls ? 0 : undefined}
            role={scrolls ? "region" : undefined}
            aria-label={scrolls ? t("advisor.readerTextAria") : undefined}
          >
            <p>{selected.text}</p>
            {sourceLine ? <p className="advisor-source">{sourceLine}</p> : null}
          </div>
          <div className="advisor-reader-acts">{primaryButton}</div>
        </article>
      </div>
    </div>
  );
}
