import {
  Bot,
  Cpu,
  Database,
  FileSearch,
  FlaskConical,
  Lock,
  MessageSquarePlus,
  ShieldCheck,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button, EmptyState, StatusPill, Tag } from "../../components/ui";
import { useI18n } from "../../i18n";
import { useSession } from "../auth/session";
import { createBackend, SUGGESTIONS } from "./backend";
import type { ChatBackend } from "./backend";
import { ChatHistory } from "./ChatHistory";
import { Composer } from "./Composer";
import { useChatMemory } from "./memory";
import { MessageList } from "./MessageList";
import { chatId, subjectOf, summarizeCapture, type ChatStart } from "./subject";
import { useChat } from "./useChat";
import "./chat.css";

const LIVE_SUGGESTIONS = [
  "chat.suggest.status",
  "chat.suggest.alerts",
  "chat.suggest.down",
  "chat.suggest.tcp",
] as const;

export function ChatPage({
  backend: injected,
  start,
  onStarted,
}: {
  backend?: ChatBackend;
  /** Opens the chat about this capture or incident. */
  start?: ChatStart | null;
  onStarted?: () => void;
}) {
  const { t } = useI18n();
  const backend = useMemo(() => injected ?? createBackend(t), [injected, t]);
  const chat = useChat(backend);
  // Chat memory needs a signed-in user: with login off there is nobody to remember a chat for.
  const memory = useChatMemory(chat, useSession() !== null, Boolean(start));
  const subject = useMemo(() => subjectOf(memory.currentId), [memory.currentId]);

  // A chat about a capture or incident always uses the real model (createBackend).
  const live = backend.live || subject !== undefined;

  // Questions to ask by themselves, one after the other: those a chat about something starts with.
  const [queue, setQueue] = useState<{ text: string; summary?: boolean }[]>([]);
  const { openAbout } = memory;
  const started = useRef<ChatStart | null>(null);
  useEffect(() => {
    if (!start || started.current === start) return;
    started.current = start;
    onStarted?.();
    void openAbout(chatId(start.subject), start.title).then((exists) => {
      const first =
        start.subject.kind === "pcap"
          ? { text: t("chat.about.summarize"), summary: true }
          : { text: t("chat.about.incident", { id: start.subject.id }) };
      setQueue([...(exists ? [] : [first]), ...(start.question ? [{ text: start.question }] : [])]);
    });
  }, [start, onStarted, openAbout, t]);

  const send = (text: string) => void chat.send(text, { subject });
  useEffect(() => {
    const [next, ...rest] = queue;
    if (!next || !subject || chat.busy) return;
    setQueue(rest);
    const ask = next.summary ? summarizeCapture(subject.id, t) : undefined;
    void chat.send(next.text, { subject, ask });
  }, [queue, chat, subject, t]);
  const stop = () => {
    setQueue([]);
    chat.stop();
  };

  const handlers = useMemo(
    () => ({
      approve: async (id: string) => {
        const device = chat.actions[id]?.device.name ?? "";
        const outcome = await chat.approve(id);
        if (outcome === "applied") toast.success(t("toast.applied", { device }));
        if (outcome === "failed") toast.error(t("action.status.failed"));
      },
      cancel: (id: string) => {
        chat.cancel(id);
        toast(t("toast.cancelled"));
      },
      rollback: async (id: string) => {
        const device = chat.actions[id]?.device.name ?? "";
        await chat.rollback(id);
        toast(t("toast.rolledBack", { device }));
      },
    }),
    [chat, t],
  );

  return (
    <div className="glass chat">
      <header className="chat__header">
        <span className="chat__avatar" aria-hidden="true">
          <Bot size={20} />
        </span>
        <div className="chat__heading">
          <h2>{t("chat.title")}</h2>
          {subject && memory.title ? (
            <p title={memory.title}>
              <FileSearch size={14} aria-hidden="true" />
              <bdi className="chat__about">{t("chat.about", { title: memory.title })}</bdi>
            </p>
          ) : (
            <p>
              <ShieldCheck size={14} aria-hidden="true" />
              {t(live ? "chat.subtitle.live" : "chat.subtitle")}
            </p>
          )}
        </div>
        <ul className="chat__badges" aria-label={t(live ? "chat.status" : "chat.status.prototype")}>
          {!live && (
            <>
              <li>
                <Tag muted>
                  <FlaskConical size={12} aria-hidden="true" />
                  {t("chat.badge.prototype")}
                </Tag>
              </li>
              <li>
                <Tag muted>
                  <Database size={12} aria-hidden="true" />
                  {t("chat.badge.mock")}
                </Tag>
              </li>
              <li>
                <Tag muted>
                  <Cpu size={12} aria-hidden="true" />
                  {t("chat.badge.simulated")}
                </Tag>
              </li>
            </>
          )}
          <li>
            <Tag muted>
              <Lock size={12} aria-hidden="true" />
              {t("chat.badge.readOnly")}
            </Tag>
          </li>
        </ul>
        {memory.enabled && memory.failed && (
          <StatusPill status="warning" label={t("chat.history.notSaved")} />
        )}
        {memory.enabled && <ChatHistory memory={memory} disabled={chat.busy} />}
        <Button variant="ghost" onClick={memory.startNew} disabled={chat.messages.length === 0}>
          <MessageSquarePlus size={16} aria-hidden="true" />
          {t("chat.newChat")}
        </Button>
      </header>

      {chat.messages.length === 0 ? (
        <div className="chat__empty">
          <EmptyState
            icon={<Bot size={28} />}
            title={t("chat.emptyTitle")}
            body={t(live ? "chat.emptyBody.live" : "chat.emptyBody")}
          >
            <ul className="chat__suggestions">
              {(live ? LIVE_SUGGESTIONS.map((key) => t(key)) : SUGGESTIONS).map((s) => (
                <li key={s}>
                  <button type="button" onClick={() => send(s)}>
                    {s}
                  </button>
                </li>
              ))}
            </ul>
          </EmptyState>
        </div>
      ) : (
        <MessageList
          messages={chat.messages}
          actions={chat.actions}
          handlers={handlers}
          live={live}
        />
      )}

      <Composer busy={chat.busy} onSend={send} onStop={stop} />
    </div>
  );
}
