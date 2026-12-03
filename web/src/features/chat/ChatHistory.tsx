import { History, Trash2 } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { Button } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { ChatMemory } from "./memory";

const when = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

/** The signed-in user's saved chats: open one, or delete it. Esc or a click outside closes the list. */
export function ChatHistory({ memory, disabled }: { memory: ChatMemory; disabled: boolean }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent | KeyboardEvent) => {
      if (
        e instanceof KeyboardEvent ? e.key === "Escape" : !root.current?.contains(e.target as Node)
      )
        setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", close);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", close);
    };
  }, [open]);

  return (
    <div className="chat-history" ref={root}>
      <Button
        variant="ghost"
        aria-expanded={open}
        aria-controls={panelId}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
      >
        <History size={16} aria-hidden="true" />
        {t("chat.history")}
      </Button>
      {open && (
        <div
          id={panelId}
          className="chat-history__panel"
          role="region"
          aria-label={t("chat.history")}
        >
          {memory.list.length === 0 ? (
            <p className="chat-history__empty muted">{t("chat.history.empty")}</p>
          ) : (
            <ul className="chat-history__list">
              {memory.list.map((c) => (
                <li key={c.id} className="chat-history__item">
                  <button
                    type="button"
                    className="chat-history__open"
                    aria-current={c.id === memory.currentId ? "true" : undefined}
                    onClick={() => {
                      setOpen(false);
                      void memory.open(c.id);
                    }}
                  >
                    <span className="chat-history__title">{c.title}</span>
                    <span className="chat-history__when muted">
                      {when.format(new Date(c.updated_at))}
                    </span>
                  </button>
                  <Button
                    variant="ghost"
                    size="sm"
                    iconOnly
                    aria-label={t("chat.history.delete", { title: c.title })}
                    title={t("chat.history.delete", { title: c.title })}
                    onClick={() => void memory.remove(c.id)}
                  >
                    <Trash2 size={14} aria-hidden="true" />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
