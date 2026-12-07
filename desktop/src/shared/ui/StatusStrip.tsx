import { useT } from "../i18n";
import { MOD_KEY } from "../lib/platform";
import { Icon } from "./Icon";

interface StatusStripProps {
  recording: boolean;
  socketLive: boolean;
  provider: "neste_pc" | "openai";
  asrLabel: string;
  noteLabel: string;
  voiceReady: boolean | null;
  onOpenPalette: () => void;
  /** Na tela da gravação, parada ("Preparar gravação") ou gravando, o painel já diz "Pronto para gravar": o topo não repete. */
  hideIdle?: boolean;
}

/** Topo: estado da captura e onde o áudio é processado. Os modelos ficam no tooltip. */
export function StatusStrip({
  recording,
  socketLive,
  provider,
  asrLabel,
  noteLabel,
  voiceReady,
  onOpenPalette,
  hideIdle = false,
}: StatusStripProps) {
  const t = useT();
  const cloud = provider === "openai";
  const engines = [
    `${t("status.asr")}: ${asrLabel}`,
    `${t("status.voice")}: ${voiceReady === null ? "…" : voiceReady ? "ResNet34 · " + t("status.local") : t("status.off")}`,
    `${t("status.llm")}: ${noteLabel}`,
  ].join("\n");
  return (
    <div className="strip">
      {recording || !hideIdle ? (
        <span className={recording ? "strip-cell strip-rec is-live" : "strip-cell strip-rec"}>
          <span className="state-led" aria-hidden />
          {recording ? t("status.live") : t("status.standby")}
        </span>
      ) : null}
      {!socketLive ? <span className="strip-cell is-warn">{t("status.offline")}</span> : null}
      <span className="strip-cell strip-engine" title={engines}>
        <Icon name={cloud ? "cloud" : "lock"} size={13} />
        {cloud ? t("console.privacyCloud") : t("console.privacyLocal")}
      </span>
      <button data-tour="search" type="button" className="strip-search" onClick={onOpenPalette}>
        <Icon name="search" size={14} />
        <span>{t("palette.open")}</span>
        <kbd>{MOD_KEY} K</kbd>
      </button>
    </div>
  );
}
