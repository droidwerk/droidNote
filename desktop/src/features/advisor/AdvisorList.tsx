import { useState } from "react";

import type { AdvisorComment } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { formatClock } from "../../shared/lib/format";

/** Lista dos comentários do Conselheiro. Texto puro sempre (nada de links nem HTML).
 *  `compact`: sem o botão de apagar. */
export function AdvisorList({
  comments,
  compact = false,
  onSeek,
  onDelete,
}: {
  comments: AdvisorComment[];
  compact?: boolean;
  onSeek?: (ms: number) => void;
  onDelete?: (id: string) => Promise<void>;
}) {
  const t = useT();
  const [failed, setFailed] = useState(false);

  const remove = async (id: string) => {
    setFailed(false);
    try {
      await onDelete?.(id);
    } catch {
      setFailed(true);
    }
  };

  return (
    <div className={compact ? "advisor-list is-compact" : "advisor-list"}>
      <p className="advisor-may-err">{t("advisor.mayErr")}</p>
      <ul>
        {comments.map((item) => (
          <li key={item.id}>
            <p className="advisor-meta">
              <span className="advisor-time">{formatClock(item.at_ms)}</span>
              <span>{t(`advisor.kind_${item.kind}`)}</span>
            </p>
            <p className="advisor-text">{item.text}</p>
            {(item.seek_ms !== null && onSeek) || (!compact && onDelete) ? (
              <p className="advisor-acts">
                {item.seek_ms !== null && onSeek ? (
                  <button type="button" className="mini-link" onClick={() => onSeek(item.seek_ms ?? item.at_ms)}>
                    {t("advisor.goTo")}
                  </button>
                ) : null}
                {!compact && onDelete ? (
                  <button type="button" className="mini-link is-danger" onClick={() => void remove(item.id)}>
                    {t("advisor.delete")}
                  </button>
                ) : null}
              </p>
            ) : null}
          </li>
        ))}
      </ul>
      {failed ? (
        <p className="field-help field-warn" role="alert">
          {t("archive.deleteFail")}
        </p>
      ) : null}
    </div>
  );
}
