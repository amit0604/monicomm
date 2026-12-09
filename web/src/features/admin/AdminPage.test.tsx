import { fireEvent, render, screen, within } from "@testing-library/react";
import { I18nProvider } from "../../i18n";
import { AdminPage } from "./AdminPage";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const view = {
  provider: "gemini",
  base_url: "http://llm:11434",
  model: "qwen2.5:7b",
  gemini_model: "gemini-2.5-flash",
  key_source: "none",
  saved: false,
  dev: true,
  llm_key_source: "none",
  secret_key: true,
};
const prodView = { ...view, provider: "ollama", dev: false };
let replies: Record<string, () => Response>;
const route = (url: string, method = "GET") =>
  url.endsWith("/test") ? "TEST" : url.endsWith("/models") ? "MODELS" : method;
const fetchMock = vi.fn(async (url: string, init?: RequestInit) =>
  replies[route(url, init?.method)](),
);

beforeEach(() => {
  localStorage.setItem("lang", "en");
  fetchMock.mockClear();
  replies = {
    GET: () => json(view),
    MODELS: () => json({ models: ["llama3:8b", "qwen2.5:7b"], error: null }),
  };
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

function open() {
  render(
    <I18nProvider>
      <AdminPage />
    </I18nProvider>,
  );
}
const typeKey = async () =>
  fireEvent.change(await screen.findByLabelText("API key"), { target: { value: " k-1 " } });
const click = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const sent = () => JSON.parse(String(fetchMock.mock.lastCall?.[1]?.body));
const sentTo = (kind: string) =>
  fetchMock.mock.calls
    .filter(([url, init]) => route(url, init?.method) === kind)
    .map(([, init]) => JSON.parse(String(init?.body)));

describe("AdminPage", () => {
  it("saves the key, hides it, and empties the field", async () => {
    replies.PUT = () => json({ ...view, key_source: "saved", saved: true });
    open();
    await typeKey();
    expect(screen.getByLabelText("API key")).toHaveAttribute("type", "password");
    click("Save");
    expect(await screen.findByText(/Saved\. Chat AI/)).toBeInTheDocument();
    expect(sent().api_key).toBe("k-1");
    expect(screen.getByLabelText("API key")).toHaveValue("");
    expect(screen.getByText("Key saved here")).toBeInTheDocument();
  });

  it.each([
    [{ ok: true, error: null }, /Connected/],
    [{ ok: false, error: "key_rejected" }, /Check the API key/],
  ])("shows the connection test result %j", async (result, text) => {
    replies.TEST = () => json(result);
    open();
    await typeKey();
    click("Test connection");
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("explains a refused address for the local model", async () => {
    replies.PUT = () => json({ detail: "external_url" }, 400);
    open();
    fireEvent.change(await screen.findByLabelText("AI provider"), { target: { value: "ollama" } });
    expect(screen.queryByLabelText("API key")).toBeNull();
    click("Save");
    expect(await screen.findByRole("alert")).toHaveTextContent("closed network");
    expect(sent()).toMatchObject({ provider: "ollama", api_key: null });
  });

  it("deletes the saved settings after confirming", async () => {
    replies.GET = () => json({ ...view, key_source: "saved", saved: true });
    replies.DELETE = () => json(view);
    vi.stubGlobal("confirm", () => true);
    open();
    await screen.findByLabelText("API key");
    click("Delete saved settings");
    expect(await screen.findByText(/Using \.env/)).toBeInTheDocument();
    expect(screen.getByText("No key set")).toBeInTheDocument();
  });

  it("in production: the local model only, chosen from the models on the server", async () => {
    replies.GET = () => json(prodView);
    replies.PUT = () => json({ ...prodView, model: "llama3:8b", saved: true });
    open();
    expect(await screen.findByText(/Chat AI uses it right away/)).toBeInTheDocument();
    const provider = await screen.findByLabelText("AI provider");
    const kinds = within(provider)
      .getAllByRole("option")
      .map((o) => o.getAttribute("value"));
    expect(kinds).toEqual(["ollama", "openai"]); // no cloud model outside dev
    expect(screen.queryByLabelText("API key")).toBeNull();
    expect(
      await screen.findByText("2 models on this server. Choose one or type its name."),
    ).toBeInTheDocument();
    const model = screen.getByLabelText("Model");
    const options = within(document.getElementById("admin-models")!).getAllByRole("option", {
      hidden: true,
    });
    expect(options.map((o) => o.getAttribute("value"))).toEqual(["llama3:8b", "qwen2.5:7b"]);
    expect(model).toHaveAttribute("list", "admin-models");
    fireEvent.change(model, { target: { value: "llama3:8b" } });
    click("Save");
    expect(await screen.findByText(/Saved\. Chat AI/)).toBeInTheDocument();
    expect(sentTo("PUT")[0]).toMatchObject({
      provider: "ollama",
      model: "llama3:8b",
      api_key: null,
    });
  });

  it("in production: an OpenAI-compatible server (vLLM) with its own key", async () => {
    replies.GET = () => json(prodView);
    replies.PUT = () =>
      json({ ...prodView, provider: "openai", llm_key_source: "saved", saved: true });
    open();
    fireEvent.change(await screen.findByLabelText("AI provider"), {
      target: { value: "openai" },
    });
    fireEvent.change(screen.getByLabelText("Server address"), {
      target: { value: "http://vllm:8000/v1" },
    });
    const key = screen.getByLabelText("Server API key (optional)");
    expect(key).toHaveAttribute("type", "password");
    fireEvent.change(key, { target: { value: " v-key " } });
    fireEvent.blur(key);
    // the models are listed from the vLLM server, with the typed key
    expect(sentTo("MODELS").at(-1)).toEqual({
      base_url: "http://vllm:8000/v1",
      provider: "openai",
      llm_key: "v-key",
    });
    click("Save");
    expect(await screen.findByText(/Saved\. Chat AI/)).toBeInTheDocument();
    expect(sentTo("PUT")[0]).toMatchObject({
      provider: "openai",
      base_url: "http://vllm:8000/v1",
      llm_key: "v-key",
      clear_llm_key: false,
      api_key: null,
    });
    expect(key).toHaveValue("");
    expect(screen.getByText(/A key is saved here, encrypted/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Forget the saved key"));
    click("Save");
    expect(await screen.findByText(/Saved\. Chat AI/)).toBeInTheDocument();
    expect(sentTo("PUT")[1]).toMatchObject({ llm_key: null, clear_llm_key: true });
  });

  it("lists the models again for a new server address, and says when it can't", async () => {
    replies.GET = () => json(prodView);
    open();
    await screen.findByText(/2 models on this server/);
    replies.MODELS = () => json({ models: [], error: "unavailable" });
    const url = screen.getByLabelText("Server address");
    fireEvent.change(url, { target: { value: "http://ai.lab.internal:11434" } });
    fireEvent.blur(url);
    expect(
      await screen.findByText("Could not list the models on this server."),
    ).toBeInTheDocument();
    expect(sentTo("MODELS").map((b) => b.base_url)).toEqual([
      "http://llm:11434",
      "http://ai.lab.internal:11434",
    ]);
  });

  it("says when the server has no models yet", async () => {
    replies.GET = () => json(prodView);
    replies.MODELS = () => json({ models: [], error: null });
    open();
    expect(await screen.findByText(/no models yet/)).toBeInTheDocument();
  });

  it("tells a user without access to sign in", async () => {
    replies.GET = () => json({ detail: "login_off" }, 403);
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign in as an admin");
  });
});
