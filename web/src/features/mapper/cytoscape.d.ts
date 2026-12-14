// The part of the Cytoscape.js API the Mapper uses. cytoscape ships no types, and adding
// @types/cytoscape would need a new dependency; if one is added later, delete this file.
declare module "cytoscape" {
  export interface ElementDefinition {
    group: "nodes" | "edges";
    data: Record<string, unknown> & { id: string };
    classes?: string;
  }
  export interface Element {
    id(): string;
    degree(): number;
    position(): { x: number; y: number };
    position(to: { x: number; y: number }): Element;
    /** True while the user holds the node (dragging it). */
    grabbed(): boolean;
  }
  export interface Collection {
    length: number;
    remove(): Collection;
    select(): Collection;
    unselect(): Collection;
    addClass(name: string): Collection;
    removeClass(name: string): Collection;
    closedNeighborhood(): Collection;
    connectedNodes(): Collection;
    connectedEdges(): Collection;
    union(other: Collection): Collection;
    filter(keep: (element: Element) => boolean): Collection;
    layout(options: Record<string, unknown>): { run(): void };
    boundingBox(): { x1: number; x2: number; y1: number; y2: number };
    shift(by: { x: number; y: number }): Collection;
    forEach(each: (element: Element) => void): void;
  }
  export interface EventObject {
    target: { id(): string } | Core;
  }
  export interface Core {
    add(elements: ElementDefinition[]): Collection;
    elements(selector?: string): Collection;
    nodes(): Collection;
    edges(): Collection;
    getElementById(id: string): Collection;
    layout(options: Record<string, unknown>): { run(): void };
    style(stylesheet: Record<string, unknown>[]): unknown;
    on(events: string, selector: string, handler: (event: EventObject) => void): Core;
    on(events: string, handler: (event: EventObject) => void): Core;
    fit(elements?: Collection, padding?: number): void;
    resize(): void;
    /** true: nodes can't be grabbed (dragged). */
    autoungrabify(on: boolean): Core;
    destroy(): void;
  }
  export default function cytoscape(options: Record<string, unknown>): Core;
}
