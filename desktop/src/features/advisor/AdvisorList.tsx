import type { AdvisorComment, AdvisorSource } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock, formatDay } from "../../shared/lib/format";
import { openExternal } from "../../shared/lib/openExternal";
import { capsuleText, sourceLine, sourceLink } from "./advisorRules";
import { KindLabel } from "./KindLabel";

/** Origem como texto: "Da reunião {título · data}", "Registro usado: ..." (fato e tarefa) ou "Do documento ...".
 *  O título quebra a linha inteiro, sem corte. "Abrir reunião" fica só no leitor. */
export function SourceLine({ source, kind = "" }: { source: AdvisorSource | null | undefined; kind?: string }) {
  const t = useT();
  const line = sourceLine(source, kind, t, formatDay);
  if (line === null) return null;
  return (
    <p className="advisor-source">
      <span>{line}</span>
    </p>
  );
}

/** Fonte da web: botão de texto, nunca âncora. Só abre o que passou por `sourceLink`; sem ele, nada aparece.
 *  O nome do site aparece inteiro (quebra a linha, sem reticências). */
export function WebSource({ source }: { source: AdvisorSource | null | undefined }) {
  const t = useT();
  const link = sourceLink(source);
  if (!link) return null;
  return (
    <p className="advisor-source is-web">
      <button
        type="button"
        className="mini-link"
        aria-label={t("advisor.sourceWebOpen", { host: link.host })}
        onClick={() => void openExternal(link.href).catch(() => undefined)}
      >
        {t("advisor.sourceWeb", { host: link.host })}
      </button>
    </p>
  );
}

/** Lista dos comentários do Conselheiro, na grade única `.advisor-row` (hora, ícone, corpo).
 *  Texto puro e inteiro sempre. Cada linha tem no máximo um controle: a hora vira "Ir para o trecho"
 *  quando há trecho e `onSeek`. `note`: false quando outra lista do mesmo painel já mostra o aviso.
 *  Apagar e "Abrir reunião" ficam só no leitor (`AdvisorReader`).
 *  `capsule`: bolha sobre a chamada, com o texto de `capsuleText` e sem a linha da reunião de origem. */
export function AdvisorList({
  comments,
  compact = false,
  note = true,
  capsule = false,
  onSeek,
}: {
  comments: AdvisorComment[];
  compact?: boolean;
  note?: boolean;
  capsule?: boolean;
  onSeek?: (ms: number) => void;
}) {
  const t = useT();

  return (
    <div className={compact ? "advisor-list is-compact" : "advisor-list"}>
      {note ? <p className="advisor-may-err">{t("advisor.mayErr")}</p> : null}
      <ul>
        {comments.map((item) => {
          const time = formatClock(item.at_ms);
          return (
            <li key={item.id} data-id={item.id} className="advisor-row">
              {item.seek_ms !== null && onSeek ? (
                <button
                  type="button"
                  className="advisor-time advisor-btn"
                  aria-label={t("advisor.goToAt", { time })}
                  onClick={() => onSeek(item.seek_ms ?? item.at_ms)}
                >
                  {time}
                </button>
              ) : (
                <span className="advisor-time">{time}</span>
              )}
              <KindLabel kind={item.kind} />
              <p className="advisor-text">{capsule ? capsuleText(item, t) : item.text}</p>
              {capsule ? null : <SourceLine source={item.source} kind={item.kind} />}
              {capsule && item.kind === "correct" ? null : <WebSource source={item.source} />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
