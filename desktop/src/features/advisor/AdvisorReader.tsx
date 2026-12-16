import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock, formatDay } from "../../shared/lib/format";
import { openExternal } from "../../shared/lib/openExternal";
import { Icon } from "../../shared/ui/Icon";
import { commentActions, focusAfterDelete, sourceLink, sourceTitle, type CommentAction } from "./advisorRules";
import { KindLabel } from "./KindLabel";
import "../session/session.css";

type OpenSession = (sessionId: string, atMs?: number) => void;
type Act = "yes" | "no" | "undo";

/** Reunião de origem ("título · data") ou o site de uma fonte da web; o texto inteiro, sem corte. */
function sourceText(comment: AdvisorComment): string | null {
  return sourceTitle(comment.source, formatDay) ?? sourceLink(comment.source)?.host ?? null;
}

/** "Mais": botão de menu (como o menu da conversa), abre para cima, dentro do leitor. Esc volta ao botão. */
function MoreMenu({ items }: { items: { id: string; label: string; danger?: boolean; run: () => void }[] }) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) trigger.current?.focus();
  };

  useLayoutEffect(() => {
    const node = menu.current;
    const rect = trigger.current?.getBoundingClientRect();
    if (!open || !node || !rect) return;
    const { width, height } = node.getBoundingClientRect();
    node.style.left = `${Math.max(8, rect.right - width)}px`;
    node.style.top = `${Math.max(8, rect.top - height - 4)}px`;
    node.querySelector<HTMLButtonElement>("[role='menuitem']")?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menu.current?.contains(target) && !trigger.current?.contains(target)) close(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  const onMenuKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const all = [...(menu.current?.querySelectorAll<HTMLButtonElement>("[role='menuitem']") ?? [])];
    const at = all.indexOf(document.activeElement as HTMLButtonElement);
    const go = (next: number) => all[(next + all.length) % all.length]?.focus();
    if (event.key === "ArrowDown") go(at + 1);
    else if (event.key === "ArrowUp") go(at - 1);
    else if (event.key === "Home") go(0);
    else if (event.key === "End") go(all.length - 1);
    else if (event.key === "Escape") close();
    else if (event.key === "Tab") close(false);
    else return;
    if (event.key !== "Tab") event.preventDefault();
    event.stopPropagation();
  };

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="advisor-btn is-quiet advisor-more"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => (open ? close(false) : setOpen(true))}
        onKeyDown={(event) => {
          if (event.key !== "ArrowDown" || open) return;
          event.preventDefault();
          setOpen(true);
        }}
      >
        {t("advisor.more")}
        <Icon name="expand" size={14} />
      </button>
      {open
        ? createPortal(
            <div ref={menu} className="session-row-menu popover advisor-menu" role="menu" aria-label={t("advisor.more")} onKeyDown={onMenuKey}>
              {items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="menuitem"
                  className={item.danger ? "is-danger" : undefined}
                  onClick={() => {
                    close(false);
                    item.run();
                  }}
                >
                  {item.label}
                </button>
              ))}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}

/** Aba "Conselheiro" depois da reunião (F3, F4): linha do tempo à esquerda, leitor do comentário escolhido à direita.
 *  A linha do tempo é uma parada de Tab (tabindex móvel). O leitor mostra o texto inteiro, uma ação principal,
 *  "Comentário relevante?" (Sim / Não, só aqui: D11) e "Mais" (Abrir reunião, Apagar comentário).
 *  `onRelevant` atualiza a lista já (otimista) e desfaz se a rota falhar: aqui ficam o foco e a linha de erro. */
export function AdvisorReader({
  comments,
  onSeek,
  onOpenSession,
  onDelete,
  onRelevant,
  onEmpty,
}: {
  comments: AdvisorComment[];
  onSeek?: (ms: number) => void;
  onOpenSession?: OpenSession;
  onDelete?: (id: string) => Promise<void>;
  onRelevant?: (id: string, relevant: boolean | null) => Promise<void>;
  /** O último comentário foi apagado: a aba some e o pai leva o foco. */
  onEmpty?: () => void;
}) {
  const t = useT();
  const askId = useId();
  const list = [...comments].sort((a, b) => a.at_ms - b.at_ms);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [failed, setFailed] = useState<"relevant" | "delete" | null>(null);
  const timeline = useRef<HTMLOListElement>(null);
  const reader = useRef<HTMLElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [scrolls, setScrolls] = useState(false);
  const pending = useRef(new Set<string>());
  // Foco pedido para depois do próximo render (o estado novo troca os botões).
  const focusNext = useRef<{ act: Act } | { row: string } | null>(null);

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

  useEffect(() => {
    const want = focusNext.current;
    if (!want) return;
    const target =
      "act" in want
        ? reader.current?.querySelector<HTMLElement>(`[data-act="${want.act}"]`)
        : timeline.current?.querySelector<HTMLElement>(`[data-id="${want.row}"]`);
    if (!target) return;
    focusNext.current = null;
    target.focus();
  });

  if (!selected) return null;

  const select = (id: string) => {
    setSelectedId(id);
    setFailed(null);
  };
  const pick = (to: number) => {
    const next = list[Math.min(list.length - 1, Math.max(0, to))];
    if (!next) return;
    select(next.id);
    timeline.current?.querySelector<HTMLElement>(`[data-id="${next.id}"]`)?.focus();
  };
  const onTimelineKey = (event: KeyboardEvent) => {
    const to = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: list.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    pick(to);
  };

  const answer = async (value: boolean | null, pressed: Act, after: Act) => {
    const id = selected.id;
    if (!onRelevant || pending.current.has(id)) return;
    pending.current.add(id);
    setFailed(null);
    if (after !== pressed) focusNext.current = { act: after };
    try {
      await onRelevant(id, value);
    } catch {
      // A lista já voltou ao valor de antes (pai); o foco volta ao botão apertado.
      focusNext.current = { act: pressed };
      setFailed("relevant");
    } finally {
      pending.current.delete(id);
    }
  };

  const remove = async () => {
    const id = selected.id;
    if (!onDelete) return;
    const next = focusAfterDelete(
      list.map((item) => item.id),
      id,
    );
    setFailed(null);
    try {
      await onDelete(id);
    } catch {
      setFailed("delete");
      return;
    }
    if (!next) {
      onEmpty?.();
      return;
    }
    setSelectedId(next);
    focusNext.current = { row: next };
  };

  const { primary, more } = commentActions(selected, "main");
  const link = sourceLink(selected.source);
  const meetingId = selected.source?.session_id;
  const time = formatClock(selected.at_ms);
  const kind = selected.kind;
  const no = selected.relevant === false;
  const yes = selected.relevant === true;
  const sourceLine = meetingId
    ? t(kind === "fact" || kind === "task" ? "advisor.fromRecord" : "advisor.fromMeeting", { title: sourceText(selected) ?? "" })
    : link
      ? t("advisor.sourceWeb", { host: link.host })
      : null;

  const openMeeting = () => {
    if (meetingId) onOpenSession?.(meetingId, selected.source?.ms ?? undefined);
  };
  let primaryButton = null;
  if (primary === "sourceWeb" && link) {
    primaryButton = (
      <button
        type="button"
        className="advisor-btn is-primary"
        aria-label={t("advisor.sourceWebOpen", { host: link.host })}
        onClick={() => void openExternal(link.href).catch(() => undefined)}
      >
        {t("advisor.sourceWebOpenShort")}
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
      <button type="button" className="advisor-btn is-primary" onClick={openMeeting}>
        {t("advisor.openSource")}
      </button>
    );
  }

  const MENU: Partial<Record<CommentAction, { label: string; danger?: boolean; run: () => void } | null>> = {
    openSource: meetingId && onOpenSession ? { label: t("advisor.openSource"), run: openMeeting } : null,
    delete: onDelete ? { label: t("advisor.delete"), danger: true, run: () => void remove() } : null,
  };
  const menuItems = more.flatMap((id) => {
    const item = MENU[id];
    return item ? [{ id, ...item }] : [];
  });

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
                    onClick={() => select(item.id)}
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
        <article ref={reader} className={`advisor-reader${no ? " is-no" : ""}`}>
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
          <div className="advisor-reader-foot">
            <div className="advisor-reader-acts">
              {no ? <p className="advisor-no-line">{t("advisor.relevantNoLine")}</p> : primaryButton}
              {/* Um bloco: quando a fileira quebra, Sim/Não e "Mais" descem juntos; "Mais" fica na linha do "Não", na borda direita. */}
              <div className="advisor-reader-end">
                {no ? (
                  <button type="button" className="advisor-btn" data-act="undo" onClick={() => void answer(null, "undo", "no")}>
                    {t("advisor.relevantUndo")}
                  </button>
                ) : onRelevant ? (
                  <div className="advisor-yesno" role="group" aria-labelledby={askId}>
                    <span id={askId}>{t("advisor.relevantAsk")}</span>
                    <button
                      type="button"
                      className="advisor-btn"
                      data-act="yes"
                      aria-pressed={yes}
                      onClick={() => void answer(yes ? null : true, "yes", "yes")}
                    >
                      {yes ? <Icon name="check" size={14} /> : null}
                      {t("advisor.relevantYes")}
                    </button>
                    <button type="button" className="advisor-btn" data-act="no" aria-pressed={false} onClick={() => void answer(false, "no", "undo")}>
                      {t("advisor.relevantNo")}
                    </button>
                  </div>
                ) : null}
                {menuItems.length ? <MoreMenu key={selected.id} items={menuItems} /> : null}
              </div>
            </div>
            {failed ? (
              <p className="field-help field-warn" role="alert">
                {t(failed === "relevant" ? "advisor.relevantFail" : "archive.deleteFail")}
              </p>
            ) : null}
          </div>
        </article>
      </div>
    </div>
  );
}
