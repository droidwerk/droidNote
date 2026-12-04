import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";

import { recordControl } from "../../app/shellRules.ts";
import type { CaptureMode } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { Icon } from "../../shared/ui/Icon";
import "../session/session.css";

const MODES: CaptureMode[] = ["meeting", "lecture", "dictation"];

interface RecordButtonProps {
  recording: boolean;
  busy: boolean;
  pending: string | null;
  mode: CaptureMode;
  /** Dica do botão (tooltip e leitor de tela): o tipo e, quando há reunião chegando, o nome que a gravação vai ter. */
  hint: string;
  onModeChange: (mode: CaptureMode) => void;
  onStart: () => void;
  onPrepare: () => void;
  onOpenLive: () => void;
}

/** "Gravar agora" da tela Hoje: um controle só; a metade direita mostra o tipo atual e abre a troca de tipo e o preparo. */
export function RecordButton({ recording, busy, pending, mode, hint, onModeChange, onStart, onPrepare, onOpenLive }: RecordButtonProps) {
  const t = useT();
  const state = recordControl({ recording, busy, pending });
  const [open, setOpen] = useState(false);
  const hintId = useId();
  const caretRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) caretRef.current?.focus();
  };

  // Mesma mecânica do menu "..." de conversa: fica dentro da janela e o foco entra no tipo marcado.
  useLayoutEffect(() => {
    const menu = menuRef.current;
    const anchor = caretRef.current?.getBoundingClientRect();
    if (!open || !menu || !anchor) return;
    const { width, height } = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(anchor.right - width, window.innerWidth - width - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(anchor.bottom + 4, window.innerHeight - height - 8))}px`;
    menu.querySelector<HTMLButtonElement>("[aria-checked='true']")?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menuRef.current?.contains(target) && !caretRef.current?.contains(target)) setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  // Gravação que começa por outro caminho (bandeja, atalho) com o menu aberto: o menu sai junto com o controle.
  useEffect(() => {
    if (state !== "ready") setOpen(false);
  }, [state]);

  const onMenuKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = [...(menuRef.current?.querySelectorAll<HTMLButtonElement>("[role^='menuitem']") ?? [])];
    const index = items.indexOf(document.activeElement as HTMLButtonElement);
    const go = (next: number) => items[(next + items.length) % items.length]?.focus();
    if (event.key === "ArrowDown") go(index + 1);
    else if (event.key === "ArrowUp") go(index - 1);
    else if (event.key === "Home") go(0);
    else if (event.key === "End") go(items.length - 1);
    else if (event.key === "Escape") close();
    else if (event.key === "Tab") close(false);
    else return;
    if (event.key !== "Tab") event.preventDefault();
    event.stopPropagation();
  };

  if (state === "go") {
    return (
      <div data-tour="today-record" className="record-control">
        <button type="button" className="button" onClick={onOpenLive}>
          <span className="nav-rec" aria-hidden />
          {t("today.goRecording")}
        </button>
      </div>
    );
  }

  const disabled = state === "disabled";
  return (
    <div data-tour="today-record" className="record-control">
      <div className="record-split">
        <button type="button" className="button button-primary" aria-describedby={hintId} title={hint} disabled={disabled} onClick={onStart}>
          <Icon name="mic" size={15} />
          {t("today.record")}
        </button>
        <button
          ref={caretRef}
          type="button"
          className="button button-primary record-caret"
          aria-label={t("today.recordOptions")}
          title={t("today.recordOptions")}
          aria-haspopup="menu"
          aria-expanded={open}
          disabled={disabled}
          onClick={() => setOpen((value) => !value)}
        >
          <span>{t(`live.${mode}`)}</span>
          <svg viewBox="0 0 20 20" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
            <path d="m5.5 8 4.5 4.5L14.5 8" />
          </svg>
        </button>
      </div>
      <p id={hintId} className="sr-only">
        {hint}
      </p>
      {open
        ? createPortal(
            <div ref={menuRef} className="session-row-menu popover" role="menu" aria-label={t("today.recordOptions")} onKeyDown={onMenuKey}>
              {MODES.map((item) => (
                <button
                  key={item}
                  type="button"
                  role="menuitemradio"
                  aria-checked={item === mode}
                  className={item === mode ? "is-current" : ""}
                  onClick={() => {
                    onModeChange(item);
                    close();
                  }}
                >
                  {t(`live.${item}`)}
                  {item === mode ? <Icon name="check" size={13} /> : null}
                </button>
              ))}
              <hr />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  onPrepare();
                }}
              >
                {t("live.prepare")}
              </button>
            </div>,
            document.body,
          )
        : null}
    </div>
  );
}
