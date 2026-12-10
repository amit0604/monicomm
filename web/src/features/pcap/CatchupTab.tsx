import { useEffect, useRef } from "react";
import { mountCatchup, type CatchupTabHandle } from "./legacy/index.js";
import type { ChatStart } from "../chat/subject";
import "./legacy/catchup.css";

// Catchup (PCAP investigation) tab. Hosts the temporary plain-JS UI in legacy/
// until it is ported to React components (PROJECT.md 2.6).
export function CatchupTab({
  theme,
  onChat,
}: {
  theme: string;
  onChat: (start: ChatStart) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const tab = useRef<CatchupTabHandle | null>(null);

  const chat = useRef(onChat);
  chat.current = onChat;

  useEffect(() => {
    tab.current = mountCatchup(host.current!, {
      apiBase: "/api/v1/pcap",
      // Questions about a capture are asked in Chat AI, in a chat named after the file.
      onAsk: ({ id, filename, question }) =>
        chat.current({ subject: { kind: "pcap", id }, title: filename, question }),
    });
    return () => {
      tab.current?.destroy();
      tab.current = null;
    };
  }, []);

  // Graph and chart colors are read from the tokens, so redraw when the theme changes.
  useEffect(() => {
    tab.current?.reload();
  }, [theme]);

  return <div ref={host} />;
}
