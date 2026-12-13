// Chats about one thing: a packet capture (Catchup) or an incident (Investigator). The
// conversation's id says which (so each capture or incident has one chat per user, and it stays
// about it when reopened); the API adds that capture's or incident's data to every question.
import type { MessageKey } from "../../i18n/en";
import { ApiError, request } from "../../lib/api";
import type { ChatBackend } from "./backend";

export interface ChatSubject {
  kind: "pcap" | "incident";
  id: string;
}

/** Asks the Chat AI page to open the chat about `subject`, and to ask `question` in it. */
export interface ChatStart {
  subject: ChatSubject;
  title: string;
  question?: string;
}

export const chatId = ({ kind, id }: ChatSubject) => `${kind}-${id}`;

export function subjectOf(conversationId: string): ChatSubject | undefined {
  const pcap = /^pcap-([0-9a-f]{32})(?:-|$)/.exec(conversationId);
  if (pcap) return { kind: "pcap", id: pcap[1] };
  const incident = /^incident-([0-9a-f]{12})(?:-|$)/.exec(conversationId);
  return incident ? { kind: "incident", id: incident[1] } : undefined;
}

/** The first answer in a chat about a capture: the same summary Catchup shows. */
export function summarizeCapture(
  captureId: string,
  t: (key: MessageKey) => string,
): ChatBackend["ask"] {
  return async function* (_question, signal) {
    let summary: { text: string; sources: number[] };
    try {
      summary = await request(`/api/v1/pcap/captures/${captureId}/summary`, {
        method: "POST",
        signal,
      });
    } catch (e) {
      if (signal.aborted) throw e;
      const down = e instanceof ApiError && e.status === 503;
      yield {
        type: "text_delta",
        text: t(down ? "chat.error.llm_unavailable" : "chat.error.failed"),
      };
      return;
    }
    yield {
      type: "meta",
      meta: {
        intent: "NETWORK_INFORMATION",
        concepts: [],
        entries: [],
        confidence: "medium",
        reason: "capture summary",
        engine: "model",
      },
    };
    yield { type: "text_delta", text: summary.text };
    yield {
      type: "sources",
      sources: summary.sources.map((n) => ({
        id: `packet-${n}`,
        kind: "log" as const,
        label: `#${n}`,
        mock: false,
      })),
    };
  };
}
