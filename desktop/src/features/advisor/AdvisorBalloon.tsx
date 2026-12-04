import { useId } from "react";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock } from "../../shared/lib/format";

/** Balão do Conselheiro, igual nas duas janelas. Nunca pega o foco e nunca pergunta nada ao modelo.
 *  Tela da gravação: "Ir para o trecho" e "Dispensar". Bolha: o texto abre a lista; só "Dispensar". */
export function AdvisorBalloon({
  comment,
  where,
  onDismiss,
  onSeek,
  onOpen,
}: {
  comment: AdvisorComment;
  where: "live" | "capsule";
  onDismiss: (id: string) => void;
  onSeek?: (ms: number) => void;
  onOpen?: () => void;
}) {
  const t = useT();
  const textId = useId();
  return (
    <div className={`advisor-balloon is-${where}`} role="status" aria-live="polite">
      <p className="advisor-meta">
        <strong>{t("advisor.name")}</strong>
        <span className="advisor-time">{formatClock(comment.at_ms)}</span>
      </p>
      {where === "capsule" ? (
        <button
          type="button"
          className="advisor-balloon-text"
          aria-label={t("advisor.seeComments")}
          aria-describedby={textId}
          title={t("advisor.seeComments")}
          onClick={onOpen}
        >
          <span id={textId}>{comment.text}</span>
        </button>
      ) : (
        <p className="advisor-balloon-text">{comment.text}</p>
      )}
      <p className="advisor-acts">
        {where === "live" && comment.seek_ms !== null && onSeek ? (
          <button type="button" className="mini-link" onClick={() => onSeek(comment.seek_ms ?? comment.at_ms)}>
            {t("advisor.goTo")}
          </button>
        ) : null}
        <button type="button" className="mini-link" onClick={() => onDismiss(comment.id)}>
          {t("advisor.dismiss")}
        </button>
      </p>
    </div>
  );
}
