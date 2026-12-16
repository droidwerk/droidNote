import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";
import { createPortal } from "react-dom";

import type { Person, Segment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import type { TranslateFn } from "../../shared/i18n/I18nProvider";
import { copyToClipboard, formatClock, highlight } from "../../shared/lib/format";
import { digitKey, IS_MAC } from "../../shared/lib/platform";
import { formatPlain, splitScene, groupTurns } from "../../shared/lib/segments";
import { useTheme } from "../../shared/lib/theme";
import { speakerName, voiceToken } from "../../shared/lib/voices";
import { Button } from "../../shared/ui/primitives";
import { menuPlacement, scrollDecision, shouldAutoScroll } from "./menuPlacement";
import { turnPatches } from "./turnPatch";

interface SpeakerInfo {
  name: string;
  color: string;
  named: boolean;
  cluster: string | null;
  uncertain: boolean;
}

const UNCERTAIN = 0.42;

function speakerInfo(segment: Segment, people: Person[]): SpeakerInfo {
  const named = Boolean(segment.speaker_id && (people.some((item) => item.id === segment.speaker_id) || segment.speaker_name));
  return {
    name: speakerName(segment, people),
    color: voiceToken(segment),
    named,
    cluster: segment.speaker_cluster ?? null,
    uncertain:
      Boolean(segment.speaker_cluster) &&
      typeof segment.speaker_confidence === "number" &&
      segment.speaker_confidence < UNCERTAIN,
  };
}

/**
 * Menu de nomes aberto. Estado e menu moram na lista, não na linha: ao vivo a linha troca de
 * SegmentRow para TurnRow e remonta, e o menu perderia a rolagem e o foco.
 */
interface ChipMenu {
  forward: boolean;
  name: string;
}

interface ChipMenuProps {
  chipId: string;
  menuOpen: boolean;
  onToggleMenu: () => void;
}

export interface SegmentPatch {
  speaker_id?: string | null;
  name?: string;
  text?: string;
  apply_forward?: boolean;
}

interface TranscriptListProps {
  segments: Segment[];
  query: string;
  emptyHint?: string;
  /** Segunda linha do vazio; null esconde (sessão antiga não vai receber trechos). */
  emptyDetail?: string | null;
  people?: Person[];
  languageLocked?: boolean;
  sessionId?: string | null;
  assigningAll?: boolean;
  activeMs?: number | null;
  /** Momento citado (ata, chat): rola até a fala e destaca. */
  focusMs?: number | null;
  receiving?: boolean;
  liveLabel?: string;
  onSeek?: (ms: number) => void;
  onPatchSegment?: (segmentId: string, payload: SegmentPatch) => Promise<void>;
  onAssignAll?: () => Promise<void>;
  onAskSelected?: (segment: Segment) => void;
}

const LAST_SPEAKER_KEY = "droidnote.lastSpeaker";

export function TranscriptList({
  segments,
  query,
  emptyHint,
  emptyDetail,
  people = [],
  languageLocked = false,
  sessionId,
  assigningAll = false,
  activeMs = null,
  focusMs = null,
  receiving = false,
  liveLabel,
  onSeek,
  onPatchSegment,
  onAssignAll,
  onAskSelected,
}: TranscriptListProps) {
  const scroller = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState<"all" | string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [chipMenu, setChipMenu] = useState<(ChipMenu & { id: string }) | null>(null);
  const [lastSpeakerId, setLastSpeakerId] = useState<string | null>(() => {
    try {
      return window.localStorage.getItem(LAST_SPEAKER_KEY);
    } catch {
      return null;
    }
  });
  const t = useT();
  useTheme();
  // Etiqueta de idioma só quando a conversa mistura idiomas; com um só, é ruído.
  const hideLanguage = languageLocked || new Set(segments.map((item) => item.language).filter(Boolean)).size < 2;

  const stuckToBottom = useRef(true);
  const turns = groupTurns(segments);
  const menuTurn = chipMenu ? turns.find((turn) => turn[0]?.id === chipMenu.id) : undefined;
  const menuOpen = Boolean(menuTurn);

  // A fala do menu deixou de abrir um turno (troca de falante ao vivo): fecha, senão a rolagem fica pausada.
  useEffect(() => {
    if (chipMenu && !menuTurn) setChipMenu(null);
  }, [chipMenu, menuTurn]);

  useEffect(() => {
    if (focusMs === null) return undefined;
    const node = scroller.current;
    if (!node) return undefined;
    const rows = [...node.querySelectorAll<HTMLElement>("article[data-start]")];
    const target =
      rows.find((row) => Number(row.dataset.end) >= focusMs && Number(row.dataset.start) <= focusMs + 1500) ??
      rows.find((row) => Number(row.dataset.end) >= focusMs) ??
      rows[rows.length - 1];
    if (!target) return undefined;
    stuckToBottom.current = false;
    target.scrollIntoView({ block: "center", behavior: "smooth" });
    target.classList.add("is-cited");
    const timer = window.setTimeout(() => target.classList.remove("is-cited"), 1800);
    return () => window.clearTimeout(timer);
  }, [focusMs]);

  useEffect(() => {
    const node = scroller.current;
    if (!node || !shouldAutoScroll(stuckToBottom.current, receiving, menuOpen)) return;
    node.scrollTop = node.scrollHeight;
  }, [segments, receiving, menuOpen]);

  const rememberSpeaker = (personId: string | null | undefined) => {
    if (!personId) return;
    setLastSpeakerId(personId);
    try {
      window.localStorage.setItem(LAST_SPEAKER_KEY, personId);
    } catch {
      /* ignore quota */
    }
  };

  const assignSelected = async (payload: SegmentPatch) => {
    if (!selectedId || !onPatchSegment) return;
    if (payload.speaker_id) rememberSpeaker(payload.speaker_id);
    await onPatchSegment(selectedId, payload);
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)) return;
      if (target?.closest?.(".speaker-menu")) return;
      if (!selectedId || !onPatchSegment) return;
      const digit = digitKey(event, IS_MAC);
      if (digit) {
        const person = people[digit - 1];
        if (!person) return;
        event.preventDefault();
        rememberSpeaker(person.id);
        void onPatchSegment(selectedId, {
          speaker_id: person.id,
          apply_forward: !event.altKey,
        });
      }
      if (event.key === "l" || event.key === "L") {
        if (!lastSpeakerId) return;
        event.preventDefault();
        void onPatchSegment(selectedId, { speaker_id: lastSpeakerId, apply_forward: false });
      }
      if (event.key === "f" || event.key === "F") {
        if (!lastSpeakerId) return;
        event.preventDefault();
        void onPatchSegment(selectedId, { speaker_id: lastSpeakerId, apply_forward: true });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedId, people, lastSpeakerId, onPatchSegment]);

  const trackScroll = () => {
    const node = scroller.current;
    if (!node) return;
    const distance = node.scrollHeight - node.scrollTop - node.clientHeight;
    stuckToBottom.current = distance < 48;
  };

  const patchFor = (turn: Segment[]) =>
    onPatchSegment
      ? async (segmentId: string, payload: SegmentPatch) => {
          if (payload.speaker_id) rememberSpeaker(payload.speaker_id);
          if (payload.speaker_id !== undefined || payload.name) {
            for (const [id, patch] of turnPatches(turn, payload)) {
              await onPatchSegment(id, patch);
            }
            return;
          }
          await onPatchSegment(segmentId, payload);
        }
      : undefined;
  const menuPatch = menuTurn ? patchFor(menuTurn) : undefined;
  const toggleMenu = (id: string) =>
    setChipMenu((current) => (current?.id === id ? null : { id, forward: true, name: "" }));

  const flash = (key: "all" | string) => {
    setCopied(key);
    window.setTimeout(() => setCopied((current) => (current === key ? null : current)), 1400);
  };

  const copyAll = async () => {
    const body = segments
      .map((item) => formatPlain(item, people))
      .join("\n\n");
    if (await copyToClipboard(body)) flash("all");
  };

  const emptyCopy = emptyHint ?? t("transcript.empty");
  const canLabel = Boolean(onPatchSegment);
  const keysActive = canLabel && Boolean(selectedId);

  return (
    <div className={receiving ? "transcript-wrap is-receiving" : "transcript-wrap"}>
      {liveLabel || segments.length > 0 ? (
      <div className="transcript-toolbar">
        <div className="transcript-meta">
          {liveLabel ? <span className="transcript-live">{liveLabel}</span> : null}
        </div>
        <div className="transcript-actions">
          {selectedId && onAskSelected ? (
            <Button
              size="sm"
              variant="quiet"
              onClick={() => {
                const selected = segments.find((item) => item.id === selectedId);
                if (selected) onAskSelected(selected);
              }}
            >
              {t("transcript.ask")}
            </Button>
          ) : null}
          {lastSpeakerId && onPatchSegment && selectedId ? (
            <Button
              size="sm"
              variant="quiet"
              onClick={() => void assignSelected({ speaker_id: lastSpeakerId, apply_forward: true })}
            >
              {t("transcript.fromHere")}
            </Button>
          ) : null}
          {segments.length > 0 ? (
            <Button size="sm" variant="quiet" onClick={() => void copyAll()}>
              {copied === "all" ? t("common.copied") : t("transcript.copyAll")}
            </Button>
          ) : null}
          {onAssignAll && segments.length > 0 ? (
            <Button
              size="sm"
              variant="quiet"
              disabled={assigningAll}
              title={t("transcript.assignTitle")}
              onClick={() => void onAssignAll()}
            >
              {assigningAll ? t("transcript.assigning") : t("transcript.assign")}
            </Button>
          ) : null}
        </div>
      </div>
      ) : null}
      {keysActive ? (
        <p className={keysActive ? "transcript-keys is-active" : "transcript-keys"}>
          {(
            <>
              <span>
                <kbd>1–9</kbd>
                {t("transcript.keysLabel")}
              </span>
              <span>
                <kbd>L</kbd>
                {t("transcript.keysRepeat")}
              </span>
              <span>
                <kbd>F</kbd>
                {t("transcript.keysForward")}
              </span>
            </>
          )}
        </p>
      ) : null}
      <div className="transcript-well">
        {segments.length === 0 ? (
          <div className={receiving ? "transcript-empty is-live" : "transcript-empty"}>
            <span className="transcript-empty-pulse" aria-hidden />
            <div>
              <strong>{emptyCopy}</strong>
              {emptyDetail === null ? null : <p>{emptyDetail ?? t("transcript.emptyHint")}</p>}
            </div>
          </div>
        ) : (
          <div className="transcript" ref={scroller} onScroll={trackScroll}>
        {turns.map((turn) => {
          const head = turn[0];
          if (!head) return null;
          const speaker = speakerInfo(head, people);
          const live = turn.some(
            (segment) =>
              activeMs !== null &&
              activeMs >= segment.start_ms &&
              activeMs < Math.max(segment.end_ms, segment.start_ms + 1),
          );
          const patch = patchFor(turn);
          const chip = { chipId: head.id, menuOpen: chipMenu?.id === head.id, onToggleMenu: () => toggleMenu(head.id) };
          if (turn.length === 1) {
            return (
              <SegmentRow
                key={head.id}
                segment={head}
                scene={splitScene(head.text)}
                speaker={speaker}
                continued={false}
                query={query}
                languageLocked={hideLanguage}
                sessionId={sessionId}
                copied={copied === head.id}
                selected={selectedId === head.id}
                live={live}
                people={people}
                t={t}
                onSelect={() => setSelectedId(head.id)}
                onSeek={onSeek}
                onPatchSegment={patch}
                onCopied={() => flash(head.id)}
                {...chip}
              />
            );
          }
          return (
            <TurnRow
              key={head.id}
              turn={turn}
              speaker={speaker}
              query={query}
              languageLocked={hideLanguage}
              sessionId={sessionId}
              copied={copied === head.id}
              selected={turn.some((item) => item.id === selectedId)}
              live={live}
              t={t}
              onSelect={() => setSelectedId(head.id)}
              onSeek={onSeek}
              onPatchSegment={patch}
              onCopied={() => flash(head.id)}
              {...chip}
            />
          );
        })}
          </div>
        )}
        {chipMenu && menuTurn?.[0] && menuPatch ? (
          <SpeakerMenu
            key={chipMenu.id}
            chipId={chipMenu.id}
            turn={menuTurn}
            scroller={scroller}
            speaker={speakerInfo(menuTurn[0], people)}
            people={people}
            lastSpeakerId={lastSpeakerId}
            t={t}
            menu={chipMenu}
            onMenu={(next) => setChipMenu(next && { ...next, id: chipMenu.id })}
            onAssign={(payload) => menuPatch(chipMenu.id, payload)}
          />
        ) : null}
      </div>
    </div>
  );
}

function TurnRow({
  turn,
  speaker,
  query,
  languageLocked,
  sessionId,
  copied,
  selected,
  live,
  t,
  onSelect,
  onSeek,
  onPatchSegment,
  onCopied,
  ...chip
}: ChipMenuProps & {
  turn: Segment[];
  speaker: SpeakerInfo;
  query: string;
  languageLocked: boolean;
  sessionId?: string | null;
  copied: boolean;
  selected: boolean;
  live: boolean;
  t: TranslateFn;
  onSelect: () => void;
  onSeek?: (ms: number) => void;
  onPatchSegment?: (segmentId: string, payload: SegmentPatch) => Promise<void>;
  onCopied: () => void;
}) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const head = turn[0];
  if (!head) return null;
  const editable = Boolean(onPatchSegment && sessionId);
  const classes = ["segment", "turn"];
  if (selected) classes.push("is-selected");
  if (live) classes.push("is-live");
  const joined = turn.map((item) => splitScene(item.text).body).join(" ");
  const language = turn.find((item) => item.language)?.language;

  return (
    <article
      data-start={turn[0]?.start_ms}
      data-end={turn[turn.length - 1]?.end_ms}
      className={classes.join(" ")}
      style={{ "--chip": speaker.color } as CSSProperties}
      onClick={onSelect}
    >
      <span className="segment-rail" aria-hidden="true" />
      <div className="segment-body">
        <div className="segment-head">
          {onPatchSegment && sessionId ? (
            <SpeakerChip speaker={speaker} t={t} {...chip} />
          ) : (
            <span className={speaker.named || speaker.cluster ? "speaker-chip" : "speaker-chip empty"}>
              {speaker.name}
            </span>
          )}
          <div className="segment-actions">
            <time
              className={onSeek ? "segment-time is-seekable" : "segment-time"}
              onClick={(event) => {
                if (!onSeek) return;
                event.stopPropagation();
                onSeek(head.start_ms);
              }}
            >
              {formatClock(head.start_ms)}
            </time>
            {!languageLocked && language ? <span className="lang">{language}</span> : null}
            <Button
              size="sm"
              variant="quiet"
              className="segment-action"
              onClick={() => {
                void copyToClipboard(joined).then((ok) => {
                  if (ok) onCopied();
                });
              }}
            >
              {copied ? t("common.copied") : t("common.copy")}
            </Button>
          </div>
        </div>
        <div className="turn-text">
          {turn.map((segment) => (
            <SegmentText
              key={segment.id}
              segmentId={segment.id}
              scene={splitScene(segment.text)}
              query={query}
              editing={editingId === segment.id}
              t={t}
              onStartEdit={() => setEditingId(segment.id)}
              onCancel={() => setEditingId(null)}
              onSave={
                onPatchSegment && editable
                  ? async (text) => {
                      await onPatchSegment(segment.id, { text, apply_forward: false });
                      setEditingId(null);
                    }
                  : undefined
              }
            />
          ))}
        </div>
      </div>
    </article>
  );
}

function SegmentRow({
  segment,
  scene,
  speaker,
  continued,
  query,
  languageLocked,
  sessionId,
  copied,
  selected,
  live,
  people,
  t,
  onSelect,
  onSeek,
  onPatchSegment,
  onCopied,
  ...chip
}: ChipMenuProps & {
  segment: Segment;
  scene: { label: string | null; body: string };
  speaker: SpeakerInfo;
  continued: boolean;
  query: string;
  languageLocked: boolean;
  sessionId?: string | null;
  copied: boolean;
  selected: boolean;
  live: boolean;
  people: Person[];
  t: TranslateFn;
  onSelect: () => void;
  onSeek?: (ms: number) => void;
  onPatchSegment?: (segmentId: string, payload: SegmentPatch) => Promise<void>;
  onCopied: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const editable = Boolean(onPatchSegment && sessionId);
  const classes = ["segment"];
  if (continued) classes.push("continued");
  if (selected) classes.push("is-selected");
  if (live) classes.push("is-live");

  return (
    <article
      data-start={segment.start_ms}
      data-end={segment.end_ms}
      className={classes.join(" ")}
      style={{ "--chip": speaker.color } as CSSProperties}
      onClick={onSelect}
    >
      <span className="segment-rail" aria-hidden="true" />
      <div className="segment-body">
        <div className="segment-head">
          {onPatchSegment && sessionId ? (
            <SpeakerChip speaker={speaker} t={t} {...chip} />
          ) : (
            <span className={speaker.named || speaker.cluster ? "speaker-chip" : "speaker-chip empty"}>
              {speaker.name}
            </span>
          )}
          <div className="segment-actions">
            <time
              className={onSeek ? "segment-time is-seekable" : "segment-time"}
              onClick={(event) => {
                if (!onSeek) return;
                event.stopPropagation();
                onSeek(segment.start_ms);
              }}
            >
              {formatClock(segment.start_ms)}
            </time>
            {!languageLocked && segment.language ? <span className="lang">{segment.language}</span> : null}
            <Button
              size="sm"
              variant="quiet"
              className="segment-action"
              onClick={() => {
                void copyToClipboard(formatPlain(segment, people)).then((ok) => {
                  if (ok) onCopied();
                });
              }}
            >
              {copied ? t("common.copied") : t("common.copy")}
            </Button>
            {editable ? (
              <Button size="sm" variant="quiet" className="segment-action" onClick={() => setEditing(true)}>
                {t("transcript.edit")}
              </Button>
            ) : null}
          </div>
        </div>
        <SegmentText
          segmentId={segment.id}
          scene={scene}
          query={query}
          editing={editing}
          t={t}
          onStartEdit={() => setEditing(true)}
          onCancel={() => setEditing(false)}
          onSave={
            onPatchSegment
              ? async (text) => {
                  await onPatchSegment(segment.id, { text, apply_forward: false });
                  setEditing(false);
                }
              : undefined
          }
        />
      </div>
    </article>
  );
}

function SegmentText({
  segmentId,
  scene,
  query,
  editing,
  t,
  onSave,
  onCancel,
  onStartEdit,
}: {
  segmentId: string;
  scene: { label: string | null; body: string };
  query: string;
  editing: boolean;
  t: TranslateFn;
  onSave?: (text: string) => Promise<void>;
  onCancel: () => void;
  onStartEdit: () => void;
}) {
  const [draft, setDraft] = useState(scene.body);

  useEffect(() => {
    if (!editing) setDraft(scene.body);
  }, [scene.body, editing]);

  if (editing && onSave) {
    return (
      <div className="segment-edit">
        <textarea
          className="segment-textarea"
          value={draft}
          autoFocus
          rows={Math.min(8, Math.max(3, draft.split("\n").length + 1))}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              event.preventDefault();
              setDraft(scene.body);
              onCancel();
            }
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
              event.preventDefault();
              void onSave(draft);
            }
          }}
        />
        <div className="segment-edit-actions">
          <Button size="sm" variant="primary" onClick={() => void onSave(draft)}>
            {t("common.save")}
          </Button>
          <Button
            size="sm"
            onClick={() => {
              setDraft(scene.body);
              onCancel();
            }}
          >
            {t("common.cancel")}
          </Button>
        </div>
      </div>
    );
  }

  return (
    <p
      className={onSave ? "segment-text editable" : "segment-text"}
      onDoubleClick={() => {
        if (onSave) onStartEdit();
      }}
    >
      {scene.label ? <span className="scene-tag">{scene.label}</span> : null}
      {highlight(scene.body, query).map((part, index) =>
        query && part.toLowerCase() === query.trim().toLowerCase() ? (
          <mark className="mark" key={`${segmentId}-${index}`}>
            {part}
          </mark>
        ) : (
          <span key={`${segmentId}-${index}`}>{part}</span>
        ),
      )}
    </p>
  );
}

function SpeakerChip({
  speaker,
  t,
  chipId,
  menuOpen,
  onToggleMenu,
}: ChipMenuProps & {
  speaker: SpeakerInfo;
  t: TranslateFn;
}) {
  return (
    <div className="speaker-picker">
      <button
        type="button"
        data-chip-for={chipId}
        aria-expanded={menuOpen}
        className={[
          "speaker-chip",
          speaker.named || speaker.cluster ? "" : "empty",
          speaker.uncertain ? "is-uncertain" : "",
        ].filter(Boolean).join(" ")}
        title={speaker.uncertain ? t("voices.lowConfidence") : undefined}
        aria-label={speaker.uncertain ? `${speaker.name}, ${t("voices.lowConfidence")}` : undefined}
        onClick={(event) => {
          event.stopPropagation();
          onToggleMenu();
        }}
      >
        <span className="speaker-dot" aria-hidden />
        {speaker.name}
      </button>
    </div>
  );
}

function SpeakerMenu({
  chipId,
  turn,
  scroller,
  speaker,
  people,
  lastSpeakerId,
  t,
  menu,
  onMenu,
  onAssign,
}: {
  chipId: string;
  turn: Segment[];
  scroller: RefObject<HTMLDivElement | null>;
  speaker: SpeakerInfo;
  people: Person[];
  lastSpeakerId: string | null;
  t: TranslateFn;
  menu: ChipMenu;
  onMenu: (next: ChipMenu | null) => void;
  onAssign: (payload: SegmentPatch) => Promise<void>;
}) {
  const { forward, name } = menu;
  const menuRef = useRef<HTMLDivElement>(null);
  // A etiqueta é achada a cada uso: a linha pode ter remontado com outro botão no lugar.
  const anchor = () => scroller.current?.querySelector<HTMLElement>(`[data-chip-for="${CSS.escape(chipId)}"]`) ?? null;
  const [rect, setRect] = useState<DOMRect | null>(() => anchor()?.getBoundingClientRect() ?? null);
  const onMenuRef = useRef(onMenu);
  onMenuRef.current = onMenu;

  // Fecha e devolve o foco à etiqueta (teclado continua de onde estava).
  const done = () => {
    onMenuRef.current(null);
    anchor()?.focus();
  };

  const commitNew = async () => {
    const cleaned = name.trim();
    if (!cleaned) return;
    await onAssign({ name: cleaned, apply_forward: forward });
    done();
  };

  // Fala nova ao vivo pode remontar a linha: mede a etiqueta de novo.
  useLayoutEffect(() => {
    const node = anchor();
    if (node) setRect(node.getBoundingClientRect());
  }, [turn]);

  useEffect(() => {
    menuRef.current?.querySelector<HTMLElement>("input, button")?.focus({ preventScroll: true });
  }, []);

  useEffect(() => {
    const onDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (anchor()?.contains(target) || menuRef.current?.contains(target)) return;
      onMenuRef.current(null);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") done();
    };
    // Rolar a lista do menu é uso normal; rolar a transcrição só reposiciona, até a etiqueta sair de vista.
    // Também roda no resize, onde o alvo é window (não é Node).
    const onScroll = (event: Event) => {
      const target = event.target instanceof Node ? event.target : null;
      const node = anchor();
      const box = node?.getBoundingClientRect();
      const area = scroller.current?.getBoundingClientRect();
      const visible = Boolean(box && area && box.bottom > area.top && box.top < area.bottom);
      const decision = scrollDecision(Boolean(target && menuRef.current?.contains(target)), visible);
      if (decision === "close") onMenuRef.current(null);
      else if (decision === "reposition" && box) setRect(box);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    document.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onScroll);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onScroll);
    };
  }, [chipId]);

  if (!rect) return null;
  return createPortal(
    <div
      className="speaker-menu portal"
      ref={menuRef}
      style={menuPlacement(rect, { width: window.innerWidth, height: window.innerHeight })}
    >
      <label className="check-control speaker-forward">
        <input
          type="checkbox"
          checked={forward}
          onChange={(event) => onMenu({ name, forward: event.target.checked })}
        />
        <span className="check-box" aria-hidden />
        <span>
          <strong>{speaker.cluster ? t("voices.applyVoice") : t("transcript.forwardTitle")}</strong>
          <small>{speaker.cluster ? t("voices.applyVoiceHint") : t("transcript.forwardHint")}</small>
        </span>
      </label>
      {lastSpeakerId
        ? people
            .filter((person) => person.id === lastSpeakerId)
            .map((person) => (
              <button
                key={`last-${person.id}`}
                type="button"
                onClick={() => {
                  void onAssign({ speaker_id: person.id, apply_forward: forward });
                  done();
                }}
              >
                {t("transcript.lastSpeaker", { name: person.name })}
              </button>
            ))
        : null}
      {people.map((person) => (
        <button
          key={person.id}
          type="button"
          onClick={() => {
            void onAssign({ speaker_id: person.id, apply_forward: forward });
            done();
          }}
        >
          {person.name}
        </button>
      ))}
      {speaker.named ? (
        <button
          type="button"
          onClick={() => {
            void onAssign({ speaker_id: null, apply_forward: false });
            done();
          }}
        >
          {t("transcript.noSpeaker")}
        </button>
      ) : null}
      <input
        className="search"
        placeholder={t("transcript.registerName")}
        aria-label={t("transcript.registerName")}
        value={name}
        onChange={(event) => onMenu({ forward, name: event.target.value })}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            void commitNew();
          }
        }}
      />
    </div>,
    document.body,
  );
}
