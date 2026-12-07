import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Plus, Trash2, User, Users, UsersRound } from "lucide-react";
import { ApiError } from "../../../lib/api";
import { Button } from "../../../components/ui";
import { useText } from "../text";
import {
  boardsApi,
  type Board,
  type Share,
  type ShareKind,
  type Sharing,
  type TeamName,
} from "./api";

const KIND_ICON = { user: User, group: Users, team: UsersRound } as const;
const MAX_SHARES = 50;

/** Who sees a dashboard and who may change it. Only its owner and admins open this. */
export function ShareDialog(props: {
  board: Board;
  onSaved: (board: Board) => void;
  onClose: () => void;
}) {
  const { t } = useText();
  const { board } = props;
  const dialog = useRef<HTMLDialogElement>(null);
  const [sharing, setSharing] = useState<Sharing>(board.sharing);
  const [shares, setShares] = useState<Share[]>(board.shares);
  const [teams, setTeams] = useState<TeamName[]>([]);
  const [kind, setKind] = useState<ShareKind>("group");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    dialog.current?.showModal?.();
    boardsApi.teams().then(setTeams, () => setTeams([]));
  }, []);

  const free = teams.filter((x) => !shares.some((s) => s.kind === "team" && s.value === x.id));
  const typed = value.trim();
  const canAdd =
    shares.length < MAX_SHARES &&
    typed !== "" &&
    !shares.some((s) => s.kind === kind && s.value.toLowerCase() === typed.toLowerCase());

  const add = () => {
    if (!canAdd) return;
    const label = kind === "team" ? (teams.find((x) => x.id === typed)?.name ?? typed) : typed;
    setShares([...shares, { kind, value: typed, can_edit: false, label }]);
    setValue("");
  };

  const save = async () => {
    setBusy(true);
    try {
      const saved = await boardsApi.share(
        board.id,
        sharing,
        shares.map(({ kind: k, value: v, can_edit }) => ({ kind: k, value: v, can_edit })),
      );
      toast.success(t("b_share_saved"));
      props.onSaved(saved);
    } catch (err) {
      toast.error(
        err instanceof ApiError && err.status === 422 ? t("b_share_invalid") : t("b_save_failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  const kindLabel = (k: ShareKind) => t(`b_share_kind_${k}`);

  return (
    <dialog
      ref={dialog}
      className="board-share glass"
      aria-labelledby="board-share-title"
      onCancel={(e) => {
        e.preventDefault();
        props.onClose();
      }}
    >
      <form
        className="board-editor__form"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <header className="board-editor__head">
          <h2 id="board-share-title" className="panel__title">
            {t("b_share_title").replace("{title}", board.title)}
          </h2>
        </header>
        <div className="board-editor__scroll">
          <fieldset className="board-share__who">
            <legend>{t("b_share_who")}</legend>
            <label className="board-check">
              <input
                type="radio"
                name="sharing"
                checked={sharing === "private"}
                onChange={() => setSharing("private")}
              />
              {t("b_share_listed")}
            </label>
            <label className="board-check">
              <input
                type="radio"
                name="sharing"
                checked={sharing === "everyone"}
                onChange={() => setSharing("everyone")}
              />
              {t("b_share_everyone")}
            </label>
          </fieldset>

          {shares.length === 0 ? (
            <p className="muted">{t("b_share_none")}</p>
          ) : (
            <ul className="board-share__list" aria-label={t("b_share_list")}>
              {shares.map((s, i) => {
                const Icon = KIND_ICON[s.kind];
                const name = `${kindLabel(s.kind)}: ${s.label}`;
                return (
                  <li key={`${s.kind}:${s.value}`}>
                    <Icon size={16} aria-hidden="true" />
                    <span className="board-share__name">
                      <bdi>{s.label}</bdi>
                      <span className="muted"> · {kindLabel(s.kind)}</span>
                    </span>
                    <select
                      className="dash-field"
                      aria-label={t("b_share_rights").replace("{name}", name)}
                      value={s.can_edit ? "edit" : "view"}
                      onChange={(e) =>
                        setShares(
                          shares.map((x, j) =>
                            j === i ? { ...x, can_edit: e.target.value === "edit" } : x,
                          ),
                        )
                      }
                    >
                      <option value="view">{t("b_share_can_view")}</option>
                      <option value="edit">{t("b_share_can_edit")}</option>
                    </select>
                    <Button
                      variant="ghost"
                      iconOnly
                      aria-label={t("b_share_remove").replace("{name}", name)}
                      title={t("b_share_remove").replace("{name}", name)}
                      onClick={() => setShares(shares.filter((_, j) => j !== i))}
                    >
                      <Trash2 size={16} aria-hidden="true" />
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}

          <div className="board-share__add">
            <label className="field">
              <span>{t("b_share_add_kind")}</span>
              <select
                className="dash-field"
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value as ShareKind);
                  setValue("");
                }}
              >
                <option value="group">{kindLabel("group")}</option>
                <option value="team">{kindLabel("team")}</option>
                <option value="user">{kindLabel("user")}</option>
              </select>
            </label>
            <label className="field board-share__value">
              <span>{t(`b_share_value_${kind}`)}</span>
              {kind === "team" ? (
                <select
                  className="dash-field"
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                >
                  <option value="">
                    {t(
                      free.length
                        ? "b_share_pick_team"
                        : teams.length
                          ? "b_share_all_teams"
                          : "b_share_no_teams",
                    )}
                  </option>
                  {free.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  className="dash-field"
                  dir="ltr"
                  maxLength={300}
                  autoComplete="off"
                  spellCheck={false}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      add();
                    }
                  }}
                />
              )}
            </label>
            <Button onClick={add} disabled={!canAdd}>
              <Plus size={16} aria-hidden="true" />
              {t("b_share_add")}
            </Button>
          </div>
          <p className="muted">{t("b_share_help")}</p>
        </div>
        <footer className="board-editor__foot">
          <Button onClick={props.onClose}>{t("b_cancel")}</Button>
          <Button variant="primary" type="submit" disabled={busy}>
            {t("b_save")}
          </Button>
        </footer>
      </form>
    </dialog>
  );
}
