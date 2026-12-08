import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";

import { api } from "../shared/api/client";
import type { Brief, ChatFocus, NoteTemplate, Person, SessionBulkAction, SessionDetail, Tag } from "../shared/api/types";
import { UserNotes } from "../features/notes/UserNotes";
import { AdvisorList } from "../features/advisor/AdvisorList";
import { AdvisorReader } from "../features/advisor/AdvisorReader";
import { withRelevant } from "../features/advisor/advisorRules";
import { BriefCard } from "../features/brief/BriefCard";
import { MindMapPanel } from "../features/mindmap/MindMapPanel";
import { MemoryPanel } from "../features/memory/MemoryPanel";
import { ContextPanel } from "../features/context/ContextPanel";
import { templateName } from "../shared/lib/templates";
import { bcp47, pluralForm, useI18n } from "../shared/i18n";
import { AudioPlayer } from "../features/audio/AudioPlayer";
import { FolderSelect } from "../features/session/FolderSelect";
import { SessionRowMenu } from "../features/session/SessionRowMenu";
import { daysLeftInTrash, useSessionActions } from "../features/session/useSessionActions";
import { NoteDocument } from "../features/document/NoteDocument";
import { modeIcon } from "../features/command/CommandPalette";
import { TourButton } from "../features/onboarding/Tour";
import { SummaryPanel } from "../features/summary/SummaryPanel";
import { DockToggle, TranscriptTicker, useTranscriptDock } from "../features/transcript/TranscriptDock";
import { TranscriptList } from "../features/transcript/TranscriptList";
import { VoiceRoster } from "../features/voices/VoiceRoster";
import { VoiceTimeline } from "../features/voices/VoiceTimeline";
import { formatClock, formatDate } from "../shared/lib/format";
import { openLocalPath, parentDirectory, saveBlob } from "../shared/lib/saveFile";
import { buildRoster, countWords, mergeVoicesByPerson } from "../shared/lib/voices";
import { Icon, type IconName } from "../shared/ui/Icon";
import { Button } from "../shared/ui/primitives";
import { SessionTitle } from "../shared/ui/SessionTitle";
import { onTabListKeyDown, panelId, tabId, tabPanelProps } from "../shared/ui/Tabs";
import { useToast } from "../shared/ui/Toast";

interface SessionPageProps {
  sessionId: string;
  seekTo?: number | null;
  templates?: NoteTemplate[];
  notesRevision?: number;
  voicesRevision?: number;
  voiceReady: boolean;
  voiceDownloading: boolean;
  onDownloadVoice: () => void;
  onDeleted: () => void;
  onRenamed?: (title: string) => void;
  onTagsChanged?: () => void;
  languageLocked?: boolean;
  onAsk?: (focus: ChatFocus) => void;
  summaryBusySessionId?: string | null;
  summaryRevision?: number;
  memoryRevision?: number;
  tasksRevision?: number;
  onOpenSession?: (sessionId: string, atMs?: number) => void;
  /** Sessão gravando agora (null sem gravação): o WAV ainda cresce e não pode ser baixado. */
  liveSessionId?: string | null;
}

type ExportFormat = "markdown" | "pdf" | "docx" | "json";
type ExportParts = "all" | "notes" | "transcript";
type SideTab = "doc" | "notes" | "context" | "mindmap" | "memory" | "voices" | "advisor";

const EXPORT_OPTIONS: { format: ExportFormat; label: string; ext: string; filter: string }[] = [
  { format: "markdown", label: "Markdown", ext: "md", filter: "Markdown" },
  { format: "pdf", label: "PDF", ext: "pdf", filter: "PDF" },
  { format: "docx", label: "DOCX", ext: "docx", filter: "Word" },
  { format: "json", label: "JSON", ext: "json", filter: "JSON" },
];

/** Aba do painel lateral: ícone sempre; o texto some quando o painel fica estreito. */
export function SideTabButton<T extends string>({
  id,
  icon,
  label,
  side,
  onPick,
  count,
  dot,
}: {
  id: T;
  icon: IconName;
  label: string;
  side: T;
  onPick: (id: T) => void;
  count?: number;
  /** Ponto de aviso na aba; o texto é o nome acessível do ponto. */
  dot?: string;
}) {
  return (
    <button
      type="button"
      role="tab"
      id={tabId("side", id)}
      aria-selected={side === id}
      aria-controls={panelId("side", id)}
      tabIndex={side === id ? 0 : -1}
      className={side === id ? "is-on" : ""}
      title={label}
      onClick={() => onPick(id)}
    >
      <Icon name={icon} size={15} />
      <span className="tab-label">{label}</span>
      {count ? <span className="tab-count">{count}</span> : null}
      {dot ? <span className="tab-dot" role="img" aria-label={dot} title={dot} /> : null}
    </button>
  );
}

/** Fecha um menu aberto com clique fora ou Esc. */
function useMenuDismiss(open: boolean, ref: RefObject<HTMLElement | null>, setOpen: (open: boolean) => void) {
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, ref, setOpen]);
}

export function SessionPage({
  sessionId,
  seekTo = null,
  templates = [],
  notesRevision = 0,
  voicesRevision = 0,
  voiceReady,
  voiceDownloading,
  onDownloadVoice,
  onDeleted,
  onRenamed,
  onTagsChanged,
  languageLocked = false,
  onAsk: onAskProp,
  summaryBusySessionId = null,
  summaryRevision = 0,
  memoryRevision = 0,
  tasksRevision = 0,
  onOpenSession,
  liveSessionId = null,
}: SessionPageProps) {
  const { t, locale } = useI18n();
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [query, setQuery] = useState("");
  const [loadingSummary, setLoadingSummary] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [catalog, setCatalog] = useState<Tag[]>([]);
  const [assigning, setAssigning] = useState(false);
  const [seekMs, setSeekMs] = useState<number | null>(null);
  const [activeMs, setActiveMs] = useState<number | null>(null);
  const [exportBusy, setExportBusy] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [sideTab, setSide] = useState<SideTab>("doc");
  const [citeMs, setCiteMs] = useState<number | null>(null);
  const [dockMin, toggleDock] = useTranscriptDock();
  const [refining, setRefining] = useState(false);
  const [recipesOpen, setRecipesOpen] = useState(false);
  const [brief, setBrief] = useState<Brief | null>(null);
  const [stillOpen, setStillOpen] = useState<number | null>(null);
  const exportRef = useRef<HTMLDivElement>(null);
  const recipesRef = useRef<HTMLDivElement>(null);
  const toast = useToast();

  const reload = useCallback(async () => {
    setDetail(await api.session(sessionId, true));
  }, [sessionId]);

  // Desfazer pode chegar depois de trocar de conversa: recarrega sempre a que está aberta.
  const reloadRef = useRef(reload);
  reloadRef.current = reload;
  const actions = useSessionActions(
    useCallback(() => {
      onTagsChanged?.();
      return reloadRef.current().catch(() => undefined);
    }, [onTagsChanged]),
    liveSessionId,
  );

  const loadPeople = useCallback(async () => {
    setPeople(await api.people());
  }, []);

  const lastSummaryRevision = useRef(summaryRevision);
  useEffect(() => {
    if (summaryRevision === lastSummaryRevision.current) return;
    lastSummaryRevision.current = summaryRevision;
    void reload();
  }, [summaryRevision, reload]);

  // Ao parar a gravação desta sessão, recarrega: o player aparece mesmo sem resumo automático.
  const lastLive = useRef(liveSessionId);
  useEffect(() => {
    const was = lastLive.current;
    lastLive.current = liveSessionId;
    if (was === sessionId && liveSessionId !== sessionId) void reload();
  }, [liveSessionId, sessionId, reload]);

  const cite = (ms: number) => {
    if (dockMin) toggleDock();
    setCiteMs(ms + Math.random() * 0.5);
    setActiveMs(ms);
    if (detail?.session.has_audio) setSeekMs(ms);
  };

  useEffect(() => {
    void reload();
    void loadPeople();
    void api.tags().then(setCatalog);
    setSeekMs(null);
    setActiveMs(null);
  }, [sessionId, reload, loadPeople]);

  useEffect(() => {
    if (seekTo !== null && seekTo !== undefined) setSeekMs(seekTo);
  }, [seekTo, sessionId]);

  // Na lixeira brief e memória dão 404: só busca depois de saber que a conversa não está lá.
  const loadedId = detail?.session.id;
  const inTrash = Boolean(detail?.session.deleted_at);

  // Reuniões parecidas (mesmo título ou mesmas pessoas) e o que ficou pendente nelas.
  useEffect(() => {
    if (loadedId !== sessionId || inTrash) {
      setBrief(null);
      return;
    }
    let alive = true;
    void api
      .brief({ sessionId })
      .then((next) => alive && setBrief(next))
      .catch(() => alive && setBrief(null));
    return () => {
      alive = false;
    };
  }, [sessionId, loadedId, inTrash, tasksRevision, memoryRevision, detail?.session.title]);

  // Selo da aba Memória = "Segue em aberto" do painel, não as tarefas pendentes.
  useEffect(() => {
    if (loadedId !== sessionId || inTrash) {
      setStillOpen(null);
      return;
    }
    let alive = true;
    void api
      .memory(sessionId)
      .then((next) => alive && setStillOpen(next.still_open.length))
      .catch(() => alive && setStillOpen(null));
    return () => {
      alive = false;
    };
  }, [sessionId, loadedId, inTrash, summaryRevision, memoryRevision, tasksRevision]);

  const lastRevision = useRef(voicesRevision);
  useEffect(() => {
    if (voicesRevision === lastRevision.current) return;
    lastRevision.current = voicesRevision;
    void reload();
  }, [voicesRevision, reload]);

  useMenuDismiss(exportOpen, exportRef, setExportOpen);
  useMenuDismiss(recipesOpen, recipesRef, setRecipesOpen);

  const merged = useMemo(() => mergeVoicesByPerson(detail?.segments ?? []), [detail?.segments]);
  const segments = merged.segments;
  const roster = useMemo(() => buildRoster(segments, people), [segments, people]);
  const words = useMemo(() => countWords(segments), [segments]);



  if (!detail) {
    return <div className="page-loading">{t("session.loading")}</div>;
  }

  // Na lixeira a conversa é só leitura: sem chat e sem gerar a ata de novo.
  const trashedAt = detail.session.deleted_at ?? null;
  const onAsk = trashedAt ? undefined : onAskProp;
  // Comentários do Conselheiro: só leitura no "doc"; a aba própria existe só quando há algum.
  const advisorComments = detail.advisor_comments ?? [];
  // Sob a ata ficam de fora os marcados "Não" (como nas exportações).
  const minutesComments = advisorComments.filter((item) => item.relevant !== false);
  const side: SideTab =
    (trashedAt && sideTab === "memory") || (sideTab === "advisor" && !advisorComments.length) ? "doc" : sideTab;
  const deleteAdvisor = trashedAt
    ? undefined
    : async (commentId: string) => {
        await api.deleteAdvisorComment(sessionId, commentId);
        setDetail((current) =>
          current ? { ...current, advisor_comments: (current.advisor_comments ?? []).filter((item) => item.id !== commentId) } : current,
        );
      };
  // "Comentário relevante?": a tela muda já; se a rota falhar, volta ao valor de antes e o leitor avisa.
  const setRelevant = trashedAt
    ? undefined
    : async (commentId: string, relevant: boolean | null) => {
        const before = advisorComments.find((item) => item.id === commentId)?.relevant ?? null;
        const apply = (value: boolean | null) =>
          setDetail((current) =>
            current ? { ...current, advisor_comments: withRelevant(current.advisor_comments ?? [], commentId, value) } : current,
          );
        apply(relevant);
        try {
          await api.setAdvisorRelevant(sessionId, commentId, relevant);
        } catch (err) {
          apply(before);
          throw err;
        }
      };

  const filtered = query.trim()
    ? segments.filter((item) => item.text.toLowerCase().includes(query.trim().toLowerCase()))
    : segments;
  const recordingNow = detail.session.status === "recording" || liveSessionId === sessionId;
  // Na lixeira o áudio dá 404: sem player.
  const audioReady = detail.session.has_audio && !recordingNow && !trashedAt;

  const rename = async (title: string) => {
    const updated = await api.renameSession(sessionId, title);
    setDetail({ ...detail, session: updated });
    onRenamed?.(updated.title);
    toast.push({ tone: "success", title: t("session.renamed") });
  };

  const generate = async (chosen?: string | null) => {
    if (trashedAt) return;
    setLoadingSummary(true);
    setSummaryError(null);
    try {
      const summary = await api.summarize(sessionId, chosen);
      setDetail((current) =>
        current
          ? {
              ...current,
              summary,
              session: chosen === undefined ? current.session : { ...current.session, template_id: chosen },
            }
          : current,
      );
      setSide("doc");
    } catch (err) {
      setSummaryError(err instanceof Error ? err.message : t("session.noteFail"));
    } finally {
      setLoadingSummary(false);
    }
  };

  const exportFile = async (format: ExportFormat, parts: ExportParts = "all") => {
    const option = EXPORT_OPTIONS.find((item) => item.format === format);
    if (!option) return;
    setExportOpen(false);
    setExportBusy(true);
    try {
      const blob = await api.exportSession(sessionId, format, parts);
      const suffix = parts === "notes" ? ` - ${t("session.exportNotes")}` : parts === "transcript" ? ` - ${t("session.exportTranscript")}` : "";
      const suggestedName = `${detail.session.title}${suffix}.${option.ext}`;
      const result = await saveBlob(blob, suggestedName, [{ name: option.filter, extensions: [option.ext] }]);
      if (result.status === "cancelled") return;
      if (result.status === "error") {
        toast.push({ tone: "error", title: t("session.exportFail"), description: result.message });
        return;
      }
      toast.push({
        tone: "success",
        title: t("session.fileSaved"),
        description: suggestedName,
        action: result.path
          ? { label: t("session.openFolder"), onClick: () => void openLocalPath(parentDirectory(result.path ?? "")) }
          : undefined,
      });
    } catch (err) {
      toast.push({
        tone: "error",
        title: t("session.exportFail"),
        description: err instanceof Error ? err.message : t("session.exportFailBody"),
      });
    } finally {
      setExportBusy(false);
    }
  };

  const act = async (action: SessionBulkAction) => {
    const result =
      action === "purge" ? await actions.purge([detail.session]) : await actions.apply([detail.session], action);
    if (result?.done.includes(sessionId) && (action === "trash" || action === "purge")) onDeleted();
  };

  const assignVoice = async (cluster: string, payload: { person_id?: string | null; name?: string }) => {
    let result = await api.assignVoice(sessionId, cluster, payload);
    for (const other of (merged.members.get(cluster) ?? [cluster]).filter((item) => item !== cluster)) {
      result = await api.assignVoice(sessionId, other, payload);
    }
    setDetail((current) => (current ? { ...current, segments: result.segments } : current));
    await loadPeople();
  };

  const refine = async () => {
    setRefining(true);
    try {
      const result = await api.refineVoices(sessionId);
      setDetail((current) => (current ? { ...current, segments: result.segments } : current));
    } finally {
      setRefining(false);
    }
  };

  const mode = detail.session.capture_mode ?? "meeting";

  return (
    <div className="page session">
      <header data-tour="session-head" className="page-head">
        <div className="page-head-copy">
          <SessionTitle value={detail.session.title} disabled={Boolean(trashedAt)} onCommit={rename} />
          {trashedAt || detail.session.archived_at ? (
            <p className="session-archive-notice" role="status">
              {trashedAt
                ? daysLeftInTrash(trashedAt) === 0
                  ? t("archive.trashNoticeToday")
                  : t(`archive.trashNotice.${pluralForm(locale, daysLeftInTrash(trashedAt))}`, { count: daysLeftInTrash(trashedAt) })
                : t("archive.archivedNotice")}
              <button type="button" onClick={() => void act(trashedAt ? "restore" : "unarchive")}>
                {trashedAt ? t("archive.restore") : t("archive.unarchive")}
              </button>
            </p>
          ) : null}
          <p className="session-meta">
            <span>
              <Icon name={modeIcon(mode)} size={13} />
              {t(`live.${mode}`)}
            </span>
            <span>{formatDate(detail.session.started_at)}</span>
            <span>{formatClock(detail.session.duration_ms)}</span>
            {roster.length ? <span>{t("voices.count", { count: roster.length })}</span> : null}
            {words ? <span>{t("console.words", { count: words.toLocaleString(bcp47(locale)) })}</span> : null}
            {detail.session.language ? <span>{detail.session.language.toUpperCase()}</span> : null}
          </p>
        </div>
        <div className="page-actions">
          {trashedAt ? null : (
          <FolderSelect
            sessionId={sessionId}
            tags={detail.session.tags ?? []}
            catalog={catalog}
            onChange={(tags) => {
              setDetail({ ...detail, session: { ...detail.session, tags } });
              void api.tags().then(setCatalog);
              onTagsChanged?.();
              toast.push({ tone: "success", title: t("session.folderSaved") });
            }}
          />
          )}
          {onAsk ? (
            <Button data-tour="session-ask" variant="quiet" onClick={() => onAsk({ sessionId, sessionTitle: detail.session.title })}>
              <Icon name="chat" size={15} />
              {t("transcript.ask")}
            </Button>
          ) : null}
          {onAsk && templates.some((item) => item.kind === "recipe") ? (
            <div className="export-menu" ref={recipesRef}>
              <Button variant="quiet" aria-expanded={recipesOpen} aria-haspopup="menu" onClick={() => setRecipesOpen((open) => !open)}>
                <Icon name="spark" size={15} />
                {t("recipes.title")}
              </Button>
              {recipesOpen ? (
                <div className="export-menu-list" role="menu">
                  {templates
                    .filter((item) => item.kind === "recipe")
                    .map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        role="menuitem"
                        onClick={() => {
                          setRecipesOpen(false);
                          onAsk({ sessionId, sessionTitle: detail.session.title, prompt: item.body });
                        }}
                      >
                        {templateName(item)}
                      </button>
                    ))}
                </div>
              ) : null}
            </div>
          ) : null}
          <div data-tour="export" className="export-menu" ref={exportRef}>
            <Button disabled={exportBusy} aria-expanded={exportOpen} aria-haspopup="menu" onClick={() => setExportOpen((open) => !open)}>
              <Icon name="export" size={15} />
              {exportBusy ? t("session.exporting") : t("session.export")}
            </Button>
            {exportOpen && !exportBusy ? (
              <div className="export-menu-list is-grouped" role="menu">
                {(["notes", "transcript"] as const).map((parts) => (
                  <div key={parts} className="export-menu-group">
                    <span>{parts === "notes" ? t("session.exportNotes") : t("session.exportTranscript")}</span>
                    {EXPORT_OPTIONS.filter((option) => option.format !== "json").map((option) => (
                      <button key={`${parts}-${option.format}`} type="button" role="menuitem" onClick={() => void exportFile(option.format, parts)}>
                        {option.label}
                        <small>.{option.ext}</small>
                      </button>
                    ))}
                  </div>
                ))}
                <div className="export-menu-group">
                  <span>{t("session.exportAll")}</span>
                  <button type="button" role="menuitem" onClick={() => void exportFile("json")}>
                    JSON
                    <small>.json</small>
                  </button>
                </div>
              </div>
            ) : null}
          </div>
          <TourButton chapter="conversa" />
          <SessionRowMenu
            session={detail.session}
            live={recordingNow}
            triggerClassName="button button-ghost page-actions-more"
            onAction={(action) => void act(action)}
          />
        </div>
      </header>

      {summaryError ? <p className="banner">{summaryError}</p> : null}


      {detail.session.has_audio || detail.segments.length ? (
      <section data-tour="playback" className="panel playback">
        {recordingNow && detail.session.has_audio ? (
          <p className="muted">{t("audio.recording")}</p>
        ) : audioReady ? (
          <AudioPlayer key={detail.session.status} sessionId={sessionId} seekMs={seekMs} onSeeked={() => setSeekMs(null)} onTimeMs={setActiveMs} />
        ) : null}
        <VoiceTimeline
          segments={segments}
          roster={roster}
          durationMs={detail.session.duration_ms}
          playheadMs={audioReady ? activeMs : null}
          onSeek={audioReady ? (ms) => setSeekMs(ms) : undefined}
        />
      </section>
      ) : null}

      <div className={`workspace is-ai-first${dockMin ? " is-dock-min" : ""}${side === "mindmap" ? " is-map" : ""}`}>
        <section data-tour="transcript" className="panel transcript-panel">
          <div className="panel-head">
            <div className="panel-title">
              <h2>{t("live.transcript")}</h2>
              <span className="panel-meta">
                {t(`transcript.${pluralForm(locale, detail.segments.length)}`, { count: detail.segments.length })}
              </span>
            </div>
            <DockToggle min={dockMin} onToggle={toggleDock} />
            {!dockMin ? (
              <label className="search-field">
                <Icon name="search" size={15} />
                <input
                  placeholder={t("session.search")}
                  aria-label={t("session.searchAria")}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                />
              </label>
            ) : null}
          </div>
          {detail.session.transcript_purged_at ? (
            <p className="purged-note">
              <Icon name="shield" size={14} />
              {t("retention.purgedNote")}
            </p>
          ) : null}
          {dockMin ? (
            <TranscriptTicker segments={segments} people={people} live={false} onExpand={toggleDock} />
          ) : (
          <TranscriptList
            focusMs={citeMs}
            segments={filtered}
            query={query}
            emptyHint={query ? t("palette.empty") : t("transcript.emptyPast")}
            emptyDetail={null}
            people={people}
            languageLocked={languageLocked}
            sessionId={sessionId}
            assigningAll={assigning}
            activeMs={activeMs}
            onSeek={audioReady ? (ms) => setSeekMs(ms) : undefined}
            onAskSelected={
              onAsk
                ? (segment) =>
                    onAsk({ sessionId, sessionTitle: detail.session.title, segmentId: segment.id, excerpt: segment.text })
                : undefined
            }
            onAssignAll={
              roster.length
                ? undefined
                : async () => {
                    setAssigning(true);
                    try {
                      const next = await api.assignSpeakers(sessionId);
                      setDetail((current) => (current ? { ...current, segments: next } : current));
                    } finally {
                      setAssigning(false);
                    }
                  }
            }
            onPatchSegment={async (segmentId, payload) => {
              const updated = await api.assignSegmentSpeaker(sessionId, segmentId, payload);
              const speakerChanged = payload.speaker_id !== undefined || Boolean(payload.name);
              // Texto mudou: o comentário que citava a fala saiu no servidor; relê para a aba e o bloco da ata.
              const quoteMayGo = payload.text !== undefined && advisorComments.length > 0;
              if (speakerChanged || quoteMayGo) {
                await reload();
                if (payload.name) await loadPeople();
                return;
              }
              setDetail((current) =>
                current
                  ? { ...current, segments: current.segments.map((item) => (item.id === updated.id ? updated : item)) }
                  : current,
              );
            }}
          />
          )}
        </section>
        <aside className="panel side-panel">
          <div className="tabs" role="tablist" onKeyDown={onTabListKeyDown}>
            <SideTabButton id="doc" icon="spark" label={t("doc.tab")} side={side} onPick={setSide} />
            <SideTabButton id="notes" icon="edit" label={t("notes.tab")} side={side} onPick={setSide} />
            <SideTabButton id="context" icon="attach" label={t("context.tab")} side={side} onPick={setSide} />
            <SideTabButton id="mindmap" icon="mindmap" label={t("mindmap.tab")} side={side} onPick={setSide} />
            {trashedAt ? null : (
              <SideTabButton id="memory" icon="memory" label={t("memory.tab")} side={side} onPick={setSide} count={stillOpen ?? undefined} />
            )}
            <SideTabButton id="voices" icon="voice" label={t("voices.title")} side={side} onPick={setSide} count={roster.length} />
            {advisorComments.length ? (
              <SideTabButton id="advisor" icon="chat" label={t("advisor.tab")} side={side} onPick={setSide} count={advisorComments.length} />
            ) : null}
          </div>
          {side === "notes" ? (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <UserNotes
                sessionId={sessionId}
                recording={false}
                momentMs={activeMs}
                revision={notesRevision + summaryRevision}
                onSeek={cite}
                onTasksChanged={onTagsChanged}
                onAsk={onAsk ? (text) => onAsk({ sessionId, sessionTitle: detail.session.title, prompt: text }) : undefined}
              />
            </div>
          ) : side === "context" ? (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <ContextPanel sessionId={sessionId} revision={summaryRevision} />
            </div>
          ) : side === "mindmap" ? (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <MindMapPanel
                sessionId={sessionId}
                title={detail.session.title}
                hasSummary={Boolean(detail.summary)}
                revision={summaryRevision + tasksRevision}
                onCite={cite}
              />
            </div>
          ) : side === "memory" ? (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <MemoryPanel
                sessionId={sessionId}
                revision={summaryRevision + memoryRevision + tasksRevision}
                onOpenSession={onOpenSession}
                onTasksChanged={onTagsChanged}
                onStillOpen={setStillOpen}
              />
              {brief ? <BriefCard brief={brief} pendingOnly previous onOpenSession={onOpenSession} onTasksChanged={onTagsChanged} /> : null}
            </div>
          ) : side === "advisor" ? (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <AdvisorReader
                comments={advisorComments}
                onSeek={cite}
                onOpenSession={onOpenSession}
                onDelete={deleteAdvisor}
                onRelevant={setRelevant}
                onEmpty={() => document.getElementById(tabId("side", "doc"))?.focus()}
              />
            </div>
          ) : side === "doc" ? (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <NoteDocument
                aiFirst={Boolean(detail.summary)}
                engineRevision={summaryRevision}
                aiNote={
                  <SummaryPanel
                    summary={detail.summary}
                    loading={loadingSummary || summaryBusySessionId === sessionId}
                    disabled={Boolean(trashedAt)}
                    title={detail.session.title}
                    captureMode={mode}
                    templates={templates}
                    templateId={detail.session.template_id ?? null}
                    onGenerate={(chosen) => void generate(chosen)}
                    onCite={cite}
                    onSaveNote={
                      trashedAt
                        ? undefined
                        : async (markdown) => {
                            const summary = await api.saveNote(sessionId, markdown);
                            setDetail({ ...detail, summary });
                          }
                    }
                  />
                }
              />
              {minutesComments.length ? (
                <section className="advisor-minutes" aria-labelledby="advisor-minutes-title">
                  <h3 id="advisor-minutes-title">{t("advisor.minutesTitle")}</h3>
                  <AdvisorList compact comments={minutesComments} onSeek={cite} />
                </section>
              ) : null}
            </div>
          ) : (
            <div className="side-body" {...tabPanelProps("side", side)}>
              <VoiceRoster
                roster={roster}
                people={people}
                engineReady={voiceReady}
                refining={refining}
                onAssign={assignVoice}
                onRefine={() => void refine()}
                onFocusVoice={audioReady ? (voice) => setSeekMs(voice.firstMs) : undefined}
                onDownloadEngine={onDownloadVoice}
                engineBusy={voiceDownloading}
              />
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
