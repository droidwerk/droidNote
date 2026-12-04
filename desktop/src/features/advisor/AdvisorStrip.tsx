import { useT } from "../../shared/i18n";
import { useFlag } from "../../shared/lib/useFlag";
import { LiveAsk } from "./LiveAsk";
import type { AdvisorMode } from "./advisorRules";

/** Faixa do Conselheiro no fim do painel lateral da gravação. Todo alvo é um botão com texto. */
export function AdvisorStrip({
  mode,
  sessionId,
  onOpenSettings,
}: {
  mode: AdvisorMode;
  sessionId: string;
  onOpenSettings: () => void;
}) {
  const t = useT();
  const [open, toggle] = useFlag("advisor.askOpen");

  if (mode === "off") {
    return (
      <div className="advisor-strip" data-tour="advisor">
        <p className="advisor-line">
          <span>{t("advisor.offLine")}</span>
          <button type="button" className="mini-link" onClick={onOpenSettings}>
            {t("advisor.openSettings")}
          </button>
        </p>
      </div>
    );
  }

  return (
    <div className="advisor-strip" data-tour="advisor">
      <p className="advisor-line">
        <span>{t("advisor.askLine")}</span>
        <button type="button" className="mini-link" aria-expanded={open} aria-controls="advisor-ask" onClick={toggle}>
          {t("advisor.openAsk")}
        </button>
      </p>
      {/* Fica montado quando fechado: a resposta não se perde ao recolher. */}
      <div id="advisor-ask" hidden={!open}>
        <LiveAsk key={sessionId} sessionId={sessionId} mode={mode} />
      </div>
    </div>
  );
}
