// Menu de nomes da etiqueta de voz (SpeakerChip). Regras puras, testadas em menuPlacement.test.mjs.

const GAP = 8; // entre a etiqueta e o menu, e entre o menu e a borda da janela
const MENU_WIDTH = 250; // .speaker-menu.portal em console.css
const MAX_HEIGHT = 360;
const FLIP_BELOW = 200; // abaixo disso, abre para cima se houver mais espaço lá

export type MenuPlacement = { top?: number; bottom?: number; left: number; maxHeight: number };

export function menuPlacement(
  rect: { top: number; bottom: number; left: number },
  view: { width: number; height: number },
): MenuPlacement {
  const left = Math.max(GAP, Math.min(rect.left, view.width - MENU_WIDTH - GAP));
  const below = view.height - rect.bottom - 2 * GAP;
  const above = rect.top - 2 * GAP;
  if (below < FLIP_BELOW && above > below) {
    return { bottom: view.height - rect.top + GAP, left, maxHeight: Math.min(MAX_HEIGHT, above) };
  }
  return { top: rect.bottom + GAP, left, maxHeight: Math.min(MAX_HEIGHT, below) };
}

// Rolar a própria lista do menu é o uso normal; rolar a transcrição só move a etiqueta.
// anchorVisible: a etiqueta existe e ainda aparece dentro da área visível da transcrição.
export function scrollDecision(insideMenu: boolean, anchorVisible: boolean): "ignore" | "reposition" | "close" {
  if (insideMenu) return "ignore";
  return anchorVisible ? "reposition" : "close";
}

// Ao vivo a transcrição desce sozinha, menos com o menu aberto (levaria a etiqueta para fora da tela).
export function shouldAutoScroll(stuckToBottom: boolean, receiving: boolean, menuOpen: boolean): boolean {
  return stuckToBottom && receiving && !menuOpen;
}
