// One icon per device type, drawn inside the map's nodes. Shapes from Lucide (ISC licence,
// lucide.dev), the same icon set as the rest of the app, inlined: nothing is fetched.
import type { DeviceType } from "./api";

const SHAPES: Record<DeviceType, string> = {
  // router
  router:
    '<rect width="20" height="8" x="2" y="14" rx="2"/><path d="M6.01 18H6"/><path d="M10.01 18H10"/>' +
    '<path d="M15 10v4"/><path d="M17.84 7.17a4 4 0 0 0-5.66 0"/><path d="M20.66 4.34a8 8 0 0 0-11.31 0"/>',
  // network
  switch:
    '<rect x="16" y="16" width="6" height="6" rx="1"/><rect x="2" y="16" width="6" height="6" rx="1"/>' +
    '<rect x="9" y="2" width="6" height="6" rx="1"/><path d="M5 16v-3a1 1 0 0 1 1-1h12a1 1 0 0 1 1 1v3"/>' +
    '<path d="M12 12V8"/>',
  // brick-wall
  firewall:
    '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M12 9v6"/><path d="M16 15v6"/>' +
    '<path d="M16 3v6"/><path d="M3 15h18"/><path d="M3 9h18"/><path d="M8 15v6"/><path d="M8 3v6"/>',
  // server
  server:
    '<rect width="20" height="8" x="2" y="2" rx="2" ry="2"/><rect width="20" height="8" x="2" y="14" rx="2" ry="2"/>' +
    '<line x1="6" x2="6.01" y1="6" y2="6"/><line x1="6" x2="6.01" y1="18" y2="18"/>',
  // monitor
  vm: '<rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/>',
  // wifi
  access_point:
    '<path d="M12 20h.01"/><path d="M2 8.82a15 15 0 0 1 20 0"/><path d="M5 12.859a10 10 0 0 1 14 0"/>' +
    '<path d="M8.5 16.429a5 5 0 0 1 7 0"/>',
  // circle-help
  unknown:
    '<circle cx="12" cy="12" r="10"/><path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>',
};

/** The type's icon as an SVG data URI, stroked in `stroke` (an rgb() color). */
export function deviceIcon(type: DeviceType, stroke: string): string {
  const svg =
    // The xmlns below is the SVG namespace, an identifier: nothing is fetched.
    `<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" ` + // airgap: allow
    `stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">` +
    `${SHAPES[type] ?? SHAPES.unknown}</svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}
