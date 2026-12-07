import type { Device } from "../api";
import type { Board, BoardInput, Filters, Panel, Spec } from "./api";

// Moving a dashboard between sites on the closed network: a JSON file, exported and imported in the
// browser. Device ids differ between sites, so the file also names each device it refers to, and an
// import finds the same device by IP address, then by name. The server checks the spec on create.
const KIND = "monicomm-dashboard";
const VERSION = 1;
export const MAX_IMPORT_BYTES = 1_000_000;

interface DeviceRef {
  name: string | null;
  ip: string;
}

export interface ExportFile {
  kind: typeof KIND;
  version: typeof VERSION;
  title: string;
  description: string;
  spec: Spec;
  devices: Record<string, DeviceRef>;
}

const allFilters = (spec: Spec): Filters[] =>
  spec.panels.flatMap((p) => [
    ...p.queries.map((q) => q.filters ?? {}),
    ...(p.options.filters ? [p.options.filters] : []),
  ]);

function deviceIds(spec: Spec): Set<string> {
  const ids = new Set<string>();
  for (const f of allFilters(spec))
    f.device_ids?.forEach((id) => !id.startsWith("$") && ids.add(id));
  for (const v of spec.variables ?? []) if (v.name === "device" && v.value) ids.add(v.value);
  return ids;
}

export function toExport(board: Board, devices: Device[]): ExportFile {
  const refs: Record<string, DeviceRef> = {};
  for (const id of deviceIds(board.spec)) {
    const d = devices.find((x) => x.id === id);
    if (d) refs[id] = { name: d.name, ip: d.ip };
  }
  return {
    kind: KIND,
    version: VERSION,
    title: board.title,
    description: board.description,
    spec: board.spec,
    devices: refs,
  };
}

export class ImportError extends Error {}

export interface Imported {
  input: BoardInput;
  missing: string[]; // devices of the file that this site doesn't have (name or IP)
}

const isObject = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

/** Read an exported file. Devices are matched here; everything else is checked by the server. */
export function fromExport(text: string, devices: Device[], missingTag: string): Imported {
  let file: unknown;
  try {
    file = JSON.parse(text);
  } catch {
    throw new ImportError("not_json");
  }
  if (!isObject(file) || file.kind !== KIND) throw new ImportError("not_dashboard");
  if (file.version !== VERSION) throw new ImportError("version");
  if (!isObject(file.spec) || !Array.isArray(file.spec.panels))
    throw new ImportError("not_dashboard");
  const spec = structuredClone(file.spec) as unknown as Spec;
  const refs = isObject(file.devices) ? (file.devices as Record<string, DeviceRef>) : {};

  const missing = new Set<string>();
  const here = new Map<string, string | null>(); // the file's device id → this site's id, or null
  const find = (id: string): string | null => {
    if (here.has(id)) return here.get(id) ?? null;
    const ref = refs[id];
    const match = ref
      ? (devices.find((d) => d.ip === ref.ip) ??
        devices.find((d) => !!ref.name && d.name?.toLowerCase() === ref.name.toLowerCase()))
      : devices.find((d) => d.id === id);
    if (!match) missing.add(ref ? (ref.name ?? ref.ip) : id);
    here.set(id, match?.id ?? null);
    return match?.id ?? null;
  };

  /** False when every device of the list is missing here. The file's ids are then kept: they
   * match nothing on this site, so the panel stays empty instead of widening to every device. */
  const remap = (f: Filters | undefined): boolean => {
    if (!f?.device_ids?.length) return true;
    const mapped = f.device_ids.flatMap((id) => {
      if (id.startsWith("$")) return [id];
      const mine = find(id);
      return mine ? [mine] : [];
    });
    if (!mapped.length) return false;
    f.device_ids = mapped;
    return true;
  };
  spec.panels.forEach((p: Panel) => {
    const kept = [...(p.queries ?? []).map((q) => remap(q.filters)), remap(p.options?.filters)];
    // flag it rather than let it quietly widen to every device
    if (kept.includes(false)) p.title = `${p.title || p.type} (${missingTag})`.slice(0, 120);
  });
  for (const v of spec.variables ?? []) {
    if (v.name === "device" && v.value) v.value = find(v.value) ?? "";
  }

  const title = typeof file.title === "string" && file.title.trim() ? file.title : "Dashboard";
  return {
    input: {
      title: title.slice(0, 120),
      description: typeof file.description === "string" ? file.description.slice(0, 500) : "",
      sharing: "private",
      spec,
    },
    missing: [...missing].sort(),
  };
}
