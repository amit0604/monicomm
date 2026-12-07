"""Saved dashboards in the database, and who may see or change them.

Phase 2 sharing: a dashboard is private (its owner and admins) or shared with everyone signed in
(view only). Technicians and admins create; the owner and admins edit and delete. With login off
everything is open and the owner is "local" (plans/team-dashboards/plan.md).
"""

import uuid
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from .models import Dashboard, DashboardIn, DashboardUpdate, Spec, Summary

COLUMNS = "id, title, description, owner, sharing, version, updated_at, updated_by"


@dataclass(frozen=True)
class Actor:
    name: str
    role: str  # admin | technician | viewer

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


class Conflict(Exception):
    def __init__(self, version: int, updated_by: str):
        super().__init__("changed since it was opened")
        self.version = version
        self.updated_by = updated_by


def can_view(actor: Actor, owner: str, sharing: str) -> bool:
    return actor.is_admin or owner == actor.name or sharing == "everyone"


def can_edit(actor: Actor, owner: str) -> bool:
    return actor.is_admin or (owner == actor.name and actor.can_create)


def _summary(row, actor: Actor, starred: bool) -> dict:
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
        "can_edit": can_edit(actor, owner),
    }


def _uuid(dashboard_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(dashboard_id)
    except ValueError:
        raise NotFound from None


def list_for(conn, actor: Actor) -> list[Summary]:
    rows = conn.execute(
        f"SELECT {COLUMNS}, s.user_name IS NOT NULL FROM dashboard d"  # noqa: S608 (fixed columns)
        " LEFT JOIN dashboard_star s ON s.dashboard_id = d.id AND s.user_name = %(me)s"
        " WHERE %(admin)s OR d.owner = %(me)s OR d.sharing = 'everyone'"
        " ORDER BY lower(d.title), d.id",
        {"me": actor.name, "admin": actor.is_admin},
    ).fetchall()
    return [Summary(**_summary(r, actor, bool(r[8]))) for r in rows]


def _load(conn, actor: Actor, dashboard_id: str, lock: bool = False):
    row = conn.execute(
        f"SELECT {COLUMNS}, spec FROM dashboard WHERE id = %s"  # noqa: S608
        + (" FOR UPDATE" if lock else ""),
        (_uuid(dashboard_id),),
    ).fetchone()
    if row is None or not can_view(actor, row[3], row[4]):
        raise NotFound
    return row


def get(conn, actor: Actor, dashboard_id: str) -> Dashboard:
    row = _load(conn, actor, dashboard_id)
    starred = conn.execute(
        "SELECT 1 FROM dashboard_star WHERE dashboard_id = %s AND user_name = %s",
        (row[0], actor.name),
    ).fetchone()
    return Dashboard(**_summary(row, actor, starred is not None), spec=Spec.model_validate(row[8]))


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
    with conn.transaction():
        row = _load(conn, actor, dashboard_id, lock=True)
        if not can_edit(actor, row[3]):
            raise Forbidden("only the owner or an admin can change this dashboard")
        if row[5] != body.version:
            raise Conflict(row[5], row[7])
        conn.execute(
            "UPDATE dashboard SET title = %s, description = %s, sharing = %s, spec = %s,"
            " version = version + 1, updated_at = now(), updated_by = %s WHERE id = %s",
            (
                body.title,
                body.description,
                body.sharing,
                Jsonb(body.spec.model_dump(mode="json")),
                actor.name,
                row[0],
            ),
        )
    return get(conn, actor, dashboard_id)


def delete(conn, actor: Actor, dashboard_id: str) -> None:
    with conn.transaction():
        row = _load(conn, actor, dashboard_id, lock=True)
        if not can_edit(actor, row[3]):
            raise Forbidden("only the owner or an admin can delete this dashboard")
        conn.execute("DELETE FROM dashboard WHERE id = %s", (row[0],))


def star(conn, actor: Actor, dashboard_id: str, on: bool) -> None:
    with conn.transaction():
        row = _load(conn, actor, dashboard_id)
        if on:
            conn.execute(
                "INSERT INTO dashboard_star (dashboard_id, user_name) VALUES (%s, %s)"
                " ON CONFLICT DO NOTHING",
                (row[0], actor.name),
            )
        else:
            conn.execute(
                "DELETE FROM dashboard_star WHERE dashboard_id = %s AND user_name = %s",
                (row[0], actor.name),
            )
