import { CheckCheck } from "lucide-react";
import { toast, Toaster, useSonner } from "sonner";
import { useI18n } from "../../i18n";
import { Button } from "../ui";

/** The pop-up messages. With several on screen, one button acknowledges (closes) them all. */
export function AlertToaster({ theme, dir }: { theme: "light" | "dark"; dir: "ltr" | "rtl" }) {
  const { t } = useI18n();
  const { toasts } = useSonner();
  const several = toasts.length > 1;
  // Lifts the stack so the button fits under it.
  const offset = several ? { bottom: "calc(var(--space-6) * 3)" } : undefined;

  return (
    <>
      <Toaster
        theme={theme}
        dir={dir}
        position="bottom-right"
        richColors
        closeButton
        offset={offset}
        mobileOffset={offset}
      />
      {several && (
        <div className="toast-ack">
          <Button variant="primary" onClick={() => toast.dismiss()}>
            <CheckCheck size={16} aria-hidden="true" />
            {t("notify.ack_all", { n: toasts.length })}
          </Button>
        </div>
      )}
    </>
  );
}
