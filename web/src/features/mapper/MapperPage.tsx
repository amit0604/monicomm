import {
  BrickWall,
  CircleHelp,
  FlaskConical,
  Monitor,
  Network,
  RotateCcw,
  Router,
  Server,
  TriangleAlert,
  Wifi,
  X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useCallback, useMemo, useState } from "react";
import type { MessageKey } from "../../i18n/en";
import { Button, ErrorState, Panel, Skeleton, StatusPill, Tag } from "../../components/ui";
import type { DeviceType, LinkStatus, MapLink, MapNode, Medium, Topology, Unlinked } from "./api";
import {
  LINK_STATUSES,
  MEDIUMS,
  acknowledgeLink,
  removeLink,
  unseenTooLong,
  useTopology,
} from "./api";
import {
  DEVICE_TONE,
  LINK_LINE,
  LINK_TONE,
  MEDIUM_TOKEN,
  countBy,
  mapName,
  neighbors,
  parallelLinks,
  shortPort,
  visibleLinks,
} from "./model";
import type { Filters } from "./model";
import { useMapText } from "./text";
import { TopologyGraph, type Arrangement, type Selection } from "./TopologyGraph";
import { useSharedPositions } from "./positions";
import { useSession } from "../auth/session";
import "./mapper.css";

const ARRANGEMENT_KEY = "monicomm.mapper.arrangement";

function savedArrangement(): Arrangement {
  try {
    return localStorage.getItem(ARRANGEMENT_KEY) === "hierarchy" ? "hierarchy" : "mesh";
  } catch {
    return "mesh";
  }
}

/** Mapper: the network as devices (nodes) and links (edges, with the port at each end). */
export function MapperPage({ theme }: { theme: string }) {
  const { t } = useMapText();
  const { data, error, reload } = useTopology();
  if (data)
    return (
      <>
        {error !== null && (
          <p className="mapper__banner" role="status">
            <TriangleAlert size={16} aria-hidden="true" />
            {t("stale")}
          </p>
        )}
        <MapperView topology={data} theme={theme} reload={reload} />
      </>
    );
  if (error !== null)
    return (
      <ErrorState
        message={t(error === 503 ? "no_source" : "failed")}
        onRetry={reload}
        retryLabel={t("retry")}
      />
    );
  return <Skeleton rows={6} label={t("loading")} />;
}

function MapperView(props: { topology: Topology; theme: string; reload: () => void }) {
  const { topology, theme } = props;
  const { t, raw } = useMapText();
  const [filters, setFilters] = useState<Filters>({ mediums: new Set(MEDIUMS), status: "" });
  const [selected, setSelected] = useState<Selection>(null);
  const [arrangement, setArrangement] = useState<Arrangement>(savedArrangement);
  const [resetKey, setResetKey] = useState(0);
  // Login off (dev / demo): everyone edits, as the api allows.
  const role = useSession()?.role;
  const canEdit = role !== "viewer";
  const shared = useSharedPositions(canEdit);
  const { move } = shared;
  const onMove = useCallback(
    (id: string, at: { x: number; y: number }) => move(arrangement, id, at),
    [move, arrangement],
  );
  const arrange = (a: Arrangement) => {
    setArrangement(a);
    try {
      localStorage.setItem(ARRANGEMENT_KEY, a);
    } catch {
      // storage blocked: the choice lasts until the page reloads
    }
  };
  const links = useMemo(() => visibleLinks(topology, filters), [topology, filters]);
  const byId = useMemo(() => new Map(topology.nodes.map((n) => [n.id, n])), [topology]);
  const issues = countBy(topology.links.map((l) => l.status));

  const deviceLabel = useCallback(
    (n: MapNode) => {
      const name = mapName(n.name);
      return n.status === "online" ? name : `${name}\n${raw(`dash.s_${n.status}` as MessageKey)}`;
    },
    [raw],
  );
  const linkLabel = useCallback((s: LinkStatus) => t(`l_${s}`), [t]);

  const toggleMedium = (m: Medium) =>
    setFilters((f) => {
      const mediums = new Set(f.mediums);
      if (mediums.has(m)) mediums.delete(m);
      else mediums.add(m);
      return { ...f, mediums };
    });

  return (
    <div className="mapper">
      <div className="mapper__bar">
        {topology.source === "demo" && (
          <span className="mapper__demo" role="note">
            <FlaskConical size={16} aria-hidden="true" />
            <strong>DEMO</strong>
            {t("demo")}
          </span>
        )}
        <span className="mapper__summary num">
          {t("summary", { devices: topology.nodes.length, links: topology.links.length })}
        </span>
        {(["down", "degraded", "unknown"] as const).map(
          (s) =>
            issues[s] && (
              <StatusPill key={s} status={LINK_TONE[s]} label={`${issues[s]} ${t(`l_${s}`)}`} />
            ),
        )}
      </div>

      {topology.unlinked || topology.unresolved ? (
        <NotConnected topology={topology} onSelect={setSelected} />
      ) : (
        topology.unresolved_links > 0 && (
          <p className="mapper__banner" role="status">
            <TriangleAlert size={16} aria-hidden="true" />
            {t("unresolved", { count: topology.unresolved_links })}
          </p>
        )
      )}

      <div className="mapper__filters">
        <fieldset className="mapper__mediums">
          <legend>{t("medium")}</legend>
          {MEDIUMS.map((m) => (
            <button
              key={m}
              type="button"
              className="mapper__chip"
              aria-pressed={filters.mediums.has(m)}
              onClick={() => toggleMedium(m)}
            >
              <Swatch medium={m} />
              {t(`m_${m}`)}
            </button>
          ))}
        </fieldset>
        <fieldset className="mapper__mediums">
          <legend>{t("arrange")}</legend>
          {(["mesh", "hierarchy"] as const).map((a) => (
            <button
              key={a}
              type="button"
              className="mapper__chip"
              aria-pressed={arrangement === a}
              onClick={() => arrange(a)}
            >
              {t(`a_${a}`)}
            </button>
          ))}
          {canEdit && (
            <button
              type="button"
              className="mapper__chip"
              title={t("resetLayoutHint")}
              onClick={() => {
                shared.reset(arrangement);
                setResetKey((n) => n + 1);
              }}
            >
              <RotateCcw size={16} aria-hidden="true" />
              {t("resetLayout")}
            </button>
          )}
        </fieldset>
        <label className="mapper__select">
          {t("status")}
          <select
            value={filters.status}
            onChange={(e) =>
              setFilters((f) => ({ ...f, status: e.target.value as LinkStatus | "" }))
            }
          >
            <option value="">{t("allStatuses")}</option>
            {LINK_STATUSES.map((s) => (
              <option key={s} value={s}>
                {t(`l_${s}`)}
              </option>
            ))}
          </select>
        </label>
      </div>

      {shared.saveFailed && (
        <p className="mapper__banner" role="status">
          <TriangleAlert size={16} aria-hidden="true" />
          {t("layoutNotSaved")}
        </p>
      )}
      {shared.offline && !shared.saveFailed && (
        <p className="mapper__banner" role="status">
          <TriangleAlert size={16} aria-hidden="true" />
          {t("layoutOffline")}
        </p>
      )}
      <UnseenLinks
        links={unseenTooLong(topology)}
        byId={byId}
        hours={topology.unseen_alert_hours ?? 24}
        onChanged={props.reload}
        onSelect={setSelected}
      />
      <div className="mapper__main">
        <Panel className="mapper__canvas">
          {shared.positions ? (
            <TopologyGraph
              nodes={topology.nodes}
              links={links}
              allLinks={topology.links}
              arrangement={arrangement}
              resetKey={resetKey}
              positions={shared.positions[arrangement]}
              onMove={canEdit ? onMove : undefined}
              selected={selected}
              onSelect={setSelected}
              theme={theme}
              label={t("graph")}
              deviceLabel={deviceLabel}
              linkLabel={linkLabel}
            />
          ) : (
            <Skeleton rows={6} label={t("loading")} />
          )}
          <Legend />
        </Panel>
        <Details
          onChanged={props.reload}
          topology={topology}
          byId={byId}
          selected={selected}
          onSelect={setSelected}
          onClose={() => setSelected(null)}
        />
      </div>

      <Panel title={t("links")} flush>
        {links.length === 0 ? (
          <p className="mapper__empty">{t("noMatch")}</p>
        ) : (
          <LinkTable links={links} byId={byId} selected={selected} onSelect={setSelected} />
        )}
      </Panel>
    </div>
  );
}

function Swatch({ medium }: { medium: Medium }) {
  return (
    <span
      className="mapper__swatch"
      style={{ borderColor: `var(${MEDIUM_TOKEN[medium]})` }}
      aria-hidden="true"
    />
  );
}

/** The same icons as the map's nodes (icons.ts draws them there). */
const TYPE_ICONS: [DeviceType, LucideIcon][] = [
  ["router", Router],
  ["switch", Network],
  ["firewall", BrickWall],
  ["server", Server],
  ["vm", Monitor],
  ["access_point", Wifi],
  ["unknown", CircleHelp],
];

function Legend() {
  const { t, raw } = useMapText();
  return (
    <section className="mapper__legend" aria-label={t("legend")}>
      <ul aria-label={t("deviceTypes")}>
        {TYPE_ICONS.map(([type, Icon]) => (
          <li key={type}>
            <Icon size={16} aria-hidden="true" />
            {raw(`dash.t_${type}`)}
          </li>
        ))}
      </ul>
      <ul>
        {MEDIUMS.map((m) => (
          <li key={m}>
            <Swatch medium={m} />
            {t(`m_${m}`)}
          </li>
        ))}
      </ul>
      <ul aria-label={t("lineStyle")}>
        {LINK_STATUSES.map((s) => (
          <li key={s}>
            <span className={`mapper__line mapper__line--${LINK_LINE[s]}`} aria-hidden="true" />
            <StatusPill status={LINK_TONE[s]} label={t(`l_${s}`)} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function speed(mbps: number | null, t: ReturnType<typeof useMapText>["t"]): string {
  if (mbps === null) return "—";
  return mbps >= 1000 ? t("gbps", { n: mbps / 1000 }) : t("mbps", { n: mbps });
}

function LinkStatusPill({ link }: { link: MapLink }) {
  const { t } = useMapText();
  return <StatusPill status={LINK_TONE[link.status]} label={t(`l_${link.status}`)} />;
}

function End({ node, port }: { node: MapNode | undefined; port: string }) {
  return (
    <span className="mapper__end">
      <span className="mono">{node?.name ?? "?"}</span>
      <span className="mapper__port mono" dir="ltr">
        {shortPort(port)}
      </span>
    </span>
  );
}

function LinkTable(props: {
  links: MapLink[];
  byId: Map<string, MapNode>;
  selected: Selection;
  onSelect: (s: Selection) => void;
}) {
  const { t } = useMapText();
  return (
    <div className="mapper__table-wrap">
      <table className="mapper__table">
        <thead>
          <tr>
            <th scope="col">{t("from")}</th>
            <th scope="col">{t("to")}</th>
            <th scope="col">{t("medium")}</th>
            <th scope="col">{t("speed")}</th>
            <th scope="col">{t("status")}</th>
            <th scope="col">{t("reason")}</th>
          </tr>
        </thead>
        <tbody>
          {props.links.map((l) => {
            const active = props.selected?.kind === "link" && props.selected.id === l.id;
            return (
              <tr key={l.id} aria-selected={active} className={active ? "is-selected" : undefined}>
                <td>
                  <button
                    type="button"
                    className="mapper__row-btn"
                    onClick={() => props.onSelect({ kind: "link", id: l.id })}
                  >
                    <End node={props.byId.get(l.a.device_id)} port={l.a.port} />
                  </button>
                </td>
                <td>
                  <End node={props.byId.get(l.b.device_id)} port={l.b.port} />
                </td>
                <td>
                  <span className="mapper__medium">
                    <Swatch medium={l.medium} />
                    {t(`m_${l.medium}`)}
                  </span>
                </td>
                <td className="num">{speed(l.speed_mbps, t)}</td>
                <td>
                  <LinkStatusPill link={l} />
                </td>
                <td className="mapper__muted">
                  {l.reason ? t(`r_${l.reason}`) : ""}
                  {l.origin && l.origin !== "snmp" && (
                    <>
                      {" "}
                      <Tag muted>{t(`o_${l.origin}`)}</Tag>
                    </>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Details(props: {
  onChanged: () => void;
  topology: Topology;
  byId: Map<string, MapNode>;
  selected: Selection;
  onSelect: (s: Selection) => void;
  onClose: () => void;
}) {
  const { t, raw } = useMapText();
  const { selected, byId } = props;
  const node = selected?.kind === "node" ? byId.get(selected.id) : undefined;
  const link =
    selected?.kind === "link" ? props.topology.links.find((l) => l.id === selected.id) : undefined;
  const close = (
    <Button variant="ghost" size="sm" iconOnly aria-label={t("close")} onClick={props.onClose}>
      <X size={16} aria-hidden="true" />
    </Button>
  );

  if (node) {
    const mine = neighbors(props.topology, node.id);
    return (
      <Panel className="mapper__details" title={node.name} actions={close}>
        <StatusPill
          status={DEVICE_TONE[node.status]}
          label={raw(`dash.s_${node.status}` as MessageKey)}
        />
        <dl className="mapper__facts">
          <dt>{t("type")}</dt>
          <dd>{raw(`dash.t_${node.type}` as MessageKey)}</dd>
          <dt>{t("ip")}</dt>
          <dd className="mono" dir="ltr">
            {node.ip}
          </dd>
          <dt>{t("vendor")}</dt>
          <dd>{[node.vendor, node.model].filter(Boolean).join(" ") || "—"}</dd>
          <dt>{t("site")}</dt>
          <dd>{node.site ?? "—"}</dd>
        </dl>
        <h3 className="mapper__subtitle">{t("deviceLinks")}</h3>
        {mine.length === 0 ? (
          <p className="mapper__muted">{t("noLinks")}</p>
        ) : (
          <ul className="mapper__neighbors">
            {mine.map((n) => (
              <li key={n.link.id} className="mapper__neighbor">
                <button
                  type="button"
                  className="mapper__row-btn"
                  onClick={() => props.onSelect({ kind: "link", id: n.link.id })}
                >
                  <span className="mapper__port mono" dir="ltr">
                    {shortPort(n.port)}
                  </span>
                  <span aria-hidden="true">→</span>
                  <End node={n.other} port={n.otherPort} />
                </button>
                <span className="mapper__medium">
                  <Swatch medium={n.link.medium} />
                  {t(`m_${n.link.medium}`)}
                  <LinkStatusPill link={n.link} />
                </span>
                <Learned link={n.link} />
              </li>
            ))}
          </ul>
        )}
      </Panel>
    );
  }

  if (link) {
    const twins = parallelLinks(props.topology, link);
    const ends = [
      { node: byId.get(link.a.device_id), port: link.a.port },
      { node: byId.get(link.b.device_id), port: link.b.port },
    ];
    return (
      <Panel className="mapper__details" title={t("details")} actions={close}>
        <LinkStatusPill link={link} />
        {link.reason && <p className="mapper__muted">{t(`r_${link.reason}`)}</p>}
        {link.origin && link.origin !== "snmp" && (
          <p className="mapper__muted">{t(`od_${link.origin}`)}</p>
        )}
        <Learned link={link} />
        {link.seen === false && link.key && (
          <LinkActions linkKey={link.key} onChanged={props.onChanged} />
        )}
        <ul className="mapper__ends">
          {ends.map(({ node: n, port }) => (
            <li key={`${n?.id}:${port}`}>
              <button
                type="button"
                className="mapper__row-btn"
                onClick={() => n && props.onSelect({ kind: "node", id: n.id })}
              >
                <End node={n} port={port} />
              </button>
            </li>
          ))}
        </ul>
        <dl className="mapper__facts">
          <dt>{t("medium")}</dt>
          <dd>
            <span className="mapper__medium">
              <Swatch medium={link.medium} />
              {t(`m_${link.medium}`)}
            </span>
          </dd>
          <dt>{t("speed")}</dt>
          <dd className="num">{speed(link.speed_mbps, t)}</dd>
        </dl>
        {twins.length > 1 && (
          <>
            <h3 className="mapper__subtitle">{t("parallel", { n: twins.length })}</h3>
            <ul className="mapper__neighbors">
              {twins.map((p) => (
                <li key={p.link.id} className="mapper__neighbor">
                  <button
                    type="button"
                    className="mapper__row-btn"
                    aria-current={p.link.id === link.id ? "true" : undefined}
                    onClick={() => props.onSelect({ kind: "link", id: p.link.id })}
                  >
                    <span className="mono" dir="ltr">
                      {shortPort(p.port)} ↔ {shortPort(p.otherPort)}
                    </span>
                  </button>
                  <LinkStatusPill link={p.link} />
                </li>
              ))}
            </ul>
          </>
        )}
      </Panel>
    );
  }

  return (
    <Panel className="mapper__details" title={t("details")}>
      <p className="mapper__muted">{t("pick")}</p>
    </Panel>
  );
}

/** How a link was learned, from which device, and when it was last seen if it isn't now. */
function Learned({ link }: { link: MapLink }) {
  const { t, relative, absolute } = useMapText();
  if (!link.protocol) return null;
  return (
    <p className="mapper__learned">
      <span>{t(`p_${link.protocol}`)}</span>
      {link.learned_from && (
        <span>
          {t("learnedFrom")} <bdi className="mono">{link.learned_from}</bdi>
        </span>
      )}
      {link.arp_from && (
        <span>
          {t("arpFrom")} <bdi className="mono">{link.arp_from}</bdi>
        </span>
      )}
      {link.seen === false && link.last_seen_at && (
        <span className="mapper__not-seen" title={absolute(link.last_seen_at)}>
          {t("notSeenSince", { when: relative(link.last_seen_at) })}
        </span>
      )}
    </p>
  );
}

/** Keep (acknowledge) or remove a link no table reports any more. */
function LinkActions({ linkKey, onChanged }: { linkKey: string; onChanged: () => void }) {
  const { t } = useMapText();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const act = async (action: (key: string) => Promise<void>) => {
    setBusy(true);
    setFailed(false);
    try {
      await action(linkKey);
      onChanged();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <span className="mapper__actions">
        <Button size="sm" disabled={busy} onClick={() => void act(acknowledgeLink)}>
          {t("acknowledge")}
        </Button>
        <Button size="sm" variant="danger" disabled={busy} onClick={() => void act(removeLink)}>
          {t("removeLink")}
        </Button>
      </span>
      {failed && (
        <p className="mapper__muted" role="alert">
          {t("actionFailed")}
        </p>
      )}
    </>
  );
}

/** The eye-catcher: links not seen for longer than the alert time, nobody acknowledged yet. */
function UnseenLinks(props: {
  links: MapLink[];
  byId: Map<string, MapNode>;
  hours: number;
  onChanged: () => void;
  onSelect: (s: Selection) => void;
}) {
  const { t, relative, absolute } = useMapText();
  if (props.links.length === 0) return null;
  const title = t("unseenTitle", { n: props.links.length, hours: props.hours });
  return (
    <section className="mapper__unseen" aria-label={title}>
      <h2 className="mapper__unseen-title">
        <TriangleAlert size={16} aria-hidden="true" />
        {title}
      </h2>
      <p className="mapper__muted">{t("unseenText")}</p>
      <ul className="mapper__unseen-list">
        {props.links.map((l) => (
          <li key={l.id}>
            <button
              type="button"
              className="mapper__row-btn"
              onClick={() => props.onSelect({ kind: "link", id: l.id })}
            >
              <End node={props.byId.get(l.a.device_id)} port={l.a.port} />
              <span aria-hidden="true">↔</span>
              <End node={props.byId.get(l.b.device_id)} port={l.b.port} />
            </button>
            {l.last_seen_at && (
              <span className="mapper__muted" title={absolute(l.last_seen_at)}>
                {t("notSeenSince", { when: relative(l.last_seen_at) })}
              </span>
            )}
            {l.key && <LinkActions linkKey={l.key} onChanged={props.onChanged} />}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Why a device has no link, as a sentence with its details filled in. */
function unlinkedWhy(u: Unlinked, t: ReturnType<typeof useMapText>["t"]): string {
  return t(`u_${u.reason}`, {
    names: (u.reason === "many_switches" ? u.switches : u.neighbors)?.join(", ") ?? "",
    switch: u.switch ?? "",
    port: u.port ?? "",
    macs: u.macs ?? "",
  });
}

/** Devices with no link and links left off the map, each with why and what to do (PROJECT.md 2.4). */
function NotConnected(props: { topology: Topology; onSelect: (s: Selection) => void }) {
  const { t } = useMapText();
  const unlinked = props.topology.unlinked ?? [];
  const unresolved = props.topology.unresolved ?? [];
  if (unlinked.length === 0 && props.topology.unresolved_links === 0) return null;
  return (
    <details className="mapper__unlinked glass">
      <summary>
        <TriangleAlert size={16} aria-hidden="true" />
        {t("unlinked_title", {
          devices: unlinked.length,
          links: props.topology.unresolved_links,
        })}
      </summary>
      {unlinked.length > 0 && (
        <div className="mapper__unlinked-part">
          <h3>{t("unlinked_devices")}</h3>
          <table className="table">
            <thead>
              <tr>
                <th scope="col">{t("unlinked_device")}</th>
                <th scope="col">{t("unlinked_why")}</th>
                <th scope="col">{t("unlinked_fix")}</th>
              </tr>
            </thead>
            <tbody>
              {unlinked.map((u) => (
                <tr key={u.device_id}>
                  <td>
                    <button
                      type="button"
                      className="mapper__row-btn"
                      onClick={() => props.onSelect({ kind: "node", id: u.device_id })}
                    >
                      <bdi>{u.name}</bdi>
                    </button>
                    <span className="muted num"> {u.ip}</span>
                  </td>
                  <td>
                    <bdi>{unlinkedWhy(u, t)}</bdi>
                  </td>
                  <td className="muted">{t(`f_${u.reason}`)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {unresolved.length > 0 && (
        <div className="mapper__unlinked-part">
          <h3>{t("unlinked_links")}</h3>
          <p className="muted">{t("unlinked_link_hint")}</p>
          <ul className="mapper__unlinked-links">
            {unresolved.map((l, i) => (
              <li key={i}>
                <bdi>
                  {l.a.device} {l.a.port}
                </bdi>
                {" ↔ "}
                <bdi>
                  {l.b.device} {l.b.port}
                </bdi>{" "}
                <span className="muted">({t(`p_${l.protocol}`)})</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </details>
  );
}
