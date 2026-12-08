import type { AdvisorComment, AdvisorSource } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock, formatDay } from "../../shared/lib/format";
import { openExternal } from "../../shared/lib/openExternal";
import { sourceLabel, sourceLink } from "./advisorRules";
import { KindLabel } from "./KindLabel";

/** Reunião de origem como texto: "Da reunião {título · data}", ou "Registro usado: ..." para fato e tarefa.
 *  O título quebra a linha inteiro, sem corte. "Abrir reunião" fica só no leitor. */
export function SourceLine({ source, kind }: { source: AdvisorSource | null | undefined; kind?: string }) {
  const t = useT();
  if (!source?.session_id) return null;
  const title = source.title ?? "";
  const label = source.started_at ? sourceLabel(title, formatDay(source.started_at)) : title;
  return (
    <p className="advisor-source">
      <span>{t(kind === "fact" || kind === "task" ? "advisor.fromRecord" : "advisor.fromMeeting", { title: label })}</span>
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
 *  Apagar e "Abrir reunião" ficam só no leitor (`AdvisorReader`). */
export function AdvisorList({
  comments,
  compact = false,
  note = true,
  onSeek,
}: {
  comments: AdvisorComment[];
  compact?: boolean;
  note?: boolean;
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
              <p className="advisor-text">{item.text}</p>
              <SourceLine source={item.source} kind={item.kind} />
              <WebSource source={item.source} />
            </li>
          );
        })}
      </ul>
    </div>
  );
}
