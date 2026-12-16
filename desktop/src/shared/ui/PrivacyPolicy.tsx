import { useI18n, useT, type UiLanguage } from "../i18n";
import { openExternal } from "../lib/openExternal";
import { ISSUES_PAGE } from "../lib/whatsNew";

const OPENAI_PRIVACY = "https://openai.com/policies/privacy-policy";
const OPENAI_KEYS = "https://platform.openai.com/api-keys";

const privacyPageUrl = (locale: UiLanguage) =>
  `https://github.com/droidwerk/droidNote/blob/main/${locale === "pt" ? "PRIVACY.pt-BR.md" : "PRIVACY.md"}`;

interface PrivacyPolicyProps {
  compact?: boolean;
}

export function PrivacyPolicy({ compact = false }: PrivacyPolicyProps) {
  const { t, locale } = useI18n();
  return (
    <div className={compact ? "privacy-body is-compact" : "privacy-body"}>
      <section>
        <h3>{t("privacy.whatTitle")}</h3>
        <p>
          {t("privacy.whatBody")}
        </p>
      </section>
      <section>
        <h3>{t("privacy.localTitle")}</h3>
        <p>
          {t("privacy.localBody")}
        </p>
      </section>
      <section>
        <h3>{t("privacy.openaiTitle")}</h3>
        <p>
          {t("privacy.openaiBody")}
        </p>
        <p>
          <button type="button" className="text-link" onClick={() => void openExternal(OPENAI_KEYS)}>
            {t("privacy.createKey")}
          </button>
          {" · "}
          <button type="button" className="text-link" onClick={() => void openExternal(OPENAI_PRIVACY)}>
            {t("privacy.openaiPrivacy")}
          </button>
        </p>
      </section>
      <section>
        <h3>{t("privacy.thirdTitle")}</h3>
        <p>
          {t("privacy.thirdBody")}
        </p>
      </section>
      <section>
        <h3>{t("privacy.moreTitle")}</h3>
        <p>
          <button type="button" className="text-link" onClick={() => void openExternal(privacyPageUrl(locale))}>
            {t("privacy.fullPage")}
          </button>
          {" · "}
          <button type="button" className="text-link" onClick={() => void openExternal(ISSUES_PAGE)}>
            {t("privacy.contact")}
          </button>
        </p>
        <p>{t("privacy.contactNote")}</p>
      </section>
    </div>
  );
}

export function PrivacyLink({ onOpen }: { onOpen: () => void }) {
  const t = useT();
  return (
    <button type="button" className="text-link" onClick={onOpen}>
      {t("privacy.link")}
    </button>
  );
}
