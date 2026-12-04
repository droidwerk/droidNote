import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";

import { useT } from "../../shared/i18n";
import { Icon } from "../../shared/ui/Icon";
import { foldName, showPersonSearch } from "./personFilter.ts";

export const PERSON_ALL = "all";

export interface PersonEntry {
  id: string;
  /** Texto na lista; a busca procura nele. */
  label: string;
  /** Tarefas abertas da pessoa. */
  count: number;
}

interface PersonFilterProps {
  value: string;
  /** Texto do botão: a escolha atual. */
  label: string;
  /** Pessoas, sem "Todos": o componente põe "Todos" no topo. */
  people: PersonEntry[];
  onChange: (id: string) => void;
}

/** Filtro de pessoa das tarefas: um botão que abre uma lista, com busca quando há muita gente. */
export function PersonFilter({ value, label, people, onChange }: PersonFilterProps) {
  const t = useT();
  const listId = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);

  const withSearch = showPersonSearch(people.length);
  const everyone = [{ id: PERSON_ALL, label: t("tasks.everyone"), count: null as number | null }, ...people];
  const needle = foldName(query);
  // Com texto na busca, "Todos" sai e sobram só as pessoas que casam.
  const options = needle ? people.filter((person) => foldName(person.label).includes(needle)) : everyone;
  const activeId = options[active] ? `${listId}-${active}` : undefined;

  const show = () => {
    setQuery("");
    setActive(Math.max(0, everyone.findIndex((item) => item.id === value)));
    setOpen(true);
  };
  const close = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };
  const choose = (id: string) => {
    onChange(id);
    close();
  };

  // Mesma mecânica do menu "..." das conversas: ancora no botão e não sai da janela.
  useLayoutEffect(() => {
    if (!open) return undefined;
    const place = () => {
      const pop = popRef.current;
      const rect = triggerRef.current?.getBoundingClientRect();
      if (!pop || !rect) return;
      const { width, height } = pop.getBoundingClientRect();
      pop.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))}px`;
      pop.style.top = `${Math.max(8, Math.min(rect.bottom + 4, window.innerHeight - height - 8))}px`;
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, options.length]);

  useEffect(() => {
    if (!open) return undefined;
    (withSearch ? inputRef.current : listRef.current)?.focus();
    // "click", não "pointerdown": o foco já assentou, então dá para devolvê-lo ao botão
    // quando o clique caiu num lugar que não recebe foco.
    const onClick = (event: MouseEvent) => {
      const target = event.target as Node;
      if (popRef.current?.contains(target) || triggerRef.current?.contains(target)) return;
      setOpen(false);
      if (!document.activeElement || document.activeElement === document.body) triggerRef.current?.focus();
    };
    document.addEventListener("click", onClick);
    return () => document.removeEventListener("click", onClick);
  }, [open, withSearch]);

  useEffect(() => {
    if (open && activeId) document.getElementById(activeId)?.scrollIntoView({ block: "nearest" });
  }, [open, activeId]);

  const onKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const last = options.length - 1;
    if (event.key === "ArrowDown") setActive((index) => Math.min(last, index + 1));
    else if (event.key === "ArrowUp") setActive((index) => Math.max(0, index - 1));
    else if (event.key === "Home") setActive(0);
    else if (event.key === "End") setActive(Math.max(0, last));
    else if (event.key === "Enter") {
      const item = options[active];
      if (item) choose(item.id);
    } else if (event.key === "Escape" || event.key === "Tab") close();
    else return;
    event.preventDefault();
    event.stopPropagation();
  };

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="person-filter"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={`${t("tasks.person")}: ${label}`}
        onClick={() => (open ? setOpen(false) : show())}
        onKeyDown={(event) => {
          if (!open && event.key === "ArrowDown") {
            event.preventDefault();
            show();
          }
        }}
      >
        <span>{label}</span>
        <svg viewBox="0 0 12 8" aria-hidden>
          <path d="M1.2 1.4 6 6.2 10.8 1.4" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open
        ? createPortal(
            <div ref={popRef} className="person-filter-pop popover" onKeyDown={onKey}>
              {withSearch ? (
                <label className="search-field">
                  <Icon name="search" size={15} />
                  <input
                    ref={inputRef}
                    role="combobox"
                    aria-expanded="true"
                    aria-controls={listId}
                    aria-activedescendant={activeId}
                    aria-autocomplete="list"
                    aria-label={t("tasks.personSearch")}
                    placeholder={t("tasks.personSearch")}
                    value={query}
                    onChange={(event) => {
                      setQuery(event.target.value);
                      setActive(0);
                    }}
                  />
                </label>
              ) : null}
              <div
                ref={listRef}
                id={listId}
                className="person-filter-list"
                role="listbox"
                aria-label={t("tasks.person")}
                tabIndex={-1}
                aria-activedescendant={withSearch ? undefined : activeId}
              >
                {options.map((item, index) => (
                  <div
                    key={item.id}
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={item.id === value}
                    className={index === active ? "person-filter-option is-active" : "person-filter-option"}
                    onMouseEnter={() => setActive(index)}
                    // Sem isto o clique tira o foco do campo antes de escolher.
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => choose(item.id)}
                  >
                    <span className="person-filter-name">
                      <span>{item.label}</span>
                      {item.id === value ? <Icon name="check" size={12} /> : null}
                    </span>
                    {item.count === null ? null : (
                      <span className="tab-count is-neutral" aria-label={`${t("tasks.filter_open")}: ${item.count}`}>
                        {item.count}
                      </span>
                    )}
                  </div>
                ))}
              </div>
              {options.length === 0 ? (
                <p className="person-filter-none" role="status">
                  {t("tasks.personNone")}
                </p>
              ) : null}
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
