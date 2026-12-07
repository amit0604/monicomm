-- Team dashboards (plans/team-dashboards/plan.md, phase 3): teams, and sharing a dashboard with a
-- person, an AD / SSO group or a team, each with view or edit rights.
-- Values are stored lower case. A team share holds the team id; deleting a team deletes its shares.

CREATE TABLE team (
    id          uuid PRIMARY KEY,
    name        text NOT NULL,
    description text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX team_name_idx ON team (lower(name));

CREATE TABLE team_member (
    team_id uuid NOT NULL REFERENCES team (id) ON DELETE CASCADE,
    kind    text NOT NULL CHECK (kind IN ('user', 'group')),
    value   text NOT NULL,
    PRIMARY KEY (team_id, kind, value)
);
CREATE INDEX team_member_value_idx ON team_member (kind, value);

CREATE TABLE dashboard_share (
    dashboard_id uuid NOT NULL REFERENCES dashboard (id) ON DELETE CASCADE,
    kind         text NOT NULL CHECK (kind IN ('user', 'group', 'team')),
    value        text NOT NULL,
    can_edit     boolean NOT NULL DEFAULT false,
    PRIMARY KEY (dashboard_id, kind, value)
);
CREATE INDEX dashboard_share_value_idx ON dashboard_share (kind, value);
