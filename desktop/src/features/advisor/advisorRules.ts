// Regras puras do Conselheiro. Só imports de tipo: `node --test` carrega este arquivo.
import type { AdvisorComment, AdvisorKind, AdvisorSource } from "../../shared/api/types";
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

/** Tipos da S4, na ordem da tela. "Você falando há muito tempo" vem desligado. */
export const ADVISOR_KINDS: readonly AdvisorKind[] = ["task", "time", "question", "talk_time", "recall", "fact"];
export const DEFAULT_KINDS: readonly AdvisorKind[] = ["task", "time", "question", "recall", "fact"];

/** Tipos que respondem com uma fonte ou um trecho: o balão diz o nome do tipo antes do texto. */
export const ANSWER_KINDS: readonly string[] = ["recall", "fact", "outside"];

function sourceFrom(value: unknown): AdvisorSource | null {
  const v = value as Partial<AdvisorSource> | null;
  return v && typeof v === "object" && typeof v.kind === "string" ? (v as AdvisorSource) : null;
}

/** Linha da fonte: o título sozinho quando ele já traz a data. */
export function sourceLabel(title: string, dateText: string): string {
  return title.includes(dateText) ? title : `${title} · ${dateText}`;
}

/** Na bolha, trecho de outra reunião vira um aviso fixo (decisão do CEO de 2026-12-04): o texto só no painel. */
export function capsuleText(comment: AdvisorComment, t: TranslateFn): string {
  return comment.source?.session_id ? t("advisor.capsuleOther") : comment.text;
}

export type BalloonAction = "goTo" | "openSource" | "sourceWeb" | "dismiss";

/** Uma ação de fonte, nunca uma fileira: com fonte, "Ir para o trecho" fica só na lista. */
export function balloonActions(comment: AdvisorComment, where: "main" | "capsule"): BalloonAction[] {
  const source = comment.source;
  if (source?.kind === "web") return ["sourceWeb", "dismiss"];
  if (source?.session_id) return where === "main" ? ["openSource", "dismiss"] : ["dismiss"];
  return where === "main" && comment.seek_ms !== null ? ["goTo", "dismiss"] : ["dismiss"];
}

/** Comentário vindo do WS: só a forma do backend; o resto é ignorado. */
export function commentFrom(value: unknown): AdvisorComment | null {
  const v = value as Partial<AdvisorComment> | null;
  if (!v || typeof v !== "object") return null;
  const strings = [v.id, v.session_id, v.kind, v.text, v.origin, v.created_at];
  if (strings.some((item) => typeof item !== "string") || typeof v.at_ms !== "number") return null;
  return { ...(v as AdvisorComment), seek_ms: typeof v.seek_ms === "number" ? v.seek_ms : null, source: sourceFrom(v.source) };
}

/** Junta por id (o que chega substitui) e ordena por at_ms. */
export function mergeComments(list: AdvisorComment[], incoming: AdvisorComment[]): AdvisorComment[] {
  const byId = new Map(list.map((item) => [item.id, item]));
  for (const item of incoming) byId.set(item.id, item);
  return [...byId.values()].sort((a, b) => a.at_ms - b.at_ms);
}

export function dropComments(list: AdvisorComment[], ids: readonly string[]): AdvisorComment[] {
  return ids.some((id) => list.some((item) => item.id === id)) ? list.filter((item) => !ids.includes(item.id)) : list;
}

/** Balão: só em "Comenta sozinho"; o comentário de regra mais novo, não dispensado e dentro do tempo.
 *  Decidido por created_at: reconectar nunca reabre um balão velho. */
export function balloonFor(input: {
  comments: AdvisorComment[];
  nowMs: number;
  balloonS: number;
  dismissed: ReadonlySet<string>;
  mode: AdvisorMode;
}): AdvisorComment | null {
  if (input.mode !== "auto") return null;
  let newest: AdvisorComment | null = null;
  let newestAt = -Infinity;
  for (const item of input.comments) {
    if (item.origin !== "rule" || input.dismissed.has(item.id)) continue;
    const at = Date.parse(item.created_at);
    if (Number.isFinite(at) && at > newestAt) {
      newest = item;
      newestAt = at;
    }
  }
  if (!newest) return null;
  return input.balloonS > 0 && input.nowMs - newestAt >= input.balloonS * 1000 ? null : newest;
}

/** Contagem do aviso do topo quando a janela está em outra tela: só em "Comenta sozinho". */
export function unseenCount(input: { comments: AdvisorComment[]; seenAtMs: number; mode: AdvisorMode }): number {
  if (input.mode !== "auto") return 0;
  return input.comments.filter((item) => item.origin === "rule" && Date.parse(item.created_at) > input.seenAtMs).length;
}
