import { useEffect, useId, useMemo, useState } from "react";

import type { Session, SessionBulkAction, Tag } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { Icon } from "../../shared/ui/Icon";
import { GROUP_ROWS, openGroupKey, recentModel, type RecentGroup } from "./recentSeries.ts";
import { recentDay, SessionSidebarItem } from "./SessionSidebarItem";

/** De onde saiu a linha: a lista visível (para achar a vizinha depois de arquivar ou apagar) e o grupo dela. */
export interface RecentRowContext {
  visible: Session[];
  groupKey: string | null;
}

interface RecentSeriesProps {
  /** Conversas ativas, da mais nova para a mais antiga. */
  sessions: Session[];
  folders: Tag[];
  /** Conversa aberta na tela; null quando a tela não é a de uma conversa. */
  activeId: string | null;
  liveId: string | null;
  busyId: string | null;
  onOpen: (sessionId: string) => void;
  onMove: (sessionId: string, folderId: string | null) => Promise<void>;
  onRename: (sessionId: string, title: string) => Promise<void>;
  onAction: (session: Session, action: SessionBulkAction, context: RecentRowContext) => void;
  /** "Ver todas": abre Conversas com a busca vazia. */
  onSeeAll: () => void;
  /** "Mais N" de um grupo: abre Conversas (com o nome da série na busca, quando é série). */
  onMore: (group: RecentGroup<Session>) => void;
}

const chevron = (
  <svg className="recent-chevron-icon" viewBox="0 0 20 20" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d="m5.5 8 4.5 4.5L14.5 8" />
  </svg>
);

/** "Recentes" da barra lateral: reuniões que se repetem ficam juntas; sem nenhuma série, a lista é simples. */
export function RecentSeries({ sessions, folders, activeId, liveId, busyId, onOpen, onMove, onRename, onAction, onSeeAll, onMore }: RecentSeriesProps) {
  const t = useT();
  const baseId = useId();
  const { flat, groups } = useMemo(() => recentModel(sessions), [sessions]);
  // "" = ainda ninguém escolheu (vale a regra openGroupKey); null = a pessoa fechou todos.
  const [chosen, setChosen] = useState<string | null>("");
  const openKey = chosen === null ? null : groups.some((group) => group.key === chosen) ? chosen : openGroupKey(groups, activeId);

  // Abrir uma conversa por qualquer caminho abre o grupo dela.
  useEffect(() => {
    if (!activeId) return;
    const holder = recentModel(sessions).groups.find((group) => group.sessions.some((session) => session.id === activeId));
    if (holder) setChosen(holder.key);
    // Só a troca de conversa abre o grupo; renomear não mexe em qual está aberto.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId]);

  const row = (session: Session, context: RecentRowContext, label: "title" | "date") => (
    <SessionSidebarItem
      key={session.id}
      session={session}
      label={label}
      folders={folders}
      live={session.id === liveId}
      busy={session.id === busyId}
      active={session.id === activeId}
      onOpen={() => onOpen(session.id)}
      onMove={onMove}
      onRename={onRename}
      onAction={(item, action) => onAction(item, action, context)}
    />
  );

  return (
    <div data-tour="recent" className="sidebar-section">
      <div className="sidebar-heading">
        <span>{t("nav.recent")}</span>
        {sessions.length > 0 ? (
          <button type="button" className="sidebar-heading-link" aria-label={t("recent.seeAllLabel", { count: sessions.length })} onClick={onSeeAll}>
            {t("nav.seeAll", { count: sessions.length })}
          </button>
        ) : null}
      </div>
      <div className="session-list">
        {sessions.length === 0 ? <div className="empty-block">{t("nav.emptySessions")}</div> : null}
        {flat ? flat.map((session) => row(session, { visible: flat, groupKey: null }, "title")) : null}
        {groups.map((group, index) => {
          const series = group.kind === "series";
          const name = series ? group.title : t("recent.oneOff");
          const newest = group.sessions[0]!;
          const open = group.key === openKey;
          const current = activeId !== null && group.sessions.some((session) => session.id === activeId);
          const listId = `${baseId}-${index}`;
          const visible = group.sessions.slice(0, GROUP_ROWS);
          const rest = group.sessions.length - visible.length;
          const copy = (
            <span className="session-item-copy">
              <strong title={name}>{name}</strong>
              <span>
                {t("recent.count", { count: group.sessions.length })}
                {" · "}
                {recentDay(newest.started_at, t, false)}
              </span>
            </span>
          );
          const toggle = () => setChosen(open ? null : group.key);
          return (
            <div className="recent-group" data-recent-group={group.key} key={group.key}>
              <div className="session-entry-line">
                {series ? (
                  <>
                    {/* O nome abre a gravação mais nova; a seta só mostra as datas. */}
                    <button
                      type="button"
                      className={current ? "session-item active" : "session-item"}
                      aria-current={current ? "true" : undefined}
                      onClick={() => {
                        setChosen(group.key);
                        onOpen(newest.id);
                      }}
                    >
                      <span className="session-item-mode" aria-hidden>
                        <Icon name="repeat" size={14} />
                      </span>
                      {copy}
                    </button>
                    <button
                      type="button"
                      className="sidebar-more recent-chevron"
                      aria-expanded={open}
                      aria-controls={listId}
                      aria-label={t("recent.showDates", { title: name })}
                      title={t("recent.showDates", { title: name })}
                      onClick={toggle}
                    >
                      {chevron}
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className={current ? "session-item active" : "session-item"}
                    aria-current={current ? "true" : undefined}
                    aria-expanded={open}
                    aria-controls={listId}
                    onClick={toggle}
                  >
                    <span className="session-item-mode" aria-hidden>
                      <Icon name="meeting" size={14} />
                    </span>
                    {copy}
                    <span className="sidebar-more recent-chevron" aria-hidden>
                      {chevron}
                    </span>
                  </button>
                )}
              </div>
              <div id={listId} className="recent-sub" hidden={!open}>
                {open ? visible.map((session) => row(session, { visible, groupKey: group.key }, series ? "date" : "title")) : null}
                {open && rest > 0 ? (
                  // ponytail: a busca de Conversas casa um trecho do título; uma gravação da série com outro nome
                  // não entra no resultado. Subida: filtro por chave da série (seriesKey) dentro de LibraryPage.
                  <button type="button" className="recent-more" aria-label={t("recent.moreLabel", { count: rest, title: name })} onClick={() => onMore(group)}>
                    {t("recent.more", { count: rest })}
                  </button>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
