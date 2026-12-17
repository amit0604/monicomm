// Mirrors api/app/modules/admin/router.py and auth_methods.py. Secrets are sent, never received.
import { ApiError, request } from "../../lib/api";

export interface LLMView {
  provider: "ollama" | "openai" | "gemini"; // openai = an OpenAI-compatible server such as vLLM
  base_url: string;
  model: string;
  gemini_model: string;
  key_source: "none" | "env" | "saved";
  saved: boolean;
  dev: boolean; // Gemini and its key can be chosen (developer machines only)
  llm_key_source: "none" | "env" | "saved"; // the OpenAI-compatible server's key
  secret_key: boolean; // MONICOMM_SECRET_KEY is set, so a server key can be saved
}

export interface LLMForm
  extends Omit<LLMView, "key_source" | "saved" | "dev" | "llm_key_source" | "secret_key"> {
  api_key: string | null; // Gemini's key. null = keep the current key
  llm_key: string | null; // the OpenAI-compatible server's key. null = keep it
  clear_llm_key: boolean;
}

export interface CheckResult {
  ok: boolean;
  error: "key_missing" | "key_rejected" | "model_not_found" | "rate_limited" | "unavailable" | null;
}

type ErrorCode =
  | "key_missing"
  | "external_url"
  | "invalid"
  | "access"
  | "dev_only"
  | "exists"
  | "in_use"
  | "not_found"
  | "unknown_poller"
  | "invalid_ip"
  | "not_read_only"
  | "secret_key_missing"
  | "damaged"
  | "invalid_relay"
  | "relay_in_use"
  | "unknown_collector"
  | "unknown_device"
  | "name_taken"
  | "missing_columns"
  | "too_many_rows"
  | "database_unavailable"
  | "cert_empty"
  | "cert_not_pem"
  | "cert_unreadable"
  | "cert_not_ca"
  | "cert_too_many"
  | "cert_too_big"
  | "failed";

const PASSED_ON: ErrorCode[] = [
  "key_missing",
  "external_url",
  "exists",
  "in_use",
  "not_found",
  "unknown_poller",
  "invalid_ip",
  "not_read_only",
  "secret_key_missing",
  "damaged",
  "invalid_relay",
  "relay_in_use",
  "unknown_collector",
  "unknown_device",
  "name_taken",
  "missing_columns",
  "too_many_rows",
  "database_unavailable",
];
// The trusted-certificates API's reasons, passed on with a cert_ prefix.
const CERT_ERRORS = ["empty", "not_pem", "unreadable", "not_ca", "too_many", "too_big"];

export class AdminError extends Error {
  constructor(readonly code: ErrorCode) {
    super(code);
  }
}

function codeOf(status: number, detail: string | undefined): ErrorCode {
  if (detail === "dev_only") return detail;
  if (detail && CERT_ERRORS.includes(detail)) return `cert_${detail}` as ErrorCode;
  const known = PASSED_ON.find((c) => c === detail);
  if (known) return known;
  if (status === 401 || status === 403) return "access";
  if (status === 422) return "invalid";
  return "failed";
}

async function call<T>(method: string, url: string, body?: unknown): Promise<T> {
  try {
    return await request<T>(url, {
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    throw e instanceof ApiError ? new AdminError(codeOf(e.status, e.detail)) : e;
  }
}

const LLM = "/api/v1/admin/llm";
export const llmApi = {
  read: () => call<LLMView>("GET", LLM),
  save: (form: LLMForm) => call<LLMView>("PUT", LLM, form),
  reset: () => call<LLMView>("DELETE", LLM),
  test: (form: LLMForm) => call<CheckResult>("POST", `${LLM}/test`, form),
  models: (base_url: string, provider: "ollama" | "openai", llm_key: string | null) =>
    call<{ models: string[]; error: "unavailable" | null }>("POST", `${LLM}/models`, {
      base_url,
      provider,
      llm_key,
    }),
};

// Login methods (LDAP, SSO). The view holds every setting except the secret.
export type AuthSection = "ldap" | "sso";
export type AuthValue = string | boolean;
export interface AuthView {
  [field: string]: AuthValue | undefined;
  enabled: boolean;
  saved: boolean;
  secret_source: "none" | "env" | "saved";
  callback_url?: string; // SSO: the address to register at the identity provider
}
export interface AuthTestResult {
  ok: boolean;
  error: string | null;
  user: { dn: string; role: string } | null; // LDAP: the looked-up test user
}

export const authApi = (section: AuthSection) => {
  const url = `/api/v1/admin/auth/${section}`;
  return {
    read: () => call<AuthView>("GET", url),
    save: (form: Record<string, AuthValue | null>) => call<AuthView>("PUT", url, form),
    reset: () => call<AuthView>("DELETE", url),
    test: (form: Record<string, AuthValue | null>) =>
      call<AuthTestResult>("POST", `${url}/test`, form),
  };
};

// Data sources (api/app/modules/admin/sources.py)
export type Health = "ok" | "warning" | "critical" | "never";
export interface Collector {
  id: string;
  name: string;
  kind: "syslog" | "snmp";
  address: string;
  notes: string;
  enabled: boolean;
  has_token: boolean;
  last_seen: string | null;
  events: number;
  health: Health;
}
export interface CollectorList {
  collectors: Collector[];
  unknown: { id: string; last_seen: string; events: number }[];
  ingest: boolean;
  filtering: boolean;
}
export type CollectorForm = Pick<Collector, "name" | "kind" | "address" | "notes" | "enabled">;
export interface Device {
  id: string;
  name: string;
  ip: string;
  /** A built-in vendor (cisco, juniper, other) or one an admin typed (lowercase slug). */
  vendor: string;
  /** A built-in role (switch, router, firewall, server, vm, access_point, other) or a typed one. */
  role: string;
  poller: string;
  credential_profile: string;
  enabled: boolean;
  last_seen: string | null;
  seen: string[];
  health: Health;
}
export type DeviceForm = Omit<Device, "id" | "last_seen" | "seen" | "health">;
export interface DeviceList {
  devices: Device[];
  vendors: string[]; // built-in ones first, then typed ones in use
  roles: string[];
}
export interface ImportResult {
  added: number;
  skipped: { line: number; ip: string }[];
  errors: { line: number; error: string }[];
}

const ADMIN = "/api/v1/admin";
export const collectorsApi = {
  list: () => call<CollectorList>("GET", `${ADMIN}/collectors`),
  add: (form: CollectorForm & { id: string }) =>
    call<{ collector: Collector; token: string }>("POST", `${ADMIN}/collectors`, form),
  update: (id: string, form: CollectorForm) =>
    call<Collector>("PUT", `${ADMIN}/collectors/${encodeURIComponent(id)}`, form),
  newToken: (id: string) =>
    call<{ token: string }>("POST", `${ADMIN}/collectors/${encodeURIComponent(id)}/token`),
  remove: (id: string) => call<void>("DELETE", `${ADMIN}/collectors/${encodeURIComponent(id)}`),
};
export const devicesApi = {
  list: () => call<DeviceList>("GET", `${ADMIN}/devices`),
  importCsv: (csv: string, poller: string) =>
    call<ImportResult>("POST", `${ADMIN}/devices/import`, { csv, poller }),
  add: (form: DeviceForm) => call<Device>("POST", `${ADMIN}/devices`, form),
  update: (id: string, form: DeviceForm) =>
    call<Device>("PUT", `${ADMIN}/devices/${encodeURIComponent(id)}`, form),
  remove: (id: string) => call<void>("DELETE", `${ADMIN}/devices/${encodeURIComponent(id)}`),
};

// Providers (api/app/modules/admin/providers.py)
export interface HostMapping {
  host: string;
  device_id: string;
}
export interface UnmatchedHost {
  ip: string;
  hostname: string;
  last_seen: string;
  events: number;
}
export interface Provider {
  id: string;
  name: string;
  type: "checkmk" | "syslog_relay";
  relays: string[];
  collector: string;
  notes: string;
  enabled: boolean;
  mappings: HostMapping[];
  last_seen: string | null;
  events: number;
  health: Health;
  hosts: number;
  unmatched: UnmatchedHost[];
  unmatched_total: number;
}
export type ProviderForm = Pick<
  Provider,
  "name" | "type" | "relays" | "collector" | "notes" | "enabled"
>;
export const providersApi = {
  list: () => call<{ providers: Provider[]; ingest: boolean }>("GET", `${ADMIN}/providers`),
  add: (form: ProviderForm) => call<Provider>("POST", `${ADMIN}/providers`, form),
  update: (id: string, form: ProviderForm) =>
    call<Provider>("PUT", `${ADMIN}/providers/${encodeURIComponent(id)}`, form),
  setMappings: (id: string, mappings: HostMapping[]) =>
    call<Provider>("PUT", `${ADMIN}/providers/${encodeURIComponent(id)}/mappings`, { mappings }),
  remove: (id: string) => call<void>("DELETE", `${ADMIN}/providers/${encodeURIComponent(id)}`),
};

// MCP (api/app/modules/admin/mcp.py)
export interface McpTool {
  name: string;
  description: string;
  read_only: boolean;
  enabled: boolean;
}
export interface McpServer {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
  has_token: boolean;
  tools: McpTool[];
  refreshed_at: string | null;
}
export interface McpServerForm {
  name: string;
  url: string;
  enabled: boolean;
  token: string | null; // null = keep the stored one
}
export interface McpTestResult {
  ok: boolean;
  error?: string;
  tools?: number;
  read_only?: number;
}
export interface AccessToken {
  id: string;
  name: string;
  created_at: string;
}

const MCP = `${ADMIN}/mcp`;
const server = (id: string) => `${MCP}/servers/${encodeURIComponent(id)}`;
export const mcpApi = {
  list: () =>
    call<{ servers: McpServer[]; secret_key: boolean; endpoint: string }>("GET", `${MCP}/servers`),
  add: (form: McpServerForm & { id: string }) => call<McpServer>("POST", `${MCP}/servers`, form),
  update: (id: string, form: McpServerForm) => call<McpServer>("PUT", server(id), form),
  remove: (id: string) => call<void>("DELETE", server(id)),
  test: (url: string, token: string | null, id = "") =>
    call<McpTestResult>("POST", `${MCP}/test`, { url, token, id }),
  refresh: (id: string) =>
    call<McpTestResult & { server: McpServer }>("POST", `${server(id)}/refresh`),
  switchTool: (id: string, tool: string, enabled: boolean) =>
    call<McpServer>("PUT", `${server(id)}/tools/${encodeURIComponent(tool)}`, { enabled }),
  tokens: () => call<AccessToken[]>("GET", `${MCP}/tokens`),
  addToken: (name: string) =>
    call<AccessToken & { token: string }>("POST", `${MCP}/tokens`, { name }),
  removeToken: (id: string) => call<void>("DELETE", `${MCP}/tokens/${encodeURIComponent(id)}`),
};

// Mirrors api/app/modules/admin/grafana.py: the site's Grafana (read-only).
export interface GrafanaForm {
  url: string;
  embed_url: string;
  token: string | null; // null or "" = keep the stored one
  verify_tls: boolean;
  embed: boolean;
  ai: boolean; // ChatIA may read dashboards and panel data
}
export interface GrafanaConnection extends Omit<GrafanaForm, "token"> {
  configured: true;
  has_token: boolean;
  secret_key: boolean;
}
export type GrafanaView = GrafanaConnection | { configured: false; secret_key: boolean };
export interface GrafanaTestResult {
  ok: boolean;
  error?: string;
  /** error "redirected": where Grafana sent us. */
  location?: string;
  version?: string;
  dashboards?: number;
  /** Why browsers won't show Grafana's panels here, if they won't. */
  embedding?: "frame_src" | "grafana" | null;
  origin?: string;
}

const GRAFANA = `${ADMIN}/grafana`;
export const grafanaApi = {
  get: () => call<GrafanaView>("GET", GRAFANA),
  save: (form: GrafanaForm) => call<GrafanaConnection>("PUT", GRAFANA, form),
  remove: () => call<void>("DELETE", GRAFANA),
  test: (form: GrafanaForm) => call<GrafanaTestResult>("POST", `${GRAFANA}/test`, form),
};

// Mirrors api/app/modules/dashboards/router.py: teams, for sharing dashboards.
export interface TeamMember {
  kind: "user" | "group";
  value: string;
}
export interface TeamForm {
  name: string;
  description: string;
  members: TeamMember[];
}
export interface Team extends TeamForm {
  id: string;
}

const TEAMS = `${ADMIN}/teams`;
const team = (id: string) => `${TEAMS}/${encodeURIComponent(id)}`;
export const teamsApi = {
  list: () => call<Team[]>("GET", TEAMS),
  add: (form: TeamForm) => call<Team>("POST", TEAMS, form),
  update: (id: string, form: TeamForm) => call<Team>("PUT", team(id), form),
  remove: (id: string) => call<void>("DELETE", team(id)),
};

// Mirrors api/app/modules/admin/trust.py: the site's own certificate authorities.
export interface TrustedCertificate {
  subject: string;
  issuer: string;
  not_after: string;
  serial: string;
}
const TRUST = `${ADMIN}/trust`;
export const trustApi = {
  get: () => call<{ certificates: TrustedCertificate[] }>("GET", TRUST),
  save: (pem: string) => call<{ certificates: TrustedCertificate[] }>("PUT", TRUST, { pem }),
  remove: () => call<void>("DELETE", TRUST),
};
