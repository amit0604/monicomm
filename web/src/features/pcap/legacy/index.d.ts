// Types for the plain-JS Catchup tab (index.js). Remove with legacy/ after the React port.
export interface CatchupTabHandle {
  open(id: string): Promise<void>;
  /** Re-read design tokens after a theme switch. */
  reload(): void;
  destroy(): void;
}

export function mountCatchup(
  root: HTMLElement,
  options: {
    apiBase?: string;
    /** A question about the open capture: the shell asks it in Chat AI. */
    onAsk: (ask: { id: string; filename: string; question: string }) => void;
  },
): CatchupTabHandle;
