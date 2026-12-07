// Regras puras da moldura do app (sem React): tela inicial, menu, controle de gravar, barra lateral.

export type View = "today" | "live" | "session" | "settings" | "chat" | "tasks" | "library" | "help";

/** View after the boot read the capture state. `current` is the view at that moment, not the default. */
export function viewAfterBoot(current: View, recording: boolean): View {
  return recording ? "live" : current;
}

export type NavId = "recording" | "today" | "library" | "tasks" | "chat";

/** Nav items, top to bottom. */
export function navItems(recording: boolean): NavId[] {
  return recording ? ["recording", "today", "library", "tasks", "chat"] : ["today", "library", "tasks", "chat"];
}

/** State of the record control on "Hoje". */
export function recordControl(input: { recording: boolean; busy: boolean; pending: string | null }): "ready" | "disabled" | "go" {
  if (input.recording) return "go";
  return input.busy || input.pending !== null ? "disabled" : "ready";
}

/** Is the app sidebar collapsed right now. */
export function sidebarCollapsed(input: { view: string; stored: boolean; libraryOpen: boolean; narrow: boolean }): boolean {
  if (input.narrow) return true;
  return input.view === "library" ? !input.libraryOpen : input.stored;
}

/** Which flag the collapse button and Ctrl+B flip. */
export function collapseFlag(view: string): "libraryOpen" | "stored" {
  return view === "library" ? "libraryOpen" : "stored";
}
