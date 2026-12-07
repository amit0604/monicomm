-- Team dashboards: each user can archive dashboards they don't need right now. Like a star, it is
-- per user: it hides the dashboard from that user's list only, and one click brings it back.

CREATE TABLE dashboard_archive (
    dashboard_id uuid NOT NULL REFERENCES dashboard (id) ON DELETE CASCADE,
    user_name    text NOT NULL,
    archived_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dashboard_id, user_name)
);
