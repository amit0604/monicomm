// Where each device goes on the map. Pure: no React, no graph engine.
import type { MapLink, MapNode } from "./api";

export interface Point {
  x: number;
  y: number;
}

const CELL_W = 150;
const CELL_H = 120;
const GAP = 90; // between the separate parts of the map
const ASPECT = 2.2; // width over height to aim for, close to the canvas

interface Block {
  w: number;
  h: number;
  at: Map<string, Point>; // device -> its center, from the block's top left corner
}

/** Blocks in rows, left to right and then down, about `aspect` times as wide as high. */
function shelve(blocks: Block[], aspect: number, gap = 0): Block {
  const area = blocks.reduce((sum, b) => sum + (b.w + gap) * (b.h + gap), 0);
  const limit = Math.max(Math.sqrt(area * aspect), ...blocks.map((b) => b.w));
  const rows: Block[][] = [];
  let used = Infinity;
  for (const b of blocks) {
    if (used + b.w > limit) {
      rows.push([]);
      used = 0;
    }
    rows[rows.length - 1].push(b);
    used += b.w + gap;
  }
  const widths = rows.map((row) => row.reduce((sum, b) => sum + b.w, gap * (row.length - 1)));
  const w = Math.max(0, ...widths);
  const at = new Map<string, Point>();
  let y = 0;
  rows.forEach((row, i) => {
    let x = (w - widths[i]) / 2;
    for (const b of row) {
      for (const [id, p] of b.at) at.set(id, { x: x + p.x, y: y + p.y });
      x += b.w + gap;
    }
    y += Math.max(...row.map((b) => b.h)) + gap;
  });
  return { w, h: Math.max(0, y - gap), at };
}

/**
 * A top-down hierarchy: in each connected part of the network the core device is on top, and every
 * device sits under the neighbor it reaches the core through. A device with many neighbors below it
 * gets them in several rows, so a star doesn't become one long line. Devices with no links are in
 * rows of their own at the bottom.
 */
export function hierarchy(nodes: MapNode[], links: MapLink[]): Map<string, Point> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const near = new Map(nodes.map((n) => [n.id, new Set<string>()]));
  for (const l of links) {
    const [a, b] = [l.a.device_id, l.b.device_id];
    if (a === b || !byId.has(a) || !byId.has(b)) continue;
    near.get(a)!.add(b);
    near.get(b)!.add(a);
  }
  const degree = (id: string) => near.get(id)!.size;
  // Devices that connect other devices. A switch full of servers is not the core: count these first.
  const hubs = (id: string) => [...near.get(id)!].filter((n) => degree(n) > 1).length;
  const isRouter = (id: string) => (byId.get(id)!.type === "router" ? 1 : 0);
  const first = (a: string, b: string) =>
    isRouter(b) - isRouter(a) ||
    hubs(b) - hubs(a) ||
    degree(b) - degree(a) ||
    byId.get(a)!.name.localeCompare(byId.get(b)!.name);

  const seen = new Set<string>();
  const parts: Block[] = [];
  const alone: Block[] = [];
  for (const root of nodes.map((n) => n.id).sort(first)) {
    if (seen.has(root)) continue;
    seen.add(root);
    if (degree(root) === 0) {
      alone.push(cell(root));
      continue;
    }
    const children = new Map<string, string[]>();
    const order = [root];
    for (const id of order) {
      const below = [...near.get(id)!].filter((n) => !seen.has(n)).sort(first);
      for (const n of below) seen.add(n);
      children.set(id, below);
      order.push(...below);
    }
    // Deepest first, so a device's children are placed before it is.
    const blocks = new Map<string, Block>();
    for (const id of order.reverse()) {
      const below = children.get(id)!.map((c) => blocks.get(c)!);
      blocks.set(id, under(id, below, id === root ? ASPECT : 1.4));
    }
    parts.push(blocks.get(root)!);
  }
  const linked = parts.length ? [shelve(parts, ASPECT, GAP)] : [];
  const rest = alone.length ? [shelve(alone, linked.length ? 8 : ASPECT)] : [];
  return shelve([...linked, ...rest], 0, GAP).at;
}

function cell(id: string): Block {
  return { w: CELL_W, h: CELL_H, at: new Map([[id, { x: CELL_W / 2, y: CELL_H / 2 }]]) };
}

/** Single devices in rows; every other row is half a step in, so links pass between devices. */
function grid(cells: Block[], aspect: number): Block {
  const cols = Math.ceil(Math.sqrt((cells.length * aspect * CELL_H) / CELL_W));
  const rows = Math.ceil(cells.length / cols);
  const at = new Map<string, Point>();
  cells.forEach((c, i) => {
    const row = Math.floor(i / cols);
    const inset = rows > 1 && row % 2 === 1 ? 1 : 0.5;
    const [id] = c.at.keys();
    at.set(id, { x: ((i % cols) + inset) * CELL_W, y: (row + 0.5) * CELL_H });
  });
  return { w: (cols + (rows > 1 ? 0.5 : 0)) * CELL_W, h: rows * CELL_H, at };
}

/** A device on top, centered over the blocks below it. */
function under(id: string, below: Block[], aspect: number): Block {
  if (below.length === 0) return cell(id);
  // The devices with nothing below them form one grid, beside the branches.
  const ends = below.filter((b) => b.at.size === 1);
  const branches = below.filter((b) => b.at.size > 1);
  const base = shelve(ends.length ? [...branches, grid(ends, aspect)] : branches, aspect);
  const at = new Map([[id, { x: base.w / 2, y: CELL_H / 2 }]]);
  for (const [child, p] of base.at) at.set(child, { x: p.x, y: p.y + CELL_H });
  return { w: base.w, h: base.h + CELL_H, at };
}
