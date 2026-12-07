import { fireEvent, render, screen } from "@testing-library/react";
import { I18nProvider } from "../../i18n";
import { Teams } from "./Teams";

const json = (body: unknown, status = 200) =>
  new Response(status === 204 ? null : JSON.stringify(body), { status });
const noc = {
  id: "a1",
  name: "NOC",
  description: "",
  members: [
    { kind: "group", value: "noc" },
    { kind: "user", value: "dana" },
  ],
};
const fetchMock = vi.fn();

beforeEach(() => {
  localStorage.setItem("lang", "en");
  fetchMock.mockReset();
  fetchMock.mockResolvedValueOnce(json([noc]));
  vi.stubGlobal("fetch", fetchMock);
  vi.stubGlobal("confirm", () => true);
});
afterEach(() => vi.unstubAllGlobals());

const open = () =>
  render(
    <I18nProvider>
      <Teams />
    </I18nProvider>,
  );
const last = () => fetchMock.mock.lastCall as [string, RequestInit];
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

describe("Teams", () => {
  it("lists teams and adds one from one name per line", async () => {
    open();
    expect(await screen.findByText("NOC")).toBeInTheDocument();
    expect(screen.getByText(/People: 1 · Groups: 1/)).toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(json({ ...noc, id: "b2", name: "Field", members: [] }, 201));
    type(/^Name/, " Field ");
    type(/^People/, "moshe\n\n Moshe \nrina");
    type(/^Groups/, "CN=Field,OU=Groups,DC=corp,DC=example");
    fireEvent.click(screen.getByRole("button", { name: "Add team" }));
    expect(await screen.findByText("Team Field added.")).toBeInTheDocument();
    const [url, init] = last();
    expect(url).toBe("/api/v1/admin/teams");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      name: "Field",
      description: "",
      members: [
        { kind: "user", value: "moshe" },
        { kind: "user", value: "rina" },
        { kind: "group", value: "CN=Field,OU=Groups,DC=corp,DC=example" },
      ],
    });
    expect(screen.getByText("Field")).toBeInTheDocument();
  });

  it("edits, says when a name is taken, and removes", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Edit NOC" }));
    expect(screen.getByLabelText(/^People/)).toHaveValue("dana");
    fetchMock.mockResolvedValueOnce(json({ detail: "name_taken" }, 409));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
    expect(last()[0]).toBe("/api/v1/admin/teams/a1");

    fetchMock.mockResolvedValueOnce(json(null, 204));
    fireEvent.click(screen.getByRole("button", { name: "Remove NOC" }));
    expect(await screen.findByText("No teams yet")).toBeInTheDocument();
    expect(last()[1].method).toBe("DELETE");
  });

  it("says to sign in as an admin without access", async () => {
    fetchMock.mockReset();
    fetchMock.mockResolvedValueOnce(json({ detail: "login_off" }, 403));
    open();
    expect(await screen.findByText("Sign in as an admin to use this page.")).toBeInTheDocument();
  });
});
