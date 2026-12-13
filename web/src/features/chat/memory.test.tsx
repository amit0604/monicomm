import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../../i18n";
import { SessionContext } from "../auth/session";
import { createMockBackend } from "./backend";
import { ChatPage } from "./ChatPage";
import { titleOf } from "./memory";
import { subjectOf, type ChatStart } from "./subject";
import type { ChatMessage } from "./types";

const URL = "/api/v1/chat/conversations";

const msg = (id: string, role: "user" | "assistant", text: string): ChatMessage => ({
  id,
  role,
  createdAt: Date.parse("2026-12-01T09:00:00Z"),
  parts: [{ type: "text", text }],
});

const SAVED = {
  c1: {
    id: "c1",
    title: "Which switch is host 10.1.4.22 on?",
    updated_at: "2026-12-01T09:00:00Z",
    messages: [
      msg("u1", "user", "Which switch is host 10.1.4.22 on?"),
      msg("a1", "assistant", "It is on access-sw-12, port Gi1/0/14."),
    ],
    actions: {},
  },
  c0: {
    id: "c0",
    title: "Show active alerts",
    updated_at: "2026-11-30T09:00:00Z",
    messages: [msg("u0", "user", "Show active alerts"), msg("a0", "assistant", "Three alerts.")],
    actions: {},
  },
};

const CAP = "0".repeat(31) + "a";

type Saved = (typeof SAVED)["c1"];
let store: Record<string, Saved>;
let failSaves: boolean;
const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
  const json = (body: unknown, status = 200) =>
    new Response(status === 204 ? null : JSON.stringify(body), { status });
  const method = init?.method ?? "GET";
  if (url === URL)
    return json(
      Object.values(store)
        .sort((a, b) => b.updated_at.localeCompare(a.updated_at))
        .map(({ id, title, updated_at }) => ({ id, title, updated_at })),
    );
  if (url === `/api/v1/pcap/captures/${CAP}/summary`)
    return json({ text: "Mostly DNS, two resets.", sources: [7] });
  const id = decodeURIComponent(url.slice(URL.length + 1));
  if (method === "GET") return store[id] ? json(store[id]) : json({ detail: "not_found" }, 404);
  if (method === "DELETE") {
    delete store[id];
    return json(null, 204);
  }
  if (failSaves) return json({ detail: "history_damaged" }, 500);
  const body = JSON.parse(String(init?.body));
  store[id] = { id, updated_at: new Date().toISOString(), ...body };
  return json({ id, title: body.title, updated_at: store[id].updated_at });
});

const saves = () =>
  fetchMock.mock.calls
    .filter(([, init]) => init?.method === "PUT")
    .map(([url, init]) => ({ url, body: JSON.parse(String(init?.body)) }));

function setup({ signedIn = true, start }: { signedIn?: boolean; start?: ChatStart } = {}) {
  const page = (
    <I18nProvider>
      <ChatPage backend={createMockBackend(0)} start={start} />
    </I18nProvider>
  );
  render(
    signedIn ? (
      <SessionContext.Provider
        value={{ user: { name: "dana", role: "viewer" }, signOut: () => {} }}
      >
        {page}
      </SessionContext.Provider>
    ) : (
      page
    ),
  );
  return userEvent.setup();
}

beforeEach(() => {
  localStorage.setItem("lang", "en");
  store = structuredClone(SAVED);
  failSaves = false;
  fetchMock.mockClear();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("Chat memory", () => {
  it("is off without login: no saved chats, nothing sent to the server", async () => {
    const user = setup({ signedIn: false });
    expect(screen.queryByRole("button", { name: "Conversations" })).toBeNull();
    await user.type(screen.getByLabelText("Message ChatIAF"), "Show active alerts{Enter}");
    await waitFor(
      () => {
        expect(document.querySelectorAll(".msg--assistant")).toHaveLength(1);
        expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    await new Promise((r) => setTimeout(r, 600)); // longer than the save delay
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("reopens the user's latest conversation", async () => {
    setup();
    expect(await screen.findByText("It is on access-sw-12, port Gi1/0/14.")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(`${URL}/c1`, expect.anything());
    // Opening a chat doesn't save it straight back.
    await new Promise((r) => setTimeout(r, 600));
    expect(saves()).toEqual([]);
  });

  it("saves the conversation after each reply, under the first question", async () => {
    store = {};
    const user = setup();
    await user.type(screen.getByLabelText("Message ChatIAF"), "Show active alerts{Enter}");
    await waitFor(() => expect(saves().length).toBeGreaterThan(0), { timeout: 4000 });
    const [first] = saves();
    expect(first.body.title).toBe("Show active alerts");
    expect(first.body.messages.map((m: ChatMessage) => m.role)).toEqual(["user", "assistant"]);
    expect(first.body.messages.some((m: ChatMessage) => m.streaming)).toBe(false);
  });

  it("continues an opened conversation in the same saved chat, and New chat starts another", async () => {
    const user = setup();
    await screen.findByText("It is on access-sw-12, port Gi1/0/14.");
    await user.type(screen.getByLabelText("Message ChatIAF"), "Show active alerts{Enter}");
    await waitFor(() => expect(saves().length).toBeGreaterThan(0), { timeout: 4000 });
    expect(saves().at(-1)!.url).toBe(`${URL}/c1`);
    expect(saves().at(-1)!.body.messages).toHaveLength(4);

    await user.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.getByText("Ask ChatIAF about your network")).toBeInTheDocument();
    const before = saves().length;
    await user.type(screen.getByLabelText("Message ChatIAF"), "Show active alerts{Enter}");
    await waitFor(() => expect(saves().length).toBeGreaterThan(before), { timeout: 4000 });
    expect(saves().at(-1)!.url).not.toBe(`${URL}/c1`);
  });

  it("lists the saved chats; opens and deletes one", async () => {
    const user = setup();
    await screen.findByText("It is on access-sw-12, port Gi1/0/14.");
    await user.click(screen.getByRole("button", { name: "Conversations" }));
    const menu = screen.getByRole("region", { name: "Conversations" });
    const items = within(menu).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual([
      expect.stringContaining("Which switch is host 10.1.4.22 on?"),
      expect.stringContaining("Show active alerts"),
    ]);
    expect(within(items[0]).getByRole("button", { current: true })).toBeInTheDocument();

    const [openOlder] = within(items[1]).getAllByRole("button");
    await user.click(openOlder);
    expect(await screen.findByText("Three alerts.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Conversations" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Conversations" }));
    await user.click(screen.getByRole("button", { name: 'Delete "Show active alerts"' }));
    await waitFor(() => expect(store.c0).toBeUndefined());
    // The open chat was deleted, so the page starts a new one.
    expect(screen.getByText("Ask ChatIAF about your network")).toBeInTheDocument();
    expect(within(screen.getByRole("region")).getAllByRole("listitem")).toHaveLength(1);
  });

  it("closes the list with Escape", async () => {
    const user = setup();
    await screen.findByText("It is on access-sw-12, port Gi1/0/14.");
    await user.click(screen.getByRole("button", { name: "Conversations" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("region", { name: "Conversations" })).toBeNull();
  });

  it("says when a chat couldn't be saved", async () => {
    store = {};
    failSaves = true;
    const user = setup();
    await user.type(screen.getByLabelText("Message ChatIAF"), "Show active alerts{Enter}");
    expect(await screen.findByText("Not saved", {}, { timeout: 4000 })).toBeInTheDocument();
  });
});

describe("A chat about a capture", () => {
  const start: ChatStart = {
    subject: { kind: "pcap", id: CAP },
    title: "branch.pcap",
    question: "Show active alerts",
  };

  it("starts with the summary, then the question, saved under the file's name", async () => {
    setup({ start });
    expect(await screen.findByText("Mostly DNS, two resets.")).toBeInTheDocument();
    await waitFor(() => expect(saves().at(-1)?.body.messages).toHaveLength(4), { timeout: 4000 });
    const last = saves().at(-1)!;
    expect(last.url).toBe(`${URL}/pcap-${CAP}`);
    expect(last.body.title).toBe("branch.pcap");
    expect(screen.getByText("About: branch.pcap")).toBeInTheDocument();
    // The latest other chat was not opened over it.
    expect(screen.queryByText("It is on access-sw-12, port Gi1/0/14.")).toBeNull();
  });

  it("goes on in the same chat the next time, without another summary", async () => {
    const id = `pcap-${CAP}`;
    store = { [id]: { ...SAVED.c1, id, title: "branch.pcap" } };
    setup({ start });
    await waitFor(() => expect(saves().at(-1)?.body.messages).toHaveLength(4), { timeout: 4000 });
    expect(saves().at(-1)!.url).toBe(`${URL}/${id}`);
    expect(screen.queryByText("Mostly DNS, two resets.")).toBeNull();
  });

  it("works without login", async () => {
    setup({ signedIn: false, start });
    expect(await screen.findByText("Mostly DNS, two resets.")).toBeInTheDocument();
    await waitFor(() => expect(document.querySelectorAll(".msg--assistant")).toHaveLength(2), {
      timeout: 4000,
    });
  });

  it("is told by the conversation's id", () => {
    expect(subjectOf(`pcap-${CAP}`)).toEqual({ kind: "pcap", id: CAP });
    expect(subjectOf("incident-0123456789ab-x1")).toEqual({
      kind: "incident",
      id: "0123456789ab",
    });
    expect(subjectOf("c-abc")).toBeUndefined();
  });
});

describe("titleOf", () => {
  it("is the first question on one line, at most 120 characters", () => {
    expect(titleOf([msg("u", "user", "  Why is\nGi1/0/5   down? ")])).toBe("Why is Gi1/0/5 down?");
    expect(titleOf([msg("u", "user", "x".repeat(300))])).toHaveLength(120);
    expect(titleOf([])).toBe("Chat");
  });
});
