import { Check, Languages } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { LANGUAGES, useI18n } from "../../i18n";
import { Button } from "../ui";

/** The top bar's language button: an icon that opens a list of the languages. */
export function LanguageMenu() {
  const { t, locale, setLocale } = useI18n();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const label = t("topbar.language");

  const closeToButton = () => {
    setOpen(false);
    root.current?.querySelector<HTMLButtonElement>(".langmenu__button")?.focus();
  };

  // Like the alerts list: Escape or a click outside closes it.
  useEffect(() => {
    if (!open) return;
    root.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]')?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        root.current?.querySelector<HTMLButtonElement>(".langmenu__button")?.focus();
      }
    };
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onDown);
    };
  }, [open]);

  // Arrow keys move between the languages, as in any menu.
  const onMenuKey = (e: React.KeyboardEvent) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const items = [
      ...(root.current?.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]') ?? []),
    ];
    const at = items.indexOf(document.activeElement as HTMLButtonElement);
    const next = (at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
    items[next]?.focus();
  };

  return (
    <div className="langmenu" ref={root}>
      <Button
        variant="ghost"
        iconOnly
        className="langmenu__button"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((o) => !o)}
      >
        <Languages size={16} aria-hidden="true" />
      </Button>
      {open && (
        <div
          id={menuId}
          className="langmenu__list"
          role="menu"
          aria-label={label}
          onKeyDown={onMenuKey}
        >
          {LANGUAGES.map((l) => (
            <button
              key={l.code}
              type="button"
              role="menuitemradio"
              aria-checked={l.code === locale}
              lang={l.code}
              className="langmenu__item"
              onClick={() => {
                setLocale(l.code);
                closeToButton();
              }}
            >
              <span>{l.name}</span>
              {l.code === locale && <Check size={16} aria-hidden="true" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
