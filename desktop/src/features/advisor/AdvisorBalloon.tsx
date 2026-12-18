import { useId } from "react";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock } from "../../shared/lib/format";
import { SourceLine, WebSource } from "./AdvisorList";
import { ANSWER_KINDS, capsuleText, commentActions } from "./advisorRules";
import { KindLabel } from "./KindLabel";

/** Comentário novo, em dois lugares. Nunca pega o foco e nunca pergunta nada ao modelo.
 *  `live`: estado `new` da barra da gravação; tipo, texto inteiro, origem e uma ação principal (`commentActions`).
 *  Sem Sim/Não e sem "Dispensar": a barra recolhe pelo próprio botão.
 *  `capsule`: o texto abre a lista; trecho de outra reunião vira o aviso fixo. */
export function AdvisorBalloon({
  comment,
  where,
  onDismiss,
  onSeek,
  onOpen,
}: {
  comment: AdvisorComment;
  where: "live" | "capsule";
  onDismiss?: (id: string) => void;
  onSeek?: (ms: number) => void;
  onOpen?: () => void;
}) {
  const t = useT();
  const textId = useId();
  const capsule = where === "capsule";
  const { primary } = commentActions(comment, capsule ? "capsule" : "main");
  const time = formatClock(comment.at_ms);

  if (!capsule) {
    return (
      <div className="advisor-new" aria-live="polite">
        <p className="advisor-new-head">
          <KindLabel kind={comment.kind} />
          <span className="advisor-time">{time}</span>
        </p>
        <p className="advisor-new-text">{comment.text}</p>
        <SourceLine source={comment.source} kind={comment.kind} />
        {primary === "sourceWeb" ? <WebSource source={comment.source} /> : null}
        {primary === "goTo" && onSeek ? (
          <p className="advisor-acts">
            <button
              type="button"
              className="advisor-btn is-primary"
              aria-label={t("advisor.goToAt", { time })}
              onClick={() => onSeek(comment.seek_ms ?? comment.at_ms)}
            >
              {t("advisor.goTo")}
            </button>
          </p>
        ) : null}
      </div>
    );
  }

  const text = capsuleText(comment, t);
  // Aviso de outra reunião já diz o que é: sem linha do tipo. "Confira este dado" mostra o tipo e o aviso que aponta
  // a janela principal, nunca o nome do tipo duas vezes.
  const kindLine =
    ANSWER_KINDS.includes(comment.kind) && (text === comment.text || comment.kind === "correct") ? t(`advisor.kind_${comment.kind}`) : null;
  return (
    <div className="advisor-balloon is-capsule" role="status" aria-live="polite">
      <p className="advisor-meta">
        <strong>{t("advisor.name")}</strong>
        <span className="advisor-time">{time}</span>
      </p>
      {kindLine ? <p className="advisor-kind">{kindLine}</p> : null}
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
      {/* Irmão de "Ver comentários", nunca dentro dele. */}
      {primary === "sourceWeb" ? <WebSource source={comment.source} /> : null}
      {onDismiss ? (
        <p className="advisor-acts">
          <button type="button" className="advisor-btn" onClick={() => onDismiss(comment.id)}>
            {t("advisor.dismiss")}
          </button>
        </p>
      ) : null}
    </div>
  );
}
