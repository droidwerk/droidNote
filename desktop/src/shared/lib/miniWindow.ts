import type { IdleAlertKind } from "../api/types";

// A janela "mini" é a bolha: criada escondida pelo Rust, mostrada quando a principal minimiza ou some.
const MINI_LABEL = "mini";

function inTauri(): boolean {
  return "__TAURI_INTERNALS__" in window;
}

// Canto inferior direito da bolha (borda externa), em px físicos. Fixo enquanto ela cresce e encolhe; zera ao arrastar.
let corner: { x: number; y: number } | null = null;
// Uma mudança de tamanho por vez: chamadas cruzadas misturavam posição de uma com tamanho de outra.
let queue: Promise<void> = Promise.resolve();

/** Redimensiona a bolha mantendo parado o canto inferior direito, sempre dentro da área útil do monitor. */
export function resizeMiniWindow(width: number, height: number): Promise<void> {
  if (!inTauri()) return Promise.resolve();
  queue = queue.then(() => fitMiniWindow(width, height)).catch(() => undefined);
  return queue;
}

async function fitMiniWindow(width: number, height: number): Promise<void> {
  const { currentMonitor, getCurrentWindow, monitorFromPoint, PhysicalPosition, PhysicalSize } = await import("@tauri-apps/api/window");
  const win = getCurrentWindow();
  const [pos, outer, inner] = await Promise.all([win.outerPosition(), win.outerSize(), win.innerSize()]);
  // setPosition move a borda externa e setSize muda a interna: a moldura invisível do Windows (outer - inner) entra na conta.
  const frameW = outer.width - inner.width;
  const frameH = outer.height - inner.height;
  const anchor = corner ?? { x: pos.x + outer.width, y: pos.y + outer.height };
  const monitor = (await monitorFromPoint(anchor.x - 1, anchor.y - 1)) ?? (await currentMonitor());
  const scale = monitor?.scaleFactor ?? (await win.scaleFactor());
  const w = Math.round(width * scale);
  const h = Math.round(height * scale);
  let x = anchor.x - w - frameW;
  let y = anchor.y - h - frameH;
  if (monitor) {
    const { position: a, size: s } = monitor.workArea;
    // O canto fica dentro da área útil; a borda esquerda/de cima nunca passa do início dela.
    anchor.x = Math.min(Math.max(anchor.x, a.x), a.x + s.width);
    anchor.y = Math.min(Math.max(anchor.y, a.y), a.y + s.height);
    x = Math.max(a.x, anchor.x - w - frameW);
    y = Math.max(a.y, anchor.y - h - frameH);
  }
  corner = anchor;
  if (w === inner.width && h === inner.height && x === pos.x && y === pos.y) return;
  // Posição antes do tamanho: ao trocar de monitor o Windows reescala a janela, e o setSize depois acerta.
  await win.setPosition(new PhysicalPosition(x, y));
  await win.setSize(new PhysicalSize(w, h));
}

// Painel aberto: tamanho da janela em px lógicos (com o padding de 8 px da caixa). Mínimo = o painel antigo, 320x420.
const PANEL_KEY = "droidnote.miniPanel.v1";
const PANEL_DEFAULT = { w: 396, h: 556 };
const PANEL_MIN = { w: 336, h: 436 };
// Tamanho físico que o próprio app pôs no painel: outro tamanho na hora de fechar foi a pessoa que puxou a borda.
let panelSet: { width: number; height: number } | null = null;

/** Último tamanho do painel, dentro da tela atual. */
function panelSize(): { w: number; h: number } {
  let saved: Partial<{ w: number; h: number }> = {};
  try {
    saved = JSON.parse(window.localStorage.getItem(PANEL_KEY) ?? "{}") as typeof saved;
  } catch {
    /* valor estragado: volta ao padrão */
  }
  const fit = (value: unknown, fallback: number, min: number, room: number) =>
    Math.round(Math.max(min, Math.min(typeof value === "number" && Number.isFinite(value) ? value : fallback, room)));
  return {
    w: fit(saved.w, PANEL_DEFAULT.w, PANEL_MIN.w, window.screen.availWidth - 24),
    h: fit(saved.h, PANEL_DEFAULT.h, PANEL_MIN.h, window.screen.availHeight - 24),
  };
}

/** Abre o painel no último tamanho e deixa puxar a borda; a bolha de 48 px nunca fica redimensionável. */
export function openPanelWindow(): Promise<void> {
  if (!inTauri()) return Promise.resolve();
  const size = panelSize();
  queue = queue
    .then(async () => {
      await fitMiniWindow(size.w, size.h);
      const { getCurrentWindow, LogicalSize } = await import("@tauri-apps/api/window");
      const win = getCurrentWindow();
      panelSet = await win.innerSize();
      // Mínimo só depois do tamanho do painel: antes, o Windows esticaria a bolha até ele.
      await win.setMinSize(new LogicalSize(PANEL_MIN.w, PANEL_MIN.h));
      await win.setResizable(true);
    })
    .catch(() => undefined);
  return queue;
}

/** Fecha o painel: guarda o tamanho que a pessoa deixou e trava a janela de novo, antes da bolha encolher. */
export function closePanelWindow(): Promise<void> {
  if (!inTauri()) return Promise.resolve();
  queue = queue
    .then(async () => {
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      const win = getCurrentWindow();
      await win.setResizable(false);
      await win.setMinSize(null);
      const [inner, scale] = await Promise.all([win.innerSize(), win.scaleFactor()]);
      if (panelSet && (inner.width !== panelSet.width || inner.height !== panelSet.height)) {
        window.localStorage.setItem(PANEL_KEY, JSON.stringify({ w: Math.round(inner.width / scale), h: Math.round(inner.height / scale) }));
        // A borda puxada mudou o canto: a bolha volta para o canto novo do painel.
        corner = null;
      }
      panelSet = null;
    })
    .catch(() => undefined);
  return queue;
}

/** Arrasta a bolha (ou o painel) e esquece o canto antigo. */
export async function dragMiniWindow(): Promise<void> {
  if (!inTauri()) return;
  corner = null;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  await getCurrentWindow().startDragging();
}

/** Bolha parada não rouba o foco; cartão ou painel aberto pode receber teclado. */
export async function setMiniFocus(on: boolean): Promise<void> {
  if (!inTauri()) return;
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const win = getCurrentWindow();
    await win.setFocusable(on);
    if (on) await win.setFocus();
  } catch {
    /* permissão de foco ausente: segue sem teclado */
  }
}

/** Botão "mini" da janela principal: encolhe o DroidNote para a bolha já aberta no painel. */
export async function openMiniPanel(): Promise<void> {
  if (!inTauri()) {
    window.open(`${location.origin}${location.pathname}#mini`, "droidnote-mini", `width=${PANEL_DEFAULT.w},height=${PANEL_DEFAULT.h}`);
    return;
  }
  const [{ emitTo }, { getCurrentWindow }] = await Promise.all([import("@tauri-apps/api/event"), import("@tauri-apps/api/window")]);
  await emitTo(MINI_LABEL, "mini-open-panel");
  await getCurrentWindow().minimize();
}

/** Da bolha de volta para a janela principal. */
export async function focusMainWindow(): Promise<void> {
  if (!inTauri()) {
    window.opener?.focus();
    return;
  }
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  const main = await WebviewWindow.getByLabel("main");
  if (!main) return;
  await main.unminimize();
  await main.show();
  await main.setFocus();
}

/** Pisca a janela principal na barra de tarefas (reunião detectada com o app minimizado). */
export async function requestAttention(): Promise<void> {
  if (!inTauri()) return;
  try {
    const { getCurrentWindow, UserAttentionType } = await import("@tauri-apps/api/window");
    await getCurrentWindow().requestUserAttention(UserAttentionType.Informational);
  } catch {
    /* opcional */
  }
}

/** Dica da bandeja: menciona a pergunta pendente (o Rust cria a bandeja com id "main"). */
export async function setTrayHint(text: string): Promise<void> {
  if (!inTauri()) return;
  try {
    const { TrayIcon } = await import("@tauri-apps/api/tray");
    await (await TrayIcon.getById("main"))?.setTooltip(text);
  } catch {
    /* bandeja sem id ou sem permissão */
  }
}

/** Tipo do idle_alert do WS; desconhecido vira silêncio, como antes. */
export function idleKind(kind: unknown): IdleAlertKind {
  return kind === "music" || kind === "event_end" ? kind : "silence";
}

/** Mostra a bolha por cima de tudo (pergunta pendente), mesmo minimizada ou atrás de outra janela flutuante. */
export async function surfaceMini(): Promise<void> {
  if (!inTauri()) return;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("surface_mini");
  } catch {
    /* Rust antigo: segue sem trazer à frente */
  }
}

export function isMiniRoute(): boolean {
  return window.location.hash === "#mini";
}
