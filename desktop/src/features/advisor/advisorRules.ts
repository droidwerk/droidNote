// Regras puras do Conselheiro. Só imports de tipo: `node --test` carrega este arquivo.
import type { AdvisorAvailable, AdvisorComment, AdvisorKind, AdvisorSource, AdvisorStatus } from "../../shared/api/types";
import type { TranslateFn } from "../../shared/i18n/I18nProvider";
import type { MessagePath } from "../../shared/i18n/types";
import type { IconName } from "../../shared/ui/Icon";

export type AdvisorMode = "off" | "ask" | "auto" | "quiet";
export type NoticeKey = "consent.advisorCloud" | "consent.advisorCloudWeb";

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

const AVAILABLE: readonly AdvisorAvailable[] = ["ok", "needs_openai", "needs_key", "needs_notice"];

/** Disponibilidade vinda do backend: ausente, null ou desconhecida vale "needs_openai" (fecha, como o backend). */
export function availableFrom(value: unknown): AdvisorAvailable {
  return AVAILABLE.includes(value as AdvisorAvailable) ? (value as AdvisorAvailable) : "needs_openai";
}

/** Código needs_* para a linha da tela: uma tabela, nunca montagem de chave (build-order, decisão 7). */
export const NEED_LINE = {
  needs_openai: "advisor.need_openai",
  needs_key: "advisor.need_key",
  needs_notice: "advisor.need_notice",
} as const satisfies Record<Exclude<AdvisorAvailable, "ok">, string>;

/** Frase que o aviso ganha: nenhuma desligado ou indisponível; senão a da nuvem.
 *  `available` passa por availableFrom (fecha no desconhecido). `web` (Pesquisar na internet) só conta nos
 *  modos que comentam sozinhos. Nunca devolve consent.advisor. */
export function noticeKey(mode: AdvisorMode, available: unknown, web = false): NoticeKey | null {
  if (mode === "off" || availableFrom(available) !== "ok") return null;
  return web && (mode === "auto" || mode === "quiet") ? "consent.advisorCloudWeb" : "consent.advisorCloud";
}

/** Línguas em que o modelo responde (MODEL_LANGS do backend). */
const MODEL_LANGS: readonly string[] = ["pt", "en", "es"];

export type OutsideNote = "advisor.outsideLang" | "advisor.outsideWeb" | "advisor.outsideCloud";

/** Gêmea de outside_path: uma linha sob o tipo "resposta de fora" dizendo de onde a resposta vem.
 *  Só roda com a OpenAI (disponibilidade "ok"): fora da língua, pela pesquisa ou pelo modelo. */
export function outsideNote(input: { web: boolean; lang: string }): OutsideNote {
  if (!MODEL_LANGS.includes(input.lang)) return "advisor.outsideLang";
  return input.web ? "advisor.outsideWeb" : "advisor.outsideCloud";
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

/** Atalhos da bolha (advisor 2.7: "suggest" é "O que eu falo agora?"). Quatro, nunca mais. */
export const QUICK_ASKS = ["sofar", "decided", "missed", "suggest"] as const;

/** Uma conversa por gravação: a bolha e a tela da gravação, montadas de novo, seguem a mesma (sessionStorage). */
export function liveChatKey(sessionId: string): string {
  return `liveask:${sessionId}`;
}

export function readLiveChat(storage: Pick<Storage, "getItem"> | undefined, sessionId: string | null): string | null {
  if (!storage || !sessionId) return null;
  try {
    return storage.getItem(liveChatKey(sessionId)) || null;
  } catch {
    return null;
  }
}

export function saveLiveChat(storage: Pick<Storage, "setItem"> | undefined, sessionId: string, chatId: string): void {
  try {
    storage?.setItem(liveChatKey(sessionId), chatId);
  } catch {
    // Armazenamento cheio ou bloqueado: a próxima pergunta abre outra conversa, nada quebra.
  }
}

/** Corpo do /chat/ask da bolha: estilo "live" sempre (o backend volta ao normal se a gravação parou). */
export function liveAskBody(message: string, chatId: string | null, sessionId: string, locale: string) {
  return { message, chat_id: chatId, session_id: sessionId, ui_language: locale, style: "live" as const };
}

/** Tipos na ordem da tela; a sugestão vem logo depois da pergunta. "Você falando há muito tempo" vem desligado. */
export const ADVISOR_KINDS: readonly AdvisorKind[] = ["task", "time", "question", "suggestion", "talk_time", "recall", "fact", "outside"];
export const DEFAULT_KINDS: readonly AdvisorKind[] = ["task", "time", "question", "suggestion", "recall", "fact", "outside"];

/** Tipos que respondem com uma fonte, um trecho ou uma sugestão: o balão diz o nome do tipo antes do texto. */
export const ANSWER_KINDS: readonly string[] = ["recall", "fact", "outside", "suggestion"];

/** Ícone (nome de Icon.tsx) e cor (token) de cada tipo; tipo desconhecido = o da pergunta, cor neutra. */
const KIND_META: Record<AdvisorKind, { icon: IconName; color: string }> = {
  task: { icon: "tasks", color: "--ok" },
  time: { icon: "clock", color: "--accent-text" },
  question: { icon: "help", color: "--warn" },
  talk_time: { icon: "mic", color: "--text-soft" },
  recall: { icon: "memory", color: "--info" },
  fact: { icon: "differ", color: "--danger" },
  outside: { icon: "search", color: "--info" },
  suggestion: { icon: "spark", color: "--accent-text" },
};

export function kindMeta(kind: string): { icon: IconName; color: string } {
  return Object.prototype.hasOwnProperty.call(KIND_META, kind) ? KIND_META[kind as AdvisorKind] : { icon: "help", color: "--text-soft" };
}

/** Na bolha sobre a chamada não entra sugestão (CEO D10): nem cartão, nem lista, nem contagem. */
export function capsuleComments(list: AdvisorComment[]): AdvisorComment[] {
  return list.some((item) => item.kind === "suggestion") ? list.filter((item) => item.kind !== "suggestion") : list;
}

/** Resposta Sim/Não aplicada na hora (otimista): só a linha do id muda. */
export function withRelevant(list: AdvisorComment[], id: string, relevant: boolean | null): AdvisorComment[] {
  return list.some((item) => item.id === id) ? list.map((item) => (item.id === id ? { ...item, relevant } : item)) : list;
}

export type CommentAction = "goTo" | "openSource" | "sourceWeb" | "delete";

/** Uma ação principal por comentário; as outras ficam em "Mais". A bolha nunca tem Ir, Abrir reunião ou Apagar. */
export function commentActions(comment: AdvisorComment, where: "main" | "capsule"): { primary: CommentAction | null; more: CommentAction[] } {
  const main = where === "main";
  const web = sourceLink(comment.source) !== null;
  const meeting = main && Boolean(comment.source?.session_id);
  const primary: CommentAction | null = web ? "sourceWeb" : main && comment.seek_ms !== null ? "goTo" : meeting ? "openSource" : null;
  const more: CommentAction[] = [];
  if (meeting && primary !== "openSource") more.push("openSource");
  if (main) more.push("delete");
  return { primary, more };
}

const COUNT_KEYS = ["check", "suggest", "addressed", "outside", "web_session", "web_day", "day"] as const;
const LAST_KINDS = ["outside", "recall", "fact", "suggestion"];

function countsFrom(value: unknown): Record<string, number> {
  const v = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
  const out: Record<string, number> = {};
  for (const key of COUNT_KEYS) if (typeof v[key] === "number") out[key] = v[key] as number;
  return out;
}

/** Objeto de status do backend (S5.6): só as chaves conhecidas, só códigos e números. */
export function statusFrom(value: unknown): AdvisorStatus {
  const v = (value && typeof value === "object" ? value : {}) as Record<string, unknown>;
  const last = v.last as Record<string, unknown> | null | undefined;
  const lastOk = last && typeof last === "object" && LAST_KINDS.includes(last.kind as string) && typeof last.code === "string" && typeof last.at_ms === "number";
  return {
    available: availableFrom(v.available),
    web: v.web === "on" ? "on" : "off",
    last: lastOk ? { kind: last.kind as string, code: last.code as string, at_ms: last.at_ms as number } : null,
    counts: countsFrom(v.counts),
    caps: countsFrom(v.caps),
  };
}

export type WhyKey = Extract<MessagePath, `advisor.why.${string}`>;

/** Código de resultado para a linha "por que ficou quieto" (frontend.md F6). Código fora da tabela: nada. */
const WHY: Record<string, WhyKey> = {
  "skipped:asr_busy": "advisor.why.busy",
  "skipped:chat_active": "advisor.why.busy",
  "skipped:lang": "advisor.why.lang",
  "gate:lang": "advisor.why.lang",
  "capped:calls": "advisor.why.capMeeting",
  "check:capped": "advisor.why.capMeeting",
  "capped:suggest": "advisor.why.capSuggest",
  "capped:day": "advisor.why.capDay",
  "capped:web_session": "advisor.why.capWebMeeting",
  "capped:web_day": "advisor.why.capWebDay",
  "capped:fails": "advisor.why.fails",
  "gate:short": "advisor.why.gateSize",
  "gate:long": "advisor.why.gateSize",
  "gate:name": "advisor.why.gateName",
  "gate:inside": "advisor.why.gateInside",
  "gate:link": "advisor.why.gateData",
  "gate:digits": "advisor.why.gateData",
  "gate:money": "advisor.why.gateData",
  timeout: "advisor.why.timeout",
  "check:timeout": "advisor.why.timeout",
  error: "advisor.why.error",
  "check:error": "advisor.why.error",
  "filtered:no_source": "advisor.why.noSource",
  "filtered:no_cite": "advisor.why.noSource",
  "filtered:no_text": "advisor.why.refused",
  "filtered:sentinel": "advisor.why.refused",
  "filtered:clean": "advisor.why.refused",
  "filtered:json": "advisor.why.refused",
  "filtered:declined": "advisor.why.refused",
  "check:json": "advisor.why.refused",
  "suggest:json": "advisor.why.refused",
  "suggest:clean": "advisor.why.refused",
  "suggest:ungrounded": "advisor.why.refused",
  stale: "advisor.why.stale",
  "suggest:stale": "advisor.why.stale",
  "check:different": "advisor.why.otherSubject",
  "check:generic": "advisor.why.otherSubject",
  "check:not_useful": "advisor.why.otherSubject",
  "check:none": "advisor.why.otherSubject",
  "check:person": "advisor.why.person",
  "gate:person": "advisor.why.person",
  "suggest:silence": "advisor.why.noSuggestion",
  "suggest:repeat": "advisor.why.repeat",
};

export function whyLine(status: AdvisorStatus, mode: AdvisorMode, kinds: readonly string[]): { key: WhyKey; atMs: number | null } | null {
  const last = status.last;
  const key = last && Object.prototype.hasOwnProperty.call(WHY, last.code) ? WHY[last.code] : undefined;
  if (last && key) return { key, atMs: last.at_ms };
  if (status.web === "off" && (mode === "auto" || mode === "quiet") && kinds.includes("outside")) return { key: "advisor.why.webOff", atMs: null };
  return null;
}

function sourceFrom(value: unknown): AdvisorSource | null {
  const v = value as Partial<AdvisorSource> | null;
  return v && typeof v === "object" && typeof v.kind === "string" ? (v as AdvisorSource) : null;
}

const URL_MAX = 500;
const HOST_MAX = 60;
const HOST_CHARS = /^[a-z0-9.-]+$/;
const LAST_LABEL = /^[a-z]{2,}$/;
// Mesmo conjunto de quote(..., safe=_SAFE) do backend: o resto vira %XX, inclusive ( ) [ ] < >.
const QUOTE_KEEP = /[A-Za-z0-9_.~\-/%:@!$&'*+,;=?]/;

function quote(text: string): string {
  return [...text].map((ch) => (QUOTE_KEEP.test(ch) ? ch : `%${ch.charCodeAt(0).toString(16).toUpperCase().padStart(2, "0")}`)).join("");
}

// urlencode do Python (quote_plus): mantém só letras, dígitos e _ . - ~.
function formEncode(text: string): string {
  return encodeURIComponent(text)
    .replace(/%20/g, "+")
    .replace(/[!'()*]/g, (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase()}`);
}

/** Endereço de uma fonte da web, pela mesma lista de safe_url do backend (fixture advisor_urls.json comum).
 *  É a única porta de um endereço para openExternal: null para tudo que não é https público e limpo. */
export function sourceLink(source: AdvisorSource | null | undefined): { href: string; host: string } | null {
  const raw = source?.kind === "web" ? source.url : null;
  if (typeof raw !== "string" || raw.length > URL_MAX || !/^[!-~]*$/.test(raw) || raw.includes("\\")) return null;
  // O URL do navegador aceita "https:x.com", "https:///x.com" e "https://@x.com"; o urlsplit do backend não.
  const netloc = /^https:\/\/([^/?#]*)/i.exec(raw)?.[1];
  if (!netloc || netloc.includes("@")) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  const host = netloc.replace(/:\d*$/, "").toLowerCase();
  const port = /:(\d*)$/.exec(netloc)?.[1] ?? "";
  if (url.protocol !== "https:" || url.username || url.password || !["", "443"].includes(port)) return null;
  if (url.hostname !== host || host.length > HOST_MAX || !HOST_CHARS.test(host) || !host.includes(".") || host === "localhost") return null;
  if (!LAST_LABEL.test(host.slice(host.lastIndexOf(".") + 1))) return null; // também recusa toda forma numérica de IP
  const query = [...url.searchParams]
    .filter(([key]) => !key.startsWith("utm_"))
    .map(([key, value]) => `${formEncode(key)}=${formEncode(value)}`)
    .join("&");
  // ponytail: o pathname do navegador resolve "/a/../b"; o backend não. Mesmo destino, texto diferente.
  return { href: `https://${host}${quote(url.pathname)}${query ? `?${quote(query)}` : ""}`, host };
}

/** Reunião de origem como texto, "título · data" (sem data, só o título); null sem reunião de origem.
 *  `day` formata a data: este arquivo só importa tipos (`node --test`). */
export function sourceTitle(source: AdvisorSource | null | undefined, day: (iso: string) => string): string | null {
  if (!source?.session_id) return null;
  const title = source.title ?? "";
  return source.started_at ? sourceLabel(title, day(source.started_at)) : title;
}

/** "título · data"; "· data" não quebra de linha (espaços duros), o título quebra normal. */
export function sourceLabel(title: string, dateText: string): string {
  return title.includes(dateText) ? title : `${title}\u00a0·\u00a0${dateText.replace(/ /g, "\u00a0")}`;
}

/** Texto de apresentação das Preferências em parágrafos, nas frases: o que faz, o que vai à OpenAI, o limite.
 *  Texto jurídico: nenhuma palavra muda, só onde quebra. */
export function leadParagraphs(text: string): string[] {
  const s = text.split(/(?<=[.!?])\s+/);
  return [s.slice(0, 2), s.slice(2, 5), s.slice(5)].map((part) => part.join(" ")).filter(Boolean);
}

/** Na bolha, trecho de outra reunião vira um aviso fixo (decisão do CEO de 2026-12-04): o texto só no painel. */
export function capsuleText(comment: AdvisorComment, t: TranslateFn): string {
  return comment.source?.session_id ? t("advisor.capsuleOther") : comment.text;
}

/** Comentário vindo do WS: só a forma do backend; o resto é ignorado. */
export function commentFrom(value: unknown): AdvisorComment | null {
  const v = value as Partial<AdvisorComment> | null;
  if (!v || typeof v !== "object") return null;
  const strings = [v.id, v.session_id, v.kind, v.text, v.origin, v.created_at];
  if (strings.some((item) => typeof item !== "string") || typeof v.at_ms !== "number") return null;
  return {
    ...(v as AdvisorComment),
    seek_ms: typeof v.seek_ms === "number" ? v.seek_ms : null,
    source: sourceFrom(v.source),
    relevant: typeof v.relevant === "boolean" ? v.relevant : null,
  };
}

/** Junta por id (o que chega substitui) e ordena por at_ms. */
export function mergeComments(list: AdvisorComment[], incoming: AdvisorComment[]): AdvisorComment[] {
  const byId = new Map(list.map((item) => [item.id, item]));
  for (const item of incoming) byId.set(item.id, item);
  return [...byId.values()].sort((a, b) => a.at_ms - b.at_ms);
}

/** O que um evento "advisor" do WS (não o hello) pede à tela ao vivo. */
export interface AdvisorEventEffect {
  /** Nada a fazer: outro tipo, ou feedback_reset (nenhuma tela ao vivo mostra Sim/Não, D11). */
  ignore: boolean;
  /** O evento traz status (V6: tick e check_now mandam evento só de status). */
  status: AdvisorStatus | null;
  /** O modo mudou: relê o tempo do comentário novo. */
  mode: boolean;
  sessionId: string | null;
  /** Ids a tirar da lista. */
  removed: string[] | null;
  /** Comentário a juntar; com id conhecido, substitui a linha (mergeComments). */
  comment: AdvisorComment | null;
  /** Comentário que pode abrir como novo: evento silent (reescrita, resposta) só troca a linha. */
  openNew: boolean;
}

export function advisorEventEffect(event: Record<string, unknown>): AdvisorEventEffect {
  const none: AdvisorEventEffect = { ignore: true, status: null, mode: false, sessionId: null, removed: null, comment: null, openNew: false };
  if (event.type !== "advisor" || event.feedback_reset) return none;
  const sessionId = typeof event.session_id === "string" ? event.session_id : null;
  const removed = sessionId && Array.isArray(event.removed) ? event.removed.filter((id): id is string => typeof id === "string") : null;
  const comment = sessionId && !removed ? commentFrom(event.comment) : null;
  return {
    ignore: false,
    status: "status" in event ? statusFrom(event.status) : null,
    mode: "mode" in event,
    sessionId,
    removed,
    comment,
    openNew: comment !== null && !event.silent,
  };
}

export function dropComments(list: AdvisorComment[], ids: readonly string[]): AdvisorComment[] {
  return ids.some((id) => list.some((item) => item.id === id)) ? list.filter((item) => !ids.includes(item.id)) : list;
}

/** Depois de apagar `id`: a vizinha que recebe o foco (a de baixo, senão a de cima). null = era a última,
 *  a lista vai desmontar e o foco é do pai (nunca da lista, que some antes do pai renderizar). */
export function focusAfterDelete(ids: readonly string[], id: string): string | null {
  const index = ids.indexOf(id);
  if (index < 0) return null;
  return ids[index + 1] ?? ids[index - 1] ?? null;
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
