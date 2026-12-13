// Chat memory: the signed-in user's saved conversations (api/app/modules/chat/history.py).
// Only with login on. The server keeps each user's own chats; nobody else can read them.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, request } from "../../lib/api";
import type { ChatMessage, ProposedAction } from "./types";

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
}

export interface SavedConversation extends ConversationSummary {
  messages: ChatMessage[];
  actions: Record<string, ProposedAction>;
}

const URL = "/api/v1/chat/conversations";
export const MAX_TITLE = 120;

export const historyApi = {
  list: () => request<ConversationSummary[]>(URL),
  get: (id: string) => request<SavedConversation>(`${URL}/${encodeURIComponent(id)}`),
  save: (
    id: string,
    body: Omit<SavedConversation, keyof ConversationSummary> & { title: string },
  ) =>
    request<ConversationSummary>(`${URL}/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  remove: (id: string) => request<void>(`${URL}/${encodeURIComponent(id)}`, { method: "DELETE" }),
};

const newId = (): string =>
  globalThis.crypto?.randomUUID?.() ??
  `c-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;

/** The first question, on one line, as the conversation's name in the list. */
export function titleOf(messages: ChatMessage[]): string {
  const first = messages.find((m) => m.role === "user");
  const part = first?.parts.find((p) => p.type === "text");
  const text = (part && "text" in part ? part.text : "").replace(/\s+/g, " ").trim();
  return (text || "Chat").slice(0, MAX_TITLE);
}

/** An action still being applied isn't saved half-way: the save waits until it settles. */
const settled = (actions: Record<string, ProposedAction>) =>
  Object.values(actions).every((a) => a.status !== "applying" && a.status !== "verifying");

const SAVE_DELAY_MS = 400;

interface Chat {
  messages: ChatMessage[];
  actions: Record<string, ProposedAction>;
  busy: boolean;
  restore: (messages: ChatMessage[], actions: Record<string, ProposedAction>) => void;
  reset: () => void;
}

/**
 * Remembers `chat` for the signed-in user: opens their latest conversation, saves after every
 * finished reply, lists, opens and deletes saved ones. `enabled` is false when login is off.
 * `opensAbout`: the page opens on a capture or incident (openAbout), not on the latest chat.
 */
export function useChatMemory(chat: Chat, enabled: boolean, opensAbout = false) {
  const [list, setList] = useState<ConversationSummary[]>([]);
  const [currentId, setCurrentId] = useState<string>(newId);
  const [failed, setFailed] = useState(false);
  const [title, setTitle] = useState<string | null>(null); // null: the first question
  const skipLatest = useRef(opensAbout);
  // What was last saved (or opened), so opening a chat doesn't save it straight back.
  const savedRef = useRef<{ messages: ChatMessage[]; actions: Chat["actions"] } | null>(null);
  const { messages, actions, busy, restore, reset } = chat;

  const open = useCallback(
    async (id: string) => {
      try {
        const saved = await historyApi.get(id);
        savedRef.current = { messages: saved.messages, actions: saved.actions };
        setCurrentId(saved.id);
        setTitle(saved.title);
        restore(saved.messages, saved.actions);
        setFailed(false);
      } catch {
        setFailed(true);
      }
    },
    [restore],
  );

  // First visit: list the user's chats and reopen the latest.
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    historyApi
      .list()
      .then((items) => {
        if (!active) return;
        setList(items);
        if (items[0] && !skipLatest.current) void open(items[0].id);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
    };
  }, [enabled, open]);

  // Save after every finished reply or action change.
  useEffect(() => {
    if (!enabled || busy || messages.length === 0 || !settled(actions)) return;
    const last = savedRef.current;
    if (last?.messages === messages && last.actions === actions) return;
    const id = currentId;
    const timer = setTimeout(() => {
      historyApi
        .save(id, { title: (title ?? titleOf(messages)).slice(0, MAX_TITLE), messages, actions })
        .then((summary) => {
          savedRef.current = { messages, actions };
          setFailed(false);
          setList((items) => [summary, ...items.filter((c) => c.id !== summary.id)]);
        })
        .catch(() => setFailed(true));
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [enabled, busy, messages, actions, currentId, title]);

  const startNew = useCallback(() => {
    savedRef.current = null;
    setCurrentId(newId());
    setTitle(null);
    reset();
  }, [reset]);

  /** Opens the user's chat `id` about a capture or incident. False: it's a new, empty one. */
  const openAbout = useCallback(
    async (id: string, name: string): Promise<boolean> => {
      savedRef.current = null;
      setCurrentId(id);
      setTitle(name);
      reset();
      if (!enabled) return false;
      try {
        const saved = await historyApi.get(id);
        savedRef.current = { messages: saved.messages, actions: saved.actions };
        restore(saved.messages, saved.actions);
        return saved.messages.length > 0;
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 404)) {
          // It may exist but can't be read now: use another id, so it isn't overwritten.
          setCurrentId(`${id}-${Date.now().toString(36)}`);
          setFailed(true);
        }
        return false;
      }
    },
    [enabled, reset, restore],
  );

  const remove = useCallback(
    async (id: string) => {
      try {
        await historyApi.remove(id);
      } catch {
        setFailed(true);
        return;
      }
      setList((items) => items.filter((c) => c.id !== id));
      if (id === currentId) startNew();
    },
    [currentId, startNew],
  );

  return { enabled, list, currentId, title, failed, open, openAbout, remove, startNew };
}

export type ChatMemory = ReturnType<typeof useChatMemory>;
