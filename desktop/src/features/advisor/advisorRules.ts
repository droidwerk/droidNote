// Regras puras do Conselheiro. Só imports de tipo: `node --test` carrega este arquivo.
import type { TranslateFn } from "../../shared/i18n/I18nProvider";

export type AdvisorMode = "off" | "ask" | "auto" | "quiet";
export type NoticeKey = "consent.advisor" | "consent.advisorCloud";

const MODES: readonly AdvisorMode[] = ["off", "ask", "auto", "quiet"];

/** Modo vindo do backend (hello, evento, ajustes): ausente ou desconhecido vale desligado. */
export function modeFrom(value: unknown): AdvisorMode {
  return MODES.includes(value as AdvisorMode) ? (value as AdvisorMode) : "off";
}

/** Texto do aviso: o da pessoa ou o padrão; com o Conselheiro ligado, a frase dele vai no fim. */
export function consentText(
  custom: string | null | undefined,
  t: TranslateFn,
  cloud = false,
  advisorKey: NoticeKey | null = null,
): string {
  const base = custom?.trim() || t(cloud ? "consent.defaultCloud" : "consent.default");
  return advisorKey ? `${base} ${t(advisorKey)}` : base;
}

/** Frase que o aviso ganha: nenhuma desligado; com o motor da OpenAI, a da nuvem. */
export function noticeKey(mode: AdvisorMode, provider: string | null | undefined): NoticeKey | null {
  if (mode === "off") return null;
  return provider === "openai" ? "consent.advisorCloud" : "consent.advisor";
}

/** Antes da S2 "Comenta sozinho" e "Só anota" ainda não fazem nada: aparecem como "Só quando eu chamar". */
export function shownMode(mode: AdvisorMode, slice2: boolean): AdvisorMode {
  return !slice2 && (mode === "auto" || mode === "quiet") ? "ask" : mode;
}

/** Aba pedida pela bolha: só um id conhecido; qualquer outra coisa não faz nada. */
export function settingsTabFrom(payload: unknown, tabs: readonly string[]): string | null {
  return typeof payload === "string" && tabs.includes(payload) ? payload : null;
}

/** Pergunta recusada com 409 (outra em andamento): volta a resposta anterior e só a pergunta digitada.
 *  Qualquer outro erro: null, e quem chama mostra o erro. */
export function refusedAsk(
  err: unknown,
  before: string,
  question: string,
  typed: boolean,
): { answer: string; question: string } | null {
  if ((err as { status?: unknown } | null)?.status !== 409) return null;
  return { answer: before, question: typed ? question : "" };
}
