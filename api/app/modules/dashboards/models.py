"""A saved dashboard: its spec (layout, panels, queries) and the API's request and response shapes.

The spec is checked here on every save, so the browser can only store panels and queries the query
API accepts. `schema_version` lets later releases upgrade old dashboards when panels change.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.history import query as hq

PanelType = Literal[
    "timeseries", "stat", "gauge", "bar", "table", "status", "events", "text", "grafana"
]
QUERY_PANELS: frozenset[str] = frozenset({"timeseries", "stat", "gauge", "bar", "table"})
TimeRange = Literal["15m", "1h", "6h", "24h", "7d", "30d"]
Sharing = Literal["private", "everyone"]
COLUMNS = 12
MAX_PANELS = 40
MAX_PANEL_QUERIES = 5

Title = Annotated[str, Field(min_length=1, max_length=120)]
Short = Annotated[str, Field(max_length=500)]


class GrafanaPanel(BaseModel):
    """A panel shown from the site's Grafana through its panel embed (/d-solo/<uid>/<slug>)."""

    model_config = ConfigDict(extra="forbid")
    uid: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")
    panel_id: int = Field(ge=0, le=1_000_000)
    slug: str = Field(default="", pattern=r"^[A-Za-z0-9_-]{0,120}$")
    org_id: int = Field(default=1, ge=1, le=1_000_000)


class Options(BaseModel):
    """Display options. Each panel type reads the ones that apply to it."""

    model_config = ConfigDict(extra="forbid")
    warn: float | None = None  # threshold: at or above = warning
    crit: float | None = None  # threshold: at or above = critical
    lower_is_worse: bool = False  # thresholds count downwards (e.g. "reachable", "interface up")
    min: float | None = None  # gauge scale
    max: float | None = None
    area: bool = False  # time series: fill under the lines
    stack: bool = False
    text: str = Field(default="", max_length=4000)  # text panel: plain text, never HTML
    limit: int = Field(default=20, ge=1, le=100)  # rows of an event list
    filters: hq.Filters = hq.Filters()  # status grid and event list
    grafana: GrafanaPanel | None = None  # grafana panel: which Grafana panel to embed


class Panel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")
    type: PanelType
    title: str = Field(default="", max_length=120)
    x: int = Field(ge=0, lt=COLUMNS)
    y: int = Field(ge=0, le=1000)
    w: int = Field(ge=1, le=COLUMNS)
    h: int = Field(ge=1, le=40)
    queries: list[hq.Query] = Field(default=[], max_length=MAX_PANEL_QUERIES)
    options: Options = Options()

    @model_validator(mode="after")
    def fits(self) -> "Panel":
        if self.x + self.w > COLUMNS:
            raise ValueError("the panel runs past the 12-column grid")
        if self.type in QUERY_PANELS and not self.queries:
            raise ValueError(f"a {self.type} panel needs a query")
        if self.type not in QUERY_PANELS and self.queries:
            raise ValueError(f"a {self.type} panel takes no query")
        if (self.type == "grafana") != (self.options.grafana is not None):
            raise ValueError("only a grafana panel names a Grafana panel, and it must")
        return self


VarName = Literal["device", "site", "vendor", "type"]
# which filter field each variable fills: a panel filter value "$device" in device_ids
VAR_FIELDS: dict[str, str] = {
    "device": "device_ids",
    "site": "sites",
    "vendor": "vendors",
    "type": "types",
}


class Variable(BaseModel):
    """A drop-down on the dashboard. Panels use it as "$name" in the matching filter; the browser
    puts the chosen value in before querying. An empty value means all."""

    model_config = ConfigDict(extra="forbid")
    name: VarName
    value: str = Field(default="", max_length=200)  # the default choice


def _filters(panel: Panel) -> list[hq.Filters]:
    return [q.filters for q in panel.queries] + [panel.options.filters]


class Skipped(BaseModel):
    """A Grafana panel the import left out, and why (a reason code the browser translates)."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=120)
    type: str = Field(default="", max_length=40)
    reason: str = Field(max_length=40)


class GrafanaSource(BaseModel):
    """Where an imported dashboard came from, so it can be imported again (updated)."""

    model_config = ConfigDict(extra="forbid")
    uid: str = Field(default="", pattern=r"^[A-Za-z0-9_.-]{0,64}$")  # "" = the file had none
    title: str = Field(default="", max_length=200)
    version: int | None = None
    imported_at: datetime
    native: int = Field(default=0, ge=0)  # panels turned into Monicomm panels
    embedded: int = Field(default=0, ge=0)  # panels shown from Grafana
    skipped: list[Skipped] = Field(default=[], max_length=200)


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    grafana: GrafanaSource | None = None  # set when imported from Grafana
    time: TimeRange = "24h"
    refresh_s: Literal[0, 30, 60, 300] = 0
    variables: list[Variable] = Field(default=[], max_length=len(VAR_FIELDS))
    panels: list[Panel] = Field(default=[], max_length=MAX_PANELS)

    @model_validator(mode="after")
    def unique_ids(self) -> "Spec":
        ids = [p.id for p in self.panels]
        if len(ids) != len(set(ids)):
            raise ValueError("panel ids must be unique")
        names = [v.name for v in self.variables]
        if len(names) != len(set(names)):
            raise ValueError("variable names must be unique")
        allowed = {VAR_FIELDS[n]: f"${n}" for n in names}
        for panel in self.panels:
            for filters in _filters(panel):
                for field in ("device_ids", "sites", "vendors", "types", "instances"):
                    for value in getattr(filters, field):
                        if value.startswith("$") and allowed.get(field) != value:
                            raise ValueError(f"{value!r} is not a variable of this dashboard")
        return self


class DashboardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    description: Short = ""
    sharing: Sharing = "private"
    spec: Spec = Spec()


class DashboardUpdate(DashboardIn):
    version: int = Field(ge=1)  # the version this edit started from
    sharing: Sharing | None = None  # None = keep. Changing it needs the right to share.


ShareKind = Literal["user", "group", "team"]
MAX_SHARES = 50
MAX_MEMBERS = 500
Value = Annotated[str, Field(min_length=1, max_length=300)]


class ShareIn(BaseModel):
    """A person (user name), an AD / SSO group (name or full DN) or a team (its id)."""

    model_config = ConfigDict(extra="forbid")
    kind: ShareKind
    value: Value
    can_edit: bool = False


class Share(ShareIn):
    label: str  # what to show: the team's name, else the value


class SharesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sharing: Sharing
    shares: list[ShareIn] = Field(default=[], max_length=MAX_SHARES)


class Member(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["user", "group"]
    value: Value


class TeamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=80)]
    description: Short = ""
    members: list[Member] = Field(default=[], max_length=MAX_MEMBERS)


class Team(TeamIn):
    id: str


class TeamName(BaseModel):
    id: str
    name: str


class Summary(BaseModel):
    id: str
    title: str
    description: str
    owner: str
    sharing: Sharing
    version: int
    updated_at: datetime
    updated_by: str
    starred: bool
    archived: bool = False  # hidden from this user's list (per user, like a star)
    can_edit: bool
    can_share: bool = False  # owner or admin: may change who sees it
    shared: bool = False  # shared with any person, group or team
    grafana_uid: str | None = None  # imported from this Grafana dashboard


class Dashboard(Summary):
    spec: Spec
    shares: list[Share] = []  # only for those who can share


class DashboardList(BaseModel):
    can_create: bool
    items: list[Summary]
