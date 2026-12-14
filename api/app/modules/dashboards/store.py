"""Saved dashboards and teams in the database, and who may see or change a dashboard.

Who sees a dashboard: admins, its owner, everyone signed in when it is shared with everyone, and
anyone it is shared with: by user name, by AD / SSO group, or through a team (a named list of
users and groups an admin keeps). Who changes it: admins, and technicians who own it or hold an
edit share. Only the owner and admins change who it is shared with. Viewers never edit, whatever
the share says. With login off everything is open and the owner is "local"
(plans/team-dashboards/plan.md).
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from .models import (
    Dashboard,
    DashboardIn,
    DashboardUpdate,
    Share,
    SharesIn,
    Spec,
    Summary,
    Team,
    TeamIn,
    TeamName,
)

COLUMNS = "id, title, description, owner, sharing, version, updated_at, updated_by"


def group_keys(groups: Iterable[str]) -> frozenset[str]:
    """What a group share can match, lower case: the full name or DN, and its short name (the CN
    of an AD DN, the last part of a Keycloak path "/it/noc"). A share written as a full DN or
    path matches only that exact group."""
    keys: set[str] = set()
    for group in groups:
        full = group.strip().lower()
        if not full:
            continue
        keys.add(full)
        if full.startswith("cn="):
            short = full[3:].split(",", 1)[0]  # an escaped "\," is rare in a group CN
        else:
            short = full.rstrip("/").rsplit("/", 1)[-1]
        if short:
            keys.add(short)
    return frozenset(keys)


@dataclass(frozen=True)
class Actor:
    name: str
    role: str  # admin | technician | viewer
    groups: frozenset[str] = frozenset()  # group_keys of the user's groups
    teams: frozenset[str] = frozenset()  # ids of the teams the user is in (see resolve)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_create(self) -> bool:
        return self.role in ("admin", "technician")


class NotFound(LookupError):
    """No such dashboard, or one this user may not see (the API answers 404 for both)."""


class Forbidden(PermissionError):
    pass


class NameTaken(ValueError):
    pass


class Invalid(ValueError):
    pass


class Conflict(Exception):
    def __init__(self, version: int, updated_by: str):
        super().__init__("changed since it was opened")
        self.version = version
        self.updated_by = updated_by


def norm(value: str) -> str:
    return value.strip().lower()


def resolve(conn, actor: Actor) -> Actor:
    """The actor with the teams they are in (by user name or by one of their groups)."""
    rows = conn.execute(
        "SELECT DISTINCT team_id FROM team_member WHERE (kind = 'user' AND value = %s)"
        " OR (kind = 'group' AND value = ANY(%s))",
        (norm(actor.name), list(actor.groups)),
    ).fetchall()
    return Actor(actor.name, actor.role, actor.groups, frozenset(str(r[0]) for r in rows))


def matches(actor: Actor, kind: str, value: str) -> bool:
    if kind == "user":
        return value == norm(actor.name)
    if kind == "group":
        return value in actor.groups
    return value in actor.teams


# shares: (kind, value, can_edit) rows of one dashboard


def can_view(actor: Actor, owner: str, sharing: str, shares=()) -> bool:
    return (
        actor.is_admin
        or owner == actor.name
        or sharing == "everyone"
        or any(matches(actor, k, v) for k, v, _ in shares)
    )


def can_edit(actor: Actor, owner: str, shares=()) -> bool:
    if actor.is_admin:
        return True
    if not actor.can_create:
        return False
    return owner == actor.name or any(e and matches(actor, k, v) for k, v, e in shares)


def can_share(actor: Actor, owner: str) -> bool:
    return actor.is_admin or (owner == actor.name and actor.can_create)


def _summary(row, actor: Actor, starred: bool, shares, archived: bool = False) -> dict:
    id_, title, description, owner, sharing, version, updated_at, updated_by = row[:8]
    return {
        "id": str(id_),
        "title": title,
        "description": description,
        "owner": owner,
        "sharing": sharing,
        "version": version,
        "updated_at": updated_at,
        "updated_by": updated_by,
        "starred": starred,
        "archived": archived,
        "can_edit": can_edit(actor, owner, shares),
        "can_share": can_share(actor, owner),
        "shared": bool(shares),
    }


def _uuid(value: str, missing: type[Exception] = NotFound) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise missing from None


def _shares(conn, ids: list) -> dict[str, list[tuple[str, str, bool]]]:
    by_id: dict[str, list[tuple[str, str, bool]]] = {}
    if ids:
        for d, kind, value, edit in conn.execute(
            "SELECT dashboard_id, kind, value, can_edit FROM dashboard_share"
            " WHERE dashboard_id = ANY(%s) ORDER BY kind, value",
            (ids,),
        ):
            by_id.setdefault(str(d), []).append((kind, value, edit))
    return by_id


def list_for(conn, actor: Actor) -> list[Summary]:
    actor = resolve(conn, actor)
    rows = conn.execute(
        f"SELECT {COLUMNS}, s.user_name IS NOT NULL, a.user_name IS NOT NULL,"  # noqa: S608
        " d.spec->'grafana'->>'uid'"
        " FROM dashboard d"
        " LEFT JOIN dashboard_star s ON s.dashboard_id = d.id AND s.user_name = %(me)s"
        " LEFT JOIN dashboard_archive a ON a.dashboard_id = d.id AND a.user_name = %(me)s"
        " WHERE %(admin)s OR d.owner = %(me)s OR d.sharing = 'everyone' OR EXISTS ("
        "   SELECT 1 FROM dashboard_share x WHERE x.dashboard_id = d.id AND ("
        "     (x.kind = 'user' AND x.value = %(user)s)"
        "     OR (x.kind = 'group' AND x.value = ANY(%(groups)s))"
        "     OR (x.kind = 'team' AND x.value = ANY(%(teams)s))))"
        " ORDER BY lower(d.title), d.id",
        {
            "me": actor.name,
            "user": norm(actor.name),
            "admin": actor.is_admin,
            "groups": list(actor.groups),
            "teams": list(actor.teams),
        },
    ).fetchall()
    shares = _shares(conn, [r[0] for r in rows])
    return [
        Summary(
            **_summary(r, actor, bool(r[8]), shares.get(str(r[0]), []), bool(r[9])),
            grafana_uid=r[10] or None,
        )
        for r in rows
    ]


def _load(conn, actor: Actor, dashboard_id: str, lock: bool = False):
    """The row and its shares; NotFound unless the actor may see it."""
    row = conn.execute(
        f"SELECT {COLUMNS}, spec FROM dashboard WHERE id = %s"  # noqa: S608
        + (" FOR UPDATE" if lock else ""),
        (_uuid(dashboard_id),),
    ).fetchone()
    if row is None:
        raise NotFound
    shares = _shares(conn, [row[0]]).get(str(row[0]), [])
    if not can_view(actor, row[3], row[4], shares):
        raise NotFound
    return row, shares


def _team_names(conn, ids: list[str]) -> dict[str, str]:
    keys = [uuid.UUID(i) for i in ids if _is_uuid(i)]
    if not keys:
        return {}
    rows = conn.execute("SELECT id, name FROM team WHERE id = ANY(%s)", (keys,)).fetchall()
    return {str(i): n for i, n in rows}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def get(conn, actor: Actor, dashboard_id: str) -> Dashboard:
    actor = resolve(conn, actor)
    row, shares = _load(conn, actor, dashboard_id)
    starred, archived = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM dashboard_star WHERE dashboard_id = %(id)s"
        "   AND user_name = %(me)s),"
        " EXISTS (SELECT 1 FROM dashboard_archive WHERE dashboard_id = %(id)s"
        "   AND user_name = %(me)s)",
        {"id": row[0], "me": actor.name},
    ).fetchone()
    shown: list[Share] = []
    if can_share(actor, row[3]):
        names = _team_names(conn, [v for k, v, _ in shares if k == "team"])
        shown = [
            Share(kind=k, value=v, can_edit=e, label=names.get(v, v) if k == "team" else v)
            for k, v, e in shares
        ]
    spec = Spec.model_validate(row[8])
    return Dashboard(
        **_summary(row, actor, starred, shares, archived),
        spec=spec,
        shares=shown,
        grafana_uid=(spec.grafana.uid or None) if spec.grafana else None,
    )


def create(conn, actor: Actor, body: DashboardIn) -> Dashboard:
    if not actor.can_create:
        raise Forbidden("viewers can't create dashboards")
    new_id = uuid.uuid4()
    with conn.transaction():
        conn.execute(
            "INSERT INTO dashboard (id, title, description, owner, sharing, spec, updated_by)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                new_id,
                body.title,
                body.description,
                actor.name,
                body.sharing,
                Jsonb(body.spec.model_dump(mode="json")),
                actor.name,
            ),
        )
    return get(conn, actor, str(new_id))


def update(conn, actor: Actor, dashboard_id: str, body: DashboardUpdate) -> Dashboard:
    actor = resolve(conn, actor)
    with conn.transaction():
        row, shares = _load(conn, actor, dashboard_id, lock=True)
        if not can_edit(actor, row[3], shares):
            raise Forbidden("you can't change this dashboard")
        sharing = row[4] if body.sharing is None else body.sharing
        if sharing != row[4] and not can_share(actor, row[3]):
            raise Forbidden("only the owner or an admin can change who sees this dashboard")
        if row[5] != body.version:
            raise Conflict(row[5], row[7])
        conn.execute(
            "UPDATE dashboard SET title = %s, description = %s, sharing = %s, spec = %s,"
            " version = version + 1, updated_at = now(), updated_by = %s WHERE id = %s",
            (
                body.title,
                body.description,
                sharing,
                Jsonb(body.spec.model_dump(mode="json")),
                actor.name,
                row[0],
            ),
        )
    return get(conn, actor, dashboard_id)


def set_shares(conn, actor: Actor, dashboard_id: str, body: SharesIn) -> Dashboard:
    """Replace who the dashboard is shared with. Not a content change: the version stays."""
    actor = resolve(conn, actor)
    wanted: dict[tuple[str, str], bool] = {}
    for share in body.shares:
        value = norm(share.value)
        if share.kind == "team":
            value = str(_uuid(value, Invalid))
        key = (share.kind, value)
        wanted[key] = wanted.get(key, False) or share.can_edit
    with conn.transaction():
        row, _ = _load(conn, actor, dashboard_id, lock=True)
        if not can_share(actor, row[3]):
            raise Forbidden("only the owner or an admin can change who sees this dashboard")
        teams = [v for k, v in wanted if k == "team"]
        if len(_team_names(conn, teams)) != len(teams):
            raise Invalid("no such team")
        conn.execute("UPDATE dashboard SET sharing = %s WHERE id = %s", (body.sharing, row[0]))
        conn.execute("DELETE FROM dashboard_share WHERE dashboard_id = %s", (row[0],))
        for (kind, value), edit in wanted.items():
            conn.execute(
                "INSERT INTO dashboard_share (dashboard_id, kind, value, can_edit)"
                " VALUES (%s, %s, %s, %s)",
                (row[0], kind, value, edit),
            )
    return get(conn, actor, dashboard_id)


def delete(conn, actor: Actor, dashboard_id: str) -> None:
    actor = resolve(conn, actor)
    with conn.transaction():
        row, _ = _load(conn, actor, dashboard_id, lock=True)
        if not can_share(actor, row[3]):  # an edit share doesn't let you delete
            raise Forbidden("only the owner or an admin can delete this dashboard")
        conn.execute("DELETE FROM dashboard WHERE id = %s", (row[0],))


def _mark(conn, actor: Actor, dashboard_id: str, table: str, on: bool) -> None:
    """Set or clear a per-user mark (star, archive). Anyone who can see the dashboard may."""
    actor = resolve(conn, actor)
    with conn.transaction():
        row, _ = _load(conn, actor, dashboard_id)
        if on:
            conn.execute(
                f"INSERT INTO {table} (dashboard_id, user_name) VALUES (%s, %s)"  # noqa: S608
                " ON CONFLICT DO NOTHING",
                (row[0], actor.name),
            )
        else:
            conn.execute(
                f"DELETE FROM {table} WHERE dashboard_id = %s AND user_name = %s",  # noqa: S608
                (row[0], actor.name),
            )


def star(conn, actor: Actor, dashboard_id: str, on: bool) -> None:
    _mark(conn, actor, dashboard_id, "dashboard_star", on)


def archive(conn, actor: Actor, dashboard_id: str, on: bool) -> None:
    """Hide the dashboard from this user's list (or bring it back). Others aren't affected."""
    _mark(conn, actor, dashboard_id, "dashboard_archive", on)


# --- Teams (admins keep them; anyone who can create a dashboard sees their names to share) ---


def team_names(conn) -> list[TeamName]:
    rows = conn.execute("SELECT id, name FROM team ORDER BY lower(name), id").fetchall()
    return [TeamName(id=str(i), name=n) for i, n in rows]


def teams(conn) -> list[Team]:
    members: dict[str, list[dict]] = {}
    for team_id, kind, value in conn.execute(
        "SELECT team_id, kind, value FROM team_member ORDER BY kind, value"
    ):
        members.setdefault(str(team_id), []).append({"kind": kind, "value": value})
    rows = conn.execute(
        "SELECT id, name, description FROM team ORDER BY lower(name), id"
    ).fetchall()
    return [
        Team(id=str(i), name=n, description=d, members=members.get(str(i), [])) for i, n, d in rows
    ]


def _write_members(conn, team_id: uuid.UUID, body: TeamIn) -> None:
    conn.execute("DELETE FROM team_member WHERE team_id = %s", (team_id,))
    for kind, value in dict.fromkeys((m.kind, norm(m.value)) for m in body.members):
        conn.execute(
            "INSERT INTO team_member (team_id, kind, value) VALUES (%s, %s, %s)",
            (team_id, kind, value),
        )


def _team(conn, team_id: uuid.UUID) -> Team:
    return next(t for t in teams(conn) if t.id == str(team_id))


def create_team(conn, body: TeamIn) -> Team:
    new_id = uuid.uuid4()
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO team (id, name, description) VALUES (%s, %s, %s)",
                (new_id, body.name.strip(), body.description),
            )
            _write_members(conn, new_id, body)
    except psycopg.errors.UniqueViolation:
        raise NameTaken from None
    return _team(conn, new_id)


def update_team(conn, team_id: str, body: TeamIn) -> Team:
    key = _uuid(team_id)
    try:
        with conn.transaction():
            found = conn.execute(
                "UPDATE team SET name = %s, description = %s, updated_at = now()"
                " WHERE id = %s RETURNING id",
                (body.name.strip(), body.description, key),
            ).fetchone()
            if found is None:
                raise NotFound
            _write_members(conn, key, body)
    except psycopg.errors.UniqueViolation:
        raise NameTaken from None
    return _team(conn, key)


def delete_team(conn, team_id: str) -> None:
    key = _uuid(team_id)
    with conn.transaction():
        if conn.execute("DELETE FROM team WHERE id = %s RETURNING id", (key,)).fetchone() is None:
            raise NotFound
        conn.execute("DELETE FROM dashboard_share WHERE kind = 'team' AND value = %s", (str(key),))
