import { FileSpreadsheet, KeyRound, Pencil, Plus, Power, Trash2 } from "lucide-react";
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
import type { MessageKey } from "../../i18n/en";
import {
  collectorsApi,
  devicesApi,
  type Collector,
  type CollectorForm,
  type CollectorList,
  type Device,
  type DeviceForm,
} from "./api";
import { DeviceImport } from "./DeviceImport";
import { GrafanaSettings } from "./GrafanaSettings";
import { TrustSettings } from "./TrustSettings";
import { EditRow, HealthPill, TokenOnce, useLoaded } from "./parts";
import { Providers } from "./Providers";
import { NoticeLine, useAction } from "./useAction";
import "./admin.css";

// Built-in values have translated labels; a value an admin typed is shown as typed.
const BUILT_IN = {
  vendor: ["cisco", "juniper", "other"],
  role: ["switch", "router", "firewall", "server", "vm", "access_point", "other"],
} as const;
type LabelKind = keyof typeof BUILT_IN;
/** Same rule as the API (inventory.LABEL): the collector splits its CSV plainly. */
const LABEL_PATTERN = "[a-z0-9][a-z0-9_\\-]*";

function useLabel() {
  const { t } = useI18n();
  return (kind: LabelKind, value: string) =>
    (BUILT_IN[kind] as readonly string[]).includes(value)
      ? t(`sources.${kind}_${value}` as MessageKey)
      : value;
}

/** A vendor or role: pick one from the list, or pick Other and (optionally) type a new name. */
function LabelField(props: {
  kind: LabelKind;
  value: string;
  choices: string[];
  onChange: (value: string) => void;
}) {
  const { t } = useI18n();
  const label = useLabel();
  const { kind, value, choices, onChange } = props;
  const listed = choices.includes(value) && value !== "other";
  const [typing, setTyping] = useState(!listed);
  const selected = typing ? "other" : value;
  return (
    <>
      <label className="field">
        {t(`sources.${kind}`)}
        <select
          className="admin__control"
          value={selected}
          onChange={(e) => {
            const v = e.target.value;
            setTyping(v === "other");
            onChange(v);
          }}
        >
          {choices.map((v) => (
            <option key={v} value={v}>
              {v === "other" ? t("sources.other_type") : label(kind, v)}
            </option>
          ))}
        </select>
      </label>
      {typing && (
        <label className="field">
          {t(`sources.${kind}_new`)}
          <input
            className="admin__control"
            dir="ltr"
            maxLength={32}
            pattern={LABEL_PATTERN}
            placeholder={t("sources.label_hint")}
            title={t("sources.label_rule")}
            value={value === "other" ? "" : value}
            onChange={(e) => onChange(e.target.value.toLowerCase().trim() || "other")}
          />
        </label>
      )}
    </>
  );
}
const NEW_COLLECTOR: Omit<CollectorForm, "enabled"> & { id: string } = {
  id: "",
  name: "",
  kind: "snmp",
  address: "",
  notes: "",
};
const NEW_DEVICE: DeviceForm = {
  name: "",
  ip: "",
  vendor: "cisco",
  role: "switch",
  poller: "",
  credential_profile: "",
  enabled: true,
};

/** The syslog and SNMP collector VMs that send data to Monicomm. */
export function Collectors({ onChange }: { onChange?: () => void }) {
  const { t } = useI18n();
  const { data, error, reload } = useLoaded<CollectorList>(collectorsApi.list);
  const [form, setForm] = useState(NEW_COLLECTOR);
  const [token, setToken] = useState<{ name: string; token: string } | null>(null);
  const { busy, notice, run } = useAction<"add" | "token" | "change">();

  if (error) return <ErrorState message={t(error)} onRetry={reload} retryLabel={t("dash.retry")} />;
  if (!data) return <Skeleton />;

  const done = () => {
    reload();
    onChange?.();
  };

  function add(e: FormEvent) {
    e.preventDefault();
    void run("add", async () => {
      const made = await collectorsApi.add({ ...form, enabled: true });
      setToken({ name: made.collector.name, token: made.token });
      setForm(NEW_COLLECTOR);
      done();
      return { ok: true, key: "sources.collector_added" };
    });
  }

  const formOf = (c: Collector): CollectorForm => ({
    name: c.name,
    kind: c.kind,
    address: c.address,
    notes: c.notes,
    enabled: c.enabled,
  });

  const newToken = (c: Collector) => {
    if (!window.confirm(t("sources.new_token_confirm", { name: c.name }))) return;
    void run("token", async () => {
      setToken({ name: c.name, token: (await collectorsApi.newToken(c.id)).token });
      return { ok: true, key: "sources.token_made" };
    });
  };
  const toggle = (c: Collector) =>
    void run("change", async () => {
      await collectorsApi.update(c.id, { ...formOf(c), enabled: !c.enabled });
      done();
      return { ok: true, key: "sources.saved" };
    });
  const remove = (c: Collector) => {
    if (!window.confirm(t("sources.remove_confirm", { name: c.name }))) return;
    void run("change", async () => {
      await collectorsApi.remove(c.id);
      done();
      return { ok: true, key: "sources.removed" };
    });
  };

  return (
    <Panel
      title={t("sources.collectors")}
      actions={
        <StatusPill
          status={data.filtering ? "ok" : "warning"}
          label={t(data.filtering ? "sources.filtering_on" : "sources.filtering_off")}
        />
      }
    >
      <div className="admin__form">
        <p className="muted">{t("sources.collectors_intro")}</p>
        {!data.ingest && <p className="admin__note">{t("sources.no_ingest")}</p>}
        {token && (
          <TokenOnce
            label={t("sources.collector_token", { name: token.name })}
            token={token.token}
            onDone={() => setToken(null)}
          />
        )}
        {data.collectors.length === 0 ? (
          <EmptyState title={t("sources.no_collectors")} body={t("sources.no_collectors_body")} />
        ) : (
          <table className="admin__table">
            <thead>
              <tr>
                <th>{t("sources.name")}</th>
                <th>{t("sources.collector_id")}</th>
                <th>{t("sources.kind")}</th>
                <th>{t("sources.health")}</th>
                <th>
                  <span className="visually-hidden">{t("sources.actions")}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data.collectors.map((c) => (
                <tr key={c.id}>
                  <td>
                    <bdi>{c.name}</bdi>
                    {c.address && <div className="muted">{c.address}</div>}
                    {!c.enabled && <Tag muted>{t("sources.off")}</Tag>}
                  </td>
                  <td className="mono" dir="ltr">
                    {c.id}
                  </td>
                  <td>{t(`sources.kind_${c.kind}`)}</td>
                  <td>
                    <HealthPill health={c.health} lastSeen={c.last_seen} />
                  </td>
                  <td className="admin__row-actions">
                    <Button
                      size="sm"
                      variant="ghost"
                      iconOnly
                      aria-label={t("sources.new_token", { name: c.name })}
                      title={t("sources.new_token", { name: c.name })}
                      disabled={busy !== null}
                      onClick={() => newToken(c)}
                    >
                      <KeyRound size={16} aria-hidden="true" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      iconOnly
                      aria-label={t(c.enabled ? "sources.turn_off" : "sources.turn_on", {
                        name: c.name,
                      })}
                      title={t(c.enabled ? "sources.turn_off" : "sources.turn_on", {
                        name: c.name,
                      })}
                      disabled={busy !== null}
                      onClick={() => toggle(c)}
                    >
                      <Power size={16} aria-hidden="true" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      iconOnly
                      aria-label={t("sources.remove", { name: c.name })}
                      title={t("sources.remove", { name: c.name })}
                      disabled={busy !== null}
                      onClick={() => remove(c)}
                    >
                      <Trash2 size={16} aria-hidden="true" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {data.unknown.length > 0 && (
          <div className="admin__note" role="note">
            <p>{t(data.filtering ? "sources.unknown_ignored" : "sources.unknown")}</p>
            <ul className="admin__list">
              {data.unknown.map((u) => (
                <li key={u.id}>
                  <span dir="ltr" className="mono">
                    {u.id}
                  </span>
                  <Button
                    size="sm"
                    onClick={() => setForm({ ...NEW_COLLECTOR, id: u.id, name: u.id })}
                  >
                    {t("sources.register")}
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        )}
        <form className="admin__grid" onSubmit={add} aria-label={t("sources.add_collector")}>
          <h3 className="admin__subtitle">{t("sources.add_collector")}</h3>
          <label className="field">
            {t("sources.collector_id")}
            <input
              className="admin__control"
              dir="ltr"
              required
              pattern="[a-z0-9][a-z0-9-]{0,62}"
              placeholder="moni-snmp-01"
              value={form.id}
              onChange={(e) => setForm({ ...form, id: e.target.value })}
            />
          </label>
          <label className="field">
            {t("sources.name")}
            <input
              className="admin__control"
              required
              maxLength={80}
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <label className="field">
            {t("sources.kind")}
            <select
              className="admin__control"
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value as Collector["kind"] })}
            >
              <option value="snmp">{t("sources.kind_snmp")}</option>
              <option value="syslog">{t("sources.kind_syslog")}</option>
            </select>
          </label>
          <label className="field">
            {t("sources.address")}
            <input
              className="admin__control"
              dir="ltr"
              maxLength={200}
              placeholder="192.168.108.20"
              value={form.address}
              onChange={(e) => setForm({ ...form, address: e.target.value })}
            />
          </label>
          <label className="field admin__wide">
            {t("sources.notes")}
            <input
              className="admin__control"
              maxLength={500}
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
            />
          </label>
          <div className="admin__actions admin__wide">
            <Button variant="primary" type="submit" disabled={busy !== null}>
              <Plus size={16} aria-hidden="true" />
              {t("sources.add")}
            </Button>
          </div>
        </form>
        <NoticeLine notice={notice} />
      </div>
    </Panel>
  );
}

/** What the SNMP collectors poll. Credentials stay on the collector: only a profile name here. */
export function Devices({ version }: { version: number }) {
  const { t } = useI18n();
  const { data, error, reload } = useLoaded(devicesApi.list);
  const collectors = useLoaded<CollectorList>(collectorsApi.list);
  const [form, setForm] = useState<DeviceForm>(NEW_DEVICE);
  // the device whose row has its edit form open, and that form's values
  const [editing, setEditing] = useState<{ id: string; form: DeviceForm } | null>(null);
  const [importing, setImporting] = useState(false);
  // a new key remounts the add form's vendor / role fields after adding
  const [formKey, setFormKey] = useState(0);
  const label = useLabel();
  const { busy, notice, setNotice, run } = useAction<"save" | "remove">();
  const reloadCollectors = collectors.reload;
  useEffect(() => {
    if (version) reloadCollectors();
  }, [version, reloadCollectors]);

  if (error) return <ErrorState message={t(error)} onRetry={reload} retryLabel={t("dash.retry")} />;
  if (!data) return <Skeleton />;

  const pollers = (collectors.data?.collectors ?? []).filter((c) => c.kind === "snmp");
  const pollerName = (id: string) =>
    id ? (pollers.find((c) => c.id === id)?.name ?? id) : t("sources.not_polled");

  function add(e: FormEvent) {
    e.preventDefault();
    void run("save", async () => {
      await devicesApi.add(form);
      setForm(NEW_DEVICE);
      setFormKey((k) => k + 1);
      reload();
      return { ok: true, key: "sources.saved" };
    });
  }

  function update(e: FormEvent) {
    e.preventDefault();
    if (!editing) return;
    void run("save", async () => {
      await devicesApi.update(editing.id, editing.form);
      setEditing(null);
      reload();
      return { ok: true, key: "sources.saved" };
    });
  }

  const edit = (d: Device) => {
    setNotice(null); // the last add's "Saved." isn't about this device
    setEditing({
      id: d.id,
      form: {
        name: d.name,
        ip: d.ip,
        vendor: d.vendor,
        role: d.role,
        poller: d.poller,
        credential_profile: d.credential_profile,
        enabled: d.enabled,
      },
    });
  };
  const setDraft = (next: DeviceForm) => editing && setEditing({ ...editing, form: next });

  /** The device fields, for the add form and a row's edit form. */
  const fields = (value: DeviceForm, set: (next: DeviceForm) => void, key: string) => (
    <>
      <label className="field">
        {t("sources.name")}
        <input
          className="admin__control"
          dir="ltr"
          required
          maxLength={80}
          pattern="[A-Za-z0-9][A-Za-z0-9._ \-]*"
          value={value.name}
          onChange={(e) => set({ ...value, name: e.target.value })}
        />
      </label>
      <label className="field">
        {t("sources.ip")}
        <input
          className="admin__control"
          dir="ltr"
          required
          maxLength={45}
          value={value.ip}
          onChange={(e) => set({ ...value, ip: e.target.value })}
        />
      </label>
      <LabelField
        key={`vendor-${key}`}
        kind="vendor"
        value={value.vendor}
        choices={data.vendors}
        onChange={(vendor) => set({ ...value, vendor })}
      />
      <LabelField
        key={`role-${key}`}
        kind="role"
        value={value.role}
        choices={data.roles}
        onChange={(role) => set({ ...value, role })}
      />
      <label className="field">
        {t("sources.polled_by")}
        <select
          className="admin__control"
          value={value.poller}
          onChange={(e) => set({ ...value, poller: e.target.value })}
        >
          <option value="">{t("sources.not_polled")}</option>
          {pollers.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        {t("sources.credential_profile")}
        <input
          className="admin__control"
          dir="ltr"
          maxLength={80}
          pattern="[A-Za-z0-9._\-]*"
          placeholder="snmp_ro"
          value={value.credential_profile}
          onChange={(e) => set({ ...value, credential_profile: e.target.value })}
        />
      </label>
      <label className="admin__check admin__wide">
        <input
          type="checkbox"
          checked={value.enabled}
          onChange={(e) => set({ ...value, enabled: e.target.checked })}
        />
        {t("sources.enabled")}
      </label>
    </>
  );
  const remove = (d: Device) => {
    if (!window.confirm(t("sources.remove_confirm", { name: d.name }))) return;
    void run("remove", async () => {
      await devicesApi.remove(d.id);
      reload();
      return { ok: true, key: "sources.removed" };
    });
  };

  return (
    <Panel title={t("sources.devices")}>
      <div className="admin__form">
        <p className="muted">{t("sources.devices_intro")}</p>
        {data.devices.length === 0 ? (
          <EmptyState title={t("sources.no_devices")} body={t("sources.no_devices_body")} />
        ) : (
          // its own scroll, so a long list doesn't push Providers far down the page
          <div
            className="admin__scroll"
            role="region"
            tabIndex={0}
            aria-label={t("sources.device_count", { count: data.devices.length })}
          >
            <table className="admin__table">
              <thead>
                <tr>
                  <th>{t("sources.name")}</th>
                  <th>{t("sources.ip")}</th>
                  <th>{t("sources.polled_by")}</th>
                  <th>{t("sources.health")}</th>
                  <th>
                    <span className="visually-hidden">{t("sources.actions")}</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.devices.map((d) => (
                  <Fragment key={d.id}>
                    <tr>
                      <td>
                        <bdi>{d.name}</bdi>
                        <div className="muted">
                          {label("vendor", d.vendor)} · {label("role", d.role)}
                        </div>
                        {!d.enabled && <Tag muted>{t("sources.off")}</Tag>}
                      </td>
                      <td className="mono" dir="ltr">
                        {d.ip}
                      </td>
                      <td>
                        <bdi>{pollerName(d.poller)}</bdi>
                        {d.credential_profile && (
                          <div className="muted" dir="ltr">
                            {d.credential_profile}
                          </div>
                        )}
                      </td>
                      <td>
                        <HealthPill health={d.health} lastSeen={d.last_seen} />
                      </td>
                      <td className="admin__row-actions">
                        <Button
                          size="sm"
                          variant="ghost"
                          iconOnly
                          aria-label={t("sources.edit", { name: d.name })}
                          title={t("sources.edit", { name: d.name })}
                          aria-expanded={editing?.id === d.id}
                          onClick={() => (editing?.id === d.id ? setEditing(null) : edit(d))}
                        >
                          <Pencil size={16} aria-hidden="true" />
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          iconOnly
                          aria-label={t("sources.remove", { name: d.name })}
                          title={t("sources.remove", { name: d.name })}
                          disabled={busy !== null}
                          onClick={() => remove(d)}
                        >
                          <Trash2 size={16} aria-hidden="true" />
                        </Button>
                      </td>
                    </tr>
                    {editing?.id === d.id && (
                      <EditRow colSpan={5} onClose={() => setEditing(null)}>
                        <form
                          className="admin__grid"
                          onSubmit={update}
                          aria-label={t("sources.edit", { name: d.name })}
                        >
                          {fields(editing.form, setDraft, `edit-${d.id}`)}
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
          </div>
        )}
        <div className="admin__actions">
          <Button aria-expanded={importing} onClick={() => setImporting((v) => !v)}>
            <FileSpreadsheet size={16} aria-hidden="true" />
            {t(importing ? "sources.import_close" : "sources.import_open")}
          </Button>
        </div>
        {importing && <DeviceImport pollers={pollers} onDone={reload} />}
        <form className="admin__grid" onSubmit={add} aria-label={t("sources.add_device")}>
          <h3 className="admin__subtitle">{t("sources.add_device")}</h3>
          {fields(form, setForm, `add-${formKey}`)}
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

/**
 * Admin tab: collectors, the device list and providers together (adding a collector updates the
 * collector choices below it).
 */
export function DataSources() {
  const [version, setVersion] = useState(0);
  return (
    <div className="admin">
      <Collectors onChange={() => setVersion((v) => v + 1)} />
      <Devices version={version} />
      <Providers version={version} />
      <GrafanaSettings />
      <TrustSettings />
    </div>
  );
}
