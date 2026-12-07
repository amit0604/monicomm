-- Team dashboards (plans/team-dashboards/plan.md, phase 2): saved dashboards and per-user stars.
-- spec holds the layout, panels and queries (JSON, with its own schema_version).

CREATE TABLE dashboard (
    id          uuid PRIMARY KEY,
    title       text NOT NULL,
    description text NOT NULL DEFAULT '',
    owner       text NOT NULL,
    sharing     text NOT NULL DEFAULT 'private' CHECK (sharing IN ('private', 'everyone')),
    spec        jsonb NOT NULL,
    version     integer NOT NULL DEFAULT 1,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    updated_by  text NOT NULL
);
CREATE INDEX dashboard_owner_idx ON dashboard (owner);

CREATE TABLE dashboard_star (
    dashboard_id uuid NOT NULL REFERENCES dashboard (id) ON DELETE CASCADE,
    user_name    text NOT NULL,
    PRIMARY KEY (dashboard_id, user_name)
);
