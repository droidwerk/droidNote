/**
 * fetch que nunca deixa o "Failed to fetch" cru chegar à tela.
 * Falha de rede (motor reiniciando, porta fechada) vira TypeError com o texto `offline`:
 * continua TypeError para quem já trata rede à parte (boot, chat). Só GET tenta de novo,
 * uma vez; escrita nunca repete. Abort (DOMException) passa intacto.
 */
export async function fetchOrOffline(
  url: string,
  init: RequestInit,
  offline: () => string,
  retryMs = 700,
): Promise<Response> {
  const attempts = (init.method ?? "GET").toUpperCase() === "GET" ? 2 : 1;
  for (let attempt = 1; ; attempt++) {
    try {
      return await fetch(url, init);
    } catch (err) {
      if (!(err instanceof TypeError)) throw err;
      if (attempt >= attempts) throw new TypeError(offline());
      await new Promise((resolve) => setTimeout(resolve, retryMs));
    }
  }
}

/** Corte no meio da leitura do corpo também é rede: mesmo texto, sem repetir. */
export async function readOrOffline<T>(read: () => Promise<T>, offline: () => string): Promise<T> {
  try {
    return await read();
  } catch (err) {
    if (err instanceof TypeError) throw new TypeError(offline());
    throw err;
  }
}
