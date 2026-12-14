import cytoscape from "cytoscape";
import type { Core, ElementDefinition } from "cytoscape";
import { useEffect, useRef } from "react";
import type { LinkStatus, MapLink, MapNode } from "./api";
import { deviceIcon } from "./icons";
import { hierarchy, type Point } from "./layout";
import { DEVICE_TONE, LINK_LINE, LINK_TONE, MEDIUM_TOKEN, shortPort } from "./model";

/** Hierarchy: the core on top, devices under it. Mesh: devices pulled together by their links. */
export type Arrangement = "hierarchy" | "mesh";
export type Selection = { kind: "node" | "link"; id: string } | null;

/** Text that rides on a link that isn't up: a symbol and a word, so status never hangs on color. */
const MARKS: Record<LinkStatus, string> = { up: "", degraded: "▲", down: "✕", unknown: "?" };

const token = (el: Element, name: string) => getComputedStyle(el).getPropertyValue(name).trim();

/**
 * A color token in a form Cytoscape can read. Tokens may use modern syntax (rgb(… / 18%)) or
 * point at other tokens; the browser's computed color is always rgb()/rgba() with commas.
 */
function color(el: Element, name: string): { rgb: string; alpha: number } {
  const probe = document.createElement("span");
  probe.style.color = `var(${name})`;
  el.appendChild(probe);
  const computed = getComputedStyle(probe).color;
  probe.remove();
  const [r = 0, g = 0, b = 0, alpha = 1] = (computed.match(/[\d.]+/g) ?? []).map(Number);
  return { rgb: `rgb(${r}, ${g}, ${b})`, alpha };
}

const rgb = (el: Element, name: string) => color(el, name).rgb;

/** A see-through token (dark theme "-soft" colors) laid over the surface, so nodes stay opaque. */
function solid(el: Element, name: string): string {
  const top = color(el, name);
  if (top.alpha >= 1) return top.rgb;
  const [over, under] = [top.rgb, rgb(el, "--surface")].map((c) => c.match(/\d+/g)!.map(Number));
  const mix = (i: number) => Math.round(over[i] * top.alpha + under[i] * (1 - top.alpha));
  return `rgb(${mix(0)}, ${mix(1)}, ${mix(2)})`;
}

function stylesheet(el: Element): Record<string, unknown>[] {
  const mono = token(el, "--font-mono") || "monospace";
  const label = {
    "font-family": mono,
    "font-size": 14,
    color: rgb(el, "--text"),
    "text-background-color": rgb(el, "--surface"),
    "text-background-opacity": 0.85,
    "text-background-padding": 2,
  };
  return [
    {
      selector: "node",
      style: {
        ...label,
        shape: "round-rectangle",
        width: 44,
        height: 44,
        "background-color": "data(fill)",
        "background-image": "data(icon)",
        "background-width": "62%",
        "background-height": "62%",
        "border-color": "data(stroke)",
        "border-width": 2,
        label: "data(label)",
        "text-wrap": "wrap",
        "text-max-width": 130,
        "text-overflow-wrap": "anywhere",
        "text-valign": "bottom",
        "text-margin-y": 6,
      },
    },
    { selector: "node.unknown-type", style: { "border-style": "dashed" } },
    {
      selector: "edge",
      style: {
        ...label,
        "font-size": 9,
        width: 3,
        "curve-style": "bezier", // parallel cables fan out, each its own line
        "control-point-step-size": 48, // far enough apart for each cable's port labels
        "line-color": "data(color)",
        "line-style": "data(line)",
        "source-label": "data(aPort)",
        "target-label": "data(bPort)",
        "source-text-offset": 30,
        "target-text-offset": 30,
        label: "data(mark)",
        color: rgb(el, "--text-muted"),
        "min-zoomed-font-size": 9, // on a zoomed-out map the ports would only be noise
      },
    },
    { selector: ".faded", style: { opacity: 0.15 } },
    { selector: "edge.down", style: { opacity: 0.75 } },
    { selector: "edge.unknown", style: { "line-dash-pattern": [2, 6] } },
    { selector: "edge.not-seen", style: { opacity: 0.45 } }, // remembered, no table reports it now
    {
      selector: ":selected",
      style: {
        "overlay-color": rgb(el, "--primary"),
        "overlay-opacity": 0.18,
        "overlay-padding": 6,
      },
    },
  ];
}

function elements(
  host: Element,
  nodes: MapNode[],
  links: MapLink[],
  text: { device: (n: MapNode) => string; link: (s: LinkStatus) => string },
): ElementDefinition[] {
  const tone = (status: string) => ({
    fill: solid(host, `--${status}-soft`),
    stroke: rgb(host, `--${status}-strong`),
  });
  return [
    ...nodes.map((n) => ({
      group: "nodes" as const,
      classes: n.type === "unknown" ? "unknown-type" : undefined,
      data: {
        id: n.id,
        label: text.device(n),
        ...tone(DEVICE_TONE[n.status]),
        icon: deviceIcon(n.type, tone(DEVICE_TONE[n.status]).stroke),
      },
    })),
    ...links.map((l) => ({
      group: "edges" as const,
      classes: l.seen === false ? `${l.status} not-seen` : l.status,
      data: {
        id: l.id,
        source: l.a.device_id,
        target: l.b.device_id,
        color: rgb(host, MEDIUM_TOKEN[l.medium]),
        line: LINK_LINE[l.status],
        aPort: shortPort(l.a.port),
        bPort: shortPort(l.b.port),
        mark: l.status === "up" ? "" : `${MARKS[l.status]} ${text.link(l.status)}`,
        tone: LINK_TONE[l.status],
      },
    })),
  ];
}

/**
 * The network map (Cytoscape.js, bundled at build time). Devices are nodes; each link is drawn in
 * its medium's color with the port at each end next to its own device.
 */
export function TopologyGraph(props: {
  nodes: MapNode[];
  links: MapLink[];
  /** Every link, also those the filters hide: a filter must not move the devices. */
  allLinks: MapLink[];
  arrangement: Arrangement;
  /** Changes when the user resets the map: lay it out again, forgetting moved devices. */
  resetKey?: number;
  /** Where people moved devices in this arrangement (shared by every user). */
  positions: Map<string, Point>;
  /** A device was dragged to a new spot. Without it (viewers) devices can't be moved. */
  onMove?: (id: string, at: Point) => void;
  selected: Selection;
  onSelect: (selection: Selection) => void;
  theme: string;
  label: string;
  deviceLabel: (n: MapNode) => string;
  linkLabel: (s: LinkStatus) => string;
}) {
  const { nodes, links, allLinks, arrangement, resetKey = 0, selected, onSelect } = props;
  const { positions, onMove } = props;
  const { theme, label, deviceLabel, linkLabel } = props;
  const host = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const drawn = useRef(""); // the devices, links and arrangement the positions are for
  const select = useRef(onSelect);
  const moved = useRef(onMove); // for the drag handler, set once
  const placed = useRef(positions); // for the redraw, which must not run on every move
  useEffect(() => {
    select.current = onSelect;
  }, [onSelect]);
  useEffect(() => {
    moved.current = onMove;
    cy.current?.autoungrabify(!onMove);
  }, [onMove]);

  useEffect(() => {
    const graph = cytoscape({
      container: host.current,
      style: stylesheet(host.current!),
      minZoom: 0.1,
      maxZoom: 2.5,
      wheelSensitivity: 0.3,
      boxSelectionEnabled: false,
    });
    graph.on("tap", "node", (e) => select.current({ kind: "node", id: idOf(e.target) }));
    graph.on("tap", "edge", (e) => select.current({ kind: "link", id: idOf(e.target) }));
    graph.on("tap", (e) => {
      if (e.target === graph) select.current(null);
    });
    // Keep where the user put a device, so the map looks the same next time and for everyone.
    graph.on("dragfree", "node", (e) => {
      const node = e.target as { id(): string; position(): Point };
      moved.current?.(node.id(), { ...node.position() });
    });
    graph.autoungrabify(!moved.current);
    cy.current = graph;
    // The panel changes width with the window and the side nav, so keep the whole map in view.
    const resize = new ResizeObserver(() => {
      graph.resize();
      graph.fit(undefined, 24);
    });
    resize.observe(host.current!);
    return () => {
      resize.disconnect();
      graph.destroy();
      cy.current = null;
    };
  }, []);

  // Redraw on new data, a filter change or a theme change (colors are read from the tokens).
  // One frame later: the shell sets the new theme on <html> after this child's effect runs.
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const graph = cy.current;
      if (!graph || !host.current) return;
      graph.style(stylesheet(host.current));
      const kept = new Map<string, Point>();
      graph.nodes().forEach((n) => kept.set(n.id(), { ...n.position() }));
      graph.elements().remove();
      graph.add(elements(host.current, nodes, allLinks, { device: deviceLabel, link: linkLabel }));
      // New data on the same map keeps the user's zoom, and any device they moved.
      const shape = [arrangement, String(resetKey), ...nodes.map((n) => n.id).sort()];
      shape.push(...allLinks.map((l) => `${l.a.device_id}>${l.b.device_id}`).sort());
      const same = drawn.current === shape.join("\n");
      drawn.current = shape.join("\n");
      const at = same ? kept : hierarchy(nodes, allLinks);
      const positions = (n: { id(): string }) => at.get(n.id()) ?? { x: 0, y: 0 };
      graph.layout({ name: "preset", positions, fit: false }).run();
      if (!same && arrangement === "mesh") mesh(graph);
      if (!same) {
        // Devices the user moved go back where they put them; new devices keep the layout's spot.
        graph.nodes().forEach((n) => {
          const p = placed.current.get(n.id());
          if (p) n.position(p);
        });
      }
      const visible = new Set(links.map((l) => l.id));
      graph
        .edges()
        .filter((e) => !visible.has(e.id()))
        .remove();
      if (!same) graph.fit(undefined, 24);
      highlight(graph, selectedRef.current);
    });
    return () => cancelAnimationFrame(frame);
  }, [nodes, links, allLinks, arrangement, resetKey, theme, deviceLabel, linkLabel]);

  // Someone (here or in another browser) moved devices: put them there, unless one is in a hand.
  useEffect(() => {
    placed.current = positions;
    cy.current?.nodes().forEach((n) => {
      const p = positions.get(n.id());
      const now = n.position();
      if (p && !n.grabbed() && (p.x !== now.x || p.y !== now.y)) n.position(p);
    });
  }, [positions]);

  const selectedRef = useRef(selected);
  useEffect(() => {
    selectedRef.current = selected;
    if (cy.current) highlight(cy.current, selected);
  }, [selected]);

  return <div ref={host} className="mapper__graph" role="img" aria-label={label} />;
}

// Starts from the hierarchy and isn't random, so the same network always looks the same.
const MESH = {
  name: "cose",
  animate: false,
  randomize: false,
  fit: false,
  nodeRepulsion: () => 400_000,
  idealEdgeLength: () => 140,
  nodeOverlap: 20,
  gravity: 0.25,
  numIter: 1500,
};

/** Pulls the linked devices together; those with no links keep their rows, moved below the rest. */
function mesh(graph: Core) {
  const linked = graph.nodes().filter((n) => n.degree() > 0);
  const alone = graph.nodes().filter((n) => n.degree() === 0);
  if (linked.length === 0) return;
  linked.union(linked.connectedEdges()).layout(MESH).run();
  if (alone.length === 0) return;
  const [top, rest] = [linked.boundingBox(), alone.boundingBox()];
  alone.shift({ x: (top.x1 + top.x2 - rest.x1 - rest.x2) / 2, y: top.y2 + 90 - rest.y1 });
}

/** Selects a device or link, and fades everything that isn't next to it (like Catchup's graph). */
function highlight(graph: Core, selected: Selection) {
  const all = graph.elements();
  all.unselect();
  all.removeClass("faded");
  if (!selected) return;
  const one = graph.getElementById(selected.id);
  if (one.length === 0) return;
  one.select();
  all.addClass("faded");
  const near = selected.kind === "node" ? one.closedNeighborhood() : one.connectedNodes();
  near.removeClass("faded");
  one.removeClass("faded");
}

function idOf(target: { id(): string } | Core): string {
  return "id" in target ? target.id() : "";
}
