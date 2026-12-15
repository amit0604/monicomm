"""App settings, read from environment variables (see .env.example)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MONICOMM_", env_file=".env", extra="ignore")

    env: str = "prod"  # dev must be set explicitly (it unlocks the dev-only options below)
    demo_data: bool = False  # dashboard demo data, works only with env=dev
    # A device that answers ping slower than this (average round trip, ms) shows as a warning
    ping_warn_ms: int = 200
    database_url: str = "postgresql://monicomm:monicomm@db:5432/monicomm"  # empty = no history
    db_pool_size: int = 5
    # Metric and event history for team dashboards (TimescaleDB), filled from the collector files
    ingest_enabled: bool = True  # needs investigator_ingest_dir (the collectors' ingest folder)
    ingest_poll_s: float = 10.0
    ingest_backfill: bool = False  # first start: also read what's already on disk (else from now)
    metrics_raw_days: int = 30  # full detail
    metrics_hourly_days: int = 365  # hourly averages
    events_days: int = 30  # syslog and traps
    redis_url: str = "redis://queue:6379/0"
    llm_base_url: str = "http://llm:11434"
    llm_model: str = "qwen2.5:7b"
    llm_timeout_s: float = 120.0
    pcap_data_dir: str = "/data/pcap"
    pcap_max_upload_mb: int = 500
    # Inside the closed network: "ollama" (Ollama's API) or "openai" (an OpenAI-compatible server
    # such as vLLM: /v1/chat/completions). "gemini" = dev-only (env=dev).
    llm_provider: str = "ollama"
    llm_api_key: str = ""  # openai only, optional: the server's key (vLLM --api-key)
    gemini_api_key: str = ""  # local .env only, never in git
    gemini_model: str = "gemini-3.5-flash-lite"  # 2.5-flash is deprecated (shutdown 2026-12-01)
    llm_settings_file: str = "/data/auth/llm-settings.json"  # Admin page model connection
    # "none" = no login; "local" = users in users_file, works on the closed network
    auth_provider: str = "none"
    users_file: str = "/data/auth/users.json"
    cookie_secure: bool = False  # true when the UI is served over HTTPS
    # Names under these domains count as inside the closed network (comma list, e.g. "corp.example")
    internal_domains: str = ""
    # LDAP / Active Directory login (read-only: search and bind). Empty URL = off.
    ldap_url: str = ""  # ldap://dc01.corp.example:389 or ldaps://dc01.corp.example:636
    ldap_start_tls: bool = False
    ldap_ca_file: str = ""  # PEM file of the internal CA, inside the container
    ldap_bind_dn: str = ""  # service account; empty = anonymous search
    ldap_bind_password: str = ""
    ldap_base_dn: str = ""
    ldap_user_filter: str = "(|(sAMAccountName={username})(uid={username}))"
    ldap_admin_group: str = ""  # group DN whose members are admins
    ldap_technician_group: str = ""
    ldap_default_role: str = "viewer"  # viewer, technician, or none (= members of the groups only)
    # SSO over OpenID Connect (on-prem AD FS, Keycloak...). Empty issuer = off.
    sso_issuer: str = ""
    sso_client_id: str = ""
    sso_client_secret: str = ""
    sso_scopes: str = "openid profile email"
    sso_groups_claim: str = "groups"
    sso_admin_group: str = ""
    sso_technician_group: str = ""
    sso_default_role: str = "viewer"
    sso_label: str = "SSO"
    sso_redirect_url: str = ""  # empty = <this server>/api/v1/auth/sso/callback
    sso_ca_file: str = ""
    sso_roles_from_ldap: bool = False  # role from the user's LDAP / AD groups, not the token
    # Admin-managed lists (collectors, devices, MCP servers), JSON files on the config volume
    config_dir: str = "/data/config"
    # Fernet key that encrypts stored MCP server tokens. Empty = they can't be saved.
    secret_key: str = ""
    # What the Admin page saved for LDAP and SSO, over the values above (secrets write-only)
    auth_settings_file: str = "/data/auth/auth-settings.json"
    investigator_ingest_dir: str = ""  # empty = listener off
    investigator_data_dir: str = "/data/investigator"
    investigator_window_s: int = 120
    investigator_poll_s: float = 5.0
    # Grafana address(es) the web container's CSP lets the browser frame (space-separated)
    # The api reads it too, to say why panels from Grafana can't be shown instead of a blank frame.
    grafana_frame_src: str = ""
    link_util_warn: float = 0.8  # link load warning (Analyzer, Investigator, Mapper); critical 1.0
    mapper_unseen_alert_hours: float = 24.0  # a remembered link unseen this long is flagged
    analyzer_data_dir: str = "/data/analyzer"
    chat_data_dir: str = "/data/chat"  # each signed-in user's saved conversations (chat memory)
    investigator_ref_bw_mbps: float = 100000.0  # estimated link cost = ref_bw / ifHighSpeed


@lru_cache
def get_settings() -> Settings:
    return Settings()
