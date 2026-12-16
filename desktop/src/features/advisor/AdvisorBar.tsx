import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { api } from "../../shared/api/client";
import type { AdvisorComment, AdvisorStatus } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock } from "../../shared/lib/format";
import { Icon } from "../../shared/ui/Icon";
import { AdvisorBalloon } from "./AdvisorBalloon";
import { AdvisorList } from "./AdvisorList";
import { LiveAsk } from "./LiveAsk";
import { availableFrom, DEFAULT_KINDS, NEED_LINE, whyLine, type AdvisorMode } from "./advisorRules";

const MODE_LINE = { ask: "advisor.askLine", auto: "advisor.watching", quiet: "advisor.quietLine" } as const;

/** Barra do Conselheiro no fim da tela da gravação (F2): terceiro filho de `.workspace`, nada por cima de nada.
 *  Estados em `data-state`: `bar` (uma linha, um botão), `new` (o comentário novo, só em "Comenta sozinho";
 *  o tempo para enquanto o ponteiro ou o foco está nele) e `open` (lista, linha do motivo e pergunta).
 *  Começa recolhida em toda gravação: o pai troca a `key` pela sessão. */
export function AdvisorBar({
  mode,
  status,
  sessionId,
  comments,
  balloon = null,
  onDismiss,
  onSeek,
  onOpenSettings,
  onOpenEngine,
}: {
  mode: AdvisorMode;
  status: AdvisorStatus;
  sessionId: string;
  comments: AdvisorComment[];
  /** Comentário novo dentro do tempo (`balloonFor`); `onDismiss` o tira ao recolher. */
  balloon?: AdvisorComment | null;
  onDismiss?: (id: string) => void;
  onSeek?: (ms: number) => void;
  /** Aba "Conselheiro" das preferências. */
  onOpenSettings: () => void;
  /** Aba "Transcrição" (motor, chave e aviso da OpenAI). */
  onOpenEngine: () => void;
}) {
  const t = useT();
  const openId = useId();
  const toggleRef = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  // Ponteiro ou foco no comentário novo: ele fica, mesmo depois do tempo.
  const [held, setHeld] = useState<AdvisorComment | null>(null);
  // Só a regra "pesquisa desligada" da linha do motivo lê os tipos; muda junto com o modo.
  const [kinds, setKinds] = useState<readonly string[]>(DEFAULT_KINDS);
  useEffect(() => {
    let live = true;
    void api
      .getSettings()
      .then((settings) => {
        if (live) setKinds(settings.advisor_kinds ?? DEFAULT_KINDS);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [mode]);

  const available = availableFrom(status.available);
  if (available !== "ok" || mode === "off") {
    const off = available === "ok";
    return (
      <section className="advisor-bar" data-state="bar" aria-label={t("advisor.name")} data-tour="advisor">
        <p className="advisor-bar-line">
          <span className="advisor-bar-name">
            <Icon name="chat" size={16} />
            <span role="status">{t(off ? "advisor.offLine" : NEED_LINE[available])}</span>
          </span>
          <button type="button" className="advisor-btn" onClick={off ? onOpenSettings : onOpenEngine}>
            {t(off ? "advisor.openSettings" : "advisor.openEngine")}
          </button>
        </p>
      </section>
    );
  }

  const ask = mode === "ask";
  const fresh = open ? null : (balloon ?? held);
  const state = open ? "open" : fresh ? "new" : "bar";
  const newest = comments.length ? comments[comments.length - 1] : null;
  const summary = ask
    ? null
    : newest
      ? t("advisor.barSummary", { count: comments.length, kind: t(`advisor.kind_${newest.kind}`), time: formatClock(newest.at_ms) })
      : t("advisor.barNone");
  const why = whyLine(status, mode, kinds);

  // Recolher (botão, Esc): o comentário novo que estava à vista não volta.
  const collapse = () => {
    if (balloon) onDismiss?.(balloon.id);
    setHeld(null);
    setOpen(false);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== "Escape" || state === "bar") return;
    event.stopPropagation();
    collapse();
    toggleRef.current?.focus();
  };

  return (
    <section className="advisor-bar" data-state={state} aria-label={t("advisor.name")} data-tour="advisor" onKeyDown={onKeyDown}>
      <p className="advisor-bar-line">
        <span className="advisor-bar-name">
          <Icon name="chat" size={16} />
          {t(MODE_LINE[mode])}
        </span>
        <span className="advisor-bar-sum" role="status">
          {summary}
        </span>
        <button
          ref={toggleRef}
          type="button"
          className="advisor-btn"
          aria-expanded={open}
          aria-controls={openId}
          onClick={() => (state === "bar" ? setOpen(true) : collapse())}
        >
          {t(state !== "bar" ? "advisor.collapse" : ask ? "advisor.openAsk" : "advisor.seeAll")}
        </button>
      </p>
      {fresh ? (
        <div
          className="advisor-bar-new"
          onPointerEnter={() => setHeld(fresh)}
          onPointerLeave={(event) => {
            if (!event.currentTarget.contains(document.activeElement)) setHeld(null);
          }}
          onFocus={() => setHeld(fresh)}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null) && !event.currentTarget.matches(":hover")) setHeld(null);
          }}
        >
          <AdvisorBalloon comment={fresh} where="live" onSeek={onSeek} />
        </div>
      ) : null}
      {/* Fica montado quando recolhido: a resposta da pergunta não se perde. */}
      <div id={openId} className="advisor-bar-open">
        <div className="advisor-bar-info">
          <p className="advisor-may-err">{t("advisor.mayErr")}</p>
          {why ? (
            <p className="advisor-why" role="status">
              {why.atMs !== null ? `${formatClock(why.atMs)} · ` : ""}
              {t(why.key)}
            </p>
          ) : null}
        </div>
        {ask ? null : (
          <div className="advisor-bar-list">
            <AdvisorList comments={[...comments].reverse()} note={false} onSeek={onSeek} />
          </div>
        )}
        <LiveAsk sessionId={sessionId} mode={mode} listShown canCheck />
      </div>
    </section>
  );
}
