import { api } from "../../shared/api/client";
import type { TranslateFn } from "../../shared/i18n/I18nProvider";
import { copyToClipboard } from "../../shared/lib/format";
import { consentText, modeFrom, noticeKey, type NoticeKey } from "../advisor/advisorRules";

// A regra pura mora em advisorRules (node --test não carrega este arquivo).
export { consentText } from "../advisor/advisorRules";

/** Copia o aviso de gravação para colar no chat da reunião. */
export async function copyConsent(t: TranslateFn): Promise<boolean> {
  let custom = "";
  let cloud = false;
  let advisor: NoticeKey | null = null;
  try {
    const settings = await api.getSettings();
    custom = settings.consent_message ?? "";
    cloud = settings.provider === "openai";
    advisor = noticeKey(modeFrom(settings.advisor_mode), settings.advisor_available, settings.advisor_web === true);
  } catch {
    /* sem backend: usa o padrão */
  }
  return copyToClipboard(consentText(custom, t, cloud, advisor));
}
