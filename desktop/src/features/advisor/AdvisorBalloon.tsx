import { useId } from "react";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock } from "../../shared/lib/format";
import { SourceLine, WebSource, type OpenSource } from "./AdvisorList";
import { ANSWER_KINDS, balloonActions, capsuleText } from "./advisorRules";

/** Balão do Conselheiro, igual nas duas janelas. Nunca pega o foco e nunca pergunta nada ao modelo.
 *  As ações vêm de `balloonActions`. Bolha: o texto abre a lista; trecho de outra reunião vira o aviso fixo. */
export function AdvisorBalloon({
  comment,
  where,
  onDismiss,
  onSeek,
  onOpen,
  onOpenSource,
}: {
  comment: AdvisorComment;
  where: "live" | "capsule";
  onDismiss: (id: string) => void;
  onSeek?: (ms: number) => void;
  onOpen?: () => void;
  onOpenSource?: OpenSource;
}) {
  const t = useT();
  const textId = useId();
  const capsule = where === "capsule";
  const text = capsule ? capsuleText(comment, t) : comment.text;
  const answer = ANSWER_KINDS.includes(comment.kind);
  // Na bolha, o aviso fixo já diz o que é: sem linha do tipo.
  const kindLine = answer && text === comment.text ? t(`advisor.kind_${comment.kind}`) : null;
  const actions = balloonActions(comment, capsule ? "capsule" : "main");
  return (
    <div className={`advisor-balloon is-${where}${answer ? " is-answer" : ""}`} role="status" aria-live="polite">
      <p className="advisor-meta">
        <strong>{t("advisor.name")}</strong>
        <span className="advisor-time">{formatClock(comment.at_ms)}</span>
      </p>
      {kindLine ? <p className="advisor-kind">{kindLine}</p> : null}
      {capsule ? (
        <button
          type="button"
          className="advisor-balloon-text"
          aria-label={t("advisor.seeComments")}
          aria-describedby={textId}
          title={t("advisor.seeComments")}
          onClick={onOpen}
        >
          <span id={textId}>{text}</span>
        </button>
      ) : (
        <>
          <p className="advisor-balloon-text">{text}</p>
          {actions.includes("openSource") ? <SourceLine source={comment.source} onOpen={onOpenSource} /> : null}
        </>
      )}
      {/* Na bolha, irmão de "Ver comentários", nunca dentro dele. */}
      {actions.includes("sourceWeb") ? <WebSource source={comment.source} /> : null}
      <p className="advisor-acts">
        {actions.includes("goTo") && onSeek ? (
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
