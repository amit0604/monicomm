import { useState } from "react";
import type { FormEvent } from "react";
import { Plus, ShieldCheck, X } from "lucide-react";
import { AiTag, Button, Tag } from "../../components/ui";
import { useI18n } from "../../i18n";
import { ApiError, MAX_CHANGES, parseChange } from "./api";
import type { Change, ChangeKind, Link, Topology } from "./api";

const KINDS: ChangeKind[] = [
  "interface_down",
  "device_down",
  "site_down",
  "link_degraded",
  "link_remove",
  "link_add",
];
const NEEDS_DEVICE: ChangeKind[] = ["interface_down", "device_down", "link_add"];
const NEEDS_LINK: ChangeKind[] = ["link_degraded", "link_remove"];

const end = (e: Link["a"]) => (e.interface ? `${e.device} ${e.interface}` : e.device);
export const linkLabel = (x: Link) => `${end(x.a)} ↔ ${end(x.b)}`;

const status = (e: unknown) => (e instanceof ApiError ? e.status : 0);

/**
 * Plan one change, or several applied together (a maintenance window): build a change, "Add
 * another change" keeps it in the plan, and Simulate runs the plan plus the change being built.
 */
export function ChangeForm({
  topology,
  busy,
  onSimulate,
}: {
  topology: Topology;
  busy: boolean;
  onSimulate: (changes: Change[]) => void;
}) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const [kind, setKind] = useState<ChangeKind>("interface_down");
  const [device, setDevice] = useState("");
  const [iface, setIface] = useState("");
  const [site, setSite] = useState("");
  const [link, setLink] = useState("");
  const [pct, setPct] = useState(50);
  const [peer, setPeer] = useState("");
  const [peerIface, setPeerIface] = useState("");
  const [mbps, setMbps] = useState("");
  const [planned, setPlanned] = useState<Change[]>([]);
  const [parsing, setParsing] = useState(false);
  const [parsed, setParsed] = useState(false);
  const [parseError, setParseError] = useState<string | null>(null);

  const node = topology.nodes.find((n) => n.id === device);
  const peerNode = topology.nodes.find((n) => n.id === peer);
  const sites = [...new Set(topology.nodes.flatMap((n) => (n.site ? [n.site] : [])))].sort();
  const links = new Map(topology.links.map((x) => [x.id, x]));

  // The change being built, with only the fields its kind uses; null while incomplete.
  function current(): Change | null {
    switch (kind) {
      case "interface_down":
        return node && node.interfaces.includes(iface) ? { kind, device, interface: iface } : null;
      case "device_down":
        return node ? { kind, device, interface: null } : null;
      case "site_down":
        return site ? { kind, site } : null;
      case "link_degraded":
        return links.has(link) && pct >= 1 && pct <= 99 ? { kind, link, capacity_pct: pct } : null;
      case "link_remove":
        return links.has(link) ? { kind, link } : null;
      case "link_add": {
        const cap = Number(mbps);
        return node && peerNode && peer !== device && (!mbps || cap >= 1)
          ? {
              kind,
              device,
              interface: iface || null,
              peer,
              peer_interface: peerIface || null,
              capacity_mbps: mbps ? cap : null,
            }
          : null;
      }
    }
  }

  function describe(c: Change): string {
    const l = c.link ? links.get(c.link) : undefined;
    return t(`analyzer.desc.${c.kind}`, {
      device: c.device ?? "",
      interface: c.interface ?? "",
      site: c.site ?? "",
      link: l ? linkLabel(l) : (c.link ?? ""),
      pct: c.capacity_pct ?? "",
      peer: c.peer ?? "",
    });
  }

  const now = current();
  const all = now ? [...planned, now] : planned;
  const full = planned.length >= MAX_CHANGES - 1;

  function clearFields() {
    setDevice("");
    setIface("");
    setSite("");
    setLink("");
    setPeer("");
    setPeerIface("");
    setMbps("");
  }

  async function understand() {
    setParsing(true);
    setParseError(null);
    setParsed(false);
    try {
      const { change } = await parseChange(text.trim());
      setKind(change.kind);
      setDevice(change.device ?? "");
      setIface(change.interface ?? "");
      setParsed(true);
    } catch (e) {
      const detail = e instanceof ApiError ? e.detail : undefined;
      setParseError(
        status(e) === 503
          ? t("analyzer.modelDown")
          : detail
            ? t("analyzer.parseFailed", { reason: detail })
            : t("analyzer.parseFailedNoReason"),
      );
    } finally {
      setParsing(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (all.length) onSimulate(all);
  }

  const deviceSelect = (label: string, value: string, set: (v: string) => void) => (
    <label className="field">
      {label}
      <select className="analyzer__select" value={value} onChange={(e) => set(e.target.value)}>
        <option value="">{t("analyzer.choose")}</option>
        {topology.nodes.map((n) => (
          <option key={n.id} value={n.id}>
            {n.id}
          </option>
        ))}
      </select>
    </label>
  );
  const ifaceSelect = (
    label: string,
    on: typeof node,
    value: string,
    set: (v: string) => void,
    empty: string,
  ) => (
    <label className="field">
      {label}
      <select
        className="analyzer__select mono"
        value={value}
        disabled={!on}
        onChange={(e) => set(e.target.value)}
      >
        <option value="">{empty}</option>
        {on?.interfaces.map((i) => (
          <option key={i} value={i}>
            {i}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <form className="analyzer__form" onSubmit={submit}>
      {topology.source === "demo" && (
        <p>
          <Tag>{t("analyzer.demo")}</Tag>
        </p>
      )}
      <label className="field">
        {t("analyzer.describe")}
        <textarea
          rows={3}
          maxLength={500}
          value={text}
          placeholder={t("analyzer.describeHint")}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <div>
        <Button onClick={understand} disabled={parsing || !text.trim()}>
          {parsing ? t("analyzer.understanding") : t("analyzer.understand")}
        </Button>
      </div>
      {parseError && (
        <p className="analyzer__note analyzer__note--error" role="alert">
          {parseError}
        </p>
      )}
      {parsed && (
        <p className="analyzer__note" role="status">
          <AiTag /> {t("analyzer.parsed")}
        </p>
      )}

      {planned.length > 0 && (
        <section className="analyzer__planned" aria-label={t("analyzer.planned")}>
          <h3 className="analyzer__planned-title">{t("analyzer.planned")}</h3>
          <ol>
            {planned.map((c, i) => (
              <li key={i}>
                <span>{describe(c)}</span>
                <Button
                  size="sm"
                  variant="ghost"
                  iconOnly
                  aria-label={t("analyzer.removeChange", { change: describe(c) })}
                  title={t("analyzer.removeChange", { change: describe(c) })}
                  onClick={() => setPlanned(planned.filter((_, j) => j !== i))}
                >
                  <X size={16} aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ol>
        </section>
      )}

      <label className="field">
        {t("analyzer.action")}
        <select
          className="analyzer__select"
          value={kind}
          onChange={(e) => setKind(e.target.value as ChangeKind)}
        >
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(`analyzer.kind.${k}`)}
            </option>
          ))}
        </select>
      </label>
      {NEEDS_DEVICE.includes(kind) &&
        deviceSelect(t("analyzer.device"), device, (v) => {
          setDevice(v);
          setIface("");
        })}
      {kind === "interface_down" &&
        ifaceSelect(t("analyzer.interface"), node, iface, setIface, t("analyzer.choose"))}
      {kind === "site_down" && (
        <label className="field">
          {t("analyzer.site")}
          <select
            className="analyzer__select"
            value={site}
            onChange={(e) => setSite(e.target.value)}
          >
            <option value="">{t("analyzer.choose")}</option>
            {sites.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      )}
      {NEEDS_LINK.includes(kind) && (
        <label className="field">
          {t("analyzer.link")}
          <select
            className="analyzer__select mono"
            value={link}
            onChange={(e) => setLink(e.target.value)}
          >
            <option value="">{t("analyzer.choose")}</option>
            {topology.links.map((x) => (
              <option key={x.id} value={x.id}>
                {`${x.id}: ${linkLabel(x)}`}
              </option>
            ))}
          </select>
        </label>
      )}
      {kind === "link_degraded" && (
        <label className="field">
          {t("analyzer.capacityPct")}
          <input
            className="analyzer__select num"
            type="number"
            min={1}
            max={99}
            value={pct}
            onChange={(e) => setPct(Number(e.target.value))}
          />
        </label>
      )}
      {kind === "link_add" && (
        <>
          {ifaceSelect(
            t("analyzer.interfaceOptional"),
            node,
            iface,
            setIface,
            t("analyzer.anyPort"),
          )}
          {deviceSelect(t("analyzer.peer"), peer, (v) => {
            setPeer(v);
            setPeerIface("");
          })}
          {ifaceSelect(
            t("analyzer.peerInterface"),
            peerNode,
            peerIface,
            setPeerIface,
            t("analyzer.anyPort"),
          )}
          <label className="field">
            {t("analyzer.capacityMbps")}
            <input
              className="analyzer__select num"
              type="number"
              min={1}
              placeholder="10000"
              value={mbps}
              onChange={(e) => setMbps(e.target.value)}
            />
          </label>
          {peer && peer === device && (
            <p className="analyzer__note analyzer__note--error" role="alert">
              {t("analyzer.samePeer")}
            </p>
          )}
        </>
      )}

      <div className="analyzer__buttons">
        <Button
          onClick={() => {
            if (!now) return;
            setPlanned([...planned, now]);
            clearFields();
          }}
          disabled={!now || full}
          title={full ? t("analyzer.maxChanges", { max: MAX_CHANGES }) : undefined}
        >
          <Plus size={16} aria-hidden="true" />
          {t("analyzer.addChange")}
        </Button>
        <Button type="submit" variant="primary" disabled={!all.length || busy}>
          {busy
            ? t("analyzer.simulating")
            : all.length > 1
              ? t("analyzer.simulateN", { count: all.length })
              : t("analyzer.simulate")}
        </Button>
      </div>
      <p className="analyzer__note muted">
        <ShieldCheck size={16} aria-hidden="true" />
        {t("analyzer.safe")}
      </p>
    </form>
  );
}
