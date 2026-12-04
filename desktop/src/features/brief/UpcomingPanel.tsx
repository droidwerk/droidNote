import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../../shared/api/client";
import type { CalendarEvent, Upcoming } from "../../shared/api/types";
import { useI18n } from "../../shared/i18n";
import { bcp47 } from "../../shared/i18n/locales";
import { useFlag } from "../../shared/lib/useFlag";
import { Icon } from "../../shared/ui/Icon";
import { BriefCard } from "./BriefCard";
import { canOpenUpcomingRow } from "./briefRules";

const REFRESH_MS = 5 * 60_000;

interface UpcomingPanelProps {
  disabled?: boolean;
  onRecord: (event: CalendarEvent) => void;
  onOpenSession: (sessionId: string) => void;
  onConnect: () => void;
  onTasksChanged?: () => void;
  /** Chamado a cada carga com a lista de 36 h; lista vazia quando a carga falha. */
  onEvents?: (events: CalendarEvent[]) => void;
}

/** Próximas reuniões do calendário (ICS); a linha com pendências abre a lista do que ficou em aberto. */
export function UpcomingPanel({ disabled, onRecord, onOpenSession, onConnect, onTasksChanged, onEvents }: UpcomingPanelProps) {
  const { t, locale } = useI18n();
  const [data, setData] = useState<Upcoming | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [later, setLater] = useState<CalendarEvent | null>(null);
  const [folded, toggleFolded] = useFlag("droidnote.upcomingCollapsed");

  const onEventsRef = useRef(onEvents);
  onEventsRef.current = onEvents;

  const load = useCallback(async () => {
    try {
      const next = await api.upcoming(36);
      setData(next);
      onEventsRef.current?.(next.events);
    } catch {
      setData(null);
      onEventsRef.current?.([]);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  // Lista de 36 h vazia: olha 14 dias à frente uma vez para dizer quando é a próxima reunião.
  const quiet = Boolean(data?.configured && !data.error && !data.events.length);
  useEffect(() => {
    if (!quiet) {
      setLater(null);
      return;
    }
    let alive = true;
    api
      .upcoming(336)
      .then((ahead) => {
        if (alive) setLater(ahead.events[0] ?? null);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [quiet]);

  if (!data) return null;

  if (!data.configured) {
    return (
      <button data-tour="upcoming" type="button" className="upcoming-connect" onClick={onConnect} title={t("calendar.connectHint")}>
        <Icon name="calendar" size={16} />
        <span>
          <strong>{t("calendar.connectTitle")}</strong>
        </span>
        <Icon name="arrow" size={14} />
      </button>
    );
  }

  const tag = bcp47(locale);
  const time = (iso: string) => new Date(iso).toLocaleTimeString(tag, { hour: "2-digit", minute: "2-digit" });
  const day = (iso: string) => {
    const date = new Date(iso);
    const today = new Date();
    if (date.toDateString() === today.toDateString()) return t("calendar.today");
    const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1);
    if (date.toDateString() === tomorrow.toDateString()) return t("calendar.tomorrow");
    return date.toLocaleDateString(tag, { weekday: "short", day: "2-digit", month: "short" });
  };

  return (
    <section data-tour="upcoming" className={folded ? "upcoming panel is-folded" : "upcoming panel"}>
      <div className="panel-head">
        <div className="panel-title">
          <span className="eyebrow">
            <Icon name="calendar" size={13} />
          </span>
          <h2>{t("calendar.title")}</h2>
          {data.events.length ? <span className="panel-meta">{t("calendar.next36")}</span> : null}
        </div>
        <div className="summary-actions">
          {folded ? null : (
            <button type="button" className="tool-btn" onClick={() => void load()} title={t("calendar.refresh")}>
              <Icon name="refresh" size={14} />
            </button>
          )}
          <button
            type="button"
            className="tool-btn panel-fold"
            onClick={toggleFolded}
            title={folded ? t("calendar.expand") : t("calendar.collapse")}
            aria-label={folded ? t("calendar.expand") : t("calendar.collapse")}
            aria-expanded={!folded}
            aria-controls="upcoming-body"
          >
            <Icon name={folded ? "expand" : "collapse"} size={14} />
          </button>
        </div>
      </div>
      {folded ? null : (
        <div id="upcoming-body">
        {data.error ? <p className="upcoming-note">{t("calendar.error", { reason: t(`calendar.err_${errorKey(data.error)}`) })}</p> : null}
        {quiet ? (
          <p className="upcoming-note">
            {t("calendar.empty")}
            {later ? (
              <>
                <br />
                {t("calendar.nextLater", { when: `${day(later.start)}, ${time(later.start)}`, title: later.title || t("calendar.untitled") })}
              </>
            ) : null}
          </p>
        ) : null}
        <ol className="upcoming-list">
          {data.events.map((event) => {
            const key = `${event.uid}-${event.start}`;
            const canOpen = canOpenUpcomingRow(event.brief.pending.length);
            const expanded = canOpen && open === key;
            const now = Date.now();
            const live = Date.parse(event.start) <= now && Date.parse(event.end) > now;
            const related = event.brief.related.length;
            const main = (
              <>
                <span className="upcoming-when">
                  <small>{live ? t("calendar.now") : day(event.start)}</small>
                  <strong>{time(event.start)}</strong>
                </span>
                <span className="upcoming-copy">
                  <strong>{event.title || t("calendar.untitled")}</strong>
                  <small>
                    {event.attendees.length ? t("calendar.people", { count: event.attendees.length }) : t("calendar.noPeople")}
                    {related ? ` · ${t("calendar.related", { count: related })}` : ""}
                    {event.brief.pending.length ? ` · ${t("calendar.pendingCount", { count: event.brief.pending.length })}` : ""}
                  </small>
                </span>
              </>
            );
            return (
              <li key={key} className={expanded ? "upcoming-item is-open" : "upcoming-item"}>
                <div className="upcoming-row">
                  {canOpen ? (
                    <button type="button" className="upcoming-main" aria-expanded={expanded} onClick={() => setOpen(expanded ? null : key)}>
                      {main}
                    </button>
                  ) : (
                    <div className="upcoming-main">{main}</div>
                  )}
                  <button
                    type="button"
                    className="button button-ghost button-sm"
                    disabled={disabled}
                    onClick={() => onRecord(event)}
                  >
                    <span className="dot" />
                    {t("calendar.record")}
                  </button>
                </div>
                {expanded ? (
                  <div className="upcoming-brief">
                    <BriefCard brief={event.brief} compact pendingOnly onOpenSession={onOpenSession} onTasksChanged={onTasksChanged} />
                  </div>
                ) : null}
              </li>
            );
          })}
        </ol>
        </div>
      )}
    </section>
  );
}

function errorKey(error: string): string {
  if (error.startsWith("http_")) return "http";
  return ["unreachable", "not_ics", "too_large", "invalid_url"].includes(error) ? error : "unreachable";
}
