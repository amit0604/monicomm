import { request } from "../../lib/api";
import { usePolled, type Polled } from "../../lib/usePolled";
import type { DeviceStatus, DeviceType } from "../dashboard/api";

// Mirrors api/app/modules/mapper/models.py. Device status and type are the Dashboard's.
export type { DeviceStatus, DeviceType };
export type Medium = "fiber" | "copper" | "wireless" | "wan";
export type LinkStatus = "up" | "degraded" | "down" | "unknown";
export type LinkReason =
  | "device_offline"
  | "port_down"
  | "not_polled"
  | "high_utilization"
  | "errors"
  | "no_port_data"
  | "reported"
  | "not_seen";
/** How a link was learned: a neighbor protocol, or the MAC address table (with an ARP table). */
export type LinkProtocol =
  | "lldp"
  | "cdp"
  | "mac_table"
  | "checkmk_lldp"
  | "checkmk_cdp"
  | "checkmk_parent";

export const MEDIUMS: Medium[] = ["fiber", "copper", "wireless", "wan"];
export const LINK_STATUSES: LinkStatus[] = ["up", "degraded", "down", "unknown"];

export interface MapNode {
  id: string;
  name: string;
  ip: string;
  type: DeviceType;
  status: DeviceStatus;
  vendor: string | null;
  model: string | null;
  site: string | null;
}
export interface Endpoint {
  device_id: string;
  port: string;
}
export interface MapLink {
  id: string;
  a: Endpoint;
  b: Endpoint;
  medium: Medium;
  speed_mbps: number | null;
  status: LinkStatus;
  reason: LinkReason | null;
  // Who reported it: Monicomm's LLDP poll, or Checkmk (its inventory's LLDP / CDP, or a parent host).
  origin?: LinkOrigin;
  protocol?: LinkProtocol;
  /** The device whose table reported it (for Checkmk, its host). */
  learned_from?: string | null;
  /** mac_table: the device whose ARP table gave the endpoint's MAC. */
  arp_from?: string | null;
  /** Links are remembered: one no table reports now has seen=false and when it was last seen. */
  key?: string;
  seen?: boolean;
  last_seen_at?: string | null;
  acknowledged?: boolean;
}
export type LinkOrigin = "snmp" | "snmp_fdb" | "checkmk_lldp" | "checkmk_cdp" | "checkmk_parent";
/** Why a device has no link (api/app/modules/mapper/models.py UnlinkedReason). */
export type UnlinkedReason =
  | "not_polled"
  | "no_snmp_answer"
  | "no_name"
  | "duplicate_name"
  | "other_end_unknown"
  | "neighbors_unmatched"
  | "no_neighbors"
  | "not_in_arp"
  | "mac_not_learned"
  | "busy_port"
  | "uplink_only"
  | "many_switches"
  | "no_data";

export interface Unlinked {
  device_id: string;
  name: string;
  ip: string;
  reason: UnlinkedReason;
  neighbors?: string[];
  switch?: string | null;
  port?: string | null;
  macs?: number | null;
  switches?: string[];
}

/** A link left off the map: one of its devices isn't in the inventory. */
export interface UnresolvedLink {
  learned_from: string | null;
  a: { device: string; port: string };
  b: { device: string; port: string };
  protocol: LinkProtocol;
}

export interface Topology {
  source: "demo" | "live";
  collected_at: string;
  nodes: MapNode[];
  links: MapLink[];
  unresolved_links: number;
  /** A link unseen this long is flagged for someone to acknowledge or remove. */
  unseen_alert_hours?: number;
  /** Devices with no link, with why; links left off the map. Older servers send neither. */
  unlinked?: Unlinked[];
  unresolved?: UnresolvedLink[];
}

const URL = "/api/v1/mapper/topology";

export type LoadedTopology = Polled<Topology>;

// Anything that isn't a topology (a proxy's error page, an old server) is a failure.
const isTopology = (body: unknown) => {
  const b = body as Partial<Topology> | null;
  return Array.isArray(b?.nodes) && Array.isArray(b?.links);
};

/** Loads the topology, refreshes it every 30 seconds and keeps the last good map if a refresh fails. */
export const useTopology = (): LoadedTopology => usePolled<Topology>(URL, isTopology);

/** Keep a link no table reports now, without being asked again. */
export const acknowledgeLink = (key: string) =>
  request<void>("/api/v1/mapper/links/acknowledge", {
    method: "POST",
    body: JSON.stringify({ key }),
  });

/** Forget a link no table reports now. */
export const removeLink = (key: string) =>
  request<void>("/api/v1/mapper/links/remove", { method: "POST", body: JSON.stringify({ key }) });

/** Links not seen for longer than the alert time, nobody acknowledged yet. */
export function unseenTooLong(topology: Topology, now = Date.now()): MapLink[] {
  const limit = (topology.unseen_alert_hours ?? 24) * 3_600_000;
  return topology.links.filter(
    (l) =>
      l.seen === false &&
      !l.acknowledged &&
      l.last_seen_at != null &&
      now - Date.parse(l.last_seen_at) >= limit,
  );
}
