import { useState } from "react";

import type { Settings } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { Card } from "../../shared/ui/primitives";
import { modeFrom, noticeKey, shownMode, type AdvisorMode } from "./advisorRules";

type Persist = (payload: Partial<Settings>) => Promise<Settings>;

/** S1: só os dois modos que já fazem algo. "Comenta sozinho" e "Só anota" entram na S2. */
const MODES: readonly AdvisorMode[] = ["off", "ask"];

/** Aba Conselheiro das Preferências. Cada troca salva na hora, como as outras abas. */
export function AdvisorSettings({ settings, persist }: { settings: Settings; persist: Persist }) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const mode = modeFrom(settings.advisor_mode);
  const shown = shownMode(mode, false);
  const notice = noticeKey(mode, settings.provider);

  const choose = async (next: AdvisorMode) => {
    setError(null);
    try {
      const saved = await persist({ advisor_mode: next });
      // Backend sem o campo ignora o pedido: diz que não salvou em vez de fingir.
      if (modeFrom(saved.advisor_mode) !== next) setError(t("settings.saveFail"));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.saveFail"));
    }
  };

  return (
    <Card className="settings-card settings-card-wide">
      <h2>{t("advisor.name")}</h2>
      <p className="advisor-lead">{t("advisor.lead")}</p>
      {settings.advisor_heavy ? <p className="field-help field-warn">{t("advisor.heavy")}</p> : null}
      <strong id="advisor-mode-label">{t("advisor.modeLabel")}</strong>
      <div className="advisor-modes" role="radiogroup" aria-labelledby="advisor-mode-label">
        {MODES.map((id) => (
          <label key={id} className="check-control">
            <input type="radio" name="advisor-mode" value={id} checked={shown === id} onChange={() => void choose(id)} />
            <span className="check-box" aria-hidden />
            <span>
              <strong>{t(`advisor.mode_${id}`)}</strong>
              <small>{t(`advisor.modeHint_${id}`)}</small>
            </span>
          </label>
        ))}
      </div>
      {notice ? <p className="field-help">{t("advisor.noticeHint", { line: t(notice) })}</p> : null}
      {error ? (
        <p className="field-help field-warn" role="alert">
          {error}
        </p>
      ) : null}
    </Card>
  );
}
