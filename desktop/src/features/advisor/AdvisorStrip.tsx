import { useRef, useState } from "react";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { useFlag } from "../../shared/lib/useFlag";
import { AdvisorBalloon } from "./AdvisorBalloon";
import { AdvisorList, type OpenSource } from "./AdvisorList";
import { LiveAsk } from "./LiveAsk";
import type { AdvisorMode } from "./advisorRules";

const LINE_KEY: Record<AdvisorMode, string> = {
  off: "advisor.offLine",
  ask: "advisor.askLine",
  auto: "advisor.watching",
  quiet: "advisor.quietLine",
};

/** Faixa do Conselheiro no fim do painel lateral da gravação. Todo alvo é um botão com texto. */
export function AdvisorStrip({
  mode,
  sessionId,
  onOpenSettings,
  comments = [],
  balloon = null,
  onDismiss,
  onDelete,
  onSeek,
  onOpenSource,
}: {
  mode: AdvisorMode;
  sessionId: string;
  onOpenSettings: () => void;
  comments?: AdvisorComment[];
  balloon?: AdvisorComment | null;
  onDismiss?: (id: string) => void;
  onDelete?: (id: string) => Promise<void>;
  onSeek?: (ms: number) => void;
  onOpenSource?: OpenSource;
}) {
  const t = useT();
  const [open, toggle] = useFlag("advisor.askOpen");
  const [listOpen, setListOpen] = useState(false);
  const askButton = useRef<HTMLButtonElement>(null);

  if (mode === "off") {
    return (
      <div className="advisor-strip" data-tour="advisor">
        <p className="advisor-line">
          <span>{t(LINE_KEY.off)}</span>
          <button type="button" className="mini-link" onClick={onOpenSettings}>
            {t("advisor.openSettings")}
          </button>
        </p>
      </div>
    );
  }

  const count = mode === "ask" ? 0 : comments.length;
  return (
    <div className="advisor-strip" data-tour="advisor">
      {balloon && onDismiss ? <AdvisorBalloon comment={balloon} where="live" onDismiss={onDismiss} onSeek={onSeek} onOpenSource={onOpenSource} /> : null}
      <p className="advisor-line">
        <span>{t(LINE_KEY[mode])}</span>
        {count ? (
          <button type="button" className="mini-link" aria-expanded={listOpen} aria-controls="advisor-comments" onClick={() => setListOpen((value) => !value)}>
            {t("advisor.seeCount", { count })}
          </button>
        ) : null}
        <button ref={askButton} type="button" className="mini-link" aria-expanded={open} aria-controls="advisor-ask" onClick={toggle}>
          {t("advisor.openAsk")}
        </button>
      </p>
      {count && listOpen ? (
        <div id="advisor-comments" className="advisor-scroll">
          <AdvisorList
            comments={comments}
            onSeek={onSeek}
            onDelete={onDelete}
            onOpenSource={onOpenSource}
            onEmpty={() => askButton.current?.focus()}
          />
        </div>
      ) : null}
      {/* Fica montado quando fechado: a resposta não se perde ao recolher. */}
      <div id="advisor-ask" hidden={!open}>
        <LiveAsk key={sessionId} sessionId={sessionId} mode={mode} listShown={Boolean(count) && listOpen} onOpenSource={onOpenSource} />
      </div>
    </div>
  );
}
