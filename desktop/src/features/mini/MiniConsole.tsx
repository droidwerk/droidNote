import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";

import { api, openTranscriptSocket, setBackend } from "../../shared/api/client";
import type { Brief, CaptureState, IdleAlertKind } from "../../shared/api/types";
import { useI18n } from "../../shared/i18n";
import { closePanelWindow, dragMiniWindow, focusMainWindow, idleKind, openPanelWindow, resizeMiniWindow, setMiniFocus, surfaceMini } from "../../shared/lib/miniWindow";
import { clusterToken, voiceName } from "../../shared/lib/voices";
import { activeElapsedMs } from "../../shared/lib/format";
import { Icon, type IconName } from "../../shared/ui/Icon";
import { MEETING_DETECTION_ENABLED } from "../meeting/MeetingBanner";
import { copyConsent } from "../consent/consent";
import { AdvisorBalloon } from "../advisor/AdvisorBalloon";
import { AdvisorList } from "../advisor/AdvisorList";
import { LiveAsk } from "../advisor/LiveAsk";
import { availableFrom, capsuleComments, inCapsule, modeFrom, NEED_LINE, shownMode, type AdvisorMode } from "../advisor/advisorRules";
import { useAdvisorComments } from "../advisor/useAdvisorComments";

interface Line {
  id: string;
  text: string;
  cluster: string | null;
  name: string | null;
}

type Pane = "live" | "ask" | "context";
type Marker = "decision" | "task" | "important" | "question";
/** bubble = só a bolha; record = cartão "Gravar" (clique parado); panel = mini painel. */
type View = "bubble" | "record" | "panel";
type AlertKind = IdleAlertKind;

const MARKERS: { id: Marker; icon: IconName }[] = [
  { id: "decision", icon: "check" },
  { id: "task", icon: "tasks" },
  { id: "important", icon: "spark" },
  { id: "question", icon: "chat" },
];
const TAIL = 8;
const MEETING_CARD_MS = 20_000;
/** Fim do evento: sem resposta nesse prazo o backend encerra (deadline_s do WS manda). */
const EVENT_END_WAIT_S = 120;
const IN_TAURI = "__TAURI_INTERNALS__" in window;
/** Duração do morph da cápsula; igual a --morph em workflow.css. */
const MORPH_MS = 260;
/** Altura da linha da cápsula; igual ao grid-template-rows de .cap-shell. */
const CAP_ROW = 32;

/** Bolha flutuante: mostra se grava, pergunta quando precisa e cresce até o mini painel. */
export function MiniConsole() {
  const { t, locale } = useI18n();
  const [ready, setReady] = useState(false);
  const [capture, setCapture] = useState<CaptureState | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [note, setNote] = useState("");
  const [flash, setFlash] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<View>("bubble");
  const [meeting, setMeeting] = useState<string | null>(null);
  // Com a janela principal à vista a bolha fica escondida e o aviso de reunião é dela.
  const [visible, setVisible] = useState(!IN_TAURI);
  const [alert, setAlert] = useState<AlertKind | null>(null);
  // Prazo da pergunta (epoch ms) e duração total, para a barra regressiva.
  const [deadline, setDeadline] = useState<{ at: number; total: number } | null>(null);
  const alertRef = useRef<AlertKind | null>(null);
  alertRef.current = alert;
  // Gravação que a agenda começou sozinha: o painel mostra o botão do aviso aos participantes.
  const [calendarStart, setCalendarStart] = useState(false);
  const visibleRef = useRef(visible);
  visibleRef.current = visible;
  const [marksOpen, setMarksOpen] = useState(false);
  const [marked, setMarked] = useState("");
  const [pane, setPane] = useState<Pane>("live");
  const [brief, setBrief] = useState<Brief | null>(null);
  // Modo do Conselheiro: vem do hello e do evento "advisor"; sem o campo, desligado.
  const [advisorMode, setAdvisorMode] = useState<AdvisorMode>("off");
  const advisorShown = shownMode(advisorMode, true);
  const advisorLive = useAdvisorComments(advisorShown, capture?.recording ? capture.session_id ?? null : null);
  const advisorOnEvent = advisorLive.onEvent;
  // A bolha fica sobre a chamada: só os tipos de inCapsule entram aqui (cartão, lista e contagem).
  const advisor = {
    ...advisorLive,
    comments: capsuleComments(advisorLive.comments),
    balloon: advisorLive.balloon && inCapsule(advisorLive.balloon.kind) ? advisorLive.balloon : null,
  };
  const tail = useRef<HTMLOListElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const bubble = useRef<HTMLButtonElement>(null);
  const shell = useRef<HTMLDivElement>(null);
  // Nível do áudio vai direto na variável CSS da cápsula: sem render a cada evento monitor.
  const setLevel = (value: number) => shell.current?.style.setProperty("--level", value.toFixed(2));
  const press = useRef<{ x: number; y: number; dragged: boolean } | null>(null);
  const markBtn = useRef<HTMLButtonElement>(null);
  const elapsed = useElapsed(capture?.recording ? capture : null);

  useEffect(() => {
    document.documentElement.classList.add("is-mini");
    let cancelled = false;
    void (async () => {
      if (IN_TAURI) {
        const { invoke } = await import("@tauri-apps/api/core");
        setBackend(await invoke<{ url: string; token: string }>("get_backend"));
      }
      if (cancelled) return;
      try {
        setCapture(await api.captureState());
      } catch {
        /* backend ainda subindo */
      }
      setReady(true);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // A janela segue o tamanho final da cápsula, presa no canto: cresce antes da animação e só encolhe depois dela.
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return undefined;
    let last = { w: 0, h: 0 };
    let timer = 0;
    const resize = (size: { w: number; h: number }) => void resizeMiniWindow(size.w, size.h).catch(() => undefined);
    const fit = () => {
      // Painel aberto: ele ocupa a janela, e o tamanho vem de openPanelWindow ou da borda puxada.
      if (el.querySelector(".bubble-panel")) {
        last = { w: el.offsetWidth, h: el.offsetHeight };
        window.clearTimeout(timer);
        return;
      }
      const target = capsuleTarget(el);
      const grown = { w: Math.max(target.w, last.w), h: Math.max(target.h, last.h) };
      if (grown.w !== last.w || grown.h !== last.h) resize(grown);
      last = grown;
      window.clearTimeout(timer);
      if (target.w === grown.w && target.h === grown.h) return;
      timer = window.setTimeout(() => {
        last = target;
        resize(target);
      }, MORPH_MS + 40);
    };
    const observer = new ResizeObserver(fit);
    observer.observe(el);
    return () => {
      observer.disconnect();
      window.clearTimeout(timer);
    };
  }, []);

  // O Rust também mostra/esconde; aqui repetimos para não depender da janela principal acordada.
  useEffect(() => {
    if (!IN_TAURI) return undefined;
    const offs: (() => void)[] = [];
    let dead = false;
    void (async () => {
      const [{ listen }, { getCurrentWindow, Window }] = await Promise.all([
        import("@tauri-apps/api/event"),
        import("@tauri-apps/api/window"),
      ]);
      const self = getCurrentWindow();
      const apply = (state: string) => {
        if (state === "minimized" || state === "hidden") {
          setVisible(true);
          void self.show();
        } else if (alertRef.current && (state === "restored" || state === "shown")) {
          // Pergunta pendente: a bolha continua à frente até alguém responder.
          setVisible(false);
          void surfaceMini();
        } else if (state === "restored" || state === "shown") {
          setVisible(false);
          setView("bubble");
          void self.hide();
          void setMiniFocus(false);
        }
      };
      offs.push(await listen<{ state: string }>("main-window-state", (event) => apply(event.payload?.state ?? "")));
      offs.push(
        await listen("mini-open-panel", () => {
          setView("panel");
          void setMiniFocus(true);
        }),
      );
      if (dead) offs.forEach((off) => off());
      const main = await Window.getByLabel("main");
      if (main && !dead) apply((await main.isMinimized()) || !(await main.isVisible()) ? "minimized" : "shown");
    })();
    return () => {
      dead = true;
      offs.forEach((off) => off());
    };
  }, []);

  useEffect(() => {
    if (!ready) return undefined;
    return openTranscriptSocket((event) => {
      advisorOnEvent(event);
      if (event.type === "capture" || event.type === "hello") {
        setCapture((current) => ({
          ...(current ?? { mic_only: false, warning: null }),
          recording: Boolean(event.recording),
          paused: Boolean(event.paused),
          paused_ms: typeof event.paused_ms === "number" ? event.paused_ms : 0,
          paused_at: typeof event.paused_at === "string" ? event.paused_at : null,
          session_id: typeof event.session_id === "string" ? event.session_id : current?.session_id ?? null,
          started_at: typeof event.started_at === "string" ? event.started_at : null,
        }) as CaptureState);
        if (!event.recording || event.paused) setLevel(0);
        if (!event.recording) {
          setCalendarStart(false);
          setAlert(null);
          setDeadline(null);
          setView((current) => (current === "panel" ? "bubble" : current));
        }
        if (event.recording) setMeeting(null);
      }
      if (event.type === "hello") {
        // Reconexão sem pergunta pendente limpa o cartão antigo.
        const pending = event.idle_alert && typeof event.idle_alert === "object" ? (event.idle_alert as { kind?: unknown; deadline_s?: unknown }) : null;
        setAlert(pending ? idleKind(pending.kind) : null);
        setDeadline(pending ? toDeadline(idleKind(pending.kind), pending.deadline_s) : null);
        const advisor = event.advisor && typeof event.advisor === "object" ? (event.advisor as { mode?: unknown }) : null;
        setAdvisorMode(modeFrom(advisor?.mode));
      }
      if (event.type === "advisor" && "mode" in event) setAdvisorMode(modeFrom(event.mode));
      if (event.type === "monitor" && typeof event.rms === "number") {
        if (document.hidden) return;
        // raiz comprime a faixa: fala normal enche as barras sem saturar.
        setLevel(Math.min(1, Math.sqrt(event.rms) * 2.5));
      }
      if (event.type === "meeting") {
        // "Gravar" também manda detected antes de começar: só "Perguntar" abre o cartão.
        if (event.status === "detected" && event.mode === "ask") setMeeting(typeof event.app === "string" ? event.app : "");
        else if (event.status === "dismissed" || event.status === "auto-started") setMeeting(null);
      }
      if (event.type === "calendar" && event.status === "auto-started") setCalendarStart(true);
      if (event.type === "idle_alert") {
        const asked = event.status === "asked";
        setAlert(asked ? idleKind(event.kind) : null);
        setDeadline(asked ? toDeadline(idleKind(event.kind), event.deadline_s) : null);
      }
      if (event.type === "segment" && event.segment && typeof event.segment === "object") {
        const segment = event.segment as { id?: string; text?: string; speaker_cluster?: string | null; speaker_name?: string | null };
        if (segment.text) {
          const next: Line = {
            id: segment.id ?? `${Date.now()}`,
            text: segment.text,
            cluster: segment.speaker_cluster ?? null,
            name: segment.speaker_name ?? null,
          };
          setLines((current) => [...current.filter((item) => item.id !== next.id), next].slice(-TAIL));
        }
      }
    });
  }, [ready, advisorOnEvent]);

  // Toda pergunta traz a bolha à frente (desminimiza, mostra, reafirma topmost); respondida, volta ao normal.
  // Só esconde na passagem pergunta -> nada: no mount a bolha pode já estar à vista pelo Rust.
  const prevAlert = useRef<AlertKind | null>(null);
  useEffect(() => {
    const was = prevAlert.current;
    prevAlert.current = alert;
    if (!IN_TAURI) return;
    if (alert) {
      void surfaceMini();
      return;
    }
    if (!was || visibleRef.current) return;
    void import("@tauri-apps/api/window").then(({ getCurrentWindow }) => getCurrentWindow().hide()).catch(() => undefined);
  }, [alert]);

  const now = useNow(deadline !== null);
  const left = deadline ? Math.max(0, Math.ceil((deadline.at - now) / 1000)) : 0;

  const recording = Boolean(capture?.recording);
  const paused = recording && Boolean(capture?.paused);
  const sessionId = capture?.session_id ?? null;
  // O balão nunca levanta a bolha nem pega o teclado: só aparece se ela já está à vista.
  const card = alert ? "alert" : recording && advisor.balloon && view !== "panel" ? "advisor" : MEETING_DETECTION_ENABLED && meeting !== null && visible && !recording ? "meeting" : view !== "bubble" && !recording ? "record" : null;
  const panel = view === "panel" && recording && !alert;
  useEffect(() => {
    if (!panel) return undefined;
    void openPanelWindow();
    return () => void closePanelWindow();
  }, [panel]);
  // "Ver comentários: N" na linha da cápsula: há comentários e nenhum balão à vista.
  const advisorCount = recording && !advisor.balloon && (advisorShown === "auto" || advisorShown === "quiet") ? advisor.comments.length : 0;
  const openComments = () => {
    setPane("ask");
    setView("panel");
    void setMiniFocus(true);
  };

  // Cartão de reunião some em 20 s, como o aviso da janela principal; só conta com a bolha à vista.
  const meetingShown = card === "meeting";
  useEffect(() => {
    if (!meetingShown) return undefined;
    const timer = window.setTimeout(() => {
      setMeeting(null);
      void api.dismissMeeting().catch(() => undefined);
    }, MEETING_CARD_MS);
    return () => window.clearTimeout(timer);
  }, [meetingShown, meeting]);

  useEffect(() => {
    if (!sessionId) {
      setBrief(null);
      return;
    }
    setLines([]);
    setMarked("");
    void api.brief({ sessionId }).then(setBrief).catch(() => setBrief(null));
  }, [sessionId]);

  useEffect(() => {
    tail.current?.lastElementChild?.scrollIntoView({ block: "nearest" });
  }, [lines, panel, pane]);

  // Foco segue a vista: painel na aba ativa, cartão no primeiro botão, recolher volta à bolha.
  const shown = panel ? "panel" : card ?? "bubble";
  const previous = useRef(shown);
  useEffect(() => {
    const was = previous.current;
    previous.current = shown;
    if (was === shown) return;
    const root = box.current;
    if (shown === "panel") root?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]')?.focus();
    else if (shown === "record") root?.querySelector<HTMLElement>(".cap-body-in .cap-btn.is-primary")?.focus();
    // O painel some do DOM antes daqui: o foco cai no body e volta para a bolha.
    else if (shown === "bubble" && (document.activeElement === document.body || root?.contains(document.activeElement))) bubble.current?.focus();
  }, [shown]);

  const collapse = () => {
    setView("bubble");
    setMarksOpen(false);
  };

  // Lista de marcadores: abre no primeiro; ao escolher ou Esc, o foco volta para "Marcar".
  useEffect(() => {
    if (marksOpen) box.current?.querySelector<HTMLElement>("#bubble-marks button")?.focus();
  }, [marksOpen]);
  const closeMarks = () => {
    setMarksOpen(false);
    markBtn.current?.focus();
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (marksOpen) closeMarks();
      else if (view !== "bubble") collapse();
      else return;
      event.preventDefault();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  });

  const nameOf = (cluster: string | null, name: string | null) => name ?? (cluster ? voiceName(cluster) : "");

  const blink = (key: string) => {
    setFlash(key);
    window.setTimeout(() => setFlash((current) => (current === key ? null : current)), 900);
  };

  const saveNote = async (text: string, key = "note", kind: Marker | null = null) => {
    const cleaned = text.trim();
    if (!cleaned || !sessionId || !recording) return;
    await api.addNote(sessionId, cleaned, null, kind);
    blink(key);
  };

  const mark = async (marker: Marker) => {
    // Com texto digitado, ele vira a anotação com esse tipo; sem texto, marca o momento.
    const text = note.trim() || t(`mini.markerMoment_${marker}`);
    await saveNote(text, marker, marker);
    setNote("");
    closeMarks();
    setMarked(t("mini.marked", { marker: t(`mini.marker_${marker}`), time: formatTimecode(elapsed) }));
  };

  const run = async (action: () => Promise<CaptureState | unknown>) => {
    if (busy) return;
    setBusy(true);
    try {
      const result = await action();
      if (result && typeof result === "object" && "recording" in result) setCapture(result as CaptureState);
    } catch {
      /* o estado real chega pelo WS */
    } finally {
      setBusy(false);
    }
  };

  const record = (title?: string) => {
    setMeeting(null);
    setView("bubble");
    void run(() => api.startCapture({ capture_mode: "meeting", title }));
  };
  const end = () => {
    setAlert(null);
    setDeadline(null);
    collapse();
    void run(() => api.stopCapture());
  };

  const onBubble = () => {
    if (press.current?.dragged) return;
    void setMiniFocus(true);
    if (card === "alert" || card === "meeting") {
      box.current?.querySelector<HTMLElement>(".cap-body-in .cap-btn")?.focus();
      return;
    }
    if (recording && (card === "advisor" || advisorCount)) setPane("ask");
    setView((current) => (recording ? "panel" : current === "record" ? "bubble" : "record"));
  };

  const look = alert ? (alert === "event_end" ? "is-end" : "is-ask") : paused ? "is-paused" : recording ? "is-rec" : "is-idle";
  const bubbleLabel = alert
    ? t(alert === "event_end" ? "mini.bubbleAskEventEnd" : "mini.bubbleAsk")
    : paused
      ? t("mini.bubblePaused")
      : recording
        ? t("mini.bubbleRec", { minutes: formatMinutes(locale, Math.max(1, Math.floor(elapsed / 60_000))) }) +
          (advisorCount ? `. ${t("advisor.seeCount", { count: advisorCount })}` : "")
        : t(card === "record" ? "mini.bubbleIdleClose" : "mini.bubbleIdle");

  const cardBody =
    card === "advisor" && advisor.balloon ? (
      <div className="cap-body-in">
        <AdvisorBalloon comment={advisor.balloon} where="capsule" onDismiss={advisor.dismiss} onOpen={openComments} />
      </div>
    ) : card === "record" ? (
      <div className="cap-body-in" role="group" aria-labelledby="bubble-record-title">
        <div className="cap-card-top">
          <strong id="bubble-record-title">{t("mini.idleTitle")}</strong>
          <button type="button" className="mini-icon" aria-label={t("mini.close")} title={t("mini.close")} onClick={collapse}>
            <Icon name="close" size={14} />
          </button>
        </div>
        <button type="button" className="cap-btn is-primary" disabled={busy} onClick={() => record()}>
          {t("mini.record")}
        </button>
      </div>
    ) : card === "meeting" ? (
      <div className="cap-body-in" role="group" aria-labelledby="bubble-meeting-title">
        <div>
          <strong id="bubble-meeting-title">{t("mini.meetingTitle")}</strong>
          {meeting ? <p>{t("mini.meetingLine", { app: meeting })}</p> : null}
        </div>
        <div className="cap-acts is-two">
          <button
            type="button"
            className="cap-btn is-primary"
            disabled={busy}
            onClick={() =>
              record(
                meeting
                  ? `${meeting} · ${new Date().toLocaleString(document.documentElement.lang || undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}`
                  : undefined,
              )
            }
          >
            {t("mini.record")}
          </button>
          <button
            type="button"
            className="cap-btn"
            onClick={() => {
              setMeeting(null);
              void api.dismissMeeting().catch(() => undefined);
            }}
          >
            {t("mini.notNow")}
          </button>
        </div>
      </div>
    ) : card === "alert" ? (
      <div className="cap-body-in" role="group" aria-labelledby="bubble-alert-title" aria-describedby="bubble-alert-line">
        <div>
          <strong id="bubble-alert-title">{alert === "event_end" ? t("mini.alertEventEndTitle") : t("mini.alertTitle")}</strong>
          <p id="bubble-alert-line">
            {alert === "event_end"
              ? t("mini.alertEventEnd", { minutes: formatMinutes(locale, Math.max(1, Math.round((deadline?.total ?? EVENT_END_WAIT_S) / 60))) })
              : alert === "music" ? t("mini.alertMusic") : t("mini.alertSilence")}
          </p>
        </div>
        {deadline ? (
          <div
            className="cap-count"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={deadline.total}
            aria-valuenow={left}
            aria-label={t("mini.alertCountdown", { seconds: left })}
            title={t("mini.alertCountdown", { seconds: left })}
          >
            <i style={{ transform: `scaleX(${left / deadline.total})` }} />
          </div>
        ) : null}
        <div className="cap-acts">
          <button
            type="button"
            className="cap-btn is-primary"
            disabled={busy}
            onClick={() => {
              setAlert(null);
              setDeadline(null);
              void run(() => api.dismissIdleAlert());
            }}
          >
            {alert === "event_end" ? t("mini.alertKeepRecording") : t("mini.alertContinue")}
          </button>
          <button type="button" className="cap-btn" disabled={busy} onClick={end}>
            {t("mini.alertEnd")}
          </button>
        </div>
      </div>
    ) : null;

  return (
    <div className="bubble-box" ref={box}>
      {panel ? (
        <div className={paused ? "mini is-expanded bubble-panel" : "mini is-expanded is-live bubble-panel"} role="group" aria-label={t("mini.panelAria")}>
          <header className="mini-head" onPointerDown={(event) => !(event.target as HTMLElement).closest("button") && void dragMiniWindow()}>
            <span className="state-led" aria-hidden />
            <span className="mini-state">{paused ? t("mini.paused") : t("mini.recording")}</span>
            <span className="mini-clock">{formatTimecode(elapsed)}</span>
            {calendarStart ? (
              <button
                type="button"
                className="mini-icon"
                title={t("consent.copyHint")}
                aria-label={t("consent.copyHint")}
                onClick={() => void copyConsent(t).then((ok) => ok && blink("consent"))}
              >
                <Icon name={flash === "consent" ? "check" : "shield"} size={14} />
              </button>
            ) : null}
            <button type="button" className="mini-icon" title={t("mini.openMain")} aria-label={t("mini.openMain")} onClick={() => void focusMainWindow()}>
              <Icon name="export" size={14} />
            </button>
            <button type="button" className="button button-ghost button-sm" onClick={collapse}>
              {t("mini.collapse")}
            </button>
          </header>
          {advisor.balloon ? (
            <AdvisorBalloon comment={advisor.balloon} where="capsule" onDismiss={advisor.dismiss} onOpen={() => setPane("ask")} />
          ) : null}
          <nav className="mini-tabs" role="tablist" aria-label={t("mini.tabsAria")}>
            {(["live", "ask", "context"] as const).map((id, index, all) => (
              <button
                key={id}
                id={`bubble-tab-${id}`}
                type="button"
                role="tab"
                aria-controls="bubble-pane"
                aria-selected={pane === id}
                tabIndex={pane === id ? 0 : -1}
                className={pane === id ? "is-on" : ""}
                onClick={() => setPane(id)}
                onKeyDown={(event) => {
                  const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
                  if (!step) return;
                  event.preventDefault();
                  const next = all[(index + step + all.length) % all.length] ?? id;
                  setPane(next);
                  (event.currentTarget.parentElement?.children[all.indexOf(next)] as HTMLElement | undefined)?.focus();
                }}
              >
                {t(`mini.pane_${id}`)}
                {id === "context" && brief?.pending.length ? <span className="tab-count">{brief.pending.length}</span> : null}
              </button>
            ))}
          </nav>
          <div className="mini-pane" id="bubble-pane" role="tabpanel" aria-labelledby={`bubble-tab-${pane}`}>
            {pane === "live" ? (
              lines.length ? (
                <ol className="mini-tail" ref={tail}>
                  {lines.map((item) => (
                    <li key={item.id} style={{ "--voice": item.cluster ? clusterToken(item.cluster) : "var(--muted)" } as CSSProperties}>
                      <b>{nameOf(item.cluster, item.name)}</b>
                      <span>{item.text}</span>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="mini-empty">{paused ? t("mini.alertPaused") : t("mini.listening")}</p>
              )
            ) : null}
            {pane === "ask" ? (
              <>
                {advisor.comments.length ? <AdvisorList compact capsule comments={advisor.comments} /> : null}
                <LiveAsk
                  key={sessionId ?? "none"}
                  sessionId={sessionId}
                  mode={advisorShown}
                  listShown={advisor.comments.length > 0}
                  canCheck={advisor.available === "ok"}
                  capsule
                />
                <AdvisorLine mode={advisorShown} available={advisor.available} />
              </>
            ) : null}
            {pane === "context" ? (
              <div className="mini-context">
                {!brief || !brief.related.length ? (
                  <p className="mini-empty">{t("brief.firstTime")}</p>
                ) : (
                  <>
                    {brief.pending.length ? (
                      <>
                        <h4>{t("brief.pending")}</h4>
                        <ul>
                          {brief.pending.slice(0, 8).map((task) => (
                            <li key={task.id}>
                              {task.text}
                              {task.owner ? <small> · {task.owner}</small> : null}
                            </li>
                          ))}
                        </ul>
                      </>
                    ) : null}
                    {brief.related[0]?.decisions.length ? (
                      <>
                        <h4>{t("brief.lastTime")}</h4>
                        <ul>
                          {brief.related[0].decisions.slice(0, 5).map((item) => (
                            <li key={item}>{item}</li>
                          ))}
                        </ul>
                      </>
                    ) : null}
                  </>
                )}
              </div>
            ) : null}
          </div>

          <div className="bubble-mark">
            <div className="bubble-mark-top">
              <button
                ref={markBtn}
                type="button"
                className="button button-ghost button-sm"
                aria-expanded={marksOpen}
                aria-controls="bubble-marks"
                onClick={() => setMarksOpen((value) => !value)}
              >
                {t("mini.mark")}
              </button>
              <span className="bubble-mark-done" aria-live="polite">{marked}</span>
            </div>
            {marksOpen ? (
              <div className="mini-markers" id="bubble-marks" role="group" aria-label={t("mini.markersAria")}>
                {MARKERS.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={flash === item.id ? "mini-marker is-done" : "mini-marker"}
                    title={t(`mini.markerHint_${item.id}`)}
                    onClick={() => void mark(item.id)}
                  >
                    <Icon name={item.icon} size={12} />
                    {t(`mini.marker_${item.id}`)}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          <footer className="mini-foot">
            <input
              className={flash === "note" ? "mini-note is-saved" : "mini-note"}
              value={note}
              placeholder={t("mini.notePlaceholder")}
              aria-label={t("mini.notePlaceholder")}
              onChange={(event) => setNote(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  const text = note;
                  setNote("");
                  void saveNote(text);
                }
              }}
            />
            {paused ? (
              <button type="button" className="button button-primary button-sm" disabled={busy} onClick={() => void run(() => api.resumeCapture())}>
                {t("mini.resume")}
              </button>
            ) : null}
            <button
              type="button"
              className="mini-rec is-live"
              disabled={busy}
              title={t("mini.alertEnd")}
              aria-label={t("mini.alertEnd")}
              onClick={end}
            >
              <span className="reactor-stop" />
            </button>
          </footer>
        </div>
      ) : (
        <div ref={shell} className={`cap-shell ${look}${cardBody ? " is-open" : ""}${advisorCount ? " has-note" : ""}`}>
          <div className="cap-body">{cardBody}</div>
          <button
            ref={bubble}
            type="button"
            className="cap"
            aria-label={bubbleLabel}
            aria-expanded={card !== null}
            onPointerDown={(event) => {
              press.current = { x: event.screenX, y: event.screenY, dragged: false };
            }}
            onPointerMove={(event) => {
              const start = press.current;
              if (!start || start.dragged || event.buttons !== 1) return;
              if (Math.hypot(event.screenX - start.x, event.screenY - start.y) < 4) return;
              start.dragged = true;
              void dragMiniWindow();
            }}
            onClick={onBubble}
          >
            {look === "is-paused" ? <Icon name="pause" size={14} /> : <span className="cap-led" aria-hidden />}
            {look === "is-idle" ? null : (
              <>
                <span className="cap-wave" aria-hidden>
                  <i />
                  <i />
                  <i />
                  <i />
                  <i />
                </span>
                {advisorCount ? (
                  <span className="cap-note" aria-hidden>
                    <Icon name="chat" size={12} />
                    {advisorCount}
                  </span>
                ) : null}
                <span className={look === "is-paused" ? "cap-time is-state" : "cap-time"}>{look === "is-paused" ? t("mini.paused") : formatShort(elapsed)}</span>
              </>
            )}
          </button>
        </div>
      )}
    </div>
  );
}

/** Linha do Conselheiro sob o "Perguntar". Sem a OpenAI pronta: o motivo e o botão para a aba Transcrição.
 *  Desligado: o botão traz a janela principal nos ajustes dele. */
function AdvisorLine({ mode, available: raw }: { mode: AdvisorMode; available: unknown }) {
  const { t } = useI18n();
  const available = availableFrom(raw);
  if (available === "ok" && mode !== "off") {
    const line = mode === "auto" ? "advisor.watching" : mode === "quiet" ? "advisor.quietLine" : "advisor.askLine";
    return <p className="advisor-line">{t(line)}</p>;
  }
  const tab = available === "ok" ? "advisor" : "transcription";
  const open = async () => {
    await focusMainWindow().catch(() => undefined);
    try {
      const { emitTo } = await import("@tauri-apps/api/event");
      await emitTo("main", "open-settings", tab);
    } catch {
      /* sem o evento a janela principal só vem para a frente */
    }
  };
  return (
    <p className="advisor-line">
      <span>{t(available === "ok" ? "advisor.offLine" : NEED_LINE[available])}</span>
      <button type="button" className="mini-link" onClick={() => void open()}>
        {t(available === "ok" ? "advisor.openSettings" : "advisor.openEngine")}
      </button>
    </p>
  );
}

/** Prazo da pergunta: deadline_s do WS; o fim do evento sem prazo usa os 120 s do backend. */
function toDeadline(kind: AlertKind, seconds: unknown): { at: number; total: number } | null {
  const total = typeof seconds === "number" && seconds > 0 ? seconds : kind === "event_end" ? EVENT_END_WAIT_S : 0;
  return total ? { at: Date.now() + total * 1000, total } : null;
}

function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return undefined;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [on]);
  return now;
}

function useElapsed(capture: CaptureState | null): number {
  const [ms, setMs] = useState(0);
  const startedAt = capture?.started_at ?? null;
  const pausedMs = capture?.paused_ms ?? 0;
  const pausedAt = capture?.paused_at ?? null;
  useEffect(() => {
    if (!startedAt) {
      setMs(0);
      return undefined;
    }
    const tick = () => setMs(activeElapsedMs(startedAt, pausedMs, pausedAt));
    tick();
    const timer = window.setInterval(tick, 500);
    return () => window.clearInterval(timer);
  }, [startedAt, pausedMs, pausedAt]);
  return ms;
}

/** Tamanho final da caixa (não o do meio da animação): largura do --w da cápsula e altura do conteúdo do cartão. */
function capsuleTarget(el: HTMLElement): { w: number; h: number } {
  const shellEl = el.querySelector<HTMLElement>(".cap-shell");
  if (!shellEl) return { w: el.offsetWidth, h: el.offsetHeight };
  const box = getComputedStyle(el);
  const padX = parseFloat(box.paddingLeft) + parseFloat(box.paddingRight);
  const padY = parseFloat(box.paddingTop) + parseFloat(box.paddingBottom);
  const width = parseFloat(getComputedStyle(shellEl).getPropertyValue("--w")) || shellEl.offsetWidth;
  const body = shellEl.querySelector<HTMLElement>(".cap-body-in");
  return { w: Math.ceil(width + padX), h: Math.ceil(CAP_ROW + (body?.offsetHeight ?? 0) + padY) };
}

/** "12 minutos" no idioma da UI; o Intl cuida do plural. */
function formatMinutes(locale: string, minutes: number): string {
  return new Intl.NumberFormat(locale, { style: "unit", unit: "minute", unitDisplay: "long" }).format(minutes);
}

/** Tempo curto da cápsula: mm:ss até uma hora, depois h:mm:ss. */
function formatShort(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
  const s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${m}:${s}` : `${m}:${s}`;
}

function formatTimecode(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = String(Math.floor(total / 3600)).padStart(2, "0");
  const m = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
  const s = String(total % 60).padStart(2, "0");
  return `${h}:${m}:${s}`;
}
