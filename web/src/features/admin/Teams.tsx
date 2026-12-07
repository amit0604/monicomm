import { Pencil, Plus, Save, Trash2, Users } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button, EmptyState, ErrorState, Panel, Skeleton } from "../../components/ui";
import { useI18n } from "../../i18n";
import type { MessageKey } from "../../i18n/en";
import { teamsApi, type Team, type TeamForm, type TeamMember } from "./api";
import { errorKey, NoticeLine, useAction } from "./useAction";
import "./admin.css";

/** One name per line → members of one kind (blank lines and repeats dropped). */
function lines(text: string, kind: TeamMember["kind"]): TeamMember[] {
  const seen = new Set<string>();
  const out: TeamMember[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const value = raw.trim();
    if (value && !seen.has(value.toLowerCase())) {
      seen.add(value.toLowerCase());
      out.push({ kind, value });
    }
  }
  return out;
}

const listOf = (team: Team, kind: TeamMember["kind"]) =>
  team.members
    .filter((m) => m.kind === kind)
    .map((m) => m.value)
    .join("\n");

interface Draft {
  id: string | null; // null = a new team
  name: string;
  description: string;
  users: string;
  groups: string;
}

const EMPTY: Draft = { id: null, name: "", description: "", users: "", groups: "" };

/** Admin > Teams: named lists of people and AD / SSO groups that dashboards are shared with. */
export function Teams() {
  const { t } = useI18n();
  const [list, setList] = useState<Team[] | null>(null);
  const [loadError, setLoadError] = useState<MessageKey | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const { busy, notice, setNotice, run } = useAction<"save" | "remove">();

  const load = useCallback(() => {
    setLoadError(null);
    teamsApi.list().then(setList, (e: unknown) => setLoadError(errorKey(e)));
  }, []);
  useEffect(load, [load]);

  if (loadError)
    return <ErrorState message={t(loadError)} onRetry={load} retryLabel={t("dash.retry")} />;
  if (!list) return <Skeleton />;

  const edit = (team: Team) => {
    setDraft({
      id: team.id,
      name: team.name,
      description: team.description,
      users: listOf(team, "user"),
      groups: listOf(team, "group"),
    });
    setNotice(null);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const form: TeamForm = {
      name: draft.name.trim(),
      description: draft.description.trim(),
      members: [...lines(draft.users, "user"), ...lines(draft.groups, "group")],
    };
    void run("save", async () => {
      const saved = draft.id ? await teamsApi.update(draft.id, form) : await teamsApi.add(form);
      setList((old) =>
        [...(old ?? []).filter((x) => x.id !== saved.id), saved].sort((a, b) =>
          a.name.localeCompare(b.name),
        ),
      );
      setDraft(EMPTY);
      return {
        ok: true,
        key: draft.id ? "teams.saved" : "teams.added",
        vars: { name: saved.name },
      };
    });
  };

  const remove = (team: Team) => {
    if (!window.confirm(t("teams.remove_confirm", { name: team.name }))) return;
    void run("remove", async () => {
      await teamsApi.remove(team.id);
      setList((old) => (old ?? []).filter((x) => x.id !== team.id));
      if (draft.id === team.id) setDraft(EMPTY);
      return { ok: true, key: "teams.removed", vars: { name: team.name } };
    });
  };

  const count = (team: Team, kind: TeamMember["kind"]) =>
    team.members.filter((m) => m.kind === kind).length;

  return (
    <div className="admin">
      <Panel title={t("teams.title")}>
        <div className="admin__form">
          <p className="muted">{t("teams.intro")}</p>
          {list.length === 0 ? (
            <EmptyState
              icon={<Users size={28} />}
              title={t("teams.none")}
              body={t("teams.none_body")}
            />
          ) : (
            <ul className="admin__list" aria-label={t("teams.title")}>
              {list.map((team) => (
                <li key={team.id}>
                  <span>
                    <bdi>{team.name}</bdi>
                    <span className="muted">
                      {" · "}
                      {t("teams.counts", {
                        users: count(team, "user"),
                        groups: count(team, "group"),
                      })}
                    </span>
                  </span>
                  <span className="admin__actions">
                    <Button
                      variant="ghost"
                      iconOnly
                      disabled={busy !== null}
                      aria-label={t("teams.edit", { name: team.name })}
                      title={t("teams.edit", { name: team.name })}
                      onClick={() => edit(team)}
                    >
                      <Pencil size={16} aria-hidden="true" />
                    </Button>
                    <Button
                      variant="ghost"
                      iconOnly
                      disabled={busy !== null}
                      aria-label={t("teams.remove", { name: team.name })}
                      title={t("teams.remove", { name: team.name })}
                      onClick={() => remove(team)}
                    >
                      <Trash2 size={16} aria-hidden="true" />
                    </Button>
                  </span>
                </li>
              ))}
            </ul>
          )}

          <form className="admin__form" onSubmit={submit}>
            <fieldset className="admin__fields" disabled={busy !== null}>
              <legend className="teams__legend">
                {draft.id ? t("teams.edit", { name: draft.name }) : t("teams.new")}
              </legend>
              <label className="field">
                {t("teams.name")}
                <input
                  className="admin__control"
                  required
                  maxLength={80}
                  autoComplete="off"
                  value={draft.name}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                />
              </label>
              <label className="field">
                {t("teams.description")}
                <input
                  className="admin__control"
                  maxLength={500}
                  value={draft.description}
                  onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                />
              </label>
              <label className="field">
                {t("teams.users")}
                <textarea
                  className="admin__control"
                  dir="ltr"
                  rows={4}
                  spellCheck={false}
                  value={draft.users}
                  onChange={(e) => setDraft({ ...draft, users: e.target.value })}
                />
              </label>
              <label className="field">
                {t("teams.groups")}
                <textarea
                  className="admin__control"
                  dir="ltr"
                  rows={4}
                  spellCheck={false}
                  value={draft.groups}
                  onChange={(e) => setDraft({ ...draft, groups: e.target.value })}
                />
                <span className="muted">{t("teams.groups_help")}</span>
              </label>
              <div className="admin__actions">
                <Button variant="primary" type="submit">
                  {draft.id ? (
                    <Save size={16} aria-hidden="true" />
                  ) : (
                    <Plus size={16} aria-hidden="true" />
                  )}
                  {t(draft.id ? "admin.save" : "teams.add")}
                </Button>
                {draft.id && (
                  <Button onClick={() => setDraft(EMPTY)}>{t("admin.users.cancel")}</Button>
                )}
              </div>
            </fieldset>
          </form>
          <NoticeLine notice={notice} />
        </div>
      </Panel>
    </div>
  );
}
