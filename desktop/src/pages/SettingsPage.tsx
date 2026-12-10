import { useEffect, useState, type KeyboardEvent } from "react";

import { api } from "../shared/api/client";
import type { ModelOption, ModelsCatalog, Person, Settings } from "../shared/api/types";
import { bcp47, CaptureLanguagePicker, isCaptureLanguage, LanguagePicker, pluralForm, useI18n } from "../shared/i18n";
import { openExternal } from "../shared/lib/openExternal";
import type { TranslateFn } from "../shared/i18n/I18nProvider";
import { AboutPage } from "./AboutPage";
import { PrivacyPage } from "./PrivacyPage";
import { openLocalPath, saveBlob, parentDirectory } from "../shared/lib/saveFile";
import { useTheme, type Theme } from "../shared/lib/theme";
import { InfoTip } from "../shared/ui/InfoTip";
import { useConfirm } from "../shared/ui/ConfirmDialog";
import { Button, Card, PageHeader, ProgressBar } from "../shared/ui/primitives";
import { ModelSelect, StatusGlyph } from "../shared/ui/ModelSelect";
import { OpenAiKeyGuide } from "../features/setup/OpenAiKeyGuide";
import { PrivacyLink } from "../shared/ui/PrivacyPolicy";
import { Icon } from "../shared/ui/Icon";
import { KeySeal } from "../shared/ui/KeySeal";
import { CalendarCard, ConsentCard, RetentionCard } from "../features/meeting/MeetingSettings";
import { MEETING_DETECTION_ENABLED } from "../features/meeting/MeetingBanner";
import { TemplateManager } from "../features/templates/TemplateManager";
import { useToast } from "../shared/ui/Toast";
import { TourButton } from "../features/onboarding/Tour";
import { AdvisorSettings } from "../features/advisor/AdvisorSettings";

/** Ids das abas, na ordem da tela; a bolha só pode pedir um destes (settingsTabFrom). */
export const SETTINGS_TABS = [
  "transcription",
  "language",
  "appearance",
  "people",
  "meetings",
  "advisor",
  "templates",
  "files",
  "privacy",
  "about",
] as const;
export type SettingsTab = (typeof SETTINGS_TABS)[number];

interface SettingsPageProps {
  onSaved?: (settings: Settings) => void;
  initialTab?: SettingsTab;
  voiceReady?: boolean;
  voiceDownloading?: boolean;
  onDownloadVoice?: () => void;
  onTemplatesChanged?: () => void;
  engineProvider?: Settings["provider"];
  /** Troca o motor na hora, pelo mesmo caminho do seletor da barra lateral. */
  onEngineChange?: (provider: NonNullable<Settings["provider"]>) => void;
}

const OPENAI_PRICING = "https://openai.com/api/pricing/";

export function SettingsPage({
  onSaved,
  initialTab = "transcription",
  engineProvider,
  voiceReady = false,
  voiceDownloading = false,
  onDownloadVoice,
  onTemplatesChanged,
  onEngineChange,
}: SettingsPageProps) {
  const { locale, t } = useI18n();
  const lang = bcp47(locale);
  const tabs: { id: SettingsTab; label: string }[] = [
    { id: "transcription", label: t("settings.tabTranscription") },
    { id: "language", label: t("settings.tabLanguage") },
    { id: "appearance", label: t("settings.tabAppearance") },
    { id: "people", label: t("settings.tabPeople") },
    { id: "meetings", label: t("settings.tabMeetings") },
    { id: "advisor", label: t("settings.tabAdvisor") },
    { id: "templates", label: t("templates.tab") },
    { id: "files", label: t("settings.tabFiles") },
    { id: "privacy", label: t("settings.tabPrivacy") },
    { id: "about", label: t("settings.tabAbout") },
  ];
  const whisperDevices: ModelOption[] = [
    {
      id: "auto",
      label: t("settings.deviceAuto"),
      installed: true,
      source: "whisper",
      detail: t("settings.deviceAutoDetail"),
    },
    {
      id: "cpu",
      label: t("settings.deviceCpu"),
      installed: true,
      source: "whisper",
      detail: t("settings.deviceCpuDetail"),
    },
    {
      id: "cuda",
      label: t("settings.deviceCuda"),
      installed: true,
      source: "whisper",
      detail: t("settings.deviceCudaDetail"),
    },
  ];
  const themeChoices: { id: Theme; label: string; blurb: string }[] = [
    { id: "dark", label: t("settings.themeDark"), blurb: t("settings.themeDarkBlurb") },
    { id: "light", label: t("settings.themeLight"), blurb: t("settings.themeLightBlurb") },
    { id: "paper", label: t("settings.themePaper"), blurb: t("settings.themePaperBlurb") },
  ];
  const [settings, setSettings] = useState<Settings | null>(null);
  const [baseline, setBaseline] = useState<Settings | null>(null);
  const [catalog, setCatalog] = useState<ModelsCatalog | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [apiKey, setApiKey] = useState("");
  const [newPerson, setNewPerson] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [downloadStatus, setDownloadStatus] = useState<{ progress: number; message: string } | null>(
    null,
  );
  const [replacingKey, setReplacingKey] = useState(false);
  const [keyTest, setKeyTest] = useState<string | null>(null);
  const [diagBusy, setDiagBusy] = useState(false);
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  // Registro do Windows é a fonte; null = sem suporte (build de dev ou fora do Tauri), some da tela.
  const [autostart, setAutostart] = useState<boolean | null>(null);
  const confirm = useConfirm();
  const toast = useToast();
  const { theme, setTheme } = useTheme();

  useEffect(() => {
    if (tab !== "meetings" || !("__TAURI_INTERNALS__" in window)) return undefined;
    let alive = true;
    void import("@tauri-apps/api/core")
      .then(({ invoke }) => invoke<boolean | null>("autostart_get"))
      .then((value) => alive && setAutostart(value ?? null))
      .catch(() => alive && setAutostart(null));
    return () => {
      alive = false;
    };
  }, [tab]);

  const toggleAutostart = async (enabled: boolean) => {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      setAutostart(await invoke<boolean>("autostart_set", { enabled }));
    } catch (err) {
      toast.push({ tone: "error", title: err instanceof Error ? err.message : String(err) });
    }
  };

  // keepDraft: "Atualizar lista" refreshes catalog and people but keeps unsaved choices.
  const load = async (keepDraft = false) => {
    setLoading(true);
    setError(null);
    try {
      const [nextSettings, nextCatalog, nextPeople] = await Promise.all([
        api.getSettings(),
        api.listModels(),
        api.people(),
      ]);
      const draft = keepDraft && settings && baseline ? diffSettings(baseline, settings) : {};
      setSettings({ ...nextSettings, ...draft });
      setBaseline(nextSettings);
      setCatalog(nextCatalog);
      setPeople(nextPeople);
      if (!keepDraft) setApiKey("");
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.loadFail"));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  useEffect(() => {
    if (engineProvider === "openai") return undefined;
    let cancelled = false;
    const follow = async () => {
      try {
        const first = await api.setupStatus();
        if (cancelled) return;
        const downloading =
          first.whisper.status === "downloading" || first.llm.status === "downloading";
        if (!downloading) return;
        setDownloading(true);
        setDownloadStatus({
          progress:
            first.whisper.status === "downloading" ? first.whisper.progress : first.llm.progress,
          message:
            first.whisper.status === "downloading" ? first.whisper.message : first.llm.message,
        });
        for (;;) {
          await new Promise((resolve) => window.setTimeout(resolve, 1000));
          const status = await api.setupStatus();
          if (cancelled) return;
          const step =
            status.whisper.status === "downloading" || status.whisper.status !== "ready"
              ? status.whisper
              : status.llm;
          setDownloadStatus({ progress: step.progress, message: step.message });
          if (status.whisper.status === "error") {
            setError(status.whisper.message);
            setDownloading(false);
            return;
          }
          if (status.llm.status === "error") {
            setError(status.llm.message);
            setDownloading(false);
            return;
          }
          if (status.whisper.status === "ready" && status.llm.status === "ready") {
            setDownloading(false);
            await load();
            return;
          }
        }
      } catch {
        if (!cancelled) setDownloading(false);
      }
    };
    void follow();
    return () => {
      cancelled = true;
    };
  }, [engineProvider]);

  useEffect(() => {
    if (!engineProvider) return;
    setSettings((current) =>
      current && current.provider !== engineProvider ? { ...current, provider: engineProvider } : current,
    );
    setBaseline((current) =>
      current && current.provider !== engineProvider ? { ...current, provider: engineProvider } : current,
    );
  }, [engineProvider]);

  if (!settings) {
    return (
      <div className="empty-block">
        {error ?? t("settings.loadingPrefs")}
      </div>
    );
  }

  const cloud = settings.provider === "openai";
  const whisperCount = (catalog?.whisper ?? []).filter((item) => item.installed).length;
  const needsDownload =
    !cloud &&
    [
      catalog?.whisper.find((item) => item.id === settings.whisper_model),
      catalog?.ollama.find((item) => item.id === settings.ollama_model),
    ].some((item) => item && !item.installed);
  const showActions = tab === "transcription" || tab === "people" || tab === "files";

  const persist = async (payload: Partial<Settings> & { asr_api_key?: string; calendar_ics_url?: string }) => {
    const next = await api.saveSettings(payload);
    setSettings(next);
    setBaseline(next);
    setApiKey("");
    setReplacingKey(false);
    setSaved(true);
    onSaved?.(next);
    return next;
  };

  const save = async () => {
    setError(null);
    try {
      if (cloud && !settings.openai_disclaimer_accepted) {
        setError(t("settings.confirmOpenai"));
        return;
      }
      const payload = diffSettings(baseline, settings);
      if (replacingKey || apiKey.trim()) payload.asr_api_key = apiKey.trim();
      await persist(payload);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.saveFail"));
    }
  };

  const clearKey = async () => {
    setError(null);
    setKeyTest(null);
    try {
      await persist({ asr_api_key: "" });
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.removeKeyFail"));
    }
  };

  const testKey = async () => {
    setError(null);
    try {
      const result = await api.testApiKey(apiKey.trim() || undefined);
      setKeyTest(result.ok ? result.message : result.message);
      if (!result.ok) setError(result.message);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.testKeyFail"));
    }
  };

  const downloadModel = async () => {
    setDownloading(true);
    setError(null);
    setDownloadStatus({ progress: 1, message: t("settings.startingDownload") });
    try {
      await save();
      await api.bootstrap();
      for (;;) {
        const status = await api.setupStatus();
        const step = status.whisper.status === "ready" ? status.llm : status.whisper;
        setDownloadStatus({ progress: step.progress, message: step.message });
        if (status.whisper.status === "error") throw new Error(status.whisper.message);
        if (status.llm.status === "error") throw new Error(status.llm.message);
        if (status.whisper.status === "ready" && status.llm.status === "ready") break;
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
      }
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("settings.downloadFail"));
    } finally {
      setDownloading(false);
    }
  };

  const exportDiagnostics = async () => {
    setError(null);
    setDiagBusy(true);
    try {
      const blob = await api.exportDiagnostics();
      const result = await saveBlob(blob, "DroidNote-diagnostico.zip", [
        { name: "Zip", extensions: ["zip"] },
      ]);
      if (result.status === "cancelled") return;
      if (result.status === "error") {
        toast.push({ tone: "error", title: t("settings.diagFail"), description: result.message });
        return;
      }
      toast.push({
        tone: "success",
        title: t("settings.diagSaved"),
        description: "DroidNote-diagnostico.zip",
        action: result.path
          ? {
              label: t("settings.openFolder"),
              onClick: () => void openLocalPath(parentDirectory(result.path ?? "")),
            }
          : undefined,
      });
    } catch (err) {
      toast.push({
        tone: "error",
        title: t("settings.diagFail"),
        description:
          err instanceof Error
            ? err.message
            : t("settings.diagFailBody"),
      });
    } finally {
      setDiagBusy(false);
    }
  };

  const addPerson = async () => {
    const name = newPerson.trim();
    if (!name) return;
    const person = await api.createPerson(name);
    setPeople((current) =>
      current.some((item) => item.id === person.id) ? current : [...current, person],
    );
    setNewPerson("");
  };

  const removePerson = async (id: string) => {
    const person = people.find((item) => item.id === id);
    const ok = await confirm({
      title: t("settings.deletePerson", { name: person?.name ?? t("settings.thisPerson") }),
      confirmLabel: t("common.delete"),
      tone: "danger",
    });
    if (!ok) return;
    await api.deletePerson(id);
    setPeople((current) => current.filter((item) => item.id !== id));
  };

  const forgetVoice = async (person: Person) => {
    const ok = await confirm({
      title: t("voices.forgetTitle", { name: person.name }),
      description: t("voices.forgetBody"),
      confirmLabel: t("voices.forget"),
      tone: "danger",
    });
    if (!ok) return;
    await api.forgetVoiceprint(person.id);
    setPeople((current) => current.map((item) => (item.id === person.id ? { ...item, has_voiceprint: false } : item)));
  };

  const onTabKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const index = tabs.findIndex((item) => item.id === tab);
    if (index < 0) return;
    if (event.key === "ArrowRight") {
      event.preventDefault();
      setTab(tabs[(index + 1) % tabs.length]?.id ?? tab);
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      setTab(tabs[(index - 1 + tabs.length) % tabs.length]?.id ?? tab);
    } else if (event.key === "Home") {
      event.preventDefault();
      setTab(tabs[0]?.id ?? tab);
    } else if (event.key === "End") {
      event.preventDefault();
      setTab(tabs[tabs.length - 1]?.id ?? tab);
    }
  };

  const openPrivacy = () => setTab("privacy");

  return (
    <div className="container settings-page">
      <PageHeader
        title={<h1>{t("settings.title")}</h1>}
        description={t("settings.description")}
        actions={<TourButton chapter="preferencias" />}
      />
      {error ? <p className="banner">{error}</p> : null}

      <div
        data-tour="settings-tabs"
        className="settings-tabs"
        role="tablist"
        aria-label={t("settings.tabsAria")}
        onKeyDown={onTabKey}
      >
        {tabs.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            id={`settings-tab-${item.id}`}
            aria-selected={tab === item.id}
            aria-controls={`settings-panel-${item.id}`}
            tabIndex={tab === item.id ? 0 : -1}
            className={tab === item.id ? "on" : ""}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      <div
        className="settings-stack"
        role="tabpanel"
        id={`settings-panel-${tab}`}
        aria-labelledby={`settings-tab-${tab}`}
      >
        {tab === "transcription" ? (
          <>
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">{t("settings.engineTitle")}<InfoTip text={t("settings.engineHelp")} /></h2>
              <div className="segmented" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={!cloud}
                  className={!cloud ? "on" : ""}
                  onClick={() =>
                    onEngineChange ? onEngineChange("neste_pc") : setSettings({ ...settings, provider: "neste_pc" })
                  }
                >
                  {t("engine.localPrivate")}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={cloud}
                  className={cloud ? "on" : ""}
                  onClick={() =>
                    // Sem chave ainda: mostra o campo aqui; o motor troca ao salvar.
                    onEngineChange && settings.has_api_key
                      ? onEngineChange("openai")
                      : setSettings({ ...settings, provider: "openai" })
                  }
                >
                  {t("engine.openaiAccurate")}
                </button>
              </div>

              {cloud ? (
                <label className="check-control">
                  <input
                    type="checkbox"
                    checked={Boolean(settings.openai_disclaimer_accepted)}
                    onChange={(event) =>
                      setSettings({ ...settings, openai_disclaimer_accepted: event.target.checked })
                    }
                  />
                  <span className="check-box" aria-hidden />
                  <span>
                    <strong>{t("settings.consentStrong")}</strong>
                    <small>
                      <PrivacyLink onOpen={openPrivacy} />
                      {" · "}
                      {t("settings.consentCloud")}
                    </small>
                  </span>
                </label>
              ) : null}

              {cloud ? (
                <div className="form-grid">
                  <label>
                    {t("settings.asrModel")}
                    <ModelSelect
                      label={t("settings.asrModel")}
                      value={settings.asr_cloud_model ?? "gpt-transcribe"}
                      options={localizeModels(
                        optionsFor(catalog?.asr_cloud ?? [], settings.asr_cloud_model ?? "", "openai"),
                        t,
                        lang,
                      )}
                      onChange={(id) => setSettings({ ...settings, asr_cloud_model: id })}
                      showStatus={false}
                    />
                  </label>
                  <label>
                    {t("settings.noteModel")}
                    <ModelSelect
                      label={t("settings.noteModel")}
                      value={settings.llm_cloud_model ?? "gpt-6-luna"}
                      options={localizeModels(
                        optionsFor(catalog?.llm_cloud ?? [], settings.llm_cloud_model ?? "", "openai"),
                        t,
                        lang,
                      )}
                      onChange={(id) => setSettings({ ...settings, llm_cloud_model: id })}
                      showStatus={false}
                    />
                  </label>
                  <p className="model-legend">
                    <button type="button" className="text-link" onClick={() => void openExternal(OPENAI_PRICING)}>
                      {t("settings.pricing")}
                    </button>
                  </p>
                  <div className="key-field">
                  <label>
                    {t("settings.apiKey")}
                    {settings.has_api_key && !replacingKey ? (
                      <div className="api-key-status">
                        <p className="muted">
                          {t("settings.keySaved", { hint: settings.api_key_hint ?? "" })}
                        </p>
                        <div className="row">
                          <Button onClick={() => setReplacingKey(true)}>{t("settings.replace")}</Button>
                          <Button variant="danger" onClick={() => void clearKey()}>
                            {t("settings.remove")}
                          </Button>
                          <Button onClick={() => void testKey()}>{t("settings.testKey")}</Button>
                        </div>
                        {keyTest ? <p className="muted">{keyTest}</p> : null}
                      </div>
                    ) : (
                      <>
                        <input
                          className="search"
                          type="password"
                          autoComplete="off"
                          placeholder={
                            settings.has_api_key
                              ? t("settings.newKeyPlaceholder", { hint: settings.api_key_hint ?? "" })
                              : "sk-…"
                          }
                          value={apiKey}
                          onChange={(event) => setApiKey(event.target.value)}
                        />
                        <div className="row">
                          <Button onClick={() => void testKey()} disabled={!apiKey.trim() && !settings.has_api_key}>
                            {t("settings.testKey")}
                          </Button>
                          {replacingKey ? (
                            <Button
                              onClick={() => {
                                setReplacingKey(false);
                                setApiKey("");
                              }}
                            >
                              {t("common.cancel")}
                            </Button>
                          ) : null}
                        </div>
                        {keyTest ? <p className="muted">{keyTest}</p> : null}
                      </>
                    )}
                  </label>
                  <KeySeal />
                  </div>
                  <OpenAiKeyGuide defaultOpen={!settings.has_api_key} />
                </div>
              ) : (
                <div className="form-grid">
                  <label>
                    {t("settings.whisperModel")}
                    <ModelSelect
                      label={t("settings.whisperModel")}
                      value={settings.whisper_model}
                      options={localizeModels(optionsFor(catalog?.whisper ?? [], settings.whisper_model, "whisper"), t, lang)}
                      onChange={(id) => setSettings({ ...settings, whisper_model: id })}
                    />
                  </label>
                  <label>
                    {t("settings.whisperDevice")}
                    <ModelSelect
                      label={t("settings.whisperDevice")}
                      value={settings.whisper_device ?? "auto"}
                      options={whisperDevices}
                      onChange={(id) => setSettings({ ...settings, whisper_device: id })}
                      showStatus={false}
                    />
                  </label>
                  <label>
                    {t("settings.noteModelOllama")}
                    <ModelSelect
                      label={t("settings.noteModel")}
                      value={settings.ollama_model}
                      options={localizeModels(optionsFor(catalog?.ollama ?? [], settings.ollama_model, "ollama"), t, lang)}
                      onChange={(id) => setSettings({ ...settings, ollama_model: id })}
                    />
                  </label>
                  <p className="model-legend">
                    <span>
                      <StatusGlyph installed />
                      {t("settings.alreadyHere")}
                    </span>
                    <span>
                      <StatusGlyph installed={false} />
                      {t("settings.willDownload")}
                    </span>
                    <InfoTip text={`${t("modelHelp.legend")} ${t("settings.localExpectBody")}`} />
                    <button type="button" className="text-link model-legend-refresh" onClick={() => void load(true)} disabled={loading}>
                      {loading ? t("settings.updating") : t("settings.refresh")}
                    </button>
                  </p>
                </div>
              )}

              {cloud ? null : (
                <>
                  <div className="row">
                    <span className={catalog?.ollama_online ? "badge on" : "badge"}>
                      {catalog?.ollama_online ? t("settings.ollamaOnline") : t("settings.ollamaOffline")}
                    </span>
                    <span className="muted">
                      {t(`settings.whisperInstalled_${pluralForm(locale, whisperCount)}`, { count: whisperCount })}
                    </span>
                  </div>
                  {needsDownload || downloading || downloadStatus ? (
                  <div className="tutorial">
                    <Button onClick={() => void downloadModel()} disabled={downloading} title={t("settings.downloadHint")}>
                      <Icon name="cloud" size={15} />
                      {downloading ? t("settings.downloading") : t("settings.downloadSelected")}
                    </Button>
                    {downloading || downloadStatus ? (
                      <div className="model-progress">
                        <ProgressBar value={downloadStatus?.progress ?? 0} />
                        <p className="muted">{downloadStatus?.message ?? t("common.preparing")}</p>
                      </div>
                    ) : null}
                  </div>
                  ) : null}
                </>
              )}
            </Card>
          </>
        ) : null}

        {tab === "language" ? (
          <>
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">
                {t("languages.uiLabel")}
                <InfoTip text={`${t("languages.uiHelp")} ${t("languages.independentHelp")}`} />
              </h2>
              <LanguagePicker
                onPicked={(id) => {
                  setSettings({ ...settings, ui_language: id });
                  void persist({ ui_language: id });
                }}
              />
            </Card>
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">{t("languages.captureLabel")}<InfoTip text={t("languages.captureHelp")} /></h2>
              <CaptureLanguagePicker
                value={isCaptureLanguage(settings.language) ? settings.language : "pt"}
                onPicked={(id) => {
                  setSettings({ ...settings, language: id });
                  void persist({ language: id });
                }}
              />
            </Card>
          </>
        ) : null}

        {tab === "appearance" ? (
          <>
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">{t("settings.appearanceTitle")}<InfoTip text={t("settings.appearanceHelp")} /></h2>
              <div className="theme-grid">
                {themeChoices.map((choice) => (
                <button
                  key={choice.id}
                  type="button"
                  className={theme === choice.id ? "theme-card is-selected" : "theme-card"}
                  aria-pressed={theme === choice.id}
                  onClick={() => setTheme(choice.id)}
                >
                  <span className={`theme-swatch theme-swatch-${choice.id}`} aria-hidden />
                  <strong>{choice.label}</strong>
                  <span>{choice.blurb}</span>
                </button>
              ))}
            </div>
          </Card>
          </>
        ) : null}

        {tab === "people" ? (
          <>
          <Card className={voiceReady ? "settings-card settings-card-wide voice-engine is-ready" : "settings-card settings-card-wide voice-engine"}>
            <div className="voice-engine-row">
              <span className="voice-engine-icon" aria-hidden>
                <Icon name="voice" size={22} />
              </span>
              <div>
                <h2 className="with-tip">{voiceReady ? t("voices.engineReady") : t("voices.engineOff")}<InfoTip text={voiceReady ? "WeSpeaker ResNet34 · ONNX · CPU" : t("voices.engineOffHint")} /></h2>
              </div>
              {!voiceReady && onDownloadVoice ? (
                <Button variant="primary" disabled={voiceDownloading} onClick={onDownloadVoice}>
                  {voiceDownloading ? t("voices.downloading") : t("voices.download")}
                </Button>
              ) : null}
            </div>
          </Card>
          <Card className="settings-card settings-card-people settings-card-wide">
            <h2 className="with-tip">{t("settings.peopleTitle")}<InfoTip text={t("settings.peopleHelp")} /></h2>
            <label>
              {t("settings.youMic")}
              <select
                className="select"
                value={settings.self_person_id ?? ""}
                onChange={(event) =>
                  setSettings({ ...settings, self_person_id: event.target.value })
                }
              >
                <option value="">{t("settings.notSet")}</option>
                {people.map((person) => (
                  <option key={person.id} value={person.id}>
                    {person.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="people-add">
              <input
                className="search"
                placeholder={t("common.name")}
                value={newPerson}
                onChange={(event) => setNewPerson(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    void addPerson();
                  }
                }}
              />
              <Button variant="primary" onClick={() => void addPerson()}>
                {t("settings.register")}
              </Button>
            </div>
            <ul className="people-list">
              {people.length === 0 ? <li className="muted">{t("settings.nobody")}</li> : null}
              {people.map((person) => (
                <li key={person.id}>
                  <span className="people-name">
                    {person.name}
                    <small className={person.has_voiceprint ? "voice-flag is-on" : "voice-flag"}>
                      {person.has_voiceprint ? t("voices.printSaved") : t("voices.noPrint")}
                    </small>
                  </span>
                  <span className="people-actions">
                    {person.has_voiceprint ? (
                      <Button size="sm" variant="quiet" onClick={() => void forgetVoice(person)}>
                        {t("voices.forget")}
                      </Button>
                    ) : null}
                    <Button size="sm" onClick={() => void removePerson(person.id)}>
                      {t("common.delete")}
                    </Button>
                  </span>
                </li>
              ))}
            </ul>
          </Card>
          </>
        ) : null}

        {tab === "files" ? (
          <>
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">{t("settings.filesTitle")}<InfoTip text={t("settings.filesHelp")} /></h2>
              <label className="check-control">
                <input
                  type="checkbox"
                  checked={settings.save_recordings !== false}
                  onChange={(event) => {
                    const checked = event.target.checked;
                    const previous = settings.save_recordings;
                    setSettings({ ...settings, save_recordings: checked });
                    void persist({ save_recordings: checked }).catch((err: unknown) => {
                      setSettings({ ...settings, save_recordings: previous });
                      setError(err instanceof Error ? err.message : t("settings.wavSaveFail"));
                    });
                  }}
                />
                <span className="check-box" aria-hidden />
                <span>
                  <strong className="with-tip">
                    {t("settings.saveWavTitle")}
                    <InfoTip text={t("settings.saveWavHint")} />
                  </strong>
                </span>
              </label>
              <label>
                {t("settings.dataFolder")}
                <input className="search" value={settings.data_dir ?? ""} readOnly />
              </label>
              <div className="people-add">
                <Button onClick={() => void openLocalPath(settings.data_dir ?? "")}>{t("settings.openData")}</Button>
              </div>
              <label>
                {t("settings.recordingsFolder")}
                <input
                  className="search"
                  value={settings.recordings_dir ?? ""}
                  onChange={(event) => setSettings({ ...settings, recordings_dir: event.target.value })}
                />
              </label>
              <div className="people-add">
                <Button onClick={() => void openLocalPath(settings.recordings_dir ?? "")}>
                  {t("settings.openRecordings")}
                </Button>
              </div>
            </Card>

            <Card className="settings-card">
              <h2>{t("settings.captureTitle")}</h2>
              <label className="check-control">
                <input
                  type="checkbox"
                  checked={settings.mic_only_default}
                  onChange={(event) =>
                    setSettings({ ...settings, mic_only_default: event.target.checked })
                  }
                />
                <span className="check-box" aria-hidden />
                <span>
                  <strong className="with-tip">{t("settings.micOnlyTitle")}<InfoTip text={t("settings.micOnlyHint")} /></strong>
                </span>
              </label>
              <label className="check-control">
                <input
                  type="checkbox"
                  checked={settings.auto_gain !== false}
                  onChange={(event) => {
                    const checked = event.target.checked;
                    setSettings({ ...settings, auto_gain: checked });
                    void persist({ auto_gain: checked });
                  }}
                />
                <span className="check-box" aria-hidden />
                <span>
                  <strong className="with-tip">{t("gain.title")}<InfoTip text={t("gain.hint")} /></strong>
                </span>
              </label>
              <label className="check-control">
                <input
                  type="checkbox"
                  checked={settings.headphones === true}
                  onChange={(event) => {
                    const checked = event.target.checked;
                    setSettings({ ...settings, headphones: checked });
                    void persist({ headphones: checked });
                  }}
                />
                <span className="check-box" aria-hidden />
                <span>
                  <strong className="with-tip">{t("headphones.title")}<InfoTip text={t("headphones.hint")} /></strong>
                </span>
              </label>
            </Card>
            <RetentionCard settings={settings} persist={persist} />
          </>
        ) : null}

        {tab === "advisor" ? <AdvisorSettings settings={settings} persist={persist} /> : null}

        {tab === "meetings" ? (
          <>
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">
                {t("meeting.settingsTitle")}
                {MEETING_DETECTION_ENABLED ? <InfoTip text={t("meeting.settingsHelp")} /> : null}
              </h2>
              {autostart !== null ? (
                <label className="check-control">
                  <input
                    type="checkbox"
                    checked={autostart}
                    aria-labelledby="autostart-title"
                    aria-describedby="autostart-hint"
                    onChange={(event) => void toggleAutostart(event.target.checked)}
                  />
                  <span className="check-box" aria-hidden />
                  <span>
                    <strong id="autostart-title">{t("mini.autostartTitle")}</strong>
                    <small id="autostart-hint">{t("mini.autostartHint")}</small>
                  </span>
                </label>
              ) : null}
              {MEETING_DETECTION_ENABLED ? (
              <>
              <strong id="meeting-conv-legend">{t("mini.convLegend")}</strong>
              <div className="segmented" role="radiogroup" aria-labelledby="meeting-conv-legend">
                {(["ask", "auto", "off"] as const).map((mode) => (
                  <button
                    key={mode}
                    type="button"
                    role="radio"
                    aria-checked={(settings.meeting_detection ?? "ask") === mode}
                    className={(settings.meeting_detection ?? "ask") === mode ? "on" : ""}
                    onClick={() => {
                      setSettings({ ...settings, meeting_detection: mode });
                      void persist({ meeting_detection: mode });
                    }}
                  >
                    {t(`meeting.mode_${mode}`)}
                  </button>
                ))}
              </div>
              </>
              ) : null}
              <label className="check-control">
                <input
                  type="checkbox"
                  checked={settings.silence_alert !== false}
                  aria-labelledby="silence-title"
                  aria-describedby="silence-hint"
                  onChange={(event) => {
                    const checked = event.target.checked;
                    setSettings({ ...settings, silence_alert: checked });
                    void persist({ silence_alert: checked });
                  }}
                />
                <span className="check-box" aria-hidden />
                <span>
                  <strong id="silence-title">{t("mini.silenceTitle")}</strong>
                  <small id="silence-hint">{t("mini.silenceHint")}</small>
                </span>
              </label>
              <label className="check-control">
                <input
                  type="checkbox"
                  checked={settings.auto_summary !== false}
                  onChange={(event) => {
                    const checked = event.target.checked;
                    setSettings({ ...settings, auto_summary: checked });
                    void persist({ auto_summary: checked });
                  }}
                />
                <span className="check-box" aria-hidden />
                <span>
                  <strong className="with-tip">{t("doc.autoTitle")}<InfoTip text={t("doc.autoHint")} /></strong>
                </span>
              </label>
            </Card>
            <CalendarCard settings={settings} persist={persist} />
            <ConsentCard settings={settings} persist={persist} />
          </>
        ) : null}

        {tab === "templates" ? <TemplateManager onChanged={onTemplatesChanged} /> : null}
        {tab === "privacy" ? <PrivacyPage /> : null}

        {tab === "about" ? (
          <>
            <AboutPage onOpenPrivacy={openPrivacy} />
            <Card className="settings-card settings-card-wide">
              <h2 className="with-tip">{t("settings.supportTitle")}<InfoTip text={t("settings.supportHelp")} /></h2>
              <Button onClick={() => void exportDiagnostics()} disabled={diagBusy}>
                {diagBusy ? t("settings.preparingDiag") : t("settings.exportDiag")}
              </Button>
            </Card>
          </>
        ) : null}

        {showActions ? (
          <div className="settings-actions">
            {tab === "transcription" ? null : (
              <Button onClick={() => void load(true)} disabled={loading}>
                {loading ? t("settings.updating") : t("settings.refresh")}
              </Button>
            )}
            <Button variant="primary" onClick={() => void save()}>
              {t("common.save")}
            </Button>
            {saved ? <p className="muted">{t("settings.savedHere")}</p> : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** "6.1 GB" do catálogo vira "6,1 GB" no idioma da tela. */
function localSizes(detail: string | undefined, lang: string): string | undefined {
  return detail?.replace(/(\d+(?:\.\d+)?)(?=\s?[KMGT]B\b)/g, (num) => Number(num).toLocaleString(lang));
}

function localizeModels(items: ModelOption[], t: TranslateFn, lang: string): ModelOption[] {
  return items.map((item) => {
    // Ponto no id (gpt-4.1-mini, qwen3.6) viraria caminho para o tradutor: nas chaves é sublinhado.
    const safeId = item.id.replace(/\./g, "_");
    const key = `models.${safeId}`;
    const label = t(key);
    // A segunda linha de cada opção explica, sem jargão, para quem aquele modelo serve.
    const helpKey = `modelHelp.${safeId}`;
    const help = t(helpKey);
    const size = localSizes(item.detail, lang);
    const detail = help === helpKey ? size : [help, size].filter(Boolean).join(" · ");
    return { ...item, label: label === key ? item.label : label, detail };
  });
}

function optionsFor(
  items: ModelOption[],
  current: string,
  source: ModelOption["source"],
): ModelOption[] {
  if (items.some((item) => item.id === current) || !current) return items;
  return [{ id: current, label: current, installed: false, source, detail: "" }, ...items];
}

const SETTINGS_KEYS: (keyof Settings)[] = [
  "whisper_model",
  "ollama_model",
  "mic_only_default",
  "whisper_device",
  "provider",
  "asr_cloud_model",
  "llm_cloud_model",
  "language",
  "ui_language",
  "recordings_dir",
  "self_person_id",
  "save_recordings",
  "openai_disclaimer_accepted",
];

function diffSettings(
  baseline: Settings | null,
  next: Settings,
): Partial<Settings> & { asr_api_key?: string } {
  if (!baseline) {
    return { save_recordings: next.save_recordings };
  }
  const payload: Partial<Settings> & { asr_api_key?: string } = {};
  for (const key of SETTINGS_KEYS) {
    if (next[key] !== baseline[key]) {
      (payload as Record<string, unknown>)[key] = next[key];
    }
  }
  return payload;
}
