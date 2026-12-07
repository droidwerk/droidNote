import { useRef, useState, type DragEvent } from "react";

import type { Session, SessionBulkAction, Tag } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import type { TranslateFn } from "../../shared/i18n/I18nProvider";
import { formatClock, formatDate, withoutTrailingDate } from "../../shared/lib/format";
import { Icon } from "../../shared/ui/Icon";
import { useToast } from "../../shared/ui/Toast";
import { modeIcon } from "../command/CommandPalette";
import { dayKind } from "./recentSeries.ts";
import { rowKeyAction, SessionRowMenu, type SessionRowMenuHandle } from "./SessionRowMenu";

/** Dia de uma conversa na barra lateral: hoje ou ontem (com a hora, quando pedida), senão dia da semana, dia e mês.
 * Sem a hora o texto divide a linha com a contagem do grupo, por isso o mês vai em número. */
export function recentDay(iso: string, t: TranslateFn, withTime: boolean): string {
  const date = new Date(iso);
  const lang = document.documentElement.lang || undefined;
  const kind = dayKind(iso, Date.now());
  if (kind === "older") return date.toLocaleDateString(lang, { weekday: "short", day: "numeric", month: withTime ? "short" : "numeric" });
  const day = t(kind === "today" ? "days.today" : "days.yesterday");
  return withTime ? `${day} ${date.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" })}` : day.toLowerCase();
}

interface SessionSidebarItemProps {
  session: Session;
  active: boolean;
  live?: boolean;
  busy?: boolean;
  /** Dentro de uma série a linha mostra a data no lugar do título (que é o mesmo em todas). */
  label?: "title" | "date";
  folders: Tag[];
  onOpen: () => void;
  onMove: (sessionId: string, folderId: string | null) => Promise<void>;
  onRename: (sessionId: string, title: string) => Promise<void>;
  onAction: (session: Session, action: SessionBulkAction) => void;
}

export function SessionSidebarItem({
  session,
  active,
  live = false,
  busy = false,
  label = "title",
  folders,
  onOpen,
  onMove,
  onRename,
  onAction,
}: SessionSidebarItemProps) {
  const t = useT();
  const toast = useToast();
  const menu = useRef<SessionRowMenuHandle>(null);
  const [dragging, setDragging] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);

  const move = async (folderId: string | null) => {
    try {
      await onMove(session.id, folderId);
    } catch (cause) {
      toast.push({ tone: "error", title: cause instanceof Error ? cause.message : t("folders.moveFail") });
    }
  };

  const commitRename = async () => {
    const title = draft?.trim();
    setDraft(null);
    if (!title || title === session.title) return;
    try {
      await onRename(session.id, title);
    } catch (cause) {
      toast.push({ tone: "error", title: cause instanceof Error ? cause.message : String(cause) });
    }
  };

  const handleDragStart = (event: DragEvent<HTMLDivElement>) => {
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("application/x-droidnote-session", session.id);
    event.dataTransfer.setData("text/plain", session.id);
    setDragging(true);
  };

  return (
    <div
      className={[
        "session-entry",
        active ? "is-active" : "",
        dragging ? "is-dragging" : "",
        busy ? "is-busy" : "",
      ].filter(Boolean).join(" ")}
      draggable={draft === null}
      onDragStart={handleDragStart}
      onDragEnd={() => setDragging(false)}
      onContextMenu={(event) => {
        event.preventDefault();
        menu.current?.openAt(event.clientX, event.clientY);
      }}
      onKeyDown={(event) => {
        const action = rowKeyAction(event, session);
        if (!action) return;
        event.preventDefault();
        if (action === "menu") menu.current?.openAt();
        else if (live) toast.push({ tone: "info", title: t("archive.liveLocked") });
        else onAction(session, action);
      }}
    >
      <div className="session-entry-line">
        {draft !== null ? (
          <input
            className="input session-entry-rename"
            value={draft}
            autoFocus
            maxLength={200}
            aria-label={t("archive.rename")}
            onChange={(event) => setDraft(event.target.value)}
            onBlur={() => void commitRename()}
            onKeyDown={(event) => {
              if (event.key === "Enter") event.currentTarget.blur();
              if (event.key === "Escape") setDraft(null);
            }}
          />
        ) : (
          <button
            type="button"
            data-session-row={session.id}
            className={active ? "session-item active" : "session-item"}
            onClick={onOpen}
          >
            <span className={live ? "session-item-mode is-live" : "session-item-mode"} aria-hidden>
              <Icon name={modeIcon(session.capture_mode)} size={14} />
            </span>
            <span className="session-item-copy">
              <strong title={session.title}>{label === "date" ? recentDay(session.started_at, t, true) : withoutTrailingDate(session.title)}</strong>
              <span>{label === "date" ? formatClock(session.duration_ms) : `${formatDate(session.started_at)} · ${formatClock(session.duration_ms)}`}</span>
            </span>
          </button>
        )}
        <SessionRowMenu
          ref={menu}
          session={session}
          live={live}
          busy={busy}
          folders={folders}
          onMove={move}
          onRename={() => setDraft(session.title)}
          onAction={(action) => onAction(session, action)}
        />
      </div>
    </div>
  );
}
