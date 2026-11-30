import { useT } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { IS_MAC, IS_WINDOWS } from "../lib/platform";
import { SECRETS_SOURCE } from "../lib/whatsNew";
import { Icon } from "./Icon";

/** Selo da chave da OpenAI: onde ela fica e para onde vai. Texto conferido com backend/app/core/secrets.py. */
export function KeySeal() {
  const t = useT();
  // DPAPI no Windows, Keychain no Mac; fora deles o selo seria falso.
  if (!IS_WINDOWS && !IS_MAC) return null;
  return (
    <div className="key-seal">
      <Icon name="shield" size={18} />
      <p>
        {t("keySeal.text")}{" "}
        <button type="button" className="text-link" onClick={() => void openExternal(SECRETS_SOURCE)}>
          {t("keySeal.link")}
        </button>
      </p>
    </div>
  );
}
