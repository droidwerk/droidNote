import { useState } from "react";

import type { AdvisorKind, Settings } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { Card } from "../../shared/ui/primitives";
import { ADVISOR_KINDS, DEFAULT_KINDS, modeFrom, noticeKey, shownMode, type AdvisorMode } from "./advisorRules";

type Persist = (payload: Partial<Settings>) => Promise<Settings>;

const MODES: readonly AdvisorMode[] = ["off", "ask", "auto", "quiet"];
const MAX_OPTIONS = [3, 6, 10] as const;
const BALLOON_OPTIONS = [10, 15, 30, 0] as const;

/** Aba Conselheiro das Preferências. Cada troca salva na hora, como as outras abas.
 *  Um controle só aparece no modo em que ele faz algo. */
export function AdvisorSettings({ settings, persist }: { settings: Settings; persist: Persist }) {
  const t = useT();
  const [error, setError] = useState<string | null>(null);
  const mode = modeFrom(settings.advisor_mode);
  const shown = shownMode(mode, true);
  const notice = noticeKey(mode, settings.provider);
  const kinds = settings.advisor_kinds ?? DEFAULT_KINDS;

  const save = async (payload: Partial<Settings>, saved: (result: Settings) => boolean) => {
    setError(null);
    try {
      // Backend sem o campo ignora o pedido: diz que não salvou em vez de fingir.
      if (!saved(await persist(payload))) setError(t("settings.saveFail"));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.saveFail"));
    }
  };

  const toggleKind = (kind: AdvisorKind, on: boolean) => {
    const next = ADVISOR_KINDS.filter((id) => (id === kind ? on : kinds.includes(id)));
    void save({ advisor_kinds: next }, (result) => (result.advisor_kinds ?? []).includes(kind) === on);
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
            <input
              type="radio"
              name="advisor-mode"
              value={id}
              checked={shown === id}
              onChange={() => void save({ advisor_mode: id }, (result) => modeFrom(result.advisor_mode) === id)}
            />
            <span className="check-box" aria-hidden />
            <span>
              <strong>{t(`advisor.mode_${id}`)}</strong>
              <small>{t(`advisor.modeHint_${id}`)}</small>
            </span>
          </label>
        ))}
      </div>
      {notice ? <p className="field-help">{t("advisor.noticeHint", { line: t(notice) })}</p> : null}
      {/* Ligado em todo modo menos "Desligado": "O que vale notar agora?" também usa a lista. */}
      {mode !== "off" ? (
        <>
          <strong id="advisor-kinds-label">{t("advisor.kindsLabel")}</strong>
          <div className="advisor-kinds" role="group" aria-labelledby="advisor-kinds-label">
            {ADVISOR_KINDS.map((id) => (
              <label key={id} className="check-control">
                <input type="checkbox" checked={kinds.includes(id)} onChange={(event) => toggleKind(id, event.target.checked)} />
                <span className="check-box" aria-hidden />
                <span>{t(`advisor.kind_${id}`)}</span>
              </label>
            ))}
          </div>
          {/* Lembrança e fato só funcionam nessas línguas: a linha fica logo abaixo dos dois. */}
          <p className="field-help">{t("advisor.recordLangs")}</p>
        </>
      ) : null}
      {mode === "auto" || mode === "quiet" ? (
        <>
          <strong>{t("advisor.limitsLabel")}</strong>
          <div className="retention-grid">
            <label className="field">
              <span>{t("advisor.maxLabel")}</span>
              <select
                className="select"
                value={settings.advisor_max ?? 3}
                onChange={(event) => {
                  const value = Number(event.target.value) as Settings["advisor_max"];
                  void save({ advisor_max: value }, (result) => result.advisor_max === value);
                }}
              >
                {MAX_OPTIONS.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
            {mode === "auto" ? (
              <label className="field">
                <span>{t("advisor.balloonLabel")}</span>
                <select
                  className="select"
                  value={settings.advisor_balloon_s ?? 15}
                  onChange={(event) => {
                    const value = Number(event.target.value) as Settings["advisor_balloon_s"];
                    void save({ advisor_balloon_s: value }, (result) => result.advisor_balloon_s === value);
                  }}
                >
                  {BALLOON_OPTIONS.map((value) => (
                    <option key={value} value={value}>
                      {value ? t("advisor.balloonSeconds", { seconds: value }) : t("advisor.balloonStay")}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </div>
        </>
      ) : null}
      {error ? (
        <p className="field-help field-warn" role="alert">
          {error}
        </p>
      ) : null}
    </Card>
  );
}
