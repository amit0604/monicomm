// The one seam between the ChatIAF UI and its backend: the in-browser mock (prototype, with the
// approval flow) or the API (POST /api/v1/chat, answers from current Monicomm data, read-only).
// Pick one at build time with VITE_CHAT_BACKEND=api|mock (default mock).
import type { MessageKey } from "../../i18n/en";
import * as assistant from "./mock/assistant";
import * as configurator from "./mock/configurator";
import type { ConversationContext } from "./mock/intent";
import type { ChatSubject } from "./subject";
import type { ActionResult, AssistantEvent, ProposedAction, Source } from "./types";

export interface HistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface AskContext extends ConversationContext {
  /** The answered questions so far, oldest first (empty after "New chat"). */
  history?: HistoryMessage[];
  /** The capture or incident this chat is about. */
  subject?: ChatSubject;
}

export interface ChatBackend {
  /** Answers come from the real model and Monicomm's data, not from the in-browser prototype. */
  live: boolean;
  /**
   * Streams one assistant reply. Read-only: the reply can propose actions but never apply them.
   * `context` summarizes earlier replies in this chat (empty after "New chat") so follow-ups can refer back.
   */
  ask(question: string, signal: AbortSignal, context?: AskContext): AsyncGenerator<AssistantEvent>;
  /** Called only by the approval UI, after a human approved. */
  applyApproved(
    action: ProposedAction,
    approvalId: string,
    approvers: string[],
  ): Promise<ActionResult>;
  rollback(action: ProposedAction): Promise<string>;
}

export function createMockBackend(pace = 1): ChatBackend {
  return {
    live: false,
    ask: (question, signal, context) =>
      assistant.respond(question, { signal, pace: 18 * pace, context }),
    applyApproved: (action, approvalId, approvers) =>
      configurator.apply({ action, approvalId, approvers }, pace),
    rollback: (action) => configurator.rollback(action, pace),
  };
}

export const SUGGESTIONS = assistant.SUGGESTIONS;

// Mirrors api/app/modules/chat/service.py (ChatReply).
interface Counts {
  devices: number;
  alerts: number;
  events: number;
}
interface ApiReply {
  source: "demo" | "live";
  reply: string;
  model: string;
  context: { collected_at: string; included: Counts; totals: Counts };
  tools?: { server: string; tool: string; ok: boolean }[]; // MCP tools the model called
  subjects?: (ChatSubject & { label: string })[]; // the capture or incidents it was given
}

const API_ERRORS = ["no_data_source", "not_allowed", "llm_unavailable"] as const;
const MAX_HISTORY = 20; // the server keeps no more than this

type Translate = (key: MessageKey) => string;

/** The live backend. It has no tools and no approval flow: Chat AI stays read-only. */
export function createHttpBackend(t: Translate, fetcher: typeof fetch = fetch): ChatBackend {
  const unavailable = () => Promise.reject(new Error("Changes are not available on the live API"));

  return {
    live: true,
    async *ask(question, signal, context) {
      const messages = [
        ...(context?.history ?? []).slice(-MAX_HISTORY),
        { role: "user" as const, content: question },
      ];
      let res: Response;
      let body: Partial<ApiReply> & { detail?: string };
      try {
        res = await fetcher("/api/v1/chat", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ messages, subject: context?.subject }),
          signal,
        });
        body = await res.json();
      } catch (e) {
        if (signal.aborted) throw e;
        yield { type: "text_delta", text: t("chat.error.failed") };
        return;
      }
      if (!res.ok || typeof body.reply !== "string" || !body.context) {
        const code = API_ERRORS.find((c) => c === body.detail) ?? "failed";
        yield { type: "text_delta", text: t(`chat.error.${code}`) };
        return;
      }
      yield {
        type: "meta",
        meta: {
          intent: "NETWORK_INFORMATION",
          concepts: [],
          entries: [],
          confidence: "medium",
          reason: `${body.model} (${body.source})`,
          engine: "model",
        },
      };
      yield { type: "text_delta", text: body.reply };
      const { included, totals, collected_at } = body.context;
      const source = (id: keyof Counts, kind: Source["kind"]): Source => ({
        id,
        kind,
        label: `${included[id]}/${totals[id]} ${id}`,
        detail: collected_at,
        mock: body.source === "demo",
      });
      const sources = [
        ...(body.subjects ?? []).map(
          (s): Source => ({
            id: `${s.kind}-${s.id}`,
            kind: s.kind === "pcap" ? "log" : "alert",
            label: s.label,
            detail: s.kind === "incident" ? s.id : "",
            mock: false,
          }),
        ),
        source("devices", "inventory"),
        source("alerts", "alert"),
        source("events", "log"),
        ...(body.tools ?? []).map(
          (call, i): Source => ({
            id: `tool-${i}`,
            kind: "tool",
            label: `${call.server} · ${call.tool}`,
            detail: call.ok ? "" : t("chat.tool_failed"),
            mock: false,
          }),
        ),
      ];
      yield { type: "sources", sources };
    },
    applyApproved: unavailable,
    rollback: unavailable,
  };
}

export function createBackend(t: Translate): ChatBackend {
  const http = createHttpBackend(t);
  if (import.meta.env.VITE_CHAT_BACKEND === "api") return http;
  const mock = createMockBackend();
  // The prototype's rules know nothing of real captures and incidents: only the API does.
  return {
    ...mock,
    ask: (question, signal, context) =>
      (context?.subject ? http : mock).ask(question, signal, context),
  };
}
