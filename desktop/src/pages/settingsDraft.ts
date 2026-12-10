import type { Settings } from "../shared/api/types";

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

export function diffSettings(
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

// "Atualizar lista": valores novos do servidor, mas o que o usuário mudou e não salvou fica.
export function mergeDraft(server: Settings, baseline: Settings | null, current: Settings | null): Settings {
  if (!baseline || !current) return server;
  return { ...server, ...diffSettings(baseline, current) };
}
