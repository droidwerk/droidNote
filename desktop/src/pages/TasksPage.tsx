import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";

import { api } from "../shared/api/client";
import type { TaskItem } from "../shared/api/types";
import { bcp47, useI18n } from "../shared/i18n";
import { formatDate } from "../shared/lib/format";
import { Icon } from "../shared/ui/Icon";
import { useToast } from "../shared/ui/Toast";
import { TourButton } from "../features/onboarding/Tour";
import { autoDoneBlock, matchesQuery, suggestedBlock } from "../features/tasks/autoDone";
import { PERSON_ALL, PersonFilter, type PersonEntry } from "../features/tasks/PersonFilter.tsx";
import { defaultPerson, isMine, splitOwners } from "../features/tasks/personFilter.ts";
import { useMicName } from "../features/tasks/useMicName";

type Filter = "open" | "done" | "all";

const PERSON_SELF = "self";
/** Prefixo das outras pessoas, para um nome nunca colidir com "all" ou "self". */
const PERSON_NAME = "name:";

interface TasksPageProps {
  revision?: number;
  onOpenSession: (sessionId: string) => void;
  onChanged?: () => void;
}

interface Group {
  key: string;
  sessionId: string | null;
  title: string;
  startedAt: string | null;
  items: TaskItem[];
}

/** Central de tarefas: as ações de todas as atas, com dono, prazo e "feito". */
export function TasksPage({ revision = 0, onOpenSession, onChanged }: TasksPageProps) {
  const { locale, t } = useI18n();
  const lang = bcp47(locale);
  const toast = useToast();
  const autoTitleId = useId();
  const suggestedTitleId = useId();
  const [items, setItems] = useState<TaskItem[]>([]);
  const [filter, setFilter] = useState<Filter>("open");
  const [loaded, setLoaded] = useState(false);
  // undefined: ainda buscando quem é o dono do microfone; null: ninguém.
  const mic = useMicName();
  // null: o padrão ainda não foi aplicado. Depois disso só o usuário muda.
  const [person, setPerson] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState("");
  const [draftOwner, setDraftOwner] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");

  const load = useCallback(async () => {
    try {
      setItems(await api.tasks("all"));
    } catch {
      setItems([]);
    }
    setLoaded(true);
  }, []);

  useEffect(() => {
    void load();
  }, [load, revision]);

  useEffect(() => {
    // Pedido preso não deixa a lista em branco: depois de um instante vale "Todos".
    const fallback = window.setTimeout(() => setPerson((current) => current ?? PERSON_ALL), 1500);
    return () => window.clearTimeout(fallback);
  }, []);

  const you = t("common.you");
  const micName = mic ?? null;
  // Padrão a cada abertura da página: o dono do microfone, se ele tem tarefa aberta.
  useEffect(() => {
    if (person === null && loaded && mic !== undefined) setPerson(defaultPerson(items, mic, you));
  }, [person, loaded, mic, items, you]);

  const counts = useMemo(
    () => ({ open: items.filter((item) => !item.done).length, done: items.filter((item) => item.done).length }),
    [items],
  );
  // "Giovanna" sozinha, quando só existe uma "Giovanna Biasin", é a mesma pessoa.
  const ownerNames = useMemo(() => [...new Set(items.flatMap((item) => splitOwners(item.owner)))], [items]);
  const canon = useMemo(() => {
    const names = micName && !ownerNames.includes(micName) ? [...ownerNames, micName] : ownerNames;
    const map = new Map<string, string>();
    for (const name of names) {
      const fuller = names.filter((other) => other.startsWith(`${name} `));
      map.set(name, !name.includes(" ") && fuller.length === 1 ? fuller[0]! : name);
    }
    return (owner: string | null) => [...new Set(splitOwners(owner).map((name) => map.get(name) ?? name))];
  }, [ownerNames, micName]);
  const mine = useCallback((owner: string | null) => isMine(owner, micName, you, ownerNames), [micName, you, ownerNames]);
  // "Você" primeiro, depois as outras pessoas com tarefa aberta, sem repetir o dono do microfone.
  const people = useMemo<PersonEntry[]>(() => {
    const open = items.filter((item) => !item.done);
    const counts = new Map<string, number>();
    for (const item of open) {
      for (const name of canon(item.owner)) if (!mine(name)) counts.set(name, (counts.get(name) ?? 0) + 1);
    }
    const selfCount = open.filter((item) => mine(item.owner)).length;
    const self = micName || selfCount ? [{ id: PERSON_SELF, label: micName ? t("tasks.personSelf", { name: micName }) : you, count: selfCount }] : [];
    const others = [...counts].sort(([a], [b]) => a.localeCompare(b)).map(([name, count]) => ({ id: PERSON_NAME + name, label: name, count }));
    return [...self, ...others];
  }, [items, canon, mine, micName, you, t]);
  const personName = person?.startsWith(PERSON_NAME) ? person.slice(PERSON_NAME.length) : null;
  // Até a lista e o filtro padrão chegarem: "Carregando…", nunca "Abertas: 0" nem "Todos".
  const ready = loaded && person !== null;
  const personLabel = personName ?? (person === PERSON_SELF ? you : ready ? t("tasks.everyone") : t("common.loading"));

  // Marcadas pela reunião e "Para confirmar": fora do filtro de pessoa, para ninguém perder o "Desfazer" nem a sugestão.
  const blocks = filter === "open" && person !== null;
  const suggested = blocks ? suggestedBlock(items, query) : [];
  const visible = items.filter((item) => {
    if (filter === "open" && item.done) return false;
    // Já está no bloco "Para confirmar": aparece uma vez só.
    if (suggested.includes(item)) return false;
    if (filter === "done" && !item.done) return false;
    if (person === PERSON_SELF && !mine(item.owner)) return false;
    if (personName && !canon(item.owner).includes(personName)) return false;
    return matchesQuery(item, query);
  });
  const autoDone = blocks ? autoDoneBlock(items, Date.now(), query) : [];
  const groups = groupBySession(visible, t("tasks.loose"), t("upcoming.untitled"));

  // A linha clicada some dos blocos: o foco vai ao mesmo controle da linha seguinte, ou ao título da página.
  const pageTitle = useRef<HTMLHeadingElement>(null);
  const focusAfter = useRef<{ list: Element | null; index: number; selector: string } | null>(null);
  const focusMoved = useRef<Element | null>(null);
  useLayoutEffect(() => {
    const want = focusAfter.current;
    if (!want) return;
    focusAfter.current = null;
    const rows = want.list?.isConnected ? want.list.children : [];
    const target = rows[Math.min(want.index, rows.length - 1)]?.querySelector<HTMLElement>(want.selector) ?? pageTitle.current;
    target?.focus();
    focusMoved.current = target;
  });

  const patch = async (task: TaskItem, payload: Parameters<typeof api.updateTask>[1], from?: HTMLElement) => {
    const previous = items;
    const row = from?.closest("li");
    const focus = from && row ? { list: row.parentElement, index: [...(row.parentElement?.children ?? [])].indexOf(row), selector: `.${[...from.classList].join(".")}` } : null;
    focusAfter.current = focus;
    setItems((current) => current.map((item) => (item.id === task.id ? { ...item, ...payload } : item)));
    try {
      const updated = await api.updateTask(task.id, payload);
      setItems((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      onChanged?.();
    } catch {
      setItems(previous);
      // A linha voltou: o foco volta a ela, se o usuário não saiu de onde o deixamos.
      const active = document.activeElement;
      if (!active || active === document.body || active === focusMoved.current) focusAfter.current = focus;
      toast.push({ tone: "error", title: t("settings.saveFail") });
    }
  };

  const add = async () => {
    const text = draft.trim();
    if (!text) return;
    try {
      const created = await api.createTask({ text, owner: draftOwner.trim() || null });
      setItems((current) => [created, ...current]);
      setDraft("");
      onChanged?.();
    } catch {
      toast.push({ tone: "error", title: t("settings.saveFail") });
    }
  };

  const startEdit = (task: TaskItem) => {
    setEditing(task.id);
    setEditDraft(task.text);
  };

  const remove = async (task: TaskItem) => {
    setItems((current) => current.filter((item) => item.id !== task.id));
    try {
      await api.deleteTask(task.id);
      onChanged?.();
    } catch {
      void load();
    }
  };

  return (
    <div className="page tasks-page">
      <header className="page-head">
        <div className="page-head-copy">
          <h1 ref={pageTitle} tabIndex={-1}>{t("tasks.title")}</h1>
          <p className="muted">{ready ? t("tasks.summary", { open: counts.open, done: counts.done }) : t("common.loading")}</p>
        </div>
        <div className="page-actions">
          <TourButton chapter="tarefas" />
        </div>
      </header>

      <form
        data-tour="task-new"
        className="task-composer"
        onSubmit={(event) => {
          event.preventDefault();
          void add();
        }}
      >
        <Icon name="plus" size={16} />
        <input
          className="task-composer-text"
          value={draft}
          placeholder={t("tasks.newPlaceholder")}
          aria-label={t("tasks.newPlaceholder")}
          onChange={(event) => setDraft(event.target.value)}
        />
        <input
          className="task-composer-owner"
          value={draftOwner}
          placeholder={t("tasks.ownerPlaceholder")}
          aria-label={t("tasks.ownerPlaceholder")}
          onChange={(event) => setDraftOwner(event.target.value)}
        />
        <button type="submit" className="tool-btn" disabled={!draft.trim()}>
          {t("tasks.add")}
        </button>
      </form>

      <div data-tour="task-filters" className="task-filters">
        <div className="segmented" role="radiogroup" aria-label={t("tasks.filterAria")}>
          {(["open", "done", "all"] as const).map((id) => (
            <button
              key={id}
              type="button"
              role="radio"
              aria-checked={filter === id}
              className={filter === id ? "on" : ""}
              onClick={() => setFilter(id)}
            >
              {t(`tasks.filter_${id}`)}
              {id !== "all" && ready ? <span className={id === "done" ? "tab-count is-neutral" : "tab-count"}>{counts[id]}</span> : null}
            </button>
          ))}
        </div>
        <PersonFilter value={person ?? PERSON_ALL} label={personLabel} people={people} onChange={setPerson} />
        <label className="search-field">
          <Icon name="search" size={15} />
          <input
            aria-label={t("tasks.search")}
            placeholder={t("tasks.search")}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
      </div>

      {suggested.length ? (
        <section className="task-group task-auto" aria-labelledby={suggestedTitleId}>
          <header className="task-group-head task-auto-head">
            <h2 id={suggestedTitleId}>{t("tasks.suggestedTitle")}</h2>
            <small>{t("tasks.suggestedHint")}</small>
          </header>
          <ul className="task-list">
            {suggested.map((task) => (
              <li key={task.id} className="task-row task-auto-row">
                <button
                  type="button"
                  className="task-check"
                  role="checkbox"
                  aria-checked={false}
                  aria-label={`${t("tasks.markDone")}: ${task.text}`}
                  onClick={(event) => void patch(task, { done: true }, event.currentTarget)}
                />
                <div className="task-auto-copy">
                  <span className="task-text">{task.text}</span>
                  <span className="task-auto-quote">
                    <strong className="task-suggest-line">{t("tasks.suggestedLine")}</strong>
                    {task.done_quote ? ` “${task.done_quote}”` : null}
                  </span>
                  {task.done_session_id && task.done_session_title ? (
                    <button type="button" className="task-auto-link" onClick={() => onOpenSession(task.done_session_id as string)}>
                      <span>{task.done_session_title}</span>
                      <Icon name="arrow" size={12} />
                    </button>
                  ) : null}
                </div>
                {task.owner ? <span className="task-owner" title={task.owner}>{task.owner}</span> : null}
                <span className="task-suggest-actions">
                  <button
                    type="button"
                    className="task-suggest-dismiss"
                    aria-label={`${t("tasks.suggestedDismiss")}: ${task.text}`}
                    onClick={(event) => void patch(task, { done_suggested: false }, event.currentTarget)}
                  >
                    {t("tasks.suggestedDismiss")}
                  </button>
                  <button
                    type="button"
                    className="tool-btn task-auto-undo task-suggest-confirm"
                    aria-label={`${t("tasks.suggestedConfirm")}: ${task.text}`}
                    onClick={(event) => void patch(task, { done: true }, event.currentTarget)}
                  >
                    {t("tasks.suggestedConfirm")}
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {autoDone.length ? (
        <section className="task-group task-auto" aria-labelledby={autoTitleId}>
          <header className="task-group-head task-auto-head">
            <h2 id={autoTitleId}>{t("tasks.autoDoneTitle")}</h2>
            <small>{t("tasks.autoDoneHint")}</small>
          </header>
          <ul className="task-list">
            {autoDone.map((task) => (
              <li key={task.id} className="task-row is-done task-auto-row">
                <button
                  type="button"
                  className="task-check"
                  role="checkbox"
                  aria-checked
                  aria-label={`${t("tasks.reopen")}: ${task.text}`}
                  onClick={(event) => void patch(task, { done: false }, event.currentTarget)}
                >
                  <Icon name="check" size={13} />
                </button>
                <div className="task-auto-copy">
                  <span className="task-text">{task.text}</span>
                  {task.done_quote ? <span className="task-auto-quote">“{task.done_quote}”</span> : null}
                  {task.done_session_id && task.done_session_title ? (
                    <button type="button" className="task-auto-link" onClick={() => onOpenSession(task.done_session_id as string)}>
                      <span>{task.done_session_title}</span>
                      <Icon name="arrow" size={12} />
                    </button>
                  ) : null}
                </div>
                {task.owner ? <span className="task-owner" title={task.owner}>{task.owner}</span> : null}
                <button
                  type="button"
                  className="tool-btn task-auto-undo"
                  aria-label={`${t("archive.undo")}: ${task.text}`}
                  onClick={(event) => void patch(task, { done: false }, event.currentTarget)}
                >
                  {t("archive.undo")}
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {!ready ? (
        // Sem piscar a lista inteira antes de o padrão "Você" entrar.
        <div data-tour="task-list" className="task-groups" aria-busy="true" />
      ) : groups.length === 0 && suggested.length ? (
        // Só há tarefas "Para confirmar": dizer "nenhuma aberta" seria falso.
        <div data-tour="task-list" className="task-groups" />
      ) : groups.length === 0 ? (
        <div data-tour="task-list" className="empty-block task-empty">
          <Icon name="tasks" size={22} />
          <strong>{filter === "done" ? t("tasks.emptyDone") : t("tasks.emptyOpen")}</strong>
          <small>{t("tasks.emptyHint")}</small>
        </div>
      ) : (
        <div data-tour="task-list" className="task-groups">
          {groups.map((group) => (
            <section className="task-group" key={group.key}>
              <header className="task-group-head">
                {group.sessionId ? (
                  <button type="button" className="task-group-link" onClick={() => onOpenSession(group.sessionId as string)}>
                    <span>{group.title}</span>
                    <Icon name="arrow" size={13} />
                  </button>
                ) : (
                  <span className="task-group-link is-static">{group.title}</span>
                )}
                {group.startedAt ? <time>{formatDate(group.startedAt)}</time> : null}
              </header>
              <ul className="task-list">
                {group.items.map((task) => (
                  <li key={task.id} className={task.done ? "task-row is-done" : "task-row"}>
                    <button
                      type="button"
                      className="task-check"
                      role="checkbox"
                      aria-checked={task.done}
                      aria-label={task.done ? t("tasks.reopen") : t("tasks.markDone")}
                      onClick={() => void patch(task, { done: !task.done })}
                    >
                      {task.done ? <Icon name="check" size={13} /> : null}
                    </button>
                    {editing === task.id ? (
                      <input
                        className="task-edit"
                        value={editDraft}
                        autoFocus
                        onChange={(event) => setEditDraft(event.target.value)}
                        onBlur={() => {
                          setEditing(null);
                          if (editDraft.trim() && editDraft.trim() !== task.text) void patch(task, { text: editDraft.trim() });
                        }}
                        onKeyDown={(event) => {
                          if (event.key === "Enter") event.currentTarget.blur();
                          if (event.key === "Escape") setEditing(null);
                        }}
                      />
                    ) : (
                      <span
                        className="task-text"
                        tabIndex={0}
                        title={t("tasks.editHint")}
                        onDoubleClick={() => startEdit(task)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === "F2") {
                            event.preventDefault();
                            startEdit(task);
                          }
                        }}
                      >
                        {task.text}
                      </span>
                    )}
                    {task.done && task.done_auto ? (
                      <span className="task-auto-badge" title={task.done_quote || t("tasks.autoDoneBadge")}>
                        {t("tasks.autoDoneBadge")}
                      </span>
                    ) : null}
                    {!task.done && task.done_suggested ? (
                      <span className="task-auto-badge" title={task.done_quote || t("tasks.suggestedBadge")}>
                        {t("tasks.suggestedBadge")}
                      </span>
                    ) : null}
                    <span className="task-meta">
                      <span className="task-owner-cell">{task.owner ? <span className="task-owner" title={task.owner}>{task.owner}</span> : null}</span>
                      <span className="task-due-cell">
                        {task.due ? (
                          <span className="task-due" title={task.due}>
                            {anchoredDue(task.due, task.session_started_at, lang)}
                          </span>
                        ) : null}
                      </span>
                      <span className="task-origin-cell">
                        {task.origin === "ai" ? (
                          <span className="task-origin" role="img" aria-label={t("tasks.fromNote")} title={t("tasks.fromNote")}>
                            <Icon name="spark" size={12} />
                          </span>
                        ) : null}
                      </span>
                    </span>
                    <button
                      type="button"
                      className="task-remove is-edit"
                      aria-label={t("tasks.edit")}
                      title={t("tasks.edit")}
                      onClick={() => startEdit(task)}
                    >
                      <Icon name="edit" size={14} />
                    </button>
                    <button
                      type="button"
                      className="task-remove"
                      aria-label={t("common.delete")}
                      title={t("common.delete")}
                      onClick={() => void remove(task)}
                    >
                      <Icon name="trash" size={14} />
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

const DUE_WORDS: [number, string[]][] = [
  [2, ["depois de amanhã", "day after tomorrow", "pasado mañana", "après-demain", "dopodomani", "übermorgen", "послезавтра"]],
  [1, ["amanhã", "tomorrow", "mañana", "demain", "domani", "morgen", "завтра"]],
  [0, ["hoje", "today", "hoy", "aujourd'hui", "oggi", "heute", "сегодня"]],
];

/**
 * Prazo relativo ("Amanhã") envelhece: vira "Amanhã · 13/11", contado da data da reunião.
 * Dia da semana ("sexta") conta até a próxima sexta depois da reunião.
 */
export function anchoredDue(due: string, startedAt: string | null, lang: string): string {
  if (!startedAt) return due;
  const base = new Date(startedAt);
  if (Number.isNaN(base.getTime())) return due;
  // "Até amanhã" conta como "amanhã".
  const lower = due
    .trim()
    .toLocaleLowerCase(lang)
    .replace(/^(?:até|by|until|hasta|jusqu'à|entro|bis|до)\s+/, "");
  let offset: number | undefined;
  let word = "";
  for (const [days, words] of DUE_WORDS) {
    const hit = words.find((item) => lower.startsWith(item));
    if (hit) {
      offset = days;
      word = hit;
      break;
    }
  }
  if (offset === undefined) {
    for (let day = 0; day < 7; day += 1) {
      // 2023-01-01 foi domingo: day 0 = domingo, como Date.getDay().
      const name = new Date(2023, 0, 1 + day).toLocaleDateString(lang, { weekday: "long" }).toLocaleLowerCase(lang);
      const short = name.split("-")[0]!;
      if (lower.startsWith(name) || lower.startsWith(short)) {
        offset = (day - base.getDay() + 7) % 7 || 7;
        word = lower.startsWith(name) ? name : short;
        break;
      }
    }
  }
  if (offset === undefined) return due;
  const at = new Date(base.getFullYear(), base.getMonth(), base.getDate() + offset);
  // Forma curta "Amanhã · 13/11": a data nunca some; o texto inteiro fica no title.
  const label = word.charAt(0).toLocaleUpperCase(lang) + word.slice(1);
  return `${label} · ${at.toLocaleDateString(lang, { day: "2-digit", month: "2-digit" })}`;
}

function groupBySession(items: TaskItem[], looseTitle: string, untitled: string): Group[] {
  const groups = new Map<string, Group>();
  for (const item of items) {
    const key = item.session_id ?? "__loose";
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        sessionId: item.session_id,
        title: item.session_id ? item.session_title ?? untitled : looseTitle,
        startedAt: item.session_started_at,
        items: [],
      };
      groups.set(key, group);
    }
    group.items.push(item);
  }
  return [...groups.values()].sort((a, b) => {
    if (!a.sessionId) return -1;
    if (!b.sessionId) return 1;
    return (b.startedAt ?? "").localeCompare(a.startedAt ?? "");
  });
}
