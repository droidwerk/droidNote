import { useCallback, useEffect, useRef, useState } from "react";

import { CommandPalette } from "../features/command/CommandPalette";
import { CaptureAlertBanner, MEETING_DETECTION_ENABLED, MeetingBanner, type MeetingNotice } from "../features/meeting/MeetingBanner";
import { RecentSeries, type RecentRowContext } from "../features/session/RecentSeries.tsx";
import { SidebarOptions } from "../features/shell/SidebarOptions";
import { useSessionActions } from "../features/session/useSessionActions";
import { WelcomeModal, WhatsNewModal } from "../features/onboarding/Onboarding";
import { Tour, type TourStart } from "../features/onboarding/Tour";
import { TOUR_EVENT } from "../features/onboarding/tourScript";
import { Wizard } from "../features/setup/Wizard";
import { ChatPage } from "../pages/ChatPage";
import { HelpPage } from "../pages/HelpPage";
import { LivePage } from "../pages/LivePage";
import { SessionPage } from "../pages/SessionPage";
import { SETTINGS_TABS, SettingsPage, type SettingsTab } from "../pages/SettingsPage";
import { modeFrom, settingsTabFrom, shownMode, unseenCount, type AdvisorMode } from "../features/advisor/advisorRules";
import { useAdvisorComments } from "../features/advisor/useAdvisorComments";
import { LibraryPage } from "../pages/LibraryPage";
import { TasksPage } from "../pages/TasksPage";
import { TodayPage } from "../pages/TodayPage";
import { copyConsent } from "../features/consent/consent";
import { autoDoneToastCount, suggestedToastCount } from "../features/tasks/autoDone";
import { liveAfter, reloadsOpenSession, showLiveBanner, type LiveCaptureEvent, type LiveSource } from "../features/capture/liveReset";
import { api, openTranscriptSocket, setBackend } from "../shared/api/client";
import type { CaptureMode, CaptureState, ChatFocus, Device, IdleAlertKind, MonitorFrame, NoteTemplate, Provider, Segment, Session, SessionBulkAction, Settings, Tag } from "../shared/api/types";
import { isCaptureLanguage, isUiLanguage, useI18n, type CaptureLanguage } from "../shared/i18n";
import { idleKind, openMiniPanel, requestAttention, setTrayHint } from "../shared/lib/miniWindow";
import { mergeSegmentLists } from "../shared/lib/segments";
import { MOD_KEY } from "../shared/lib/platform";
import { activeElapsedMs, formatClock } from "../shared/lib/format";
import { useFlag } from "../shared/lib/useFlag";
import { useUpdateNotice } from "../shared/lib/useUpdateNotice";
import { decideOnboarding, LAST_VERSION_KEY, readStored, WELCOME_KEY, writeStored } from "../shared/lib/whatsNew";
import { BrandLockup } from "../shared/ui/Brand";
import { BootScreen } from "../shared/ui/BootScreen";
import { useConfirm } from "../shared/ui/ConfirmDialog";
import { Icon, type IconName } from "../shared/ui/Icon";
import { StatusStrip } from "../shared/ui/StatusStrip";
import { useToast } from "../shared/ui/Toast";
import { collapseFlag, navItems, sidebarCollapsed, viewAfterBoot, type View } from "./shellRules";

/** Janela estreita: a barra lateral fica sempre na forma recolhida. */
const NARROW_QUERY = "(max-width: 900px)";

const idleCapture: CaptureState = {
  recording: false,
  session_id: null,
  mic_only: false,
  warning: null,
  phase: "idle",
  started_at: null,
};

export function App() {
  const { t, setLocale } = useI18n();
  const [ready, setReady] = useState(false);
  const [needsWizard, setNeedsWizard] = useState(true);
  const [view, setView] = useState<View>("today");
  const [sessions, setSessions] = useState<Session[]>([]);
  const [tags, setTags] = useState<Tag[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const mainScroll = useRef<HTMLDivElement>(null);
  // Outra reunião abre do topo: o scroll da anterior cortava o título.
  useEffect(() => {
    mainScroll.current?.scrollTo(0, 0);
  }, [activeId]);
  /** Sessão da captura (a que o "Ao vivo" mostra); independe da conversa aberta em "Conversas". */
  const [captureId, setCaptureId] = useState<string | null>(null);
  const [capture, setCapture] = useState<CaptureState>(idleCapture);
  const [liveSegments, setLiveSegments] = useState<Segment[]>([]);
  const [micOnly, setMicOnly] = useState(false);
  const [captureMode, setCaptureMode] = useState<CaptureMode>("meeting");
  const [loopbackId, setLoopbackId] = useState("");
  const [participantIds, setParticipantIds] = useState<string[]>([]);
  const [language, setLanguage] = useState<CaptureLanguage>("pt");
  const [asrProvider, setAsrProvider] = useState<Provider>("neste_pc");
  const [hasApiKey, setHasApiKey] = useState(false);
  const [openaiDisclaimer, setOpenaiDisclaimer] = useState(false);
  const [providerBusy, setProviderBusy] = useState(false);
  const [devices, setDevices] = useState<Device[]>([]);
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<"start" | "stop" | null>(null);
  const [captureError, setCaptureError] = useState<string | null>(null);
  const [monitor, setMonitor] = useState<MonitorFrame | null>(null);
  const [asrBusy, setAsrBusy] = useState(false);
  const [asrQueued, setAsrQueued] = useState(0);
  const [speakersBusy, setSpeakersBusy] = useState(false);
  const [socketLive, setSocketLive] = useState(false);
  const [lastMonitorAt, setLastMonitorAt] = useState<number | null>(null);
  const [monitorStale, setMonitorStale] = useState(false);
  const [socketGeneration, setSocketGeneration] = useState(0);
  const staleReconnectTriggered = useRef(false);
  const [bootError, setBootError] = useState<string | null>(null);
  const [bootAttempt, setBootAttempt] = useState(0);
  const [chatFocus, setChatFocus] = useState<ChatFocus | null>(null);
  const [voicesRevision, setVoicesRevision] = useState(0);
  const [voiceReady, setVoiceReady] = useState<boolean | null>(null);
  const [voiceDownloading, setVoiceDownloading] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [sessionSeek, setSessionSeek] = useState<number | null>(null);
  const [templates, setTemplates] = useState<NoteTemplate[]>([]);
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [meetingNotice, setMeetingNotice] = useState<MeetingNotice | null>(null);
  const [idleAlert, setIdleAlert] = useState<IdleAlertKind | null>(null);
  const [notesRevision, setNotesRevision] = useState(0);
  const [tasksRevision, setTasksRevision] = useState(0);
  const [openTasks, setOpenTasks] = useState(0);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("transcription");
  // Modo do Conselheiro: hello e evento "advisor" bastam, sem buscar os ajustes.
  const [advisorMode, setAdvisorMode] = useState<AdvisorMode>("off");
  // Busca com que Conversas abre; `n` muda quando a tela precisa nascer de novo com outro texto.
  const [libraryQuery, setLibraryQuery] = useState({ text: "", n: 0 });
  // Quem atualizou com agenda conectada recebe uma vez a oferta de gravar as reuniões sozinho.
  const [calendarOffer, setCalendarOffer] = useState(false);
  // Barra lateral: em Conversas ela recolhe sozinha, a não ser que a pessoa a tenha aberto lá; nas outras telas vale a escolha salva.
  const [navStored, toggleNavStored] = useFlag("droidnote.navCollapsed");
  const [navLibraryOpen, toggleNavLibraryOpen] = useFlag("droidnote.navLibraryOpen");
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_QUERY).matches);
  useEffect(() => {
    const media = window.matchMedia(NARROW_QUERY);
    const onChange = () => setNarrow(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  const navCollapsed = sidebarCollapsed({ view, stored: navStored, libraryOpen: navLibraryOpen, narrow });
  const toggleNav = useCallback(() => {
    // Janela estreita: a barra fica sempre recolhida e o atalho não muda a escolha salva.
    if (narrow) return;
    if (collapseFlag(view) === "libraryOpen") toggleNavLibraryOpen();
    else toggleNavStored();
  }, [narrow, view, toggleNavLibraryOpen, toggleNavStored]);
  const [summaryBusy, setSummaryBusy] = useState<string | null>(null);
  const [summaryRevision, setSummaryRevision] = useState(0);
  const [memoryRevision, setMemoryRevision] = useState(0);
  // O socket é criado uma vez; a reação à ata automática lê sempre o estado atual por aqui.
  const onSummaryEvent = useRef<(event: Record<string, unknown>) => void>(() => undefined);
  const recordingRef = useRef(false);
  const loadTemplates = useCallback(async () => {
    try {
      setTemplates(await api.templates());
    } catch {
      setTemplates([]);
    }
  }, []);
  const [engineInfo, setEngineInfo] = useState({ asr: "—", note: "—" });
  const captureIdRef = useRef<string | null>(null);
  captureIdRef.current = captureId;
  const viewRef = useRef<View>(view);
  // Comentários da gravação em andamento (S2); a bolha tem a sua própria cópia.
  const advisorShown = shownMode(advisorMode, true);
  const advisorLive = useAdvisorComments(advisorShown, capture.recording ? capture.session_id : null);
  const advisorOnEvent = advisorLive.onEvent;
  // Último momento em que a pessoa estava na tela da gravação: o aviso do topo conta o que veio depois.
  const [advisorSeenAt, setAdvisorSeenAt] = useState(() => Date.now());
  useEffect(() => {
    if (view !== "live") return undefined;
    setAdvisorSeenAt(Date.now());
    return () => setAdvisorSeenAt(Date.now());
  }, [view]);
  const advisorUnseen = unseenCount({ comments: advisorLive.comments, seenAtMs: advisorSeenAt, mode: advisorShown });
  viewRef.current = view;
  // Único ponto que decide o que o Ao vivo mostra depois de um estado de captura (boot, hello, evento, resposta do stop).
  const applyLive = useCallback((source: LiveSource, event: LiveCaptureEvent) => {
    const outcome = liveAfter({ source, event, previousLiveId: captureIdRef.current, view: viewRef.current });
    // No mesmo tick: o segundo caminho do mesmo stop já encontra o Ao vivo vazio e não age.
    captureIdRef.current = outcome.liveId;
    setCaptureId(outcome.liveId);
    if (outcome.cleared) {
      // Quem estava nesta reunião fica gravado nela; a próxima começa com a sala vazia.
      setLiveSegments([]);
      setParticipantIds([]);
    }
    if (outcome.open) {
      setActiveId(outcome.open);
      setSessionSeek(null);
      setView("session");
    }
  }, []);
  const updateSettled = useUpdateNotice(ready && !needsWizard && !bootError);
  // Instalação nova = o assistente abriu nesta execução. Só ela vê as boas-vindas; quem já usava não.
  const freshInstall = useRef(false);
  const onboardingChecked = useRef(false);
  const [onboarding, setOnboarding] = useState<{ kind: "welcome" } | { kind: "news"; version: string } | null>(null);
  // O tour nunca abre sozinho: só por "Fazer o tour", pela Ajuda, pelo "?" da tela ou pela paleta.
  const [tour, setTour] = useState<{ start: TourStart; key: number } | null>(null);
  const endTour = useCallback(() => setTour(null), []);
  const startTour = useCallback(() => {
    // O tour fecha as novidades: conta como visto (escrita idempotente, segura no StrictMode).
    setOnboarding((current) => {
      if (current?.kind === "news") writeStored(LAST_VERSION_KEY, current.version);
      return null;
    });
    setTour((current) => ({ start: { kind: "picker" }, key: (current?.key ?? 0) + 1 }));
  }, []);
  useEffect(() => {
    const onRequest = (event: Event) => {
      const chapter = (event as CustomEvent<string | null>).detail;
      setTour((current) => ({ start: chapter ? { kind: "chapter", chapter } : { kind: "picker" }, key: (current?.key ?? 0) + 1 }));
    };
    window.addEventListener(TOUR_EVENT, onRequest);
    return () => window.removeEventListener(TOUR_EVENT, onRequest);
  }, []);

  // Um diálogo por vez: o aviso de nova versão vem primeiro; boas-vindas ou novidades só depois dele.
  useEffect(() => {
    if (!ready || needsWizard || bootError || !updateSettled || onboardingChecked.current) return;
    onboardingChecked.current = true;
    void import("@tauri-apps/api/app")
      .then(({ getVersion }) => getVersion())
      .catch(() => "")
      .then(async (current) => {
        const last = readStored(LAST_VERSION_KEY);
        const welcomeSeen = readStored(WELCOME_KEY) !== null;
        if (!welcomeSeen) writeStored(WELCOME_KEY, "1");
        const sessionCount =
          !last && !welcomeSeen ? await api.sessions().then((list) => list.length).catch(() => null) : null;
        const kind = decideOnboarding({ wizardRan: freshInstall.current, last, welcomeSeen, sessionCount, current });
        // Novidades: a versão só é anotada quando o aviso fecha; fechar o app antes mostra de novo.
        if (current && kind !== "news") writeStored(LAST_VERSION_KEY, current);
        if (kind === "welcome") setOnboarding({ kind: "welcome" });
        if (kind === "news") setOnboarding({ kind: "news", version: current.trim().replace(/^v/i, "") });
      });
  }, [ready, needsWizard, bootError, updateSettled]);

  const openChat = useCallback((focus?: ChatFocus) => {
    setChatFocus(focus ?? null);
    setView("chat");
  }, []);

  const loadSessions = useCallback(async () => {
    const listed = await api.sessions();
    setSessions(listed);
    try {
      setTags(await api.tags());
    } catch {
      setTags([]);
    }
  }, []);

  const liveSessionId = capture.recording ? capture.session_id : null;
  const sessionActions = useSessionActions(loadSessions, liveSessionId);
  const [rowBusy, setRowBusy] = useState<string | null>(null);

  const applyEngineSettings = useCallback((settings: Settings) => {
    const cloud = settings.provider === "openai";
    setAsrProvider(cloud ? "openai" : "neste_pc");
    setHasApiKey(Boolean(settings.has_api_key));
    setOpenaiDisclaimer(Boolean(settings.openai_disclaimer_accepted));
    setEngineInfo({
      asr: cloud
        ? settings.asr_cloud_model ?? "OpenAI"
        : `Whisper ${settings.whisper_model}${settings.whisper_device && settings.whisper_device !== "auto" ? ` · ${settings.whisper_device}` : ""}`,
      note: cloud ? settings.llm_cloud_model ?? "OpenAI" : settings.ollama_model,
    });
  }, []);

  const watchVoiceEngine = useCallback(async () => {
    for (let attempt = 0; attempt < 240; attempt += 1) {
      try {
        const status = await api.setupStatus();
        const voice = status.voice;
        if (!voice) {
          setVoiceReady(false);
          setVoiceDownloading(false);
          return;
        }
        if (voice.status === "ready") {
          setVoiceReady(true);
          setVoiceDownloading(false);
          return;
        }
        setVoiceReady(false);
        if (voice.status === "error" || voice.status === "missing") {
          setVoiceDownloading(false);
          return;
        }
        setVoiceDownloading(true);
      } catch {
        return;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 2500));
    }
  }, []);

  const downloadVoice = useCallback(async () => {
    setVoiceDownloading(true);
    try {
      await api.downloadVoice();
    } catch (err) {
      setVoiceDownloading(false);
      toast.push({ tone: "error", title: err instanceof Error ? err.message : t("voices.download") });
      return;
    }
    await new Promise((resolve) => window.setTimeout(resolve, 600));
    await watchVoiceEngine();
  }, [toast, t, watchVoiceEngine]);

  const enginePrepRef = useRef(0);

  const prepareLocalEngine = useCallback(async () => {
    const token = ++enginePrepRef.current;
    let status = await api.setupStatus();
    if (token !== enginePrepRef.current) return;
    if (status.capture_ready) {
      setCaptureError(null);
      return;
    }
    toast.push({
      tone: "info",
      title: t("engine.preparingTitle"),
      description: t("engine.preparingBody"),
    });
    setCaptureError(status.whisper.message);
    await api.bootstrap({ provider: "neste_pc" });
    let stuckMissing = 0;
    while (token === enginePrepRef.current) {
      status = await api.setupStatus();
      if (token !== enginePrepRef.current) return;
      if (status.capture_ready) {
        setCaptureError(null);
        toast.push({
          tone: "success",
          title: t("engine.readyTitle"),
          description: t("engine.readyBody"),
        });
        return;
      }
      if (status.whisper.status === "error") {
        setCaptureError(status.whisper.message);
        toast.push({
          tone: "error",
          title: t("engine.loadFailTitle"),
          description: status.whisper.message,
        });
        return;
      }
      if (status.whisper.status === "missing") {
        stuckMissing += 1;
        if (stuckMissing > 8) {
          setCaptureError(status.whisper.message);
          return;
        }
      } else {
        stuckMissing = 0;
      }
      setCaptureError(status.whisper.message);
      await new Promise((resolve) => window.setTimeout(resolve, 1500));
    }
  }, [t, toast]);

  const switchProvider = useCallback(
    async (next: Provider) => {
      if (next === asrProvider || providerBusy) return;
      if (next === "openai" && !hasApiKey) {
        toast.push({
          tone: "info",
          title: t("engine.missingKeyTitle"),
          description: t("engine.missingKeyBody"),
        });
        setView("settings");
        return;
      }
      if (next === "openai" && !openaiDisclaimer) {
        const ok = await confirm({
          title: t("engine.useOpenaiTitle"),
          description: t("engine.useOpenaiBody"),
          confirmLabel: t("engine.useOpenaiConfirm"),
        });
        if (!ok) return;
      }
      setProviderBusy(true);
      try {
        const saved = await api.saveSettings({
          provider: next,
          openai_disclaimer_accepted: next === "openai" ? true : undefined,
        });
        applyEngineSettings(saved);
        if (next === "neste_pc") {
          void prepareLocalEngine();
        } else {
          enginePrepRef.current += 1;
          setCaptureError(null);
        }
      } catch (err) {
        toast.push({
          tone: "error",
          title: t("engine.switchFailTitle"),
          description: err instanceof Error ? err.message : t("engine.switchFailBody"),
        });
      } finally {
        setProviderBusy(false);
      }
    },
    [
      applyEngineSettings,
      asrProvider,
      confirm,
      hasApiKey,
      openaiDisclaimer,
      prepareLocalEngine,
      providerBusy,
      t,
      toast,
    ],
  );

  useEffect(() => {
    let cancelled = false;
    const boot = async () => {
      setBootError(null);
      setReady(false);
      try {
        const invoke = await getTauriInvoke();
        if (invoke) {
          const info = await invoke("get_backend");
          setBackend(info);
        }
        // O motor local pode levar alguns segundos a mais para abrir a porta
        // (antivírus, banco grande): erro de rede no início vira nova tentativa.
        const status = await untilBackendAnswers(() => api.setupStatus(), () => cancelled);
        const settings = await api.getSettings();
        if (!cancelled) {
          if (isUiLanguage(settings.ui_language)) setLocale(settings.ui_language);
          setMicOnly(settings.mic_only_default);
          setLanguage(isCaptureLanguage(settings.language) ? settings.language : "pt");
          applyEngineSettings(settings);
          setCalendarOffer(Boolean(settings.calendar_auto_record_offer));
          const wizard = !status.disclaimer_accepted || !status.setup_complete;
          if (wizard) freshInstall.current = true;
          setNeedsWizard(wizard);
          setVoiceReady(status.voice ? status.voice.status === "ready" : false);
          if (status.voice?.status === "downloading") {
            setVoiceDownloading(true);
            void watchVoiceEngine();
          }
          if (!status.audio_ok) {
            setCaptureError(
              status.audio_message || t("engine.noMic"),
            );
          } else if (!status.capture_ready) {
            setCaptureError(status.whisper.message || t("engine.asrNotReady"));
            if (settings.provider !== "openai" && !wizard) void prepareLocalEngine();
          }
          setReady(true);
        }
        try {
          const listed = await api.devices();
          if (!cancelled) setDevices(listed);
        } catch {
          /* devices optional until capture */
        }
        await loadSessions();
        const state = await api.captureState();
        if (!cancelled) {
          setCapture(state);
          applyLive("boot", state);
          // Gravação em curso é o que há para ver; sem ela, fica a tela em que a pessoa já estava.
          setView((current) => viewAfterBoot(current, state.recording));
        }
      } catch (err) {
        if (!cancelled) {
          setBootError(
            err instanceof Error && !isNetworkError(err)
              ? err.message
              : t("boot.backendFailed"),
          );
          setReady(true);
        }
      }
    };
    void boot();
    return () => {
      cancelled = true;
    };
  }, [loadSessions, bootAttempt]);

  useEffect(() => {
    if (!ready || needsWizard) return;
    return openTranscriptSocket(
      (event) => {
        advisorOnEvent(event);
        if (event.type === "hello") {
          const advisor = event.advisor && typeof event.advisor === "object" ? (event.advisor as { mode?: unknown }) : null;
          setAdvisorMode(modeFrom(advisor?.mode));
          if (typeof event.recording === "boolean") {
            applyLive("hello", { recording: event.recording, session_id: typeof event.session_id === "string" ? event.session_id : null });
          }
          setCapture((current) => ({
            ...current,
            recording:
              typeof event.recording === "boolean" ? event.recording : current.recording,
            session_id:
              typeof event.session_id === "string" ? event.session_id : current.session_id,
            started_at:
              typeof event.started_at === "string" ? event.started_at : current.started_at,
            paused: typeof event.paused === "boolean" ? event.paused : current.paused,
            paused_ms: typeof event.paused_ms === "number" ? event.paused_ms : 0,
            paused_at: typeof event.paused_at === "string" ? event.paused_at : null,
          }));
          if (event.idle_alert && typeof event.idle_alert === "object") {
            setIdleAlert(idleKind((event.idle_alert as { kind?: unknown }).kind));
          } else {
            setIdleAlert(null);
          }
          if (event.recording === false) {
            setMonitor(null);
            setLastMonitorAt(null);
          } else if (event.recording === true) {
            setLastMonitorAt((current) => current ?? Date.now());
          }
        }
        if (event.type === "segment" && isSegment(event.segment)) {
          const segment = event.segment;
          setLiveSegments((current) => {
            const existing = current.find((item) => item.id === segment.id);
            const next =
              existing?.speaker_id && !segment.speaker_id
                ? {
                    ...segment,
                    speaker_id: existing.speaker_id,
                    speaker_name: existing.speaker_name ?? segment.speaker_name,
                  }
                : segment;
            return [...current.filter((item) => item.id !== next.id), next];
          });
        }
        if (event.type === "advisor" && "mode" in event) setAdvisorMode(modeFrom(event.mode));
        if (event.type === "capture") {
          setCapture((current) => ({
            ...current,
            recording: Boolean(event.recording),
            paused: Boolean(event.paused),
            paused_ms: typeof event.paused_ms === "number" ? event.paused_ms : 0,
            paused_at: typeof event.paused_at === "string" ? event.paused_at : null,
            session_id: typeof event.session_id === "string" ? event.session_id : current.session_id,
            phase: isPhase(event.phase) ? event.phase : current.phase,
            warning: typeof event.warning === "string" ? event.warning : current.warning,
            loopback_name:
              typeof event.loopback_name === "string" ? event.loopback_name : current.loopback_name,
            started_at: event.recording
              ? typeof event.started_at === "string"
                ? event.started_at
                : current.started_at
              : null,
          }));
          applyLive("capture", { recording: Boolean(event.recording), session_id: typeof event.session_id === "string" ? event.session_id : null });
          if (!event.recording) {
            setMonitor(null);
            setLastMonitorAt(null);
          } else {
            setLastMonitorAt((current) => current ?? Date.now());
          }
          void loadSessions();
        }
        if (event.type === "monitor" && isMonitor(event)) {
          setMonitor(toMonitor(event));
          setLastMonitorAt(Date.now());
          setMonitorStale(false);
          staleReconnectTriggered.current = false;
        }
        if (event.type === "asr") {
          const queued = typeof event.queued === "number" ? event.queued : 0;
          if (typeof event.queued === "number") setAsrQueued(queued);
          if (event.status === "start" || queued > 0) {
            setAsrBusy(true);
          }
          if (event.status === "done") {
            if (queued === 0) setAsrBusy(false);
          }
        }
        if (event.type === "speakers") {
          setSpeakersBusy(event.status === "start");
        }
        // Fim do escoamento da fila: a conversa aberta recarrega e mostra o fim da transcrição.
        if (reloadsOpenSession(event)) setVoicesRevision((value) => value + 1);
        if (MEETING_DETECTION_ENABLED && event.type === "meeting") {
          const app = typeof event.app === "string" ? event.app : "";
          if (event.status === "detected" || event.status === "auto-started") {
            setMeetingNotice({ status: event.status, app, browser: Boolean(event.browser) });
            if (event.status === "detected") void requestAttention();
          } else if (event.status === "ended") {
            setMeetingNotice(event.recording ? { status: "ended", app, browser: false } : null);
          } else if (event.status === "dismissed") {
            setMeetingNotice(null);
          }
        }
        if (event.type === "idle_alert") {
          const asked = event.status === "asked";
          setIdleAlert(asked ? idleKind(event.kind) : null);
          if (asked) void requestAttention();
        }
        if (event.type === "calendar" && event.status === "auto-started") {
          // Gravação que começou sozinha: o aviso aos participantes fica a um clique (LGPD art. 6, VI; art. 9).
          toast.push({
            tone: "success",
            title: t("meeting.calendarAutoStarted", { title: typeof event.title === "string" ? event.title : "" }),
            description: t("meeting.calendarAutoStartedHint"),
            durationMs: 15_000,
            action: {
              label: t("consent.copy"),
              onClick: () =>
                void copyConsent(t).then((ok) =>
                  toast.push({ tone: ok ? "success" : "error", title: ok ? t("consent.copied") : t("consent.copyFail") }),
                ),
            },
          });
          void requestAttention();
        }
        if (event.type === "note") {
          setNotesRevision((value) => value + 1);
        }
        if (event.type === "tasks") {
          setTasksRevision((value) => value + 1);
          // A reunião marcou tarefas sozinha: avisa uma vez, com o caminho para conferir e desfazer.
          const ticked = autoDoneToastCount(event);
          if (ticked) {
            toast.push({
              tone: "info",
              key: "tasks-auto-done",
              title: t("tasks.autoDoneToast", { count: ticked }),
              durationMs: 10_000,
              action: { label: t("tasks.autoDoneSee"), onClick: () => setView("tasks") },
            });
          }
          const suggested = suggestedToastCount(event);
          if (suggested) {
            toast.push({
              tone: "info",
              key: "tasks-suggested",
              title: t("tasks.suggestedToast", { count: suggested }),
              durationMs: 10_000,
              action: { label: t("tasks.autoDoneSee"), onClick: () => setView("tasks") },
            });
          }
        }
        if (event.type === "summary") {
          onSummaryEvent.current(event);
        }
        if (event.type === "memory" && event.status === "done") {
          setMemoryRevision((value) => value + 1);
        }
        if (event.type === "voices") {
          setVoicesRevision((value) => value + 1);
          const current = captureIdRef.current;
          if (current && event.session_id === current) {
            void api
              .session(current)
              .then((detail) => setLiveSegments((list) => mergeSegmentLists(list, detail.segments)))
              .catch(() => undefined);
          }
        }
      },
      (live) => {
        setSocketLive(live);
        if (!live) {
          setMonitor(null);
          setLastMonitorAt(null);
          setMonitorStale(true);
        }
      },
    );
  }, [ready, needsWizard, loadSessions, socketGeneration, advisorOnEvent]);

  useEffect(() => {
    if (!capture.recording) {
      setMonitorStale(false);
      return undefined;
    }
    const check = () => {
      const stale = !socketLive || lastMonitorAt === null || Date.now() - lastMonitorAt > 2400;
      setMonitorStale(stale);
      if (stale && socketLive && !staleReconnectTriggered.current) {
        staleReconnectTriggered.current = true;
        setSocketGeneration((generation) => generation + 1);
      }
    };
    check();
    const timer = window.setInterval(check, 600);
    return () => window.clearInterval(timer);
  }, [capture.recording, lastMonitorAt, socketLive]);

  useEffect(() => {
    if (!capture.recording || !captureId) return undefined;
    let cancelled = false;
    const tick = async () => {
      try {
        const detail = await api.session(captureId);
        if (cancelled) return;
        setLiveSegments((current) => mergeSegmentLists(current, detail.segments));
      } catch {
        /* poll is a fallback */
      }
    };
    const timer = window.setInterval(() => void tick(), 2000);
    void tick();
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [capture.recording, captureId]);

  const toggle = useCallback(async (override?: { mode?: CaptureMode; title?: string; planned_end?: string }) => {
    if (busy) return;
    setBusy(true);
    setCaptureError(null);
    const previous = capture;
    try {
      if (capture.recording) {
        setPending("stop");
        setCapture({ ...capture, recording: false, phase: "idle" });
        const state = await api.stopCapture();
        setCapture(state);
        setMonitor(null);
        setLastMonitorAt(null);
        applyLive("stopReply", state);
        await loadSessions();
        return;
      }
      setPending("start");
      staleReconnectTriggered.current = false;
      const mode = override?.mode ?? captureMode;
      const state = await api.startCapture({
        mic_only: mode === "dictation" ? true : micOnly,
        loopback_id: loopbackId || undefined,
        participant_ids: participantIds,
        capture_mode: mode,
        title: override?.title,
        planned_end: override?.planned_end,
        template_id: templateId,
      });
      setCapture(state);
      setLastMonitorAt(Date.now());
      setLiveSegments([]);
      if (state.session_id) setCaptureId(state.session_id);
      setView("live");
      await loadSessions();
    } catch (error) {
      setCapture(previous);
      const message = error instanceof Error ? error.message : t("engine.captureFail");
      setCaptureError(message);
      // O banner do erro só existe na tela de gravação; fora dela (Hoje, paleta) avisa por toast.
      if (view !== "live") toast.push({ tone: "error", title: t("engine.captureFail"), description: message });
      try {
        setCapture(await api.captureState());
      } catch {
        /* keep previous */
      }
    } finally {
      setPending(null);
      setBusy(false);
    }
  }, [busy, capture, loadSessions, micOnly, loopbackId, participantIds, captureMode, templateId, t, toast, view]);

  useEffect(() => {
    const was = recordingRef.current;
    recordingRef.current = capture.recording;
    if (was && !capture.recording) {
      setNotesRevision((value) => value + 1);
      setIdleAlert(null);
    }
  }, [capture.recording]);

  // A dica da bandeja menciona a pergunta enquanto ela espera resposta.
  useEffect(() => {
    void setTrayHint(idleAlert ? t(idleAlert === "event_end" ? "mini.trayAskEventEnd" : "mini.trayAsk") : "DroidNote");
  }, [idleAlert, t]);

  useEffect(() => {
    if (!ready || needsWizard) return;
    void api
      .tasks("open")
      .then((items) => setOpenTasks(items.length))
      .catch(() => undefined);
  }, [ready, needsWizard, tasksRevision]);

  const consent = useCallback(() => {
    void copyConsent(t).then((ok) =>
      toast.push({
        tone: ok ? "success" : "error",
        title: ok ? t("consent.copied") : t("consent.copyFail"),
        description: ok ? t("consent.copiedHint") : undefined,
      }),
    );
  }, [t, toast]);

  const openSettings = (tab: SettingsTab = "transcription") => {
    setSettingsTab(tab);
    setView("settings");
  };

  onSummaryEvent.current = (event) => {
    const sessionId = typeof event.session_id === "string" ? event.session_id : null;
    if (!sessionId) return;
    const title = sessions.find((item) => item.id === sessionId)?.title ?? "";
    if (event.status === "start") {
      setSummaryBusy(sessionId);
      return;
    }
    setSummaryBusy((current) => (current === sessionId ? null : current));
    setSummaryRevision((value) => value + 1);
    if (event.status === "done") {
      toast.push({
        tone: "success",
        title: t("doc.readyTitle"),
        description: title || undefined,
        action: { label: t("doc.readyOpen"), onClick: () => openSession(sessionId) },
      });
    } else if (event.status === "skipped") {
      toast.push({ tone: "info", title: t("engine.offTitle"), description: t("doc.skipped") });
    } else if (event.status === "error") {
      toast.push({ tone: "error", title: t("doc.failed") });
    }
  };

  useEffect(() => {
    if (!ready || needsWizard) return;
    void loadTemplates();
    void api
      .meeting()
      .then((status) => {
        if (status.active && !status.dismissed && status.app) {
          setMeetingNotice({ status: "detected", app: status.app, browser: Boolean(status.browser) });
        }
      })
      .catch(() => undefined);
  }, [ready, needsWizard, loadTemplates]);

  useEffect(() => {
    if (!ready || needsWizard) return undefined;
    const onKey = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      if ((event.ctrlKey || event.metaKey) && key === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      } else if ((event.ctrlKey || event.metaKey) && event.shiftKey && key === "r") {
        event.preventDefault();
        void toggle();
      } else if ((event.ctrlKey || event.metaKey) && !event.shiftKey && key === "b") {
        event.preventDefault();
        toggleNav();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [ready, needsWizard, toggle, toggleNav]);

  useEffect(() => {
    if (!ready || needsWizard) return undefined;
    let unlisten: (() => void) | undefined;
    void import("@tauri-apps/api/event")
      .then(({ listen }) => listen("tray-toggle-capture", () => void toggle()))
      .then((fn) => {
        unlisten = fn;
      })
      .catch(() => undefined);
    return () => unlisten?.();
  }, [ready, needsWizard, toggle]);

  // A bolha pede uma aba das Preferências ("Abrir ajustes do Conselheiro"); id desconhecido não faz nada.
  useEffect(() => {
    if (!ready || needsWizard) return undefined;
    let unlisten: (() => void) | undefined;
    let dead = false;
    void import("@tauri-apps/api/event")
      .then(({ listen }) =>
        listen<unknown>("open-settings", (event) => {
          const tab = settingsTabFrom(event.payload, SETTINGS_TABS);
          if (tab) openSettings(tab as SettingsTab);
        }),
      )
      .then((fn) => {
        if (dead) fn();
        else unlisten = fn;
      })
      .catch(() => undefined);
    return () => {
      dead = true;
      unlisten?.();
    };
  }, [ready, needsWizard]);

  if (!ready) {
    return <BootScreen message={t("boot.loading")} />;
  }

  if (bootError) {
    return (
      <BootScreen
        message={t("boot.loading")}
        error={bootError}
        onRetry={() => {
          setReady(false);
          setBootAttempt((current) => current + 1);
        }}
      />
    );
  }

  if (needsWizard) {
    return <Wizard onDone={() => setNeedsWizard(false)} />;
  }

  const moveSessionToFolder = async (sessionId: string, folderId: string | null) => {
    const assigned = await api.setSessionTags(sessionId, folderId ? [folderId] : []);
    setSessions((current) =>
      current.map((session) => session.id === sessionId ? { ...session, tags: assigned } : session),
    );
  };

  /**
   * Abre Conversas. Só "Mais N" de uma série chega com texto na busca; os outros caminhos abrem com ela vazia.
   * `focusSearch`: o controle clicado some (a barra recolhe sozinha em Conversas), então o foco vai para a busca.
   */
  const openLibrary = (focusSearch = false, search = "") => {
    setLibraryQuery((current) => (search || current.text ? { text: search, n: current.n + 1 } : current));
    setView("library");
    if (focusSearch) requestAnimationFrame(() => document.querySelector<HTMLInputElement>('[data-tour="library-search"] input')?.focus());
  };

  const openSession = (sessionId: string, atMs?: number) => {
    setActiveId(sessionId);
    setSessionSeek(atMs ?? null);
    setView("session");
  };

  /** "Gravar" numa linha de Próximas reuniões, na tela Hoje. */
  const recordEvent = (event: { title: string; end: string }) => {
    setCaptureMode("meeting");
    setMicOnly(false);
    void toggle({ mode: "meeting", title: event.title || undefined, planned_end: event.end || undefined });
  };

  /** Tipo de gravação: ditado usa só o microfone. O mesmo em Hoje e em Preparar gravação. */
  const changeCaptureMode = (mode: CaptureMode) => {
    setCaptureMode(mode);
    if (mode === "dictation") setMicOnly(true);
    if (mode === "lecture" || mode === "meeting") setMicOnly(false);
  };

  const renameSidebarSession = async (sessionId: string, title: string) => {
    const updated = await api.renameSession(sessionId, title);
    setSessions((current) => current.map((item) => (item.id === sessionId ? { ...item, title: updated.title } : item)));
  };

  /** Arquivar ou apagar pela barra lateral: a conversa aberta dá lugar à próxima linha visível do mesmo grupo, senão à anterior, senão a Conversas. */
  const actOnSidebarRow = async (session: Session, action: SessionBulkAction, { visible, groupKey }: RecentRowContext) => {
    const index = visible.findIndex((entry) => entry.id === session.id);
    const next = visible[index + 1] ?? visible[index - 1] ?? null;
    const wasOpen = view === "session" && activeId === session.id;
    setRowBusy(session.id);
    const result = await sessionActions.apply([session], action);
    setRowBusy(null);
    if (!result?.done.includes(session.id)) return;
    if (wasOpen) {
      if (next) openSession(next.id);
      else {
        setActiveId(null);
        openLibrary();
      }
    }
    // O foco segue para a linha vizinha, senão para a linha do grupo, senão para "Conversas"; nunca para o body.
    requestAnimationFrame(() => {
      const target =
        (next ? document.querySelector<HTMLElement>(`[data-session-row="${next.id}"]`) : null) ??
        (groupKey ? document.querySelector<HTMLElement>(`[data-recent-group="${groupKey}"] button`) : null);
      (target ?? document.querySelector<HTMLElement>('[data-tour="library"]'))?.focus();
    });
  };

  // Conversas que o tour pode abrir: a que está sendo gravada fica de fora.
  const tourSessions = sessions.filter((session) => !(capture.recording && session.id === capture.session_id));
  const openTourSession = () => {
    if (view === "session" && activeId) return true;
    const latest = tourSessions[0];
    if (!latest) return false;
    openSession(latest.id);
    return true;
  };

  return (
    <div className={["shell", capture.recording ? "is-recording" : "", navCollapsed ? "is-nav-collapsed" : ""].filter(Boolean).join(" ")}>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <BrandLockup size="sidebar" />
          {narrow ? null : (
            <button
              type="button"
              className="sidebar-toggle"
              onClick={toggleNav}
              title={`${navCollapsed ? t("nav.expandSidebar") : t("nav.collapseSidebar")} (${MOD_KEY} B)`}
              aria-label={navCollapsed ? t("nav.expandSidebar") : t("nav.collapseSidebar")}
              aria-expanded={!navCollapsed}
            >
              <Icon name="rail" size={16} />
            </button>
          )}
        </div>
        <nav data-tour="nav" className="nav" aria-label={t("nav.primary")}>
          {navItems(capture.recording).map((id) => {
            if (id === "recording") return <RecordingNav key={id} label={t("nav.recording")} capture={capture} active={view === "live"} onClick={() => setView("live")} />;
            if (id === "today") return <NavButton key={id} icon="calendar" label={t("nav.today")} active={view === "today"} onClick={() => setView("today")} />;
            if (id === "library") return <NavButton key={id} tour="library" icon="folder" label={t("nav.library")} active={view === "library"} onClick={() => openLibrary()} />;
            if (id === "tasks") return <NavButton key={id} icon="tasks" label={t("nav.tasks")} active={view === "tasks"} onClick={() => setView("tasks")} badge={openTasks ? String(openTasks) : undefined} />;
            return <NavButton key={id} icon="chat" label={t("nav.chat")} active={view === "chat"} onClick={() => openChat()} />;
          })}
        </nav>
        <RecentSeries
          sessions={sessions}
          folders={tags}
          activeId={view === "session" ? activeId : null}
          liveId={liveSessionId}
          busyId={rowBusy}
          onOpen={(sessionId) => openSession(sessionId)}
          onMove={moveSessionToFolder}
          onRename={renameSidebarSession}
          onAction={(item, action, context) => void actOnSidebarRow(item, action, context)}
          onSeeAll={() => openLibrary(true)}
          onMore={(group) => openLibrary(true, group.kind === "series" ? group.title : "")}
        />
        <SidebarOptions
          engine={asrProvider}
          engineDisabled={providerBusy || capture.recording || pending !== null}
          collapsed={navCollapsed}
          active={view === "settings" || view === "help"}
          onEngineChange={(next) => void switchProvider(next)}
          onSettings={() => openSettings()}
          onHelp={() => setView("help")}
        />
      </aside>
      <main className="main">
        <StatusStrip
          hideIdle={view === "live"}
          recording={capture.recording}
          socketLive={socketLive}
          provider={asrProvider}
          asrLabel={engineInfo.asr}
          noteLabel={engineInfo.note}
          voiceReady={voiceReady}
          onOpenPalette={() => setPaletteOpen(true)}
        />
        <div ref={mainScroll} className="main-scroll">
          {MEETING_DETECTION_ENABLED && meetingNotice ? (
            <MeetingBanner
              notice={meetingNotice}
              recording={capture.recording}
              busy={busy}
              onRecord={() => {
                const app = meetingNotice.app;
                setMeetingNotice(null);
                setCaptureMode("meeting");
                setMicOnly(false);
                void toggle({ mode: "meeting", title: `${app} · ${new Date().toLocaleString(document.documentElement.lang || undefined, { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}` });
              }}
              onStop={() => {
                setMeetingNotice(null);
                void toggle();
              }}
              onDismiss={() => {
                setMeetingNotice(null);
                void api.dismissMeeting().catch(() => undefined);
              }}
              onCopyConsent={consent}
            />
          ) : null}
          {calendarOffer && !needsWizard ? (
            <div className="meeting-banner" role="region" aria-labelledby="calendar-offer-title">
              <span className="meeting-banner-icon" aria-hidden>
                <Icon name="calendar" size={18} />
              </span>
              <div className="meeting-banner-copy">
                <strong id="calendar-offer-title">{t("meeting.calendarOfferTitle")}</strong>
                <small>{t("meeting.calendarOfferBody")}</small>
              </div>
              <div className="meeting-banner-actions">
                {[false, true].map((on) => (
                  <button
                    key={String(on)}
                    type="button"
                    className={on ? "button button-primary button-sm" : "button button-ghost button-sm"}
                    onClick={() => {
                      // As duas respostas limpam a oferta no servidor (setup.py zera calendar_auto_record_offer).
                      setCalendarOffer(false);
                      void api
                        .saveSettings({ calendar_auto_record: on })
                        .catch(() => toast.push({ tone: "error", title: t("settings.saveFail") }));
                    }}
                  >
                    {on ? t("meeting.calendarOfferOn") : t("meeting.calendarOfferLater")}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {capture.recording && ((idleAlert && idleAlert !== "event_end") || capture.paused) ? (
            <CaptureAlertBanner
              alert={idleAlert === "event_end" ? null : idleAlert}
              busy={busy}
              onContinue={() => {
                setIdleAlert(null);
                void api.dismissIdleAlert().catch(() => undefined);
              }}
              onEnd={() => {
                setIdleAlert(null);
                void toggle();
              }}
              onResume={() => {
                void api.resumeCapture().then(setCapture).catch(() => undefined);
              }}
            />
          ) : null}
          {showLiveBanner({ view, recording: capture.recording }) ? (
            <button type="button" className="live-banner" onClick={() => setView("live")}>
              <span className="state-led" aria-hidden />
              {t("nav.activeTranscript")}
              {advisorUnseen ? <span className="sr-only">. </span> : null}
              {advisorUnseen ? <span className="live-banner-note">{t("advisor.bannerCount", { count: advisorUnseen })}</span> : null}
              <Icon name="arrow" size={14} />
            </button>
          ) : null}
          {view === "today" ? (
            <TodayPage
              capture={capture}
              busy={busy}
              pending={pending}
              captureMode={captureMode}
              onCaptureModeChange={changeCaptureMode}
              onStart={(args) => void toggle(args)}
              onPrepare={() => {
                setView("live");
                // O item de menu que tinha o foco some com a troca de tela: o foco vai para o título do preparo.
                requestAnimationFrame(() => document.querySelector<HTMLElement>(".console .page-head h1")?.focus());
              }}
              onOpenLive={() => setView("live")}
              sessions={sessions}
              liveSessionId={capture.recording ? capture.session_id : null}
              tasksRevision={tasksRevision}
              onTasksChanged={() => setTasksRevision((value) => value + 1)}
              onOpenSession={(sessionId) => openSession(sessionId)}
              onOpenTasks={() => setView("tasks")}
              onOpenLibrary={() => openLibrary(true)}
              onConnectCalendar={() => openSettings("meetings")}
              onRecordEvent={recordEvent}
            />
          ) : null}
          {view === "live" ? (
            <LivePage
              capture={capture}
              sessionId={captureId}
              liveSegments={liveSegments}
              busy={busy}
              error={captureError}
              pending={pending}
              micOnly={micOnly}
              monitor={monitor}
              asrBusy={asrBusy}
              asrQueued={asrQueued}
              speakersBusy={speakersBusy}
              socketLive={socketLive}
              monitorStale={monitorStale}
              loopbackId={loopbackId}
              devices={devices}
              voicesRevision={voicesRevision}
              voiceReady={Boolean(voiceReady)}
              voiceDownloading={voiceDownloading}
              onDownloadVoice={() => void downloadVoice()}
              onMicOnlyChange={setMicOnly}
              onLoopbackChange={setLoopbackId}
              onToggle={() => void toggle()}
              onTitleChange={async (title) => {
                if (!captureId) return;
                const updated = await api.renameSession(captureId, title);
                setSessions((current) => current.map((item) => (item.id === updated.id ? updated : item)));
              }}
              participantIds={participantIds}
              onParticipantIdsChange={setParticipantIds}
              languageLocked={language !== "auto"}
              captureLanguage={language}
              captureMode={captureMode}
              templates={templates}
              templateId={templateId}
              onTemplateChange={setTemplateId}
              notesRevision={notesRevision}
              onOpenMini={() => void openMiniPanel()}
              onCopyConsent={consent}
              tasksRevision={tasksRevision}
              onTasksChanged={() => setTasksRevision((value) => value + 1)}
              onOpenSession={(sessionId, atMs) => openSession(sessionId, atMs)}
              summaryBusySessionId={summaryBusy}
              summaryRevision={summaryRevision}
              memoryRevision={memoryRevision}
              onOpenSettings={() => openSettings("transcription")}
              advisorMode={advisorShown}
              onOpenAdvisorSettings={() => openSettings("advisor")}
              advisorComments={advisorLive.comments}
              advisorBalloon={advisorLive.balloon}
              onAdvisorDismiss={advisorLive.dismiss}
              advisorStatus={advisorLive.status}
              engineProvider={asrProvider}
              onCaptureModeChange={changeCaptureMode}
              onCaptureLanguageChange={(id) => {
                setLanguage(id);
                void api.saveSettings({ language: id }).catch(() => {
                  toast.push({ tone: "error", title: t("settings.saveFail") });
                });
              }}
              onAsk={openChat}
            />
          ) : null}
          {view === "session" && activeId ? (
            <SessionPage
              sessionId={activeId}
              liveSessionId={capture.recording ? capture.session_id : null}
              summaryBusySessionId={summaryBusy}
              summaryRevision={summaryRevision}
              memoryRevision={memoryRevision}
              tasksRevision={tasksRevision}
              onOpenSession={(sessionId, atMs) => openSession(sessionId, atMs)}
              seekTo={sessionSeek}
              templates={templates}
              notesRevision={notesRevision}
              voicesRevision={voicesRevision}
              voiceReady={Boolean(voiceReady)}
              voiceDownloading={voiceDownloading}
              onDownloadVoice={() => void downloadVoice()}
              onDeleted={() => {
                if (captureId === activeId) setCaptureId(null);
                // `sessions` ainda é a lista de antes da lixeira: a vizinha dela abre no lugar.
                const index = sessions.findIndex((item) => item.id === activeId);
                const next = index >= 0 ? (sessions[index + 1] ?? sessions[index - 1]) : undefined;
                if (next) openSession(next.id);
                else {
                  setActiveId(null);
                  openLibrary();
                }
              }}
              onRenamed={(title) => {
                if (!activeId) return;
                setSessions((current) => current.map((item) => (item.id === activeId ? { ...item, title } : item)));
              }}
              onTagsChanged={() => void loadSessions()}
              languageLocked={language !== "auto"}
              onAsk={openChat}
            />
          ) : null}
          {view === "library" ? (
            <LibraryPage
              key={libraryQuery.n}
              initialQuery={libraryQuery.text}
              sessions={sessions}
              folders={tags}
              liveSessionId={capture.recording ? capture.session_id : null}
              onOpenSession={(sessionId) => openSession(sessionId)}
              onChanged={loadSessions}
              onRecordFirst={() => setView("today")}
            />
          ) : null}
          {view === "tasks" ? (
            <TasksPage
              revision={tasksRevision}
              onOpenSession={(sessionId) => openSession(sessionId)}
              onChanged={() => setTasksRevision((value) => value + 1)}
            />
          ) : null}
          {view === "chat" ? (
            <ChatPage
              recipes={templates.filter((item) => item.kind === "recipe")}
              focus={chatFocus}
              onFocusConsumed={() => setChatFocus(null)}
              onOpenSession={(sessionId, atMs) => openSession(sessionId, atMs)}
              onOpenSettings={() => openSettings("transcription")}
            />
          ) : null}
          {view === "help" ? <HelpPage /> : null}
          {view === "settings" ? (
            <SettingsPage
              key={settingsTab}
              initialTab={settingsTab}
              engineProvider={asrProvider}
              onEngineChange={(next) => void switchProvider(next)}
              voiceReady={Boolean(voiceReady)}
              voiceDownloading={voiceDownloading}
              onDownloadVoice={() => void downloadVoice()}
              onTemplatesChanged={() => void loadTemplates()}
              onSaved={(next) => {
                setMicOnly(next.mic_only_default);
                setLanguage(isCaptureLanguage(next.language) ? next.language : "pt");
                applyEngineSettings(next);
                if (isUiLanguage(next.ui_language)) setLocale(next.ui_language);
              }}
            />
          ) : null}
        </div>
      </main>
      <CommandPalette
        open={paletteOpen}
        sessions={sessions}
        recording={capture.recording}
        onClose={() => setPaletteOpen(false)}
        onOpenSession={openSession}
        onToggleCapture={() => void toggle()}
        onOpenChat={() => openChat()}
        onOpenSettings={() => openSettings()}
        onOpenLive={() => setView("live")}
        onOpenToday={() => setView("today")}
        onOpenTasks={() => setView("tasks")}
      />
      {onboarding?.kind === "welcome" ? (
        <WelcomeModal
          local={asrProvider !== "openai"}
          onClose={() => setOnboarding(null)}
          onTour={startTour}
          onHelp={() => {
            setOnboarding(null);
            setView("help");
          }}
        />
      ) : null}
      {onboarding?.kind === "news" ? (
        <WhatsNewModal
          version={onboarding.version}
          onClose={() => {
            writeStored(LAST_VERSION_KEY, onboarding.version);
            setOnboarding(null);
          }}
        />
      ) : null}
      {tour ? (
        <Tour
          key={tour.key}
          start={tour.start}
          view={view}
          recording={capture.recording}
          hasSession={tourSessions.length > 0}
          onNavigate={(next) => (next === "library" ? openLibrary() : setView(next))}
          onOpenSession={openTourSession}
          onEnd={endTour}
        />
      ) : null}
    </div>
  );
}

const BOOT_RETRY_MS = 25_000;

/** "Failed to fetch" do WebView: porta fechada, motor ainda subindo ou caído. */
function isNetworkError(err: unknown): boolean {
  return err instanceof TypeError || (err instanceof Error && /failed to fetch|networkerror|load failed/i.test(err.message));
}

async function untilBackendAnswers<T>(call: () => Promise<T>, cancelled: () => boolean): Promise<T> {
  const started = Date.now();
  let delay = 250;
  for (;;) {
    try {
      return await call();
    } catch (err) {
      if (!isNetworkError(err) || cancelled() || Date.now() - started > BOOT_RETRY_MS) throw err;
      await new Promise((resolve) => window.setTimeout(resolve, delay));
      delay = Math.min(delay * 2, 2_000);
    }
  }
}

function NavButton({
  tour,
  icon,
  label,
  active,
  onClick,
  badge,
}: {
  icon: IconName;
  label: string;
  active: boolean;
  onClick: () => void;
  badge?: string;
  tour?: string;
}) {
  return (
    <button data-tour={tour} className={active ? "nav-item is-active" : "nav-item"} aria-current={active ? "page" : undefined} onClick={onClick} type="button" title={label}>
      <Icon name={icon} size={18} />
      <span>{label}</span>
      {badge ? <span className={/^\d+$/.test(badge) ? "nav-badge is-count" : "nav-badge"}>{badge}</span> : null}
    </button>
  );
}

/** Item "Gravando" do menu: só existe durante a gravação. O relógio anda aqui dentro, uma vez por segundo, sem redesenhar o App. */
function RecordingNav({ label, capture, active, onClick }: { label: string; capture: CaptureState; active: boolean; onClick: () => void }) {
  const { started_at: startedAt = null, paused_ms: pausedMs = 0, paused_at: pausedAt = null } = capture;
  const [, setTick] = useState(0);
  useEffect(() => {
    // Em pausa o tempo fica parado: sem relógio.
    if (pausedAt) return undefined;
    const timer = window.setInterval(() => setTick((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, [pausedAt]);
  const time = formatClock(activeElapsedMs(startedAt, pausedMs, pausedAt));
  // O nome leva o tempo, mas nada é anunciado a cada segundo: sem aria-live e sem role="timer".
  return (
    <button className={active ? "nav-item is-rec is-active" : "nav-item is-rec"} aria-current={active ? "page" : undefined} aria-label={`${label} ${time}`} onClick={onClick} type="button" title={label}>
      <span className="nav-rec" aria-hidden />
      <span>{label}</span>
      <span className="nav-badge">{time}</span>
    </button>
  );
}

function isSegment(value: unknown): value is Segment {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return typeof record.id === "string" && typeof record.text === "string";
}

function isPhase(value: unknown): value is NonNullable<CaptureState["phase"]> {
  return value === "idle" || value === "loading" || value === "listening" || value === "transcribing";
}

function isMonitor(value: Record<string, unknown>): boolean {
  return Array.isArray(value.bars) && typeof value.rms === "number";
}

function toMonitor(value: Record<string, unknown>): MonitorFrame {
  const bars = Array.isArray(value.bars)
    ? value.bars.filter((item): item is number => typeof item === "number")
    : [];
  return {
    rms: typeof value.rms === "number" ? value.rms : 0,
    speech: Boolean(value.speech),
    bars,
    queued: typeof value.queued === "number" ? value.queued : 0,
    buffer_ms: typeof value.buffer_ms === "number" ? value.buffer_ms : 0,
    phase: typeof value.phase === "string" ? value.phase : "listening",
    whisper_loaded: Boolean(value.whisper_loaded),
    channels: isRecord(value.channels)
      ? {
          mic: toChannel(value.channels.mic) ?? { rms: 0, speech: false },
          system: toChannel(value.channels.system),
        }
      : null,
    voice:
      // Uma voz da sessão (cluster) ou uma pessoa conhecida pela impressão vocal (só person_id).
      isRecord(value.voice) && (typeof value.voice.cluster === "string" || typeof value.voice.person_id === "string")
        ? {
            cluster: typeof value.voice.cluster === "string" ? value.voice.cluster : null,
            person_id: typeof value.voice.person_id === "string" ? value.voice.person_id : null,
            name: typeof value.voice.name === "string" ? value.voice.name : null,
            source: typeof value.voice.source === "string" ? value.voice.source : null,
            at_ms: typeof value.voice.at_ms === "number" ? value.voice.at_ms : 0,
          }
        : null,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object";
}

function toChannel(value: unknown): { rms: number; speech: boolean; echo?: number } | null {
  if (!isRecord(value)) return null;
  return {
    rms: typeof value.rms === "number" ? value.rms : 0,
    speech: Boolean(value.speech),
    echo: typeof value.echo === "number" ? value.echo : undefined,
  };
}

async function getTauriInvoke(): Promise<
  | ((cmd: string) => Promise<{ url: string; token: string }>)
  | null
> {
  if (!("__TAURI_INTERNALS__" in window)) {
    return null;
  }
  try {
    const module = await import("@tauri-apps/api/core");
    return module.invoke as (cmd: string) => Promise<{ url: string; token: string }>;
  } catch {
    return null;
  }
}
