import { useEffect, useId, useRef, useState, type FocusEvent, type KeyboardEvent } from "react";

import type { Provider } from "../../shared/api/types";
import { useT } from "../../shared/i18n";
import { AppVersion, SiteCredit } from "../../shared/ui/Brand";
import { EngineSwitch } from "../../shared/ui/EngineSwitch";
import { Icon } from "../../shared/ui/Icon";

interface SidebarOptionsProps {
  engine: Provider;
  engineDisabled: boolean;
  /** Barra recolhida: só o ícone, com o nome no botão. */
  collapsed: boolean;
  /** Preferências ou Ajuda estão abertas. */
  active: boolean;
  onEngineChange: (value: Provider) => void;
  onSettings: () => void;
  onHelp: () => void;
}

/** Rodapé da barra lateral: um botão "Opções" que abre Preferências, Ajuda e a escolha do motor. */
export function SidebarOptions({ engine, engineDisabled, collapsed, active, onEngineChange, onSettings, onHelp }: SidebarOptionsProps) {
  const t = useT();
  const panelId = useId();
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    panelRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!panelRef.current?.contains(target) && !buttonRef.current?.contains(target)) setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (!open || event.key !== "Escape") return;
    event.stopPropagation();
    setOpen(false);
    buttonRef.current?.focus();
  };

  // O foco saiu do botão e do painel (Tab depois do último item, Shift+Tab antes do botão): o painel fecha e o foco segue.
  // Sem destino e com a janela fora de foco é troca de janela: fica como está.
  const onBlur = (event: FocusEvent<HTMLDivElement>) => {
    if (!open) return;
    const next = event.relatedTarget as Node | null;
    if (next ? event.currentTarget.contains(next) : !document.hasFocus()) return;
    setOpen(false);
  };

  // O botão do painel some ao fechar: o foco volta para "Opções" antes de trocar de tela.
  const go = (action: () => void) => {
    setOpen(false);
    buttonRef.current?.focus();
    action();
  };

  return (
    <div className="sidebar-footer" onKeyDown={onKeyDown} onBlur={onBlur}>
      <button
        ref={buttonRef}
        data-tour="options"
        type="button"
        className={active ? "nav-item is-active" : "nav-item"}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        aria-label={collapsed ? t("nav.options") : undefined}
        title={t("nav.options")}
        onClick={() => setOpen((value) => !value)}
      >
        <Icon name="settings" size={18} />
        <span>{t("nav.options")}</span>
        <span className="sidebar-options-value">{t(engine === "openai" ? "engine.openai" : "engine.local")}</span>
      </button>
      {open ? (
        // tabIndex -1: um clique no fundo do painel mantém o foco dentro dele.
        <div ref={panelRef} id={panelId} className="sidebar-options-menu popover" tabIndex={-1}>
          <button type="button" onClick={() => go(onSettings)}>
            {t("nav.settings")}
          </button>
          <button type="button" onClick={() => go(onHelp)}>
            {t("nav.help")}
          </button>
          <span className="sidebar-options-label">{t("nav.optionsEngine")}</span>
          {/* ponytail: cada botão do motor é uma parada de Tab e as setas não fazem nada (como já era);
              o padrão de rádio com uma parada e setas entra dentro do EngineSwitch, para todo lugar que o usa. */}
          <EngineSwitch
            value={engine}
            disabled={engineDisabled}
            // O foco vai para "Opções" antes da troca: se abrir o diálogo de confirmação, o painel fecha
            // e o diálogo devolve o foco para um botão que continua na tela.
            onChange={(value) => {
              buttonRef.current?.focus();
              onEngineChange(value);
            }}
          />
          <div className="sidebar-credit-row">
            <SiteCredit className="sidebar-credit" />
            <AppVersion />
          </div>
        </div>
      ) : null}
    </div>
  );
}
