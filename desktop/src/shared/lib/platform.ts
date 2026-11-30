// Sem imports: os testes rodam este arquivo direto no node.
export function isMacUserAgent(userAgent: string): boolean {
  return /Macintosh/.test(userAgent);
}

const USER_AGENT = typeof navigator === "undefined" ? "" : navigator.userAgent;

/** Detectado uma vez: o WKWebView se anuncia como "Macintosh". */
export const IS_MAC = isMacUserAgent(USER_AGENT);
export const IS_WINDOWS = /Windows/i.test(USER_AGENT);

export const MOD_KEY = IS_MAC ? "⌘" : "Ctrl";
export const ALT_KEY = IS_MAC ? "⌥" : "Alt";

/** Troca o que se repete nos catálogos; frases que citam o Windows ficam em i18n/catalogs/mac.ts. */
export function macText(text: string): string {
  return text.replace(/\bPC(?=s?\b)|ПК/g, "Mac").replace(/\b(?:Ctrl|Strg)\b/g, "⌘");
}

/** Dígito 1-9 da tecla. No Mac, Option+1 chega como "¡" em `key`, então vale o `code`. */
export function digitKey(event: { key: string; code: string; altKey: boolean }, mac: boolean): number | null {
  const digit = mac && event.altKey ? /^Digit([1-9])$/.exec(event.code)?.[1] : /^[1-9]$/.exec(event.key)?.[0];
  return digit ? Number(digit) : null;
}
