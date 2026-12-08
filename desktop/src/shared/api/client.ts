import type {
  AdvisorComment,
  BackendInfo,
  CaptureMode,
  CaptureState,
  ChatDetail,
  ChatMessage,
  ChatScope,
  ChatStyle,
  ChatThread,
  SolveTarget,
  Device,
  ModelsCatalog,
  Person,
  SearchResult,
  Segment,
  Session,
  SessionBulkAction,
  SessionBulkResult,
  SessionDetail,
  SessionScope,
  Settings,
  SetupComponent,
  SetupPlan,
  SetupStatus,
  Summary,
  MeetingStatus,
  NoteKind,
  NoteTemplate,
  Tag,
  UserNote,
  VoicesResult,
  Brief,
  Memory,
  MindMap,
  ChatDocument,
  RetentionReport,
  TaskItem,
  TaskStatus,
  Upcoming,
} from "./types";
import { tr } from "../i18n/runtime";
import { fetchOrOffline, readOrOffline } from "./network";

export type { SearchResult } from "./types";

const TOKEN_HEADER = "X-DroidNote-Token";
const offline = () => tr("common.offline");

let backend: BackendInfo = {
  url: import.meta.env.VITE_DROIDNOTE_URL ?? "http://127.0.0.1:8765",
  token: import.meta.env.VITE_DROIDNOTE_TOKEN ?? "",
};

export function setBackend(info: BackendInfo): void {
  backend = info;
}

export function getBackend(): BackendInfo {
  return backend;
}

function readErrorDetail(payload: unknown): string {
  if (!payload || typeof payload !== "object") return "";
  const detail = (payload as { detail?: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          return String((item as { msg: unknown }).msg);
        }
        return "";
      })
      .filter(Boolean)
      .join(" ");
  }
  return "";
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set(TOKEN_HEADER, backend.token);
  if (init.body && !headers.has("Content-Type") && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetchOrOffline(`${backend.url}${path}`, { ...init, headers }, offline);
  if (response.status === 204) {
    return undefined as T;
  }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const parsed: unknown = await response.json();
      detail = readErrorDetail(parsed) || detail;
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  const contentType = response.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    return (await readOrOffline(() => response.json(), offline)) as T;
  }
  return (await readOrOffline(() => response.text(), offline)) as T;
}

async function download(path: string): Promise<Blob> {
  const response = await fetchOrOffline(`${backend.url}${path}`, {
    headers: { [TOKEN_HEADER]: backend.token },
  }, offline);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const parsed: unknown = await response.json();
      detail = readErrorDetail(parsed) || detail;
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  return readOrOffline(() => response.blob(), offline);
}

export const api = {
  health: () => request<{ status: string; capture: string }>("/health"),
  setupStatus: () => request<SetupStatus>("/setup/status"),
  setupPlan: () => request<SetupPlan>("/setup/plan"),
  acceptDisclaimer: (kind: "local" | "openai" = "local") =>
    request<SetupStatus>("/setup/disclaimer", {
      method: "POST",
      body: JSON.stringify({ accepted: true, kind }),
    }),
  bootstrap: (payload?: {
    provider?: Settings["provider"];
    ollama_model?: string;
    whisper_model?: string;
    save_recordings?: boolean;
  }) =>
    request<SetupStatus>("/setup/bootstrap", {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    }),
  getSettings: () => request<Settings>("/setup/settings"),
  startLlm: () => request<SetupStatus>("/setup/llm/start", { method: "POST" }),
  listModels: () => request<ModelsCatalog>("/setup/models"),
  exportDiagnostics: () => download("/setup/diagnostics"),
  saveSettings: (payload: Partial<Settings> & { asr_api_key?: string; calendar_ics_url?: string }) =>
    request<Settings>("/setup/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testApiKey: (asr_api_key?: string) =>
    request<{ ok: boolean; message: string }>("/setup/test-key", {
      method: "POST",
      body: JSON.stringify({ asr_api_key: asr_api_key ?? null }),
    }),
  people: () => request<Person[]>("/people"),
  createPerson: (name: string) =>
    request<Person>("/people", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  deletePerson: (id: string) => request<void>(`/people/${id}`, { method: "DELETE" }),
  tags: () => request<Tag[]>("/tags"),
  createTag: (name: string) =>
    request<Tag>("/tags", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  deleteTag: (id: string) => request<void>(`/tags/${id}`, { method: "DELETE" }),
  renameTag: (id: string, name: string) =>
    request<Tag>(`/tags/${id}`, { method: "PATCH", body: JSON.stringify({ name }) }),
  setSessionTags: (sessionId: string, tagIds: string[]) =>
    request<Tag[]>(`/sessions/${sessionId}/tags`, {
      method: "PUT",
      body: JSON.stringify({ tag_ids: tagIds }),
    }),
  setParticipants: (sessionId: string, personIds: string[]) =>
    request<Person[]>(`/sessions/${sessionId}/participants`, {
      method: "PUT",
      body: JSON.stringify({ person_ids: personIds }),
    }),
  assignSegmentSpeaker: (
    sessionId: string,
    segmentId: string,
    payload: { speaker_id?: string | null; name?: string; text?: string; apply_forward?: boolean },
  ) =>
    request<Segment>(`/sessions/${sessionId}/segments/${segmentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  voices: (sessionId: string) => request<VoicesResult>(`/sessions/${sessionId}/voices`),
  refineVoices: (sessionId: string) =>
    request<VoicesResult>(`/sessions/${sessionId}/voices/refine`, { method: "POST" }),
  assignVoice: (sessionId: string, cluster: string, payload: { person_id?: string | null; name?: string }) =>
    request<VoicesResult>(`/sessions/${sessionId}/voices/${encodeURIComponent(cluster)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  forgetVoiceprint: (personId: string) =>
    request<void>(`/people/${personId}/voiceprint`, { method: "DELETE" }),
  downloadVoice: () => request<SetupComponent>("/setup/voice/download", { method: "POST" }),
  assignSpeakers: (sessionId: string) =>
    request<Segment[]>(`/sessions/${sessionId}/speakers/assign`, { method: "POST" }),
  devices: () => request<Device[]>("/capture/devices"),
  captureState: () => request<CaptureState>("/capture/state"),
  startCapture: (payload: {
    mic_only?: boolean;
    title?: string;
    loopback_id?: string;
    microphone_id?: string;
    participant_ids?: string[];
    capture_mode?: CaptureMode;
    template_id?: string | null;
    /** Fim planejado (ISO com fuso): no horário, o backend pergunta se continua. */
    planned_end?: string;
  }) =>
    request<CaptureState>("/capture/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  stopCapture: () => request<CaptureState>("/capture/stop", { method: "POST" }),
  pauseCapture: () => request<CaptureState>("/capture/pause", { method: "POST" }),
  resumeCapture: () => request<CaptureState>("/capture/resume", { method: "POST" }),
  dismissIdleAlert: () => request<unknown>("/capture/idle-alert/dismiss", { method: "POST" }),
  /** "O que vale notar agora?": regras do Conselheiro, sem modelo. 409 fora da gravação ou desligado. */
  checkAdvisor: () => request<{ comments: AdvisorComment[] }>("/capture/advisor/check", { method: "POST" }),
  deleteAdvisorComment: (sessionId: string, commentId: string) =>
    request<void>(`/sessions/${sessionId}/advisor/${encodeURIComponent(commentId)}`, { method: "DELETE" }),
  /** "Comentário relevante?": true Sim, false Não, null desfaz. 200 devolve o comentário. */
  setAdvisorRelevant: (sessionId: string, commentId: string, relevant: boolean | null) =>
    request<AdvisorComment>(`/sessions/${sessionId}/advisor/${encodeURIComponent(commentId)}/relevant`, {
      method: "PUT",
      body: JSON.stringify({ relevant }),
    }),
  /** Apaga todas as respostas Sim/Não deste computador; os comentários ficam. */
  forgetAdvisorFeedback: () => request<{ cleared: number }>("/setup/advisor/feedback", { method: "DELETE" }),
  sessions: (tagId?: string, scope: SessionScope = "active") => {
    const params = new URLSearchParams({ scope });
    if (tagId) params.set("tag_id", tagId);
    return request<Session[]>(`/sessions?${params}`);
  },
  /** includeTrash: a página da conversa abre também a que está na lixeira, para mostrar o aviso. */
  session: (id: string, includeTrash = false) =>
    request<SessionDetail>(`/sessions/${id}${includeTrash ? "?include=trash" : ""}`),
  renameSession: (id: string, title: string) =>
    request<Session>(`/sessions/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ title }),
    }),
  /** Arquivar, lixeira, restaurar e apagar de vez: uma chamada para uma ou várias conversas. */
  bulkSessions: (ids: string[], action: SessionBulkAction) =>
    request<SessionBulkResult>("/sessions/bulk", {
      method: "POST",
      body: JSON.stringify({ ids, action }),
    }),
  search: (q: string, sessionId?: string) => {
    const path = sessionId
      ? `/sessions/${sessionId}/search?q=${encodeURIComponent(q)}`
      : `/sessions/search?q=${encodeURIComponent(q)}`;
    return request<SearchResult>(path);
  },
  summarize: (id: string, templateId?: string | null) =>
    request<Summary>(
      `/sessions/${id}/summarize${templateId !== undefined ? `?template_id=${encodeURIComponent(templateId ?? "")}` : ""}`,
      { method: "POST" },
    ),
  notes: (sessionId: string) => request<UserNote[]>(`/sessions/${sessionId}/notes`),
  addNote: (sessionId: string, text: string, atMs?: number | null, kind?: NoteKind | null) =>
    request<UserNote>(`/sessions/${sessionId}/notes`, {
      method: "POST",
      body: JSON.stringify({ text, at_ms: atMs ?? null, kind: kind ?? null }),
    }),
  updateNote: (sessionId: string, noteId: string, payload: { text?: string; kind?: NoteKind | null }) =>
    request<UserNote[]>(`/sessions/${sessionId}/notes/${noteId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  expandNote: (sessionId: string, noteId: string, uiLanguage?: string) =>
    request<{ text: string }>(
      `/sessions/${sessionId}/notes/${noteId}/expand${uiLanguage ? `?ui_language=${uiLanguage}` : ""}`,
      { method: "POST" },
    ),
  deleteNote: (sessionId: string, noteId: string) =>
    request<void>(`/sessions/${sessionId}/notes/${noteId}`, { method: "DELETE" }),
  templates: (kind?: "note" | "recipe") =>
    request<NoteTemplate[]>(`/templates${kind ? `?kind=${kind}` : ""}`),
  createTemplate: (payload: { kind: "note" | "recipe"; name: string; body: string; capture_mode?: CaptureMode | null }) =>
    request<NoteTemplate>("/templates", { method: "POST", body: JSON.stringify(payload) }),
  updateTemplate: (id: string, payload: { name?: string; body?: string }) =>
    request<NoteTemplate>(`/templates/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteTemplate: (id: string) => request<void>(`/templates/${id}`, { method: "DELETE" }),
  uploadDocument: (file: File, chatId?: string | null) => {
    const form = new FormData();
    form.append("file", file);
    if (chatId) form.append("chat_id", chatId);
    return request<ChatDocument>("/documents", { method: "POST", body: form });
  },
  documents: (chatId: string) => request<ChatDocument[]>(`/documents?chat_id=${encodeURIComponent(chatId)}`),
  attachUrl: (url: string, chatId?: string | null) =>
    request<ChatDocument>("/documents/url", { method: "POST", body: JSON.stringify({ url, chat_id: chatId ?? null }) }),
  deleteDocument: (id: string) => request<void>(`/documents/${id}`, { method: "DELETE" }),
  tasks: (status: TaskStatus = "all") => request<TaskItem[]>(`/tasks?status=${status}`),
  createTask: (payload: { text: string; owner?: string | null; due?: string | null; session_id?: string | null }) =>
    request<TaskItem>("/tasks", { method: "POST", body: JSON.stringify(payload) }),
  updateTask: (id: string, payload: Partial<Pick<TaskItem, "text" | "owner" | "due" | "done">> & { done_suggested?: false }) =>
    request<TaskItem>(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteTask: (id: string) => request<void>(`/tasks/${id}`, { method: "DELETE" }),
  brief: (query: { sessionId?: string; title?: string; people?: string[] }) => {
    const params = new URLSearchParams();
    if (query.sessionId) params.set("session_id", query.sessionId);
    if (query.title) params.set("title", query.title);
    if (query.people?.length) params.set("people", query.people.join(","));
    return request<Brief>(`/brief?${params.toString()}`);
  },
  sessionDocuments: (sessionId: string) => request<ChatDocument[]>(`/sessions/${sessionId}/documents`),
  uploadSessionDocument: (sessionId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<ChatDocument>(`/sessions/${sessionId}/documents`, { method: "POST", body: form });
  },
  mindmap: (sessionId: string) => request<MindMap>(`/sessions/${sessionId}/mindmap`),
  saveMindMap: (sessionId: string, data: unknown) =>
    request<MindMap>(`/sessions/${sessionId}/mindmap`, { method: "PUT", body: JSON.stringify({ data }) }),
  resetMindMap: (sessionId: string) => request<MindMap>(`/sessions/${sessionId}/mindmap/reset`, { method: "POST" }),
  refineMindMap: (sessionId: string) => request<MindMap>(`/sessions/${sessionId}/mindmap/refine`, { method: "POST" }),
  memory: (sessionId: string) => request<Memory>(`/sessions/${sessionId}/memory`),
  compareMemory: (sessionId: string, force = false) =>
    request<Memory>(`/sessions/${sessionId}/memory${force ? "?force=true" : ""}`, { method: "POST" }),
  upcoming: (hours = 36) => request<Upcoming>(`/calendar/upcoming?hours=${hours}`),
  testCalendar: (url: string) =>
    request<{ ok: boolean; events: number; error: string | null; limited?: boolean }>("/calendar/test", {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  retentionPreview: (audioDays: number, transcriptDays: number) =>
    request<RetentionReport>(`/setup/retention/preview?audio_days=${audioDays}&transcript_days=${transcriptDays}`),
  runRetention: () => request<RetentionReport>("/setup/retention/run", { method: "POST" }),
  meeting: () => request<MeetingStatus>("/capture/meeting"),
  dismissMeeting: () => request<MeetingStatus>("/capture/meeting/dismiss", { method: "POST" }),
  saveNote: (id: string, notes_markdown: string) =>
    request<Summary>(`/sessions/${id}/note`, {
      method: "PUT",
      body: JSON.stringify({ notes_markdown }),
    }),
  sessionAudio: (id: string) => download(`/sessions/${id}/audio`),
  exportSession: (id: string, format: "markdown" | "json" | "pdf" | "docx", parts: "all" | "notes" | "transcript" = "all") =>
    download(`/sessions/${id}/export?format=${format}&parts=${parts}`),
  exportMarkdown: async (id: string): Promise<string> => {
    const blob = await download(`/sessions/${id}/export?format=markdown`);
    return blob.text();
  },
  chats: () => request<ChatThread[]>("/chat"),
  chat: (id: string) => request<ChatDetail>(`/chat/${id}`),
  deleteChat: (id: string) => request<void>(`/chat/${id}`, { method: "DELETE" }),
  renameChat: (id: string, title: string) =>
    request<ChatThread>(`/chat/${id}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  chatImage: (id: string) => download(`/chat/images/${id}`),
  exportChatMessage: (chatId: string, messageId: string, format: "markdown" | "pdf" | "docx") =>
    download(`/chat/${chatId}/messages/${messageId}/export?format=${format}`),
};

export async function askChat(
  payload: {
    message: string;
    chat_id?: string | null;
    session_id?: string | null;
    segment_ids?: string[];
    document_ids?: string[];
    ui_language?: string;
    style?: ChatStyle;
    grounded?: boolean;
    solve_target?: SolveTarget;
    scope?: ChatScope | null;
    images?: { name: string; mime: string; data: string }[];
    /** Reenvio depois de erro: o backend reaproveita a pergunta já gravada. */
    retry?: boolean;
    /** Comando "/" escolhido (flashcards, exam...); o backend valida numa lista e ignora o resto. */
    command?: string | null;
  },
  onToken: (token: string) => void,
  signal?: AbortSignal,
  /** Primeiro evento do stream: o id do chat (novo ou não), antes dos tokens. */
  onChatId?: (chatId: string) => void,
): Promise<{ chat: ChatThread; message: ChatMessage }> {
  const headers = new Headers();
  headers.set(TOKEN_HEADER, backend.token);
  headers.set("Content-Type", "application/json");
  const response = await fetchOrOffline(`${backend.url}/chat/ask`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
    signal,
  }, offline);
  if (!response.ok || !response.body) {
    let detail = response.statusText;
    try {
      const parsed: unknown = await response.json();
      detail = readErrorDetail(parsed) || detail;
    } catch {
      /* keep */
    }
    // status vai junto: o chat ao vivo trata 409 (outra pergunta em andamento) à parte.
    throw Object.assign(new Error(detail), { status: response.status });
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let doneChat: ChatThread | null = null;
  let doneMessage: ChatMessage | null = null;
  while (true) {
    const { done, value } = await readOrOffline(() => reader.read(), offline);
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";
    for (const part of parts) {
      applyEvent(part);
    }
  }
  if (buffer.trim()) applyEvent(buffer);
  if (!doneChat || !doneMessage) {
    throw new Error(tr("chat.incomplete"));
  }
  return { chat: doneChat, message: doneMessage };

  function applyEvent(part: string) {
    const line = part.replace(/^data:\s*/m, "").trim();
    if (!line) return;
    const event = JSON.parse(line) as {
      chat_id?: string;
      token?: string;
      error?: string;
      done?: boolean;
      chat?: ChatThread;
      message?: ChatMessage;
    };
    if (event.chat_id) onChatId?.(event.chat_id);
    if (event.token) onToken(event.token);
    if (event.error) throw new Error(event.error);
    if (event.done && event.chat && event.message) {
      doneChat = event.chat;
      doneMessage = event.message;
    }
  }
}

export function openTranscriptSocket(
  onEvent: (event: Record<string, unknown>) => void,
  onStatus?: (live: boolean) => void,
): () => void {
  const url = new URL(backend.url.replace(/^http/, "ws") + "/ws/transcript");
  url.searchParams.set("token", backend.token);
  let closed = false;
  let socket: WebSocket | null = null;
  let retry: number | undefined;

  const connect = () => {
    if (closed) return;
    socket = new WebSocket(url);
    socket.onopen = () => onStatus?.(true);
    socket.onmessage = (message) => {
      try {
        onEvent(JSON.parse(message.data as string) as Record<string, unknown>);
      } catch {
        /* ignore malformed frames */
      }
    };
    socket.onerror = () => {
      socket?.close();
    };
    socket.onclose = () => {
      onStatus?.(false);
      if (!closed) {
        if (retry) window.clearTimeout(retry);
        retry = window.setTimeout(connect, 1500);
      }
    };
  };
  connect();
  return () => {
    closed = true;
    if (retry) window.clearTimeout(retry);
    socket?.close();
  };
}
