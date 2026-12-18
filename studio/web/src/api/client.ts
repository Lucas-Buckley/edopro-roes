import { getStudioTransport } from "./transport";

export {
  ApiError,
  ApiRequestError,
  HttpTransport,
  getStudioTransport,
  setStudioTransport,
  getStudioCapabilities,
  isWebMode,
} from "./transport";
export type {
  StudioRuntimeMode,
  StudioCapabilities,
  StudioTransport,
} from "./transport";

export type ConflictPolicy =
  | "auto_remap"
  | "prefer_existing"
  | "prefer_incoming"
  | "prompt";

export interface BootstrapInfo {
  ok: boolean;
  token: string;
  profile: string;
  version: string;
  url: string;
}

export interface ArtFailureItem {
  passcode?: number;
  name?: string;
  url?: string;
  error?: string;
  reason?: string;
  pack_key?: string;
}

export interface SyncSummary {
  synced_at?: string;
  pack_key?: string;
  synced?: string[];
  count?: number;
  updated_pic_codes?: number[];
  art_failed_cards?: ArtFailureItem[];
  art_substantive?: boolean;
  art_change_note?: string;
  substantive_art_changes?: Array<{
    pack_key: string;
    art_change_note?: string;
  }>;
  remaps_applied?: RemapEntry[];
}

export interface PackSubscription {
  pack_key: string;
  creator_id: string;
  pack_id: string;
  display_name: string;
  pack_version: string;
  source: string;
  canonical_source?: string;
  source_url?: string;
  mode?: string;
  repo_path?: string;
  pack_dir?: string;
  data_path?: string;
  script_path?: string;
  lflist_path?: string;
  pics_path?: string;
  pic_url?: string | null;
  compat_sha256: string;
  passcodes: number[];
  setcodes?: number[];
  race_bits?: number[];
  system_ids?: number[];
  counters?: number[];
  tofu_status: string;
  public_key?: string | null;
  art_revision?: string | null;
  art_sha256?: string | null;
  art_substantive?: boolean;
  art_change_note?: string | null;
  creator_anchor?: string;
  creator_handle?: string;
  source_origin?: string;
  synced_at?: string;
  installed_on_disk?: boolean;
}

export interface FriendEntry {
  source: string;
  pic_url?: string | null;
  note?: string;
}

export interface TrustedCreatorEntry {
  display_name: string;
  trusted_at?: string;
  note?: string;
}

export interface WorkspacePackSummary {
  pack_key: string;
  creator_id: string;
  pack_id: string;
  display_name: string;
  pack_version: string;
  card_count: number;
  passcode_block?: { start: number; end: number };
  creator_anchor?: string;
  creator_handle?: string;
  identity_locked?: boolean;
  moved_to?: string;
  workspace_dir: string;
  updated_at?: string;
}

export interface CreatorIdentityResponse {
  ok: boolean;
  verified: boolean;
  is_draft: boolean;
  creator_id: string;
  creator_anchor: string;
  creator_handle: string;
  display_name: string;
  default_repo: string;
  local_draft_creator_id: string;
}

export type P2PTunnelMode = "auto" | "always" | "off";

export interface StudioSettings {
  conflict_policy: ConflictPolicy;
  allow_vanilla_lan_override: boolean;
  debug_mode?: boolean;
  auto_subscribe_followed_creators: string[];
  github_oauth_client_id: string;
  github_app_client_id: string;
  p2p_tunnel_mode?: P2PTunnelMode;
  p2p_relay_urls?: string[];
  edgeProxyUrl?: string;
  webRelayUrl?: string;
  web_relay_url?: string;
  officialArtCdnTemplate?: string;
}

export interface FollowedCreatorEntry {
  catalog_url: string;
  source: string;
  display_name: string;
  auto_subscribe_new: boolean;
  known_packs: string[];
  followed_at: string;
  last_checked_at: string;
}

export interface SettingsResponse {
  ok: boolean;
  profile: string;
  settings: StudioSettings;
  followed_creators: Record<string, FollowedCreatorEntry>;
}

export interface SettingsPatch {
  conflict_policy?: ConflictPolicy;
  allow_vanilla_lan_override?: boolean;
  debug_mode?: boolean;
  auto_subscribe_followed_creators?: string[];
  github_oauth_client_id?: string;
  github_app_client_id?: string;
  p2p_tunnel_mode?: P2PTunnelMode;
  p2p_relay_urls?: string[] | string;
  edgeProxyUrl?: string;
  webRelayUrl?: string;
  web_relay_url?: string;
  officialArtCdnTemplate?: string;
}

export interface CatalogPackItem {
  pack_id: string;
  pack_key: string;
  pack_version: string;
  title: string;
  description?: string;
  card_count: number;
  pack_json_url: string;
  compat_sha256: string;
  art_privacy?: "public" | "private_vault" | string;
}

export interface CreatorCatalog {
  schema_version?: number;
  creator_id: string;
  display_name: string;
  updated_at?: string;
  catalog_url?: string;
  fallback_single_pack?: boolean;
  packs: CatalogPackItem[];
}

export interface CatalogFetchResponse {
  ok: boolean;
  source: string;
  creator_id: string;
  display_name: string;
  catalog_url: string;
  fallback_single_pack: boolean;
  pack_count: number;
  packs: CatalogPackItem[];
  catalog: CreatorCatalog;
}

export interface CatalogSubscribeRequest {
  source: string;
  pack_ids?: string[];
  all?: boolean;
  follow_new_packs?: boolean;
  policy?: ConflictPolicy;
  allow_unsigned?: boolean;
  no_vendor_check?: boolean;
}

export interface CatalogSubscribeResponse {
  ok: boolean;
  creator_id: string;
  catalog_url: string;
  follow_new_packs: boolean;
  subscribed: string[];
  count: number;
  known_packs: string[];
  followed_creator: FollowedCreatorEntry;
  results: Record<string, SyncResult>;
  profile_compat_sha256: string;
}

export interface DependencyUpdateItem {
  pack_key: string;
  block_id: string;
  pinned_version: string;
  latest_version: string;
  pinned_sha256: string;
  latest_sha256: string;
  release_notes?: string;
  breaking_hint?: string;
  source_url?: string;
}

export interface DependencyUpdatesResponse {
  ok: boolean;
  workspace_key: string;
  checked_count: number;
  has_updates: boolean;
  updates: DependencyUpdateItem[];
}

export interface UpgradeDependencyResponse {
  ok: boolean;
  workspace_key: string;
  pack_key: string;
  block_id: string;
  previous_version: string;
  pinned_version: string;
  previous_sha256: string;
  pinned_sha256: string;
  block_path: string;
  helper_path?: string | null;
  pinned_dependency: Record<string, unknown>;
  ready_for_engine_verify: boolean;
}

export interface VisualToPsctRequest {
  program: Record<string, unknown>;
  pack?: string;
  card?: Partial<CardRecord>;
}

export interface VisualToPsctResponse {
  ok: boolean;
  psct: string;
  psct_text: string;
  text?: string;
  [key: string]: unknown;
}

export interface VisualFromPsctRequest {
  psct?: string;
  psct_text?: string;
  effect_text?: string;
  text?: string;
  passcode?: number;
  name?: string;
  card_type_hint?: string;
  pack?: string;
  card?: Partial<CardRecord>;
}

export interface VisualFromPsctResponse {
  ok: boolean;
  program: Record<string, unknown>;
  [key: string]: unknown;
}

export interface OfficialCardSummary {
  passcode: number;
  ot?: number;
  alias?: number;
  setcode?: number;
  type: number;
  atk: number;
  def: number;
  level: number;
  lscale?: number | null;
  rscale?: number | null;
  race: number;
  attribute: number;
  category?: number;
  name: string;
  desc: string;
  effect_text: string;
  has_script: boolean;
  is_staple?: boolean;
  staple_title?: string;
  strings?: string[];
}

export interface OfficialCardCoverage {
  total_steps: number;
  preset_steps: number;
  raw_lua_count: number;
  custom_cond_count: number;
  psct_fallback_count: number;
  is_fully_visual: boolean;
  visual_coverage_pct: number;
}

export interface OfficialGeneratedPsct {
  ok?: boolean;
  psct_text?: string;
  pendulum_psct?: string;
  monster_psct?: string;
  warnings?: string[];
  blocks_rendered?: number;
}

export interface OfficialCardInspection {
  ok: boolean;
  card: OfficialCardSummary;
  has_script: boolean;
  script_path: string | null;
  lua_source: string;
  program: Record<string, unknown>;
  generated_psct: string | OfficialGeneratedPsct;
  coverage: OfficialCardCoverage;
}

export interface OfficialSearchResponse {
  ok: boolean;
  available: boolean;
  cdb_path: string | null;
  total: number;
  limit: number;
  offset: number;
  items: OfficialCardSummary[];
  staples: OfficialCardSummary[];
}

export interface OfficialCloneResponse {
  ok: boolean;
  workspace_key: string;
  passcode: number;
  card: CardRecord;
  coverage: OfficialCardCoverage;
}

export interface StudioStatus {
  ok: boolean;
  profile: string;
  schema_version: number;
  profile_compat_sha256: string;
  conflict_policy: ConflictPolicy;
  allow_vanilla_lan_override?: boolean;
  settings?: StudioSettings;
  followed_creators?: Record<string, FollowedCreatorEntry>;
  followed_creator_count?: number;
  subscription_count: number;
  friend_count: number;
  trusted_creator_count: number;
  subscriptions: Record<string, PackSubscription>;
  friends: Record<string, FriendEntry>;
  tofu_pins: Record<string, string>;
  trusted_creators: Record<string, TrustedCreatorEntry>;
  vault_credentials_keys: string[];
  last_sync_summary?: SyncSummary | null;
  user_configs_exists: boolean;
  user_configs_backup_exists: boolean;
  workspace_packs?: WorkspacePackSummary[];
  workspace_pack_count?: number;
}

export interface PackListResponse {
  ok: boolean;
  profile: string;
  profile_compat_sha256: string;
  conflict_policy: ConflictPolicy;
  count: number;
  packs: PackSubscription[];
}

export interface CardRecord {
  passcode: number;
  name: string;
  ot?: number;
  alias?: number;
  setcode?: number;
  type: number;
  atk: number;
  def: number;
  level: number;
  lscale?: number | null;
  rscale?: number | null;
  race: number;
  attribute: number;
  category?: number;
  limit?: number;
  strings?: string[];
  effect_text: string;
  has_script?: boolean;
  script_path?: string | null;
  has_art?: boolean;
  art_path?: string | null;
  lua_source?: string;
  visual_program?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface RemapEntry {
  kind?: string;
  old_value?: number | string;
  new_value?: number | string;
  reason?: string;
  [key: string]: unknown;
}

export interface PackInfoResponse {
  ok: boolean;
  origin: "subscribed" | "workspace";
  pack_key: string;
  subscription?: PackSubscription;
  pack_dir: string;
  metadata: Record<string, unknown>;
  mechanics?: MechanicsDescriptor;
  blocks?: BlockDescriptor[];
  remaps: RemapEntry[];
  card_count: number;
  cards: CardRecord[];
}

export interface ConflictItem {
  kind: string;
  value: number;
  with_pack?: string;
  suggested?: number | null;
  reason?: string;
  [key: string]: unknown;
}

export interface ConflictReport {
  has_conflicts: boolean;
  fatal_conflicts: ConflictItem[];
  remappable_conflicts: ConflictItem[];
  warnings: string[];
}

export interface ConflictsResponse {
  ok: boolean;
  conflict_policy: ConflictPolicy;
  manual_conflict_overrides?: Record<string, unknown>;
  has_conflicts: boolean;
  target?: string;
  pack_key?: string;
  packs?: Record<string, ConflictReport>;
  remaps_by_pack?: Record<string, RemapEntry[]>;
  fatal_conflicts?: ConflictItem[];
  remappable_conflicts?: ConflictItem[];
  warnings?: string[];
}

export interface SubscribePackRequest {
  source: string;
  creator_id?: string;
  pack_id?: string;
  source_url?: string;
  pic_url?: string;
  vault_invite?: string;
  policy?: ConflictPolicy;
  manual_overrides?: Record<string, unknown>;
  allow_unsigned?: boolean;
  allow_key_rotation?: boolean;
  native_git?: boolean;
  no_vendor_check?: boolean;
}

export interface SyncResult {
  ok: boolean;
  pack_key?: string;
  creator_id?: string;
  pack_id?: string;
  tofu_status?: string;
  public_key?: string | null;
  remaps_applied?: RemapEntry[];
  updated_pic_codes?: number[];
  art_download_count?: number;
  art_failed_cards?: ArtFailureItem[];
  art_substantive?: boolean;
  art_change_note?: string;
  synced?: string[];
  count?: number;
  substantive_art_changes?: Array<{
    pack_key: string;
    art_change_note?: string;
  }>;
  profile_compat_sha256: string;
}

export interface RollbackResponse {
  ok: boolean;
  removed_packs: string[];
  restored_from_backup: boolean;
  cleaned_user_configs: boolean;
}

export interface FriendsListResponse {
  ok: boolean;
  profile: string;
  count: number;
  friends: Record<string, FriendEntry>;
}

export interface VaultInviteResponse {
  ok: boolean;
  pack_key: string;
  owner: string;
  vault_repo: string;
  has_token: boolean;
}

export interface TrustedListResponse {
  ok: boolean;
  profile: string;
  count: number;
  trusted_creators: Record<string, TrustedCreatorEntry>;
}

export interface DiscoveredEndpoint {
  kind: string;
  host: string;
  port: number;
  transport_hint: string;
  scope: string;
  label: string;
  reachable_by: string;
}

export interface P2PTunnelDiscovery {
  available: boolean;
  installed: boolean;
  path?: string | null;
  backend: string;
  version?: string | null;
  mode: P2PTunnelMode;
  custom_relays: string[];
  relay_summary: string;
  reason?: string | null;
}

export interface P2PJoinTunnelStatus {
  ok?: boolean;
  active: boolean;
  running: boolean;
  pid: number | null;
  host: string | null;
  port: number | null;
  listen: string | null;
  remote_endpoint_id: string | null;
  relays: string[];
  started_at: number | null;
  ticket_preview: string | null;
  backend: string;
}

export interface EndpointsDiscovery {
  ok?: boolean;
  port: number;
  endpoints: DiscoveredEndpoint[];
  primary_endpoint: DiscoveredEndpoint;
  p2p_tunnel?: P2PTunnelDiscovery;
  tailscale: {
    available: boolean;
    ip: string | null;
    binary: string | null;
  };
  cloudflared: {
    available: boolean;
    binary: string | null;
    tunnel_url: string | null;
    status: string;
  };
  upnp: {
    ok: boolean;
    method: string;
    external_ip: string | null;
    external_port: number | null;
    error?: string | null;
  };
  lan_ip: string;
  status_badge: string;
  guidance: string[];
  guidance_note: string;
}

export interface RoomRequiredPack {
  pack_key: string;
  source_url: string;
  compat_sha256: string;
  public_key: string;
}

export interface WebCrossplayStatus {
  enabled: boolean;
  status: string;
  room_id: string | null;
  relay_url: string | null;
  error: string | null;
}

export interface DecodedRoomPayload {
  host: string;
  port: number;
  room_name: string;
  room_password: string;
  host_creator_id: string;
  host_display_name: string;
  transport_hint: string;
  required_packs: RoomRequiredPack[];
  p2p_ticket?: string;
  web_relay?: {
    relay_url: string;
    room_id: string;
  };
}

export interface RoomStatusResponse {
  ok: boolean;
  active: boolean;
  room_code: string | null;
  port: number;
  endpoints: DiscoveredEndpoint[];
  primary_endpoint: DiscoveredEndpoint | null;
  required_packs: RoomRequiredPack[];
  started_at: number | null;
  upnp_mapping: Record<string, unknown> | null;
  process_pid: number | null;
  process_running: boolean;
  tunnel_url: string | null;
  p2p_ticket?: string | null;
  p2p_tunnel?: {
    active: boolean;
    running: boolean;
    pid: number | null;
    ticket: string | null;
    endpoint_id: string | null;
    relays: string[];
    custom_relays: string[];
    error: string | null;
    backend: string;
  };
  web_crossplay?: WebCrossplayStatus;
  join_tunnel?: P2PJoinTunnelStatus;
  guidance_note: string | null;
  room_info: DecodedRoomPayload | null;
  discovery?: EndpointsDiscovery;
  last_persisted?: Partial<RoomStatusResponse>;
}

export interface HostRoomRequest {
  port?: number;
  room_name?: string;
  room_password?: string;
  host_creator_id?: string;
  host_display_name?: string;
  required_packs?: RoomRequiredPack[];
  include_subscribed_packs?: boolean;
  try_upnp?: boolean;
  host_override?: string;
  transport_hint_override?: string;
  use_quick_tunnel?: boolean;
  use_p2p_tunnel?: boolean | null;
  p2p_no_default_relay?: boolean;
  use_web_relay?: boolean;
  web_relay_url?: string;
  web_room_id?: string;
  edgeProxyUrl?: string;
  webRelayUrl?: string;
  officialArtCdnTemplate?: string;
}

export interface BlockDescriptor {
  block_id: string;
  full_id?: string;
  short_id?: string;
  category: string;
  label: string;
  description?: string;
  inputs?: unknown[];
  branches?: unknown[];
  defaults?: Record<string, unknown>;
  source_pack?: string;
  [key: string]: unknown;
}

export interface MechanicsDescriptor {
  schema_version?: number;
  creator_id?: string;
  pack_id?: string;
  custom_types: Array<Record<string, unknown>>;
  custom_races: Array<Record<string, unknown>>;
  custom_counters: Array<Record<string, unknown>>;
  custom_setcodes: Array<Record<string, unknown>>;
  keywords: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export type GitHubAuthMode = "oauth_app" | "github_app" | "pat" | "gh_cli";

export interface AuthMethodInfo {
  mode: GitHubAuthMode;
  label: string;
  badge?: string;
  description?: string;
  recommended?: boolean;
  default?: boolean;
  flow?: string;
  scopes?: string;
  can_create_repos?: boolean;
  repo_scope?: string;
  client_id?: string;
  client_id_configured?: boolean;
  needs_client_id?: boolean;
  client_id_source?: string;
  env_vars?: string[];
  settings_key?: string;
  install_url?: string | null;
  cli_installed?: boolean;
  authenticated?: boolean;
  available: boolean;
  status: string;
}

export interface ActiveAuthSummary {
  authenticated: boolean;
  auth_mode: GitHubAuthMode | string | null;
  token_kind: string | null;
  source: string | null;
  granted_repos: string[] | null;
  user: { login?: string; name?: string; [key: string]: unknown } | null;
}

export interface PublishAuthStatus {
  ok: boolean;
  authenticated: boolean;
  user: { login?: string; name?: string; [key: string]: unknown } | null;
  remote_error: string | null;
  default_mode?: GitHubAuthMode;
  recommended_mode?: GitHubAuthMode;
  active_auth?: ActiveAuthSummary;
  methods?: AuthMethodInfo[];
  modes?: Record<string, AuthMethodInfo>;
}

export interface PublishAuthStartRequest {
  client_id?: string;
  scopes?: string;
  auth_mode?: "oauth_app" | "github_app";
}

export interface PublishAuthPollRequest {
  device_code: string;
  client_id?: string;
  auth_mode?: "oauth_app" | "github_app";
}

export interface PublishPatResponse {
  ok: boolean;
  authenticated: boolean;
  auth_mode: string;
  auth_label: string;
  token_kind: string;
  scopes: string[];
  user: { login?: string; name?: string; [key: string]: unknown } | null;
  token_store: string;
}

// ---------------------------------------------------------------------------
// Portable Profile Bundle (.edopro-profile.zip)
// ---------------------------------------------------------------------------

export interface ProfileBundleCreatorIdentity {
  creator_id: string;
  verified: boolean;
  local_draft_creator_id: string;
  key_creator_ids: string[];
  public_keys: Record<string, string>;
}

export interface ProfileBundleWorkspaceMeta {
  dir_name: string;
  card_count: number;
  pack_key?: string;
  creator_id?: string;
  pack_id?: string;
  display_name?: string;
  pack_version?: string;
}

export interface ProfileBundleManifest {
  version: number;
  created_at: string;
  creator_identity: ProfileBundleCreatorIdentity;
  includes_keys: boolean;
  keys_encrypted: boolean;
  includes_auth_token: boolean;
  workspaces: ProfileBundleWorkspaceMeta[];
  subscribed_packs: number;
  friends_count: number;
  trusted_creators_count: number;
  decks_count: number;
  replays_count: number;
  source_deck_dir: string;
  source_replay_dir: string;
  file_sha256: Record<string, string>;
}

export interface ExportProfileBundleOptions {
  include_keys?: boolean;
  include_workspaces?: boolean;
  include_decks?: boolean;
  include_replays?: boolean;
  passphrase?: string;
}

export interface ExportProfileBundleResponse {
  ok: boolean;
  filename: string;
  manifest: ProfileBundleManifest;
  size_bytes: number;
  bundle_b64?: string;
  output_path?: string;
}

export interface PreviewProfileBundleRequest {
  bundle_b64: string;
  passphrase?: string;
}

export interface PreviewProfileBundleResponse {
  ok: boolean;
  valid: boolean;
  version: number;
  created_at: string | null;
  creator_identity: ProfileBundleCreatorIdentity | null;
  includes_keys: boolean;
  keys_encrypted: boolean;
  passphrase_required: boolean;
  passphrase_valid: boolean | null;
  key_creator_ids: string[];
  includes_auth_token: boolean;
  workspaces: ProfileBundleWorkspaceMeta[];
  subscribed_packs: number;
  friends_count: number;
  trusted_creators_count: number;
  decks_count: number;
  replays_count: number;
  file_count: number;
  manifest: ProfileBundleManifest;
}

export interface ImportProfileBundleRequest {
  bundle_b64: string;
  mode: "merge" | "replace";
  passphrase?: string;
  overwrite_existing_keys?: boolean;
}

export interface ImportProfileBundleResponse {
  ok: boolean;
  mode: "merge" | "replace";
  profile: string;
  manifest: ProfileBundleManifest;
  keys_installed: string[];
  keys_skipped: string[];
  workspaces_imported: string[];
  decks_imported: string[];
  replays_imported: string[];
  decks_dir: string;
  replays_dir: string;
  files_written?: number;
  backup_taken: boolean;
}

// ---------------------------------------------------------------------------
// Decks & .ydk
// ---------------------------------------------------------------------------

export interface DeckSummary {
  id: string;
  name: string;
  main_count: number;
  extra_count: number;
  side_count: number;
  has_custom_cards: boolean;
  custom_pack_ids: string[];
  updated_at: string;
  source_dir: "decks" | "deck" | string;
}

export interface DeckCustomPackInfo {
  pack_key: string;
  creator_id?: string;
  pack_id?: string;
  source_url?: string;
  compat_sha256?: string;
  public_key?: string;
  origin?: string;
  passcodes: number[];
}

export interface DeckCardMetadata {
  passcode: number;
  ot?: number;
  alias?: number;
  setcode?: number;
  type: number;
  atk: number;
  def: number;
  level: number;
  lscale?: number | null;
  rscale?: number | null;
  race: number;
  attribute: number;
  category?: number;
  name: string;
  desc: string;
  effect_text: string;
  is_custom: boolean;
  source: "official" | "installed_pack" | "workspace" | "registry" | string;
  pack_key: string | null;
  creator_id: string | null;
  pack_id: string | null;
  art_url: string | null;
}

export interface DeckDetail {
  id: string;
  name: string;
  main: number[];
  extra: number[];
  side: number[];
  main_count: number;
  extra_count: number;
  side_count: number;
  ydk_text: string;
  warnings: string[];
  has_custom_cards: boolean;
  custom_pack_ids: string[];
  custom_packs: DeckCustomPackInfo[];
  cards: Record<string, DeckCardMetadata>;
  updated_at: string;
  source_dir: "decks" | "deck" | string;
}

export interface DeckListResponse {
  ok: boolean;
  count: number;
  decks: DeckSummary[];
}

export interface DeckDetailResponse {
  ok: boolean;
  deck: DeckDetail;
}

export interface SaveDeckRequest {
  id: string;
  main: number[];
  extra: number[];
  side: number[];
  name?: string;
}

export interface ImportYdkRequest {
  id: string;
  ydk_text: string;
}

export interface ExportYdkResponse {
  ok: boolean;
  id: string;
  ydk: string;
}

export interface DeleteDeckResponse {
  ok: boolean;
  deleted: boolean;
  id: string;
  removed_paths: string[];
}

// ---------------------------------------------------------------------------
// Companion & Cross-Play
// ---------------------------------------------------------------------------

export interface CompanionStatusResponse {
  ok: boolean;
  enabled: boolean;
  paired?: boolean;
  pairing_code?: string | null;
  pairing_url?: string | null;
  token?: string | null;
  token_preview?: string | null;
  bridge_url?: string | null;
  device_name?: string | null;
  created_at?: string | null;
  expires_at?: string | null;
  last_seen_at?: string | null;
  [key: string]: unknown;
}

export interface CompanionRevokeResponse {
  ok: boolean;
  enabled?: boolean;
  revoked?: boolean;
  [key: string]: unknown;
}

export interface JoinCrossplayRoomRequest {
  room_code: string;
}

export interface JoinCrossplayRoomResponse {
  ok: boolean;
  host: string;
  port: number;
  listen: string;
  relay_url: string;
  room_id: string;
  room_info?: DecodedRoomPayload;
  [key: string]: unknown;
}

async function requestJson<T>(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  body?: unknown
): Promise<T> {
  return getStudioTransport().request<T>(method, path, body);
}

function buildQuery(params: Record<string, string | boolean | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") {
      search.set(k, typeof v === "boolean" ? (v ? "1" : "0") : String(v));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export function getArtPreviewUrl(
  packRef: string,
  passcodeOrFilename: number | string,
  fallback = true
): string {
  const filename =
    typeof passcodeOrFilename === "number"
      ? `${passcodeOrFilename}.png`
      : passcodeOrFilename;
  const cleanPack = packRef.replace(/^\/+|\/+$/g, "");
  const endpoint = `/api/art/preview/${encodeURIComponent(cleanPack)}/${encodeURIComponent(
    filename
  )}?fallback=${fallback ? "1" : "0"}`;
  const resolved = getStudioTransport().getArtUrl(endpoint);
  return typeof resolved === "string" ? resolved : endpoint;
}

export const studioApi = {
  // Core / Session
  getHealth: () => requestJson<{ ok: boolean; version: string }>("GET", "/api/health"),
  getBootstrap: () => requestJson<BootstrapInfo>("GET", "/api/bootstrap"),
  getStatus: () => requestJson<StudioStatus>("GET", "/api/status"),

  syncAll: (opts?: {
    source?: string;
    allow_unsigned?: boolean;
    allow_key_rotation?: boolean;
    no_vendor_check?: boolean;
  }) => requestJson<SyncResult>("POST", "/api/sync", opts ?? {}),

  rollbackAll: () => requestJson<RollbackResponse>("POST", "/api/rollback", {}),

  // Packs & Conflicts
  listPacks: () => requestJson<PackListResponse>("GET", "/api/packs"),

  subscribePack: (req: SubscribePackRequest) =>
    requestJson<SyncResult>("POST", "/api/packs/subscribe", req),

  unsubscribePack: (packRef: string, removeFiles = true) =>
    requestJson<{
      ok: boolean;
      unsubscribed: string;
      removed_dir: boolean;
      profile_compat_sha256: string;
    }>("POST", "/api/packs/unsubscribe", {
      pack_key: packRef,
      remove_files: removeFiles,
    }),

  getPackInfo: (packRef: string) =>
    requestJson<PackInfoResponse>(
      "GET",
      `/api/packs/info${buildQuery({ pack: packRef })}`
    ),

  getConflicts: (opts?: {
    source?: string;
    pack?: string;
    no_vendor_check?: boolean;
  }) =>
    requestJson<ConflictsResponse>(
      "GET",
      `/api/packs/conflicts${buildQuery({
        source: opts?.source,
        pack: opts?.pack,
        no_vendor_check: opts?.no_vendor_check,
      })}`
    ),

  setConflictPolicy: (
    policy: ConflictPolicy,
    manualOverrides?: Record<string, unknown>,
    packKey?: string
  ) =>
    requestJson<{
      ok: boolean;
      conflict_policy: ConflictPolicy;
      manual_conflict_overrides: Record<string, unknown>;
    }>("POST", "/api/packs/policy", {
      policy,
      manual_overrides: manualOverrides,
      pack_key: packKey,
    }),

  // Settings & Multi-Pack Creator Catalogs
  getSettings: () => requestJson<SettingsResponse>("GET", "/api/settings"),

  updateSettings: (patch: SettingsPatch) =>
    requestJson<SettingsResponse>("POST", "/api/settings", patch),

  fetchCreatorCatalog: (source: string) =>
    requestJson<CatalogFetchResponse>(
      "GET",
      `/api/catalog${buildQuery({ source })}`
    ),

  subscribeCatalog: (payload: CatalogSubscribeRequest) =>
    requestJson<CatalogSubscribeResponse>(
      "POST",
      "/api/catalog/subscribe",
      payload
    ),

  // Friends, Vault Invites & Trust
  listFriends: () => requestJson<FriendsListResponse>("GET", "/api/friends"),

  addFriend: (req: {
    friend_id: string;
    source: string;
    pic_url?: string;
    note?: string;
  }) =>
    requestJson<{ ok: boolean; friend_id: string; friend: FriendEntry }>(
      "POST",
      "/api/friends",
      req
    ),

  removeFriend: (friendId: string) =>
    requestJson<{ ok: boolean; removed_friend_id: string }>(
      "DELETE",
      `/api/friends/${encodeURIComponent(friendId)}`
    ),

  importFriends: (pathOrUrl: string) =>
    requestJson<{ ok: boolean; imported: string[]; count: number }>(
      "POST",
      "/api/friends/import",
      { path_or_url: pathOrUrl }
    ),

  importVaultInvite: (inviteCode: string, packKey?: string) =>
    requestJson<VaultInviteResponse>("POST", "/api/friends/vault", {
      invite_code: inviteCode,
      pack_key: packKey || undefined,
    }),

  listTrusted: () => requestJson<TrustedListResponse>("GET", "/api/trust"),

  addTrusted: (req: {
    creator_id: string;
    display_name?: string;
    note?: string;
  }) =>
    requestJson<{
      ok: boolean;
      creator_id: string;
      trusted_creator: TrustedCreatorEntry;
    }>("POST", "/api/trust", req),

  removeTrusted: (creatorId: string) =>
    requestJson<{ ok: boolean; removed_creator_id: string }>(
      "DELETE",
      `/api/trust/${encodeURIComponent(creatorId)}`
    ),

  // Match-Temp Cache
  stageMatchTemp: (req: {
    source: string;
    match_id: string;
    allow_untrusted?: boolean;
    allow_unsigned?: boolean;
    creator_id?: string;
    pack_id?: string;
    vault_invite?: string;
  }) => requestJson<Record<string, unknown>>("POST", "/api/match-temp/stage", req),

  promoteMatchTemp: (matchId: string, packKey: string) =>
    requestJson<Record<string, unknown>>("POST", "/api/match-temp/promote", {
      match_id: matchId,
      pack_key: packKey,
    }),

  purgeMatchTemp: (opts?: { match_id?: string; max_age_seconds?: number }) =>
    requestJson<Record<string, unknown>>(
      "POST",
      "/api/match-temp/purge",
      opts ?? {}
    ),

  // Room Hosting & Join-by-Code
  hostRoom: (req: HostRoomRequest) =>
    requestJson<RoomStatusResponse>("POST", "/api/room/host", req),

  stopRoom: () =>
    requestJson<{ ok: boolean; was_active: boolean }>(
      "POST",
      "/api/room/stop",
      {}
    ),

  getRoomStatus: (probePort?: number) =>
    requestJson<RoomStatusResponse>(
      "GET",
      `/api/room/status${buildQuery({ port: probePort })}`
    ),

  getRoomEndpoints: (port = 7911, tryUpnp = true) =>
    requestJson<EndpointsDiscovery>(
      "GET",
      `/api/room/endpoints${buildQuery({ port, try_upnp: tryUpnp })}`
    ),

  decodeRoomCode: (code: string) =>
    requestJson<{ ok: boolean; room: DecodedRoomPayload }>(
      "POST",
      "/api/room/decode",
      { code }
    ),

  startRoomJoinTunnel: (req: {
    ticket?: string;
    code?: string;
    listen?: string;
    no_default_relay?: boolean;
  }) => requestJson<P2PJoinTunnelStatus>("POST", "/api/room/join-tunnel", req),

  stopRoomJoinTunnel: () =>
    requestJson<{ ok: boolean; was_active: boolean; stopped: boolean }>(
      "POST",
      "/api/room/join-tunnel/stop",
      {}
    ),

  getRoomJoinTunnelStatus: () =>
    requestJson<P2PJoinTunnelStatus>("GET", "/api/room/join-tunnel/status"),

  // Creator Workspace, Cards, Visual Studio, Mechanics & Publishing
  listWorkspace: () =>
    requestJson<{
      ok: boolean;
      workspace_root: string;
      count: number;
      packs: WorkspacePackSummary[];
    }>("GET", "/api/workspace"),

  initWorkspace: (req: {
    creator_id?: string;
    pack_id: string;
    display_name?: string;
    pack_version?: string;
    source_url?: string;
    art_privacy?: string;
    art_fallback_mode?: string;
  }) => requestJson<Record<string, unknown>>("POST", "/api/workspace/init", req),

  getCreatorIdentity: () =>
    requestJson<CreatorIdentityResponse>("GET", "/api/creator/identity"),

  setWorkspaceMovedTo: (packRef: string, movedTo: string) =>
    requestJson<{ ok: boolean; pack_key: string; moved_to: string }>(
      "POST",
      `/api/workspace/${encodeURIComponent(packRef)}/moved-to`,
      { moved_to: movedTo }
    ),

  exportCreatorKey: (creatorId: string) =>
    requestJson<{ ok: boolean; creator_id: string; keypair: Record<string, unknown> }>(
      "GET",
      `/api/creator/key/export${buildQuery({ creator_id: creatorId })}`
    ),

  importCreatorKey: (creatorId: string, keypair: Record<string, unknown>) =>
    requestJson<{ ok: boolean; creator_id: string; public_key: string }>(
      "POST",
      "/api/creator/key/import",
      { creator_id: creatorId, keypair }
    ),

  getWorkspaceInfo: (packRef: string) =>
    requestJson<Record<string, unknown>>(
      "GET",
      `/api/workspace/${encodeURIComponent(packRef)}`
    ),

  buildWorkspace: (packRef: string) =>
    requestJson<Record<string, unknown>>(
      "POST",
      `/api/workspace/${encodeURIComponent(packRef)}/build`,
      {}
    ),

  refreshWorkspace: (packRef: string, noVendorCheck = false) =>
    requestJson<Record<string, unknown>>(
      "POST",
      `/api/workspace/${encodeURIComponent(packRef)}/refresh`,
      { no_vendor_check: noVendorCheck }
    ),

  getDependencyUpdates: (creatorId: string, packId: string) =>
    requestJson<DependencyUpdatesResponse>(
      "GET",
      `/api/workspace/${encodeURIComponent(creatorId)}/${encodeURIComponent(
        packId
      )}/dep-updates`
    ),

  upgradeDependencyPin: (
    creatorId: string,
    packId: string,
    depPackKey: string,
    blockId: string
  ) =>
    requestJson<UpgradeDependencyResponse>(
      "POST",
      `/api/workspace/${encodeURIComponent(creatorId)}/${encodeURIComponent(
        packId
      )}/upgrade-dep`,
      {
        pack_key: depPackKey,
        dep_pack_key: depPackKey,
        block_id: blockId,
      }
    ),

  listCards: (packRef: string) =>
    requestJson<{
      ok: boolean;
      pack_key: string;
      count: number;
      cards: CardRecord[];
    }>("GET", `/api/cards${buildQuery({ pack: packRef })}`),

  getCard: (packRef: string, passcode: number | string) =>
    requestJson<{ ok: boolean; pack_key: string; card: CardRecord }>(
      "GET",
      `/api/cards/${encodeURIComponent(String(passcode))}${buildQuery({
        pack: packRef,
      })}`
    ),

  createCard: (
    packRef: string,
    card: Partial<CardRecord>,
    luaSource?: string
  ) =>
    requestJson<{
      ok: boolean;
      pack_key: string;
      passcode: number;
      card: CardRecord;
    }>("POST", "/api/cards", {
      pack: packRef,
      card,
      lua_source: luaSource,
    }),

  updateCard: (
    packRef: string,
    passcode: number | string,
    updates: Partial<CardRecord>,
    luaSource?: string
  ) =>
    requestJson<{
      ok: boolean;
      pack_key: string;
      passcode: number;
      card: CardRecord;
    }>("PUT", `/api/cards/${encodeURIComponent(String(passcode))}`, {
      pack: packRef,
      card: updates,
      lua_source: luaSource,
    }),

  deleteCard: (packRef: string, passcode: number | string) =>
    requestJson<{ ok: boolean; deleted_passcode: number }>(
      "DELETE",
      `/api/cards/${encodeURIComponent(String(passcode))}${buildQuery({
        pack: packRef,
      })}`
    ),

  verifyCard: (req: {
    pack?: string;
    passcode?: number | string;
    card?: Partial<CardRecord>;
    lua_source?: string;
    visual_program?: Record<string, unknown>;
  }) => requestJson<Record<string, unknown>>("POST", "/api/cards/verify", req),

  importCardArt: (req: {
    pack: string;
    passcode: number | string;
    src_path?: string;
    image_base64?: string;
    filename?: string;
  }) =>
    requestJson<Record<string, unknown>>("POST", "/api/cards/import-art", req),

  renderFallbackArt: (pack: string, passcode: number | string) =>
    requestJson<Record<string, unknown>>("POST", "/api/cards/render-fallback", {
      pack,
      passcode,
    }),

  listBlocks: (opts?: {
    category?: string;
    source_pack?: string;
    pack?: string;
  }) =>
    requestJson<{ ok: boolean; count: number; blocks: BlockDescriptor[] }>(
      "GET",
      `/api/blocks${buildQuery({
        category: opts?.category,
        source_pack: opts?.source_pack,
        pack: opts?.pack,
      })}`
    ),

  createBlock: (packRef: string, block: Record<string, unknown>) =>
    requestJson<Record<string, unknown>>("POST", "/api/blocks", {
      pack: packRef,
      block,
    }),

  visualCompile: (program: Record<string, unknown>, packRef?: string) =>
    requestJson<{
      ok: boolean;
      lua: string;
      derived_blocks: BlockDescriptor[];
      syntax_errors: string[];
    }>("POST", "/api/visual/compile", {
      program,
      pack: packRef,
    }),

  visualParse: (
    luaSource: string,
    opts?: { passcode?: number; name?: string; pack?: string }
  ) =>
    requestJson<{
      ok: boolean;
      program: Record<string, unknown>;
      syntax_errors: string[];
    }>("POST", "/api/visual/parse", {
      lua_source: luaSource,
      passcode: opts?.passcode,
      name: opts?.name,
      pack: opts?.pack,
    }),

  visualRoundtrip: (opts: {
    program?: Record<string, unknown>;
    lua_source?: string;
    passcode?: number;
    name?: string;
    pack?: string;
  }) =>
    requestJson<Record<string, unknown>>("POST", "/api/visual/roundtrip", opts),

  visualToPsct: (payload: VisualToPsctRequest) =>
    requestJson<VisualToPsctResponse>("POST", "/api/visual/to-psct", payload),

  visualFromPsct: (payload: VisualFromPsctRequest) =>
    requestJson<VisualFromPsctResponse>(
      "POST",
      "/api/visual/from-psct",
      payload
    ),

  // Official Card Explorer (Learn by Example)
  searchOfficialCards: (
    params: {
      query?: string;
      card_type?: string;
      limit?: number;
      offset?: number;
      staples_only?: boolean;
    } = {}
  ) =>
    requestJson<OfficialSearchResponse>(
      "GET",
      `/api/official/search${buildQuery({
        q: params.query?.trim() || undefined,
        type:
          params.card_type && params.card_type !== "all"
            ? params.card_type
            : undefined,
        limit: params.limit,
        offset: params.offset,
        staples_only: params.staples_only ? 1 : undefined,
      })}`
    ),

  inspectOfficialCard: (passcode: number) =>
    requestJson<OfficialCardInspection>(
      "GET",
      `/api/official/card/${encodeURIComponent(String(passcode))}`
    ),

  cloneOfficialCard: (payload: {
    passcode: number;
    workspace_key: string;
    new_name?: string;
  }) =>
    requestJson<OfficialCloneResponse>("POST", "/api/official/clone", {
      passcode: payload.passcode,
      workspace_key: payload.workspace_key,
      ...(payload.new_name?.trim() ? { new_name: payload.new_name.trim() } : {}),
    }),

  listMechanics: (packRef?: string) =>
    requestJson<{
      ok: boolean;
      pack_key?: string;
      mechanics?: MechanicsDescriptor;
      count?: number;
      mechanics_by_pack?: Record<string, MechanicsDescriptor>;
    }>("GET", `/api/mechanics${buildQuery({ pack: packRef })}`),

  saveMechanics: (packRef: string, mechanics: MechanicsDescriptor) =>
    requestJson<{
      ok: boolean;
      pack_key: string;
      mechanics_path: string;
      mechanics: MechanicsDescriptor;
    }>("POST", "/api/mechanics", {
      pack: packRef,
      mechanics,
    }),

  getPublishAuth: (checkRemote = false) =>
    requestJson<PublishAuthStatus>(
      "GET",
      `/api/publish/auth${buildQuery({ check_remote: checkRemote })}`
    ),

  publishAuthStart: (opts?: PublishAuthStartRequest) =>
    requestJson<Record<string, unknown>>(
      "POST",
      "/api/publish/auth/start",
      {
        auth_mode: opts?.auth_mode ?? "oauth_app",
        client_id: opts?.client_id,
        scopes: opts?.scopes,
      }
    ),

  publishAuthPoll: (
    optsOrDeviceCode: PublishAuthPollRequest | string,
    clientId?: string,
    authMode?: "oauth_app" | "github_app"
  ) => {
    const body: PublishAuthPollRequest =
      typeof optsOrDeviceCode === "string"
        ? {
            device_code: optsOrDeviceCode,
            client_id: clientId,
            auth_mode: authMode ?? "oauth_app",
          }
        : {
            auth_mode: optsOrDeviceCode.auth_mode ?? "oauth_app",
            device_code: optsOrDeviceCode.device_code,
            client_id: optsOrDeviceCode.client_id,
          };
    return requestJson<Record<string, unknown>>(
      "POST",
      "/api/publish/auth/poll",
      body
    );
  },

  publishPat: (
    token: string,
    opts?: { validate?: boolean; granted_repos?: string[] }
  ) =>
    requestJson<PublishPatResponse>("POST", "/api/publish/auth/pat", {
      token,
      validate: opts?.validate ?? true,
      granted_repos: opts?.granted_repos,
    }),

  publishAuthLogout: () =>
    requestJson<{ ok: boolean; removed: boolean }>(
      "POST",
      "/api/publish/auth/logout",
      {}
    ),

  publishRelease: (req: {
    pack: string;
    owner?: string;
    repo_name?: string;
    tag?: string;
    pack_version?: string;
    art_privacy?: string;
    vault_repo?: string;
    token?: string;
    dry_run?: boolean;
  }) => requestJson<Record<string, unknown>>("POST", "/api/publish/release", req),

  publishVaultInvite: (req: {
    owner: string;
    vault_repo: string;
    pack_key?: string;
    read_token?: string;
  }) =>
    requestJson<{ ok: boolean; invite_code: string }>(
      "POST",
      "/api/publish/vault-invite",
      req
    ),

  // Portable Profile Bundle
  exportProfileBundle: (opts?: ExportProfileBundleOptions) =>
    requestJson<ExportProfileBundleResponse>(
      "POST",
      "/api/profile/export",
      opts ?? {}
    ),

  previewProfileBundle: (payload: PreviewProfileBundleRequest) =>
    requestJson<PreviewProfileBundleResponse>(
      "POST",
      "/api/profile/preview",
      payload
    ),

  importProfileBundle: (payload: ImportProfileBundleRequest) =>
    requestJson<ImportProfileBundleResponse>(
      "POST",
      "/api/profile/import",
      payload
    ),

  // Decks & .ydk
  listDecks: () => requestJson<DeckListResponse>("GET", "/api/decks"),

  getDeck: (deckId: string) =>
    requestJson<DeckDetailResponse>(
      "GET",
      `/api/decks/${encodeURIComponent(deckId)}`
    ),

  saveDeck: (payload: SaveDeckRequest) =>
    requestJson<DeckDetailResponse>("POST", "/api/decks", payload),

  importYdk: (payload: ImportYdkRequest) =>
    requestJson<DeckDetailResponse>("POST", "/api/decks/import-ydk", payload),

  exportYdk: (deckId: string) =>
    requestJson<ExportYdkResponse>(
      "GET",
      `/api/decks/${encodeURIComponent(deckId)}/ydk?format=json`
    ),

  deleteDeck: (deckId: string) =>
    requestJson<DeleteDeckResponse>(
      "DELETE",
      `/api/decks/${encodeURIComponent(deckId)}`
    ),

  // Companion & Cross-Play
  getCompanionStatus: () =>
    requestJson<CompanionStatusResponse>("GET", "/api/companion/status"),

  enableCompanionPairing: () =>
    requestJson<CompanionStatusResponse>("POST", "/api/companion/enable", {}),

  revokeCompanionPairing: () =>
    requestJson<CompanionRevokeResponse>("POST", "/api/companion/revoke", {}),

  joinCrossplayRoom: (payload: JoinCrossplayRoomRequest) =>
    requestJson<JoinCrossplayRoomResponse>(
      "POST",
      "/api/room/join-crossplay",
      payload
    ),
};
