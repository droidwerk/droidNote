import { useEffect, useState } from "react";

import { api } from "../../shared/api/client";
import type { AdvisorKind, Settings } from "../../shared/api/types";
import { useI18n } from "../../shared/i18n";
import { useConfirm } from "../../shared/ui/ConfirmDialog";
import { Card } from "../../shared/ui/primitives";
import { useToast } from "../../shared/ui/Toast";
import {
  ADVISOR_KINDS,
  availableFrom,
  DEFAULT_KINDS,
  leadParagraphs,
  modeFrom,
  NEED_LINE,
  noticeKey,
  outsideNote,
  shownMode,
  type AdvisorMode,
} from "./advisorRules";

type Persist = (payload: Partial<Settings>) => Promise<Settings>;

const MODES: readonly AdvisorMode[] = ["off", "ask", "auto", "quiet"];
const BALLOON_OPTIONS = [10, 15, 30, 0] as const;
const TONES = ["neutral", "direct", "warm"] as const;
const LENGTHS = ["short", "normal"] as const;
const INSTRUCTIONS_MAX = 500;

/** Aba Conselheiro das Preferências. Cada troca salva na hora, como as outras abas.
 *  Um controle só aparece no modo em que ele faz algo. Sem a OpenAI pronta (`advisor_available`), a linha do
 *  motivo fica no topo e os controles ficam num fieldset desativado, com os valores guardados à vista. */
export function AdvisorSettings({ settings, persist }: { settings: Settings; persist: Persist }) {
  const { t, locale } = useI18n();
  const toast = useToast();
  const confirm = useConfirm();
  const [error, setError] = useState<string | null>(null);
  const [instructions, setInstructions] = useState(settings.advisor_instructions ?? "");
  useEffect(() => setInstructions(settings.advisor_instructions ?? ""), [settings.advisor_instructions]);
  const mode = modeFrom(settings.advisor_mode);
  const shown = shownMode(mode, true);
  const web = settings.advisor_web === true;
  const available = availableFrom(settings.advisor_available);
  const notice = noticeKey(mode, settings.advisor_available, web);
  const kinds = settings.advisor_kinds ?? DEFAULT_KINDS;
  const outside = outsideNote({ web, lang: settings.ui_language || locale });
  // A resposta de fora só sai nos modos que comentam sozinhos e com o tipo ligado.
  const answers = (mode === "auto" || mode === "quiet") && kinds.includes("outside");

  const save = async (payload: Partial<Settings>, saved: (result: Settings) => boolean) => {
    setError(null);
    try {
      // Backend sem o campo ignora o pedido: diz que não salvou em vez de fingir.
      if (!saved(await persist(payload))) setError(t("settings.saveFail"));
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.saveFail"));
    }
  };

  // Motor, chave e aviso da OpenAI ficam na aba Transcrição desta mesma página.
  const openEngine = () => {
    const tab = document.getElementById("settings-tab-transcription");
    tab?.click();
    tab?.focus();
  };

  const forget = async () => {
    const ok = await confirm({
      title: t("advisor.forgetTitle"),
      description: t("advisor.forgetBody"),
      confirmLabel: t("advisor.forgetConfirm"),
      tone: "danger",
    });
    if (!ok) return;
    setError(null);
    try {
      await api.forgetAdvisorFeedback();
      toast.push({ tone: "success", title: t("advisor.forgetDone") });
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
      {available !== "ok" ? (
        <p className="advisor-line">
          <span>{t(NEED_LINE[available])}</span>
          <button type="button" className="advisor-btn" onClick={openEngine}>
            {t("advisor.openEngine")}
          </button>
        </p>
      ) : null}
      {leadParagraphs(t("advisor.lead")).map((part) => (
        <p key={part} className="advisor-lead">
          {part}
        </p>
      ))}
      {/* Desativado, nenhum controle daqui manda pedido. "Esquecer" fica fora: é só deste computador. */}
      <fieldset className="advisor-fields" disabled={available !== "ok"}>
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
                  <input
                    type="checkbox"
                    checked={kinds.includes(id)}
                    aria-labelledby={id === "outside" ? "advisor-outside-name" : undefined}
                    aria-describedby={id === "outside" ? "advisor-outside-note" : undefined}
                    onChange={(event) => toggleKind(id, event.target.checked)}
                  />
                  <span className="check-box" aria-hidden />
                  {id === "outside" ? (
                    // De onde vem a resposta, numa linha (gêmea de outside_path): descrição, fora do nome.
                    <span>
                      <span id="advisor-outside-name">{t(`advisor.kind_${id}`)}</span>
                      <small id="advisor-outside-note">{t(outside)}</small>
                    </span>
                  ) : (
                    <span>{t(`advisor.kind_${id}`)}</span>
                  )}
                </label>
              ))}
            </div>
            {/* Lembrança e fato só funcionam nessas línguas. */}
            <p className="field-help">{t("advisor.recordLangs")}</p>
          </>
        ) : null}
        {/* Vem desligado (CEO 2026-12-04); com a OpenAI pronta, nada mais o desativa. */}
        {answers ? (
          <label className="check-control">
            <input
              type="checkbox"
              checked={web}
              aria-labelledby="advisor-web-name"
              aria-describedby="advisor-web-hint"
              onChange={(event) => {
                const on = event.target.checked;
                void save({ advisor_web: on }, (result) => result.advisor_web === on);
              }}
            />
            <span className="check-box" aria-hidden />
            <span>
              <span id="advisor-web-name">{t("advisor.webLabel")}</span>
              <small id="advisor-web-hint">
                {t("advisor.webHint", {
                  session: settings.advisor_web_session_max ?? 5,
                  max: settings.advisor_web_day_max ?? 20,
                })}
              </small>
            </span>
          </label>
        ) : null}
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
        {/* Estilo da resposta de fora; nunca vai na pesquisa na internet. */}
        {answers ? (
          <>
            <label className="field">
              <span>{t("advisor.instructionsLabel")}</span>
              <textarea
                className="input consent-text"
                rows={2}
                maxLength={INSTRUCTIONS_MAX}
                value={instructions}
                placeholder={t("advisor.instructionsPlaceholder")}
                onChange={(event) => setInstructions(event.target.value)}
                onBlur={() => {
                  const value = instructions.trim();
                  if (value !== (settings.advisor_instructions ?? "")) {
                    void save({ advisor_instructions: value }, (result) => result.advisor_instructions === value);
                  }
                }}
              />
            </label>
            <div className="retention-grid">
              <label className="field">
                <span>{t("advisor.toneLabel")}</span>
                <select
                  className="select"
                  value={settings.advisor_tone ?? "neutral"}
                  onChange={(event) => {
                    const value = event.target.value as (typeof TONES)[number];
                    void save({ advisor_tone: value }, (result) => result.advisor_tone === value);
                  }}
                >
                  {TONES.map((value) => (
                    <option key={value} value={value}>
                      {t(`advisor.tone_${value}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>{t("advisor.lengthLabel")}</span>
                <select
                  className="select"
                  value={settings.advisor_length ?? "short"}
                  onChange={(event) => {
                    const value = event.target.value as (typeof LENGTHS)[number];
                    void save({ advisor_length: value }, (result) => result.advisor_length === value);
                  }}
                >
                  {LENGTHS.map((value) => (
                    <option key={value} value={value}>
                      {t(`advisor.length_${value}`)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </>
        ) : null}
      </fieldset>
      {/* Em todo modo: as respostas Sim e Não ficam neste computador, com ou sem a OpenAI. */}
      <div>
        <button type="button" className="advisor-btn" onClick={() => void forget()}>
          {t("advisor.forget")}
        </button>
        <p className="field-help">{t("advisor.forgetHint")}</p>
      </div>
      {error ? (
        <p className="field-help field-warn" role="alert">
          {error}
        </p>
      ) : null}
    </Card>
  );
}
