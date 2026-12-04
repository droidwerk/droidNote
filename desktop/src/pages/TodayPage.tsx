import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";

import { UpcomingPanel } from "../features/brief/UpcomingPanel";
import { RecordButton } from "../features/today/RecordButton";
import { lastConversations, recordStart, soonEvent, todayPanels, todayTasks } from "../features/today/todayRules.ts";
import { TourButton } from "../features/onboarding/Tour";
import { useMicName } from "../features/tasks/useMicName";
import { api } from "../shared/api/client";
import type { CalendarEvent, CaptureMode, CaptureState, Session, TaskItem } from "../shared/api/types";
import { bcp47, useI18n } from "../shared/i18n";
import { formatClock, formatDate, withoutTrailingDate } from "../shared/lib/format";
import { Icon } from "../shared/ui/Icon";
import { useToast } from "../shared/ui/Toast";
import { anchoredDue } from "./TasksPage";
import "../features/today/today.css";

interface TodayPageProps {
  capture: CaptureState;
  busy: boolean;
  pending: "start" | "stop" | null;
  captureMode: CaptureMode;
  onCaptureModeChange: (mode: CaptureMode) => void;
  /** O `toggle` do App: começa a gravar e abre a tela da gravação. */
  onStart: (args: { mode: CaptureMode; title?: string; planned_end?: string }) => void;
  onPrepare: () => void;
  onOpenLive: () => void;
  /** Lista ativa, da mais nova para a mais antiga. */
  sessions: Session[];
  /** Sessão sendo gravada agora: fica fora de "Últimas conversas". */
  liveSessionId: string | null;
  tasksRevision: number;
  onTasksChanged: () => void;
  onOpenSession: (sessionId: string) => void;
  onOpenTasks: () => void;
  onOpenLibrary: () => void;
  onConnectCalendar: () => void;
  onRecordEvent: (event: CalendarEvent) => void;
}

/** Tela inicial: o que há para hoje. Próximas reuniões, tarefas abertas e as últimas conversas. */
export function TodayPage({
  capture,
  busy,
  pending,
  captureMode,
  onCaptureModeChange,
  onStart,
  onPrepare,
  onOpenLive,
  sessions,
  liveSessionId,
  tasksRevision,
  onTasksChanged,
  onOpenSession,
  onOpenTasks,
  onOpenLibrary,
  onConnectCalendar,
  onRecordEvent,
}: TodayPageProps) {
  const { locale, t } = useI18n();
  const lang = bcp47(locale);
  const toast = useToast();
  const mic = useMicName();
  // null: ainda não respondeu, ou o último pedido falhou (sem linha e sem "Ver todas").
  const [open, setOpen] = useState<TaskItem[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [ticking, setTicking] = useState<string | null>(null);
  const tasksTitleId = useId();
  const tasksLinkId = useId();
  const recentTitleId = useId();
  const recentLinkId = useId();
  const tasksPanel = useRef<HTMLElement>(null);
  const pageTitle = useRef<HTMLHeadingElement>(null);
  /** Posição da linha que acabou de sair: o foco vai para quem ocupa o lugar dela. */
  const focusAfter = useRef<number | null>(null);
  // Agenda de 36 h que o painel de reuniões já carregou: "Gravar agora" lê daqui, sem um segundo pedido.
  const events = useRef<CalendarEvent[]>([]);
  // Relógio da linha sob o botão. Sem timer: renova ao montar, a cada carga da agenda e quando a janela volta ao foco.
  const [now, setNow] = useState(() => Date.now());
  const onEvents = useCallback((list: CalendarEvent[]) => {
    events.current = list;
    setNow(Date.now());
  }, []);
  useEffect(() => {
    const refresh = () => setNow(Date.now());
    window.addEventListener("focus", refresh);
    return () => window.removeEventListener("focus", refresh);
  }, []);

  useEffect(() => {
    let alive = true;
    api
      .tasks("open")
      .then((items) => {
        if (!alive) return;
        setOpen(items);
        setFailed(false);
      })
      .catch(() => {
        if (!alive) return;
        // As linhas somem: o foco que estava no painel vai para o título, nunca para o body.
        if (tasksPanel.current?.contains(document.activeElement)) focusAfter.current = 0;
        setOpen(null);
        setFailed(true);
      });
    return () => {
      alive = false;
    };
  }, [tasksRevision]);

  const loading = !failed && (open === null || mic === undefined);
  const tasks = open && mic !== undefined ? todayTasks(open, mic, t("common.you")) : null;
  const panels = todayPanels(sessions.length, tasks ? tasks.total : null);
  const recent = lastConversations(sessions, liveSessionId);

  useLayoutEffect(() => {
    const index = focusAfter.current;
    if (index === null) return;
    focusAfter.current = null;
    const panel = tasksPanel.current;
    // Última tarefa de uma pasta sem conversa: o painel sai da tela e o foco vai para o título da página.
    if (!panel) return pageTitle.current?.focus();
    const boxes = panel.querySelectorAll<HTMLElement>(".task-check");
    const target = boxes[index] ?? boxes[index - 1] ?? panel.querySelector<HTMLElement>(".today-all") ?? panel.querySelector<HTMLElement>("h2");
    target?.focus();
  });

  const tick = async (task: TaskItem, index: number) => {
    if (ticking) return;
    setTicking(task.id);
    try {
      await api.updateTask(task.id, { done: true });
      focusAfter.current = index;
      setOpen((current) => current?.filter((item) => item.id !== task.id) ?? null);
      onTasksChanged();
    } catch {
      // A linha fica, a caixa volta a ficar vazia e o foco continua nela.
      toast.push({ tone: "error", title: t("settings.saveFail") });
    }
    setTicking(null);
  };

  const today = new Date().toLocaleDateString(lang, { weekday: "long", day: "numeric", month: "long" });
  const hinted = recordStart(captureMode, soonEvent(events.current, now)).title;
  const hint = hinted ? `${t(`live.${captureMode}`)} · ${t("today.startsAs", { title: hinted })}` : t(`live.${captureMode}`);

  return (
    <div className="page today-page">
      <header className="page-head">
        <div className="page-head-copy">
          <h1 ref={pageTitle} tabIndex={-1}>
            {t("nav.today")}
          </h1>
          <p className="muted today-date">{today}</p>
        </div>
        <div className="page-actions">
          <RecordButton
            recording={capture.recording}
            busy={busy}
            pending={pending}
            mode={captureMode}
            hint={hint}
            onModeChange={onCaptureModeChange}
            // A reunião é escolhida no clique, com o relógio do clique; a linha de dica pode estar até 5 min atrás.
            onStart={() => onStart(recordStart(captureMode, soonEvent(events.current, Date.now())))}
            onPrepare={onPrepare}
            onOpenLive={onOpenLive}
          />
          <TourButton chapter="hoje" />
        </div>
      </header>

      <div className="today-wrap">
        <div className="today-grid">
          <div className="today-meetings">
            <UpcomingPanel
              disabled={busy || pending !== null || capture.recording}
              onRecord={onRecordEvent}
              onOpenSession={onOpenSession}
              onConnect={onConnectCalendar}
              onTasksChanged={onTasksChanged}
              onEvents={onEvents}
            />
          </div>

          {panels.tasks ? (
            <section
              ref={tasksPanel}
              data-tour="today-tasks"
              className="panel today-panel today-tasks"
              aria-labelledby={tasksTitleId}
              aria-busy={loading || undefined}
            >
              <div className="panel-head">
                {/* Carregando: o título guarda o lugar sem aparecer, para não trocar de texto quando a resposta chega. */}
                <h2 id={tasksTitleId} tabIndex={-1} style={loading ? { visibility: "hidden" } : undefined}>
                  {tasks?.mine ? t("today.myTasks") : t("today.openTasks")}
                </h2>
                {tasks && tasks.total > 0 ? (
                  <button
                    type="button"
                    id={tasksLinkId}
                    className="text-link today-all"
                    aria-labelledby={`${tasksLinkId} ${tasksTitleId}`}
                    onClick={onOpenTasks}
                  >
                    {t("nav.seeAll", { count: tasks.total })}
                  </button>
                ) : null}
              </div>
              {/* Pedido que falhou: sem linha e sem texto. "Nada pendente." diria o que o app não sabe. */}
              {tasks && tasks.items.length === 0 ? <p className="today-empty">{t("tasks.emptyOpen")}</p> : null}
              {tasks && tasks.items.length > 0 ? (
                <ul className="task-list">
                  {tasks.items.map((task, index) => (
                    <li key={task.id} className="task-row today-task">
                      <button
                        type="button"
                        className="task-check"
                        role="checkbox"
                        aria-checked={ticking === task.id}
                        aria-label={task.text}
                        onClick={() => void tick(task, index)}
                      >
                        {ticking === task.id ? <Icon name="check" size={13} /> : null}
                      </button>
                      <div className="today-task-copy">
                        <span className="task-text">{task.text}</span>
                        {(task.session_id && task.session_title) || task.due ? (
                          <small className="today-task-meta">
                            {task.session_id && task.session_title ? (
                              <button type="button" className="today-task-link" onClick={() => onOpenSession(task.session_id as string)}>
                                {withoutTrailingDate(task.session_title)}
                              </button>
                            ) : null}
                            {task.session_id && task.session_title && task.due ? <span aria-hidden> · </span> : null}
                            {task.due ? <span title={task.due}>{anchoredDue(task.due, task.session_started_at, lang)}</span> : null}
                          </small>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : null}
            </section>
          ) : null}

          {panels.recent ? (
            <section data-tour="today-recent" className="panel today-panel today-recent" aria-labelledby={recentTitleId}>
              <div className="panel-head">
                <h2 id={recentTitleId}>{t("today.lastSessions")}</h2>
                <button
                  type="button"
                  id={recentLinkId}
                  className="text-link today-all"
                  aria-labelledby={`${recentLinkId} ${recentTitleId}`}
                  onClick={onOpenLibrary}
                >
                  {t("nav.seeAll", { count: sessions.length })}
                </button>
              </div>
              <ul className="today-rows">
                {recent.map((session) => (
                  <li key={session.id}>
                    <button type="button" className="today-row" onClick={() => onOpenSession(session.id)}>
                      <strong title={session.title}>{withoutTrailingDate(session.title)}</strong>
                      <small>
                        {formatDate(session.started_at)} · {formatClock(session.duration_ms)}
                      </small>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      </div>
    </div>
  );
}
