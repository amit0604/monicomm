import { Link2, Pencil, Plus, Power, Trash2, X } from "lucide-react";
import { Fragment, useEffect, useState, type FormEvent } from "react";
import {
  Button,
  EmptyState,
  ErrorState,
  Panel,
  Skeleton,
  StatusPill,
  Tag,
} from "../../components/ui";
import { useI18n } from "../../i18n";
import {
  collectorsApi,
  devicesApi,
  providersApi,
  type CollectorList,
  type Device,
  type Provider,
  type ProviderForm,
} from "./api";
import { EditRow, HealthPill, useLoaded } from "./parts";
import { NoticeLine, useAction } from "./useAction";

/** A provider's edit form: its id, values, and relays as typed. */
interface Draft {
  id: string;
  form: ProviderForm;
  relays: string;
}

const NEW_PROVIDER: ProviderForm = {
  name: "",
  type: "checkmk",
  relays: [],
  collector: "",
  notes: "",
  enabled: true,
};
const TYPES: Provider["type"][] = ["checkmk", "syslog_relay"];

/** "10.9.0.5, 10.9.0.6" -> ["10.9.0.5", "10.9.0.6"]. The server checks each address. */
const splitRelays = (text: string) => text.split(/[\s,]+/).filter(Boolean);

const formOf = (p: Provider): ProviderForm => ({
  name: p.name,
  type: p.type,
  relays: p.relays,
  collector: p.collector,
  notes: p.notes,
  enabled: p.enabled,
});

/**
 * Third-party systems the devices already report to (Checkmk). Phase 1: the provider relays its
 * devices' syslog to a syslog collector. Monicomm never connects to a provider.
 */
export function Providers({ version }: { version: number }) {
  const { t } = useI18n();
  const { data, error, reload } = useLoaded(providersApi.list);
  const collectors = useLoaded<CollectorList>(collectorsApi.list);
  const devices = useLoaded(devicesApi.list);
  const [form, setForm] = useState<ProviderForm>(NEW_PROVIDER);
  const [relayText, setRelayText] = useState("");
  // the provider whose row has its edit form open, and that form's values
  const [editing, setEditing] = useState<Draft | null>(null);
  const { busy, notice, setNotice, run } = useAction<"save" | "change">();
  const reloadCollectors = collectors.reload;
  useEffect(() => {
    if (version) reloadCollectors();
  }, [version, reloadCollectors]);

  if (error) return <ErrorState message={t(error)} onRetry={reload} retryLabel={t("dash.retry")} />;
  if (!data) return <Skeleton />;

  const syslogCollectors = (collectors.data?.collectors ?? []).filter((c) => c.kind === "syslog");
  const collectorName = (id: string) =>
    id ? (syslogCollectors.find((c) => c.id === id)?.name ?? id) : t("providers.no_collector");
  const deviceList = devices.data?.devices ?? [];

  function add(e: FormEvent) {
    e.preventDefault();
    const body = { ...form, relays: splitRelays(relayText) };
    void run("save", async () => {
      await providersApi.add(body);
      setForm(NEW_PROVIDER);
      setRelayText("");
      reload();
      return { ok: true, key: "providers.added" };
    });
  }

  function update(e: FormEvent) {
    e.preventDefault();
    if (!editing) return;
    const { id, form: draft, relays } = editing;
    void run("save", async () => {
      await providersApi.update(id, { ...draft, relays: splitRelays(relays) });
      setEditing(null);
      reload();
      return { ok: true, key: "sources.saved" };
    });
  }

  const edit = (p: Provider) => {
    setNotice(null); // the last add's notice isn't about this provider
    setEditing({ id: p.id, form: formOf(p), relays: p.relays.join(", ") });
  };

  /** The provider fields, for the add form and a row's edit form. */
  const fields = (
    value: ProviderForm,
    set: (next: ProviderForm) => void,
    relays: string,
    setRelays: (text: string) => void,
    key: string,
  ) => (
    <>
      <label className="field">
        {t("sources.name")}
        <input
          className="admin__control"
          required
          maxLength={80}
          placeholder="Checkmk"
          value={value.name}
          onChange={(e) => set({ ...value, name: e.target.value })}
        />
      </label>
      <label className="field">
        {t("sources.kind")}
        <select
          className="admin__control"
          value={value.type}
          onChange={(e) => set({ ...value, type: e.target.value as Provider["type"] })}
        >
          {TYPES.map((type) => (
            <option key={type} value={type}>
              {t(`providers.type_${type}`)}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        {t("providers.relays")}
        <input
          className="admin__control"
          dir="ltr"
          maxLength={1000}
          placeholder="192.168.108.30"
          aria-describedby={`provider-relays-hint-${key}`}
          value={relays}
          onChange={(e) => setRelays(e.target.value)}
        />
      </label>
      <label className="field">
        {t("providers.collector")}
        <select
          className="admin__control"
          value={value.collector}
          onChange={(e) => set({ ...value, collector: e.target.value })}
        >
          <option value="">{t("providers.no_collector")}</option>
          {syslogCollectors.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <p id={`provider-relays-hint-${key}`} className="muted admin__wide">
        {t("providers.relays_hint")}
      </p>
      <label className="field admin__wide">
        {t("sources.notes")}
        <input
          className="admin__control"
          maxLength={500}
          value={value.notes}
          onChange={(e) => set({ ...value, notes: e.target.value })}
        />
      </label>
      <label className="admin__check admin__wide">
        <input
          type="checkbox"
          checked={value.enabled}
          onChange={(e) => set({ ...value, enabled: e.target.checked })}
        />
        {t("providers.enabled")}
      </label>
    </>
  );
  const toggle = (p: Provider) =>
    void run("change", async () => {
      await providersApi.update(p.id, { ...formOf(p), enabled: !p.enabled });
      reload();
      return { ok: true, key: "sources.saved" };
    });
  const remove = (p: Provider) => {
    if (!window.confirm(t("sources.remove_confirm", { name: p.name }))) return;
    void run("change", async () => {
      await providersApi.remove(p.id);
      if (editing?.id === p.id) setEditing(null);
      reload();
      return { ok: true, key: "sources.removed" };
    });
  };
  const setMappings = (p: Provider, mappings: Provider["mappings"]) =>
    void run("change", async () => {
      await providersApi.setMappings(p.id, mappings);
      reload();
      return { ok: true, key: "sources.saved" };
    });

  return (
    <Panel title={t("providers.title")}>
      <div className="admin__form">
        <p className="muted">{t("providers.intro")}</p>
        {!data.ingest && <p className="admin__note">{t("sources.no_ingest")}</p>}
        {data.providers.length === 0 ? (
          <EmptyState title={t("providers.none")} body={t("providers.none_body")} />
        ) : (
          <table className="admin__table">
            <thead>
              <tr>
                <th>{t("sources.name")}</th>
                <th>{t("providers.relays")}</th>
                <th>{t("providers.collector")}</th>
                <th>{t("sources.health")}</th>
                <th>{t("providers.hosts")}</th>
                <th>
                  <span className="visually-hidden">{t("sources.actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.providers.map((p) => (
                <Fragment key={p.id}>
                  <tr>
                    <td>
                      <bdi>{p.name}</bdi>
                      <div className="muted">
                        {t(`providers.type_${p.type}`)} ·{" "}
                        <span className="mono" dir="ltr">
                          {p.id}
                        </span>
                      </div>
                      {!p.enabled && <Tag muted>{t("sources.off")}</Tag>}
                    </td>
                    <td className="mono" dir="ltr">
                      {p.relays.length ? p.relays.join(", ") : "—"}
                    </td>
                    <td>
                      <bdi>{collectorName(p.collector)}</bdi>
                    </td>
                    <td>
                      <HealthPill health={p.health} lastSeen={p.last_seen} />
                    </td>
                    <td>
                      {p.unmatched_total > 0 ? (
                        <StatusPill
                          status="warning"
                          label={t("providers.unmatched_count", {
                            hosts: p.hosts,
                            unmatched: p.unmatched_total,
                          })}
                        />
                      ) : (
                        t("providers.host_count", { hosts: p.hosts })
                      )}
                    </td>
                    <td className="admin__row-actions">
                      <Button
                        size="sm"
                        variant="ghost"
                        iconOnly
                        aria-label={t("sources.edit", { name: p.name })}
                        title={t("sources.edit", { name: p.name })}
                        aria-expanded={editing?.id === p.id}
                        onClick={() => (editing?.id === p.id ? setEditing(null) : edit(p))}
                      >
                        <Pencil size={16} aria-hidden="true" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        iconOnly
                        aria-label={t(p.enabled ? "sources.turn_off" : "sources.turn_on", {
                          name: p.name,
                        })}
                        title={t(p.enabled ? "sources.turn_off" : "sources.turn_on", {
                          name: p.name,
                        })}
                        disabled={busy !== null}
                        onClick={() => toggle(p)}
                      >
                        <Power size={16} aria-hidden="true" />
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        iconOnly
                        aria-label={t("sources.remove", { name: p.name })}
                        title={t("sources.remove", { name: p.name })}
                        disabled={busy !== null}
                        onClick={() => remove(p)}
                      >
                        <Trash2 size={16} aria-hidden="true" />
                      </Button>
                    </td>
                  </tr>
                  {editing?.id === p.id && (
                    <EditRow colSpan={6} onClose={() => setEditing(null)}>
                      <form
                        className="admin__grid"
                        onSubmit={update}
                        aria-label={t("sources.edit", { name: p.name })}
                      >
                        {fields(
                          editing.form,
                          (next) => setEditing({ ...editing, form: next }),
                          editing.relays,
                          (relays) => setEditing({ ...editing, relays }),
                          `edit-${p.id}`,
                        )}
                        <div className="admin__actions admin__wide">
                          <Button variant="primary" type="submit" disabled={busy !== null}>
                            <Pencil size={16} aria-hidden="true" />
                            {t("admin.save")}
                          </Button>
                          <Button onClick={() => setEditing(null)}>
                            {t("admin.users.cancel")}
                          </Button>
                        </div>
                        <NoticeLine notice={notice} />
                      </form>
                    </EditRow>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        )}
        {data.providers.map((p) =>
          p.unmatched.length > 0 || p.mappings.length > 0 ? (
            <HostMappings
              key={p.id}
              provider={p}
              devices={deviceList}
              busy={busy !== null}
              onSave={(mappings) => setMappings(p, mappings)}
            />
          ) : null,
        )}
        <form className="admin__grid" onSubmit={add} aria-label={t("providers.add")}>
          <h3 className="admin__subtitle">{t("providers.add")}</h3>
          {fields(form, setForm, relayText, setRelayText, "add")}
          <div className="admin__actions admin__wide">
            <Button variant="primary" type="submit" disabled={busy !== null}>
              <Plus size={16} aria-hidden="true" />
              {t("sources.add")}
            </Button>
          </div>
        </form>
        {!editing && <NoticeLine notice={notice} />}
      </div>
    </Panel>
  );
}

/** The hosts the identity rule couldn't match (IP, then name), and the admin's mappings for them. */
function HostMappings({
  provider,
  devices,
  busy,
  onSave,
}: {
  provider: Provider;
  devices: Device[];
  busy: boolean;
  onSave: (mappings: Provider["mappings"]) => void;
}) {
  const { t, relative } = useI18n();
  const [choice, setChoice] = useState<Record<string, string>>({});
  const deviceName = (id: string) => devices.find((d) => d.id === id)?.name ?? id;
  const p = provider;

  return (
    <section className="admin__note" aria-label={t("providers.mapping_title", { name: p.name })}>
      <h3 className="admin__subtitle">{t("providers.mapping_title", { name: p.name })}</h3>
      {p.unmatched.length > 0 && (
        <>
          <p>{t("providers.unmatched_intro")}</p>
          <ul className="admin__list">
            {p.unmatched.map((u) => {
              const host = u.hostname || u.ip;
              return (
                <li key={u.ip}>
                  <span>
                    <span className="mono" dir="ltr">
                      {u.ip}
                    </span>
                    {u.hostname && (
                      <>
                        {" · "}
                        <bdi>{u.hostname}</bdi>
                      </>
                    )}
                    <span className="muted">
                      {" · "}
                      {relative(u.last_seen)}
                    </span>
                  </span>
                  <span className="admin__map">
                    <select
                      className="admin__control admin__map-select"
                      aria-label={t("providers.map_to", { host })}
                      value={choice[u.ip] ?? ""}
                      onChange={(e) => setChoice({ ...choice, [u.ip]: e.target.value })}
                    >
                      <option value="">{t("providers.choose_device")}</option>
                      {devices.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.name} ({d.ip})
                        </option>
                      ))}
                    </select>
                    <Button
                      size="sm"
                      disabled={busy || !choice[u.ip]}
                      onClick={() =>
                        onSave([...p.mappings, { host, device_id: choice[u.ip] ?? "" }])
                      }
                    >
                      <Link2 size={16} aria-hidden="true" />
                      {t("providers.map")}
                    </Button>
                  </span>
                </li>
              );
            })}
          </ul>
          {p.unmatched_total > p.unmatched.length && (
            <p className="muted">
              {t("providers.unmatched_more", { more: p.unmatched_total - p.unmatched.length })}
            </p>
          )}
        </>
      )}
      {p.mappings.length > 0 && (
        <>
          <p>{t("providers.mappings")}</p>
          <ul className="admin__list">
            {p.mappings.map((m) => (
              <li key={m.host}>
                <span>
                  <bdi className="mono">{m.host}</bdi>
                  {" → "}
                  <bdi>{deviceName(m.device_id)}</bdi>
                </span>
                <Button
                  size="sm"
                  variant="ghost"
                  iconOnly
                  aria-label={t("providers.unmap", { host: m.host })}
                  title={t("providers.unmap", { host: m.host })}
                  disabled={busy}
                  onClick={() => onSave(p.mappings.filter((x) => x.host !== m.host))}
                >
                  <X size={16} aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
