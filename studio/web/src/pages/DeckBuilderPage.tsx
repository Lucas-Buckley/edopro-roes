import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpDown,
  BookOpen,
  Cpu,
  Download,
  FileUp,
  FolderPlus,
  Layers,
  Minus,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  ApiError,
  studioApi,
  type CardRecord,
  type DeckCardMetadata,
  type DeckDetail,
  type DeckSummary,
  type MechanicsDescriptor,
  type OfficialCardSummary,
  type PackSubscription,
  type WorkspacePackSummary,
} from "../api/client";
import { createArtErrorHandler, useArtUrl } from "../api/useArtUrl";
import { FieldLabel } from "../components/FieldLabel";
import { useDebugMode } from "../context/DebugModeContext";

export interface DeckBuilderPageProps {
  onPlaytestDeck?: (deckId: string) => void;
  onHostWithDeck?: (deckId: string) => void;
  onRefresh?: () => Promise<void> | void;
  notify?: (message: string, tone?: "success" | "error" | "info") => void;
}

type DeckSection = "main" | "extra" | "side";
type SearchSourceFilter = "all" | "official" | "custom";
type InspectorTab = "info" | "mechanics";

interface CatalogCard {
  passcode: number;
  name: string;
  type: number;
  atk: number;
  def: number;
  level: number;
  lscale?: number | null;
  rscale?: number | null;
  race: number;
  attribute: number;
  setcode?: number;
  limit?: number;
  effect_text: string;
  desc?: string;
  is_custom: boolean;
  source: string;
  pack_key: string | null;
  pack_display_name?: string | null;
  creator_id?: string | null;
  pack_id?: string | null;
  art_url: string | null;
  custom_type_label?: string;
  functional_classes?: string[];
  pendulum_effect?: string;
  monster_effect?: string;
  strings?: string[];
}

const DECK_ID_REGEX = /^[a-z0-9_-]{1,64}$/;
const MAX_MAIN_DECK = 60;
const MAX_EXTRA_DECK = 15;
const MAX_SIDE_DECK = 15;
const MAX_CARD_COPIES = 3;
const CUSTOM_PASSCODE_MIN = 990_000_000;
const CUSTOM_PASSCODE_MAX = 999_999_999;

const TYPE_MONSTER = 0x1;
const TYPE_SPELL = 0x2;
const TYPE_TRAP = 0x4;
const TYPE_NORMAL = 0x10;
const TYPE_EFFECT = 0x20;
const TYPE_FUSION = 0x40;
const TYPE_RITUAL = 0x80;
const TYPE_SPIRIT = 0x200;
const TYPE_UNION = 0x400;
const TYPE_GEMINI = 0x800;
const TYPE_TUNER = 0x1000;
const TYPE_SYNCHRO = 0x2000;
const TYPE_FLIP = 0x200000;
const TYPE_TOON = 0x400000;
const TYPE_XYZ = 0x800000;
const TYPE_PENDULUM = 0x1000000;
const TYPE_SPSUMMON = 0x2000000;
const TYPE_LINK = 0x4000000;
const TYPE_EXTRA = TYPE_FUSION | TYPE_SYNCHRO | TYPE_XYZ | TYPE_LINK;

const CARD_TYPE_FILTERS: Array<{ value: string; label: string }> = [
  { value: "all", label: "All Types" },
  { value: "monster", label: "Monster" },
  { value: "spell", label: "Spell" },
  { value: "trap", label: "Trap" },
  { value: "fusion", label: "Fusion" },
  { value: "synchro", label: "Synchro" },
  { value: "xyz", label: "Xyz" },
  { value: "link", label: "Link" },
  { value: "ritual", label: "Ritual" },
  { value: "pendulum", label: "Pendulum" },
];

const ATTRIBUTE_LABELS: Record<number, string> = {
  0x01: "EARTH",
  0x02: "WATER",
  0x04: "FIRE",
  0x08: "WIND",
  0x10: "LIGHT",
  0x20: "DARK",
  0x40: "DIVINE",
};

const RACE_LABELS: Record<number, string> = {
  0x1: "Warrior",
  0x2: "Spellcaster",
  0x4: "Fairy",
  0x8: "Fiend",
  0x10: "Zombie",
  0x20: "Machine",
  0x40: "Aqua",
  0x80: "Pyro",
  0x100: "Rock",
  0x200: "Winged Beast",
  0x400: "Plant",
  0x800: "Insect",
  0x1000: "Thunder",
  0x2000: "Dragon",
  0x4000: "Beast",
  0x8000: "Beast-Warrior",
  0x10000: "Dinosaur",
  0x20000: "Fish",
  0x40000: "Sea Serpent",
  0x80000: "Reptile",
  0x100000: "Psychic",
  0x200000: "Divine-Beast",
  0x400000: "Creator God",
  0x800000: "Wyrm",
  0x1000000: "Cyberse",
  0x2000000: "Illusion",
};

function sanitizeDeckId(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "")
    .slice(0, 64);
}

function isExtraDeckCard(typeVal: number): boolean {
  return (typeVal & TYPE_EXTRA) !== 0;
}

function isCustomPasscode(passcode: number): boolean {
  return passcode >= CUSTOM_PASSCODE_MIN && passcode <= CUSTOM_PASSCODE_MAX;
}

function parseIntOrHex(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isFinite(raw)) return Math.trunc(raw);
  if (typeof raw === "string") {
    const t = raw.trim();
    if (!t) return null;
    const parsed = t.toLowerCase().startsWith("0x")
      ? Number.parseInt(t, 16)
      : Number.parseInt(t, 10);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function raceValueFromDescriptor(item: Record<string, unknown>): number | null {
  if (
    typeof item.value === "number" &&
    Number.isFinite(item.value) &&
    item.value > 0
  ) {
    return item.value;
  }
  if (typeof item.hex === "string" && item.hex.trim()) {
    try {
      return Number(BigInt(item.hex.trim()));
    } catch {
      // fall through
    }
  }
  const bit = parseIntOrHex(item.bit ?? item.race_bit);
  if (bit !== null && bit >= 0 && bit <= 52) {
    return Number(1n << BigInt(bit));
  }
  return null;
}

function unpackSetcodes(raw: number | string | undefined): number[] {
  let val = 0n;
  try {
    val =
      typeof raw === "string"
        ? BigInt(raw.trim() || "0")
        : BigInt(Math.trunc(Number(raw || 0)));
  } catch {
    return [];
  }
  const out: number[] = [];
  for (const shift of [0n, 16n, 32n, 48n]) {
    const chunk = Number((val >> shift) & 0xffffn);
    if (chunk > 0 && !out.includes(chunk)) out.push(chunk);
  }
  return out;
}

function formatHex4(value: number): string {
  return `0x${Math.max(0, value).toString(16).padStart(4, "0")}`;
}

function formatAtkDef(val: number): string {
  return val < 0 ? "?" : String(val);
}

function formatFrameLabel(typeVal: number): string {
  if ((typeVal & TYPE_SPELL) !== 0) {
    if ((typeVal & 0x10000) !== 0) return "Quick-Play Spell";
    if ((typeVal & 0x40000) !== 0) return "Equip Spell";
    if ((typeVal & 0x80000) !== 0) return "Field Spell";
    if ((typeVal & 0x20000) !== 0) return "Continuous Spell";
    if ((typeVal & TYPE_RITUAL) !== 0) return "Ritual Spell";
    return "Normal Spell";
  }
  if ((typeVal & TYPE_TRAP) !== 0) {
    if ((typeVal & 0x100000) !== 0) return "Counter Trap";
    if ((typeVal & 0x20000) !== 0) return "Continuous Trap";
    return "Normal Trap";
  }
  if ((typeVal & TYPE_MONSTER) === 0 && typeVal === 0) {
    return "Card";
  }
  const parts: string[] = [];
  if ((typeVal & TYPE_FUSION) !== 0) parts.push("Fusion");
  if ((typeVal & TYPE_RITUAL) !== 0) parts.push("Ritual");
  if ((typeVal & TYPE_SYNCHRO) !== 0) parts.push("Synchro");
  if ((typeVal & TYPE_XYZ) !== 0) parts.push("Xyz");
  if ((typeVal & TYPE_LINK) !== 0) parts.push("Link");
  if ((typeVal & TYPE_PENDULUM) !== 0) parts.push("Pendulum");
  if ((typeVal & TYPE_TUNER) !== 0) parts.push("Tuner");
  if ((typeVal & TYPE_FLIP) !== 0) parts.push("Flip");
  if ((typeVal & TYPE_SPIRIT) !== 0) parts.push("Spirit");
  if ((typeVal & TYPE_UNION) !== 0) parts.push("Union");
  if ((typeVal & TYPE_GEMINI) !== 0) parts.push("Gemini");
  if ((typeVal & TYPE_TOON) !== 0) parts.push("Toon");
  if ((typeVal & TYPE_SPSUMMON) !== 0) parts.push("Special Summon");
  if ((typeVal & TYPE_EFFECT) !== 0) parts.push("Effect");
  else if ((typeVal & TYPE_NORMAL) !== 0) parts.push("Normal");
  return parts.length > 0 ? `${parts.join(" ")} Monster` : "Monster";
}

function resolveRaceName(
  raceVal: number,
  mechanics?: MechanicsDescriptor | null,
  debugMode = false
): string {
  if (!raceVal) return "";
  if (RACE_LABELS[raceVal]) return RACE_LABELS[raceVal];
  if (mechanics?.custom_races) {
    for (const item of mechanics.custom_races) {
      const val = raceValueFromDescriptor(item);
      if (val === raceVal) {
        return String(item.name || item.label || (debugMode ? `Custom Race (${raceVal})` : "Custom Type"));
      }
    }
  }
  return debugMode ? `Race 0x${raceVal.toString(16)}` : "Custom Type";
}

function matchesCardTypeFilter(typeVal: number, filter: string): boolean {
  switch (filter) {
    case "all":
      return true;
    case "monster":
      return (typeVal & TYPE_MONSTER) !== 0;
    case "spell":
      return (typeVal & TYPE_SPELL) !== 0;
    case "trap":
      return (typeVal & TYPE_TRAP) !== 0;
    case "fusion":
      return (typeVal & TYPE_FUSION) !== 0;
    case "synchro":
      return (typeVal & TYPE_SYNCHRO) !== 0;
    case "xyz":
      return (typeVal & TYPE_XYZ) !== 0;
    case "link":
      return (typeVal & TYPE_LINK) !== 0;
    case "ritual":
      return (typeVal & TYPE_RITUAL) !== 0;
    case "pendulum":
      return (typeVal & TYPE_PENDULUM) !== 0;
    default:
      return true;
  }
}

function normalizeOfficialCard(c: OfficialCardSummary): CatalogCard {
  const desc = c.effect_text || c.desc || "";
  return {
    passcode: Number(c.passcode),
    name: c.name || `Card ${c.passcode}`,
    type: Number(c.type || 0),
    atk: Number(c.atk || 0),
    def: Number(c.def || 0),
    level: Number(c.level || 0),
    lscale: c.lscale ?? null,
    rscale: c.rscale ?? null,
    race: Number(c.race || 0),
    attribute: Number(c.attribute || 0),
    setcode: c.setcode,
    effect_text: desc,
    desc,
    is_custom: false,
    source: "official",
    pack_key: null,
    pack_display_name: null,
    art_url: null,
    strings: c.strings,
  };
}

function normalizeCustomCardRecord(
  c: CardRecord,
  packKey: string,
  origin: "workspace" | "installed_pack",
  packDisplayName?: string
): CatalogCard {
  const [cid, pid] = packKey.split("/");
  const desc = String(c.effect_text || c.desc || "");
  return {
    passcode: Number(c.passcode),
    name: c.name || `Card ${c.passcode}`,
    type: Number(c.type || 0),
    atk: Number(c.atk || 0),
    def: Number(c.def || 0),
    level: Number(c.level || 0),
    lscale: c.lscale ?? null,
    rscale: c.rscale ?? null,
    race: Number(c.race || 0),
    attribute: Number(c.attribute || 0),
    setcode: c.setcode,
    limit: c.limit,
    effect_text: desc,
    desc,
    is_custom: true,
    source: origin,
    pack_key: packKey,
    pack_display_name: packDisplayName || packKey,
    creator_id: cid || null,
    pack_id: pid || null,
    art_url: `/api/art/preview/${encodeURIComponent(packKey)}/${Number(
      c.passcode
    )}.png`,
    custom_type_label:
      typeof c.custom_type_label === "string" ? c.custom_type_label : undefined,
    functional_classes: Array.isArray(c.functional_classes)
      ? c.functional_classes.map(String)
      : undefined,
    pendulum_effect:
      typeof c.pendulum_effect === "string" ? c.pendulum_effect : undefined,
    monster_effect:
      typeof c.monster_effect === "string" ? c.monster_effect : undefined,
    strings: Array.isArray(c.strings) ? c.strings.map(String) : undefined,
  };
}

function normalizeDeckMetaCard(m: DeckCardMetadata): CatalogCard {
  const desc = m.effect_text || m.desc || "";
  return {
    passcode: Number(m.passcode),
    name: m.name || `Card ${m.passcode}`,
    type: Number(m.type || 0),
    atk: Number(m.atk || 0),
    def: Number(m.def || 0),
    level: Number(m.level || 0),
    lscale: m.lscale ?? null,
    rscale: m.rscale ?? null,
    race: Number(m.race || 0),
    attribute: Number(m.attribute || 0),
    setcode: m.setcode,
    effect_text: desc,
    desc,
    is_custom: Boolean(m.is_custom) || isCustomPasscode(Number(m.passcode)),
    source: m.source || (m.is_custom ? "installed_pack" : "official"),
    pack_key: m.pack_key || null,
    creator_id: m.creator_id || null,
    pack_id: m.pack_id || null,
    art_url: m.art_url || null,
  };
}

function formatQuickStats(
  card: CatalogCard,
  mechanics?: MechanicsDescriptor | null,
  debugMode = false
): string {
  const frame = formatFrameLabel(card.type);
  if ((card.type & TYPE_MONSTER) === 0) {
    return frame;
  }
  const attr = ATTRIBUTE_LABELS[card.attribute] || "";
  const race = resolveRaceName(card.race, mechanics, debugMode);
  const isLink = (card.type & TYPE_LINK) !== 0;
  const isXyz = (card.type & TYPE_XYZ) !== 0;
  const lv = isLink
    ? `LINK-${card.level}`
    : isXyz
      ? `Rank ${card.level}`
      : `Lv ${card.level}`;
  const stats = isLink
    ? `${formatAtkDef(card.atk)} ATK`
    : `${formatAtkDef(card.atk)}/${formatAtkDef(card.def)}`;
  return [card.custom_type_label || frame, attr, race, lv, stats]
    .filter(Boolean)
    .join(" · ");
}

function getCardSortWeight(card?: CatalogCard | null): [number, number, string, number] {
  if (!card) return [9, 0, "", 0];
  const t = card.type;
  let group = 0; // Monster
  if ((t & TYPE_SPELL) !== 0) group = 1;
  else if ((t & TYPE_TRAP) !== 0) group = 2;
  const levelKey = group === 0 ? -card.level : 0;
  return [group, levelKey, card.name.toLowerCase(), card.passcode];
}

function CardArtwork({
  card,
  passcode,
  size = "small",
  className,
  alt,
}: {
  card?: Partial<CatalogCard> | null;
  passcode: number;
  size?: "small" | "full";
  className?: string;
  alt?: string;
}): JSX.Element {
  const isCustom = Boolean(card?.is_custom) || isCustomPasscode(passcode);
  const pathOrEndpoint = isCustom
    ? card?.pack_key || card?.art_url || null
    : null;
  const src = useArtUrl(pathOrEndpoint, passcode, {
    size,
    fallback: true,
  });
  const onError = createArtErrorHandler({
    pathOrEndpoint,
    officialCode: passcode,
    packRef: card?.pack_key ?? null,
  });

  return (
    <img
      src={src}
      onError={onError}
      alt={alt || card?.name || `Card ${passcode}`}
      className={className}
      loading="lazy"
    />
  );
}

export function DeckBuilderPage({
  onPlaytestDeck,
  onHostWithDeck,
  onRefresh,
  notify,
}: DeckBuilderPageProps): JSX.Element {
  const { debugMode } = useDebugMode();
  const [inlineToast, setInlineToast] = useState<{
    tone: "success" | "error" | "info";
    message: string;
  } | null>(null);

  const emitNotify = useCallback(
    (message: string, tone: "success" | "error" | "info" = "info") => {
      if (notify) {
        notify(message, tone);
      } else {
        setInlineToast({ tone, message });
        window.setTimeout(() => setInlineToast(null), 5000);
      }
    },
    [notify]
  );

  // Saved Decks & Active Deck State
  const [decks, setDecks] = useState<DeckSummary[]>([]);
  const [loadingDecks, setLoadingDecks] = useState(true);
  const [activeDeckId, setActiveDeckId] = useState<string>("");
  const [activeDeckMeta, setActiveDeckMeta] = useState<DeckDetail | null>(null);
  const [deckName, setDeckName] = useState<string>("");
  const [mainCards, setMainCards] = useState<number[]>([]);
  const [extraCards, setExtraCards] = useState<number[]>([]);
  const [sideCards, setSideCards] = useState<number[]>([]);
  const [deckWarnings, setDeckWarnings] = useState<string[]>([]);
  const [dirty, setDirty] = useState(false);
  const [savingDeck, setSavingDeck] = useState(false);
  const [exportingDeck, setExportingDeck] = useState(false);
  const [deletingDeck, setDeletingDeck] = useState(false);

  // Card Metadata Cache (deck cards + custom catalog + official search hits)
  const [cardCache, setCardCache] = useState<Record<number, CatalogCard>>({});
  const [customCards, setCustomCards] = useState<CatalogCard[]>([]);
  const [mechanicsByPack, setMechanicsByPack] = useState<
    Record<string, MechanicsDescriptor>
  >({});
  const [loadingCustomCatalog, setLoadingCustomCatalog] = useState(false);

  // Search Panel State
  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [searchSource, setSearchSource] = useState<SearchSourceFilter>("all");
  const [cardTypeFilter, setCardTypeFilter] = useState("all");
  const [customPackFilter, setCustomPackFilter] = useState("all");
  const [officialAvailable, setOfficialAvailable] = useState(true);
  const [officialTotal, setOfficialTotal] = useState(0);
  const [officialItems, setOfficialItems] = useState<CatalogCard[]>([]);
  const [searchingOfficial, setSearchingOfficial] = useState(false);
  const [loadingMoreOfficial, setLoadingMoreOfficial] = useState(false);
  const [officialError, setOfficialError] = useState<string | null>(null);

  // Inspector State
  const [selectedCard, setSelectedCard] = useState<CatalogCard | null>(null);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("info");
  const [fetchingOfficialInspect, setFetchingOfficialInspect] = useState(false);

  // Modals: New Deck, Import .ydk, Delete Confirm
  const [newDeckModalOpen, setNewDeckModalOpen] = useState(false);
  const [newDeckIdInput, setNewDeckIdInput] = useState("");
  const [newDeckNameInput, setNewDeckNameInput] = useState("");
  const [newDeckIdTouched, setNewDeckIdTouched] = useState(false);
  const [creatingDeck, setCreatingDeck] = useState(false);

  const [importModalOpen, setImportModalOpen] = useState(false);
  const [importDeckNameInput, setImportDeckNameInput] = useState("");
  const [importDeckIdInput, setImportDeckIdInput] = useState("");
  const [importDeckIdTouched, setImportDeckIdTouched] = useState(false);
  const [importYdkText, setImportYdkText] = useState("");
  const [importingYdk, setImportingYdk] = useState(false);

  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);

  const searchEpochRef = useRef(0);
  const activeDeckIdRef = useRef(activeDeckId);
  activeDeckIdRef.current = activeDeckId;

  const mergeCardCache = useCallback((cards: CatalogCard[]) => {
    if (cards.length === 0) return;
    setCardCache((prev) => {
      const next = { ...prev };
      for (const card of cards) {
        const existing = next[card.passcode];
        // Prefer richer custom/workspace metadata over stub fallback
        if (!existing || (card.is_custom && !existing.is_custom) || card.name !== `Card ${card.passcode}`) {
          next[card.passcode] = { ...existing, ...card };
        }
      }
      return next;
    });
  }, []);

  const loadCustomCatalog = useCallback(async () => {
    setLoadingCustomCatalog(true);
    try {
      const [wsRes, packsRes, mechRes] = await Promise.all([
        studioApi.listWorkspace().catch(() => ({ ok: true, workspace_root: "", count: 0, packs: [] as WorkspacePackSummary[] })),
        studioApi.listPacks().catch(() => ({ ok: true, profile: "", profile_compat_sha256: "", conflict_policy: "auto_remap" as const, count: 0, packs: [] as PackSubscription[] })),
        studioApi.listMechanics().catch(() => null),
      ]);

      const nextMechanics: Record<string, MechanicsDescriptor> = {};
      if (mechRes?.mechanics_by_pack) {
        for (const [key, val] of Object.entries(mechRes.mechanics_by_pack)) {
          const cleanKey = key.replace(/^workspace:/, "");
          nextMechanics[cleanKey] = val;
        }
      }

      const wsPacks = wsRes.packs || [];
      const subPacks = packsRes.packs || [];

      const [wsDetails, subDetails] = await Promise.all([
        Promise.allSettled(
          wsPacks.map((wp) => studioApi.getWorkspaceInfo(wp.pack_key))
        ),
        Promise.allSettled(
          subPacks.map((sp) => studioApi.getPackInfo(sp.pack_key))
        ),
      ]);

      const collectedByCode = new Map<number, CatalogCard>();

      wsDetails.forEach((result, idx) => {
        if (result.status !== "fulfilled") return;
        const wp = wsPacks[idx];
        const info = result.value;
        const pkey = String(info.pack_key || wp.pack_key);
        if (info.mechanics && typeof info.mechanics === "object") {
          nextMechanics[pkey] = info.mechanics as MechanicsDescriptor;
        }
        const rawCards = Array.isArray(info.cards)
          ? (info.cards as CardRecord[])
          : [];
        for (const raw of rawCards) {
          const norm = normalizeCustomCardRecord(
            raw,
            pkey,
            "workspace",
            wp.display_name || pkey
          );
          collectedByCode.set(norm.passcode, norm);
        }
      });

      subDetails.forEach((result, idx) => {
        if (result.status !== "fulfilled") return;
        const sp = subPacks[idx];
        const info = result.value;
        const pkey = String(info.pack_key || sp.pack_key);
        if (info.mechanics && !nextMechanics[pkey]) {
          nextMechanics[pkey] = info.mechanics;
        }
        const rawCards = Array.isArray(info.cards) ? info.cards : [];
        for (const raw of rawCards) {
          const norm = normalizeCustomCardRecord(
            raw,
            pkey,
            "installed_pack",
            sp.display_name || pkey
          );
          if (!collectedByCode.has(norm.passcode)) {
            collectedByCode.set(norm.passcode, norm);
          }
        }
      });

      const list = Array.from(collectedByCode.values()).sort((a, b) =>
        a.name.localeCompare(b.name)
      );
      setCustomCards(list);
      setMechanicsByPack((prev) => ({ ...prev, ...nextMechanics }));
      mergeCardCache(list);
    } finally {
      setLoadingCustomCatalog(false);
    }
  }, [mergeCardCache]);

  const applyDeckDetail = useCallback(
    (detail: DeckDetail) => {
      setActiveDeckId(detail.id);
      setActiveDeckMeta(detail);
      setDeckName(detail.name || detail.id);
      setMainCards(Array.isArray(detail.main) ? detail.main.map(Number) : []);
      setExtraCards(Array.isArray(detail.extra) ? detail.extra.map(Number) : []);
      setSideCards(Array.isArray(detail.side) ? detail.side.map(Number) : []);
      setDeckWarnings(Array.isArray(detail.warnings) ? detail.warnings : []);
      setDirty(false);

      const metas = Object.values(detail.cards || {}).map(normalizeDeckMetaCard);
      mergeCardCache(metas);
    },
    [mergeCardCache]
  );

  const loadDeckById = useCallback(
    async (deckId: string) => {
      if (!deckId) {
        setActiveDeckId("");
        setActiveDeckMeta(null);
        return;
      }
      try {
        const res = await studioApi.getDeck(deckId);
        applyDeckDetail(res.deck);
      } catch (err) {
        emitNotify(
          err instanceof Error ? err.message : `Failed to load deck ${deckId}`,
          "error"
        );
      }
    },
    [applyDeckDetail, emitNotify]
  );

  const loadDecksList = useCallback(
    async (preferDeckId?: string) => {
      setLoadingDecks(true);
      try {
        const res = await studioApi.listDecks();
        const nextDecks = res.decks || [];
        setDecks(nextDecks);
        const targetId =
          preferDeckId && nextDecks.some((d) => d.id === preferDeckId)
            ? preferDeckId
            : activeDeckIdRef.current &&
                nextDecks.some((d) => d.id === activeDeckIdRef.current)
              ? activeDeckIdRef.current
              : nextDecks[0]?.id || "";
        if (targetId) {
          await loadDeckById(targetId);
        } else {
          setActiveDeckId("");
          setActiveDeckMeta(null);
          setDeckName("");
          setMainCards([]);
          setExtraCards([]);
          setSideCards([]);
          setDeckWarnings([]);
          setDirty(false);
        }
      } catch (err) {
        emitNotify(
          err instanceof Error ? err.message : "Failed to load saved decks",
          "error"
        );
      } finally {
        setLoadingDecks(false);
      }
    },
    [emitNotify, loadDeckById]
  );

  useEffect(() => {
    void loadDecksList();
    void loadCustomCatalog();
  }, [loadDecksList, loadCustomCatalog]);

  // Debounce search query
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchQuery);
    }, 240);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  const fetchOfficialCards = useCallback(
    async (opts: { offset: number; append: boolean }) => {
      if (searchSource === "custom") return;
      const epoch = ++searchEpochRef.current;
      if (opts.append) {
        setLoadingMoreOfficial(true);
      } else {
        setSearchingOfficial(true);
      }
      setOfficialError(null);
      try {
        const res = await studioApi.searchOfficialCards({
          query: debouncedQuery,
          card_type: cardTypeFilter,
          limit: 40,
          offset: opts.offset,
        });
        if (epoch !== searchEpochRef.current) return;
        setOfficialAvailable(Boolean(res.available));
        setOfficialTotal(res.total || 0);
        const sourceItems =
          (res.items || []).length > 0 || debouncedQuery.trim() || cardTypeFilter !== "all"
            ? res.items || []
            : res.staples || [];
        const normalized = sourceItems.map(normalizeOfficialCard);
        mergeCardCache(normalized);
        setOfficialItems((prev) =>
          opts.append ? [...prev, ...normalized] : normalized
        );
      } catch (err) {
        if (epoch !== searchEpochRef.current) return;
        setOfficialError(
          err instanceof Error ? err.message : "Failed to search official cards"
        );
      } finally {
        if (epoch === searchEpochRef.current) {
          setSearchingOfficial(false);
          setLoadingMoreOfficial(false);
        }
      }
    },
    [cardTypeFilter, debouncedQuery, mergeCardCache, searchSource]
  );

  useEffect(() => {
    if (searchSource === "custom") return;
    void fetchOfficialCards({ offset: 0, append: false });
  }, [fetchOfficialCards, searchSource]);

  const customPackChoices = useMemo(() => {
    const map = new Map<string, string>();
    for (const c of customCards) {
      if (c.pack_key) {
        map.set(c.pack_key, c.pack_display_name || c.pack_key);
      }
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [customCards]);

  const filteredCustomCards = useMemo(() => {
    if (searchSource === "official") return [];
    const q = debouncedQuery.trim().toLowerCase();
    return customCards.filter((card) => {
      if (customPackFilter !== "all" && card.pack_key !== customPackFilter) {
        return false;
      }
      if (!matchesCardTypeFilter(card.type, cardTypeFilter)) {
        return false;
      }
      if (!q) return true;
      return (
        card.name.toLowerCase().includes(q) ||
        String(card.passcode).includes(q) ||
        card.effect_text.toLowerCase().includes(q) ||
        (card.pack_key || "").toLowerCase().includes(q) ||
        (card.custom_type_label || "").toLowerCase().includes(q)
      );
    });
  }, [cardTypeFilter, customCards, customPackFilter, debouncedQuery, searchSource]);

  const visibleSearchResults = useMemo(() => {
    if (searchSource === "custom") return filteredCustomCards;
    if (searchSource === "official") return officialItems;
    // "all": show matching custom cards first (deduplicated by passcode), then official cards
    const seen = new Set<number>();
    const merged: CatalogCard[] = [];
    for (const c of filteredCustomCards) {
      if (!seen.has(c.passcode)) {
        seen.add(c.passcode);
        merged.push(c);
      }
    }
    for (const o of officialItems) {
      if (!seen.has(o.passcode)) {
        seen.add(o.passcode);
        merged.push(o);
      }
    }
    return merged;
  }, [filteredCustomCards, officialItems, searchSource]);

  const resolveCard = useCallback(
    (passcode: number): CatalogCard => {
      const cached = cardCache[passcode];
      if (cached) return cached;
      const custom = isCustomPasscode(passcode);
      return {
        passcode,
        name: `Card ${passcode}`,
        type: 0,
        atk: 0,
        def: 0,
        level: 0,
        race: 0,
        attribute: 0,
        effect_text: "",
        is_custom: custom,
        source: custom ? "custom" : "official",
        pack_key: null,
        art_url: null,
      };
    },
    [cardCache]
  );

  // Total copies across Main + Extra + Side
  const copyCountByCode = useMemo(() => {
    const counts = new Map<number, number>();
    for (const code of [...mainCards, ...extraCards, ...sideCards]) {
      counts.set(code, (counts.get(code) ?? 0) + 1);
    }
    return counts;
  }, [extraCards, mainCards, sideCards]);

  const packDisplayNameByKey = useMemo(() => {
    const map: Record<string, string> = {};
    for (const c of customCards) {
      if (c.pack_key && c.pack_display_name) {
        map[c.pack_key] = c.pack_display_name;
      }
    }
    for (const cp of activeDeckMeta?.custom_packs ?? []) {
      if (cp.pack_key && !map[cp.pack_key]) {
        map[cp.pack_key] = cp.pack_id || cp.pack_key;
      }
    }
    return map;
  }, [activeDeckMeta, customCards]);

  // Live Custom-Card Guard computation
  const customGuard = useMemo(() => {
    const allCodes = [...mainCards, ...extraCards, ...sideCards];
    const packIds = new Set<string>();
    let hasCustom = false;
    let unresolvedCustomCount = 0;

    for (const code of allCodes) {
      const meta = cardCache[code];
      if (meta?.is_custom || isCustomPasscode(code)) {
        hasCustom = true;
        if (meta?.pack_key) {
          packIds.add(meta.pack_key);
        } else {
          unresolvedCustomCount += 1;
        }
      }
    }

    // Include any server-reported pack_ids if still matching cards in deck
    if (activeDeckMeta?.custom_packs) {
      const codeSet = new Set(allCodes);
      for (const cp of activeDeckMeta.custom_packs) {
        if (cp.pack_key && cp.passcodes.some((p) => codeSet.has(p))) {
          hasCustom = true;
          packIds.add(cp.pack_key);
        }
      }
    }

    return {
      hasCustom,
      customPackIds: Array.from(packIds).sort(),
      unresolvedCustomCount,
    };
  }, [activeDeckMeta, cardCache, extraCards, mainCards, sideCards]);

  const handleInspectCard = useCallback((card: CatalogCard) => {
    setSelectedCard(card);
    if (!card.is_custom && !isCustomPasscode(card.passcode)) {
      setInspectorTab("info");
    }
  }, []);

  const handleInspectPasscode = useCallback(
    (passcode: number) => {
      handleInspectCard(resolveCard(passcode));
    },
    [handleInspectCard, resolveCard]
  );

  const handleAddCard = useCallback(
    (card: CatalogCard, targetSection?: DeckSection) => {
      mergeCardCache([card]);
      const currentTotal = copyCountByCode.get(card.passcode) ?? 0;
      if (currentTotal >= MAX_CARD_COPIES) {
        emitNotify(
          `Maximum ${MAX_CARD_COPIES} copies of "${card.name}" allowed across Main, Extra, and Side decks.`,
          "info"
        );
        return;
      }

      const isExtraMonster = isExtraDeckCard(card.type);
      const section: DeckSection =
        targetSection ?? (isExtraMonster ? "extra" : "main");

      if (section === "main") {
        if (isExtraMonster) {
          emitNotify(
            `"${card.name}" is an Extra Deck monster and belongs in Extra or Side Deck.`,
            "info"
          );
          return;
        }
        if (mainCards.length >= MAX_MAIN_DECK) {
          emitNotify(
            `Main Deck is full (${MAX_MAIN_DECK}/${MAX_MAIN_DECK} cards).`,
            "error"
          );
          return;
        }
        setMainCards((prev) => [...prev, card.passcode]);
        setDirty(true);
      } else if (section === "extra") {
        if (card.type !== 0 && !isExtraMonster) {
          emitNotify(
            `Only Fusion, Synchro, Xyz, and Link monsters can be added to the Extra Deck.`,
            "info"
          );
          return;
        }
        if (extraCards.length >= MAX_EXTRA_DECK) {
          emitNotify(
            `Extra Deck is full (${MAX_EXTRA_DECK}/${MAX_EXTRA_DECK} cards).`,
            "error"
          );
          return;
        }
        setExtraCards((prev) => [...prev, card.passcode]);
        setDirty(true);
      } else {
        if (sideCards.length >= MAX_SIDE_DECK) {
          emitNotify(
            `Side Deck is full (${MAX_SIDE_DECK}/${MAX_SIDE_DECK} cards).`,
            "error"
          );
          return;
        }
        setSideCards((prev) => [...prev, card.passcode]);
        setDirty(true);
      }
    },
    [
      copyCountByCode,
      emitNotify,
      extraCards.length,
      mainCards.length,
      mergeCardCache,
      sideCards.length,
    ]
  );

  const handleRemoveAtIndex = useCallback(
    (section: DeckSection, index: number) => {
      if (section === "main") {
        setMainCards((prev) => prev.filter((_, idx) => idx !== index));
      } else if (section === "extra") {
        setExtraCards((prev) => prev.filter((_, idx) => idx !== index));
      } else {
        setSideCards((prev) => prev.filter((_, idx) => idx !== index));
      }
      setDirty(true);
    },
    []
  );

  const handleSortDeck = useCallback(() => {
    const cmp = (a: number, b: number) => {
      const wa = getCardSortWeight(cardCache[a]);
      const wb = getCardSortWeight(cardCache[b]);
      if (wa[0] !== wb[0]) return wa[0] - wb[0];
      if (wa[1] !== wb[1]) return wa[1] - wb[1];
      const nameCmp = wa[2].localeCompare(wb[2]);
      if (nameCmp !== 0) return nameCmp;
      return wa[3] - wb[3];
    };
    setMainCards((prev) => [...prev].sort(cmp));
    setExtraCards((prev) => [...prev].sort(cmp));
    setSideCards((prev) => [...prev].sort(cmp));
    setDirty(true);
  }, [cardCache]);

  const persistDeck = useCallback(
    async (overrideId?: string): Promise<DeckDetail | null> => {
      const targetId = (overrideId || activeDeckId).trim();
      if (!targetId) {
        setNewDeckModalOpen(true);
        emitNotify(
          debugMode
            ? "Choose a safe Deck ID first to save this deck."
            : "Name your new deck first to save it.",
          "info"
        );
        return null;
      }
      if (!DECK_ID_REGEX.test(targetId)) {
        emitNotify(
          "Deck ID must match ^[a-z0-9_-]{1,64}$ (lowercase letters, digits, '-' or '_').",
          "error"
        );
        return null;
      }
      setSavingDeck(true);
      try {
        const res = await studioApi.saveDeck({
          id: targetId,
          main: mainCards,
          extra: extraCards,
          side: sideCards,
          name: deckName.trim() || targetId,
        });
        applyDeckDetail(res.deck);
        await loadDecksList(res.deck.id);
        await onRefresh?.();
        emitNotify(
          debugMode
            ? `Saved deck "${res.deck.name}" (${res.deck.id}).`
            : `Saved deck "${res.deck.name}".`,
          "success"
        );
        return res.deck;
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
              ? err.message
              : "Failed to save deck";
        emitNotify(msg, "error");
        return null;
      } finally {
        setSavingDeck(false);
      }
    },
    [
      activeDeckId,
      applyDeckDetail,
      debugMode,
      deckName,
      emitNotify,
      extraCards,
      loadDecksList,
      mainCards,
      onRefresh,
      sideCards,
    ]
  );

  const handleCreateDeckSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = newDeckNameInput.trim();
    const derivedId =
      sanitizeDeckId(trimmedName) ||
      (trimmedName ? `deck-${Date.now().toString(36)}` : "");
    const safeId = debugMode
      ? newDeckIdInput.trim()
      : newDeckIdInput.trim() || derivedId;
    if (!DECK_ID_REGEX.test(safeId)) {
      emitNotify(
        debugMode
          ? "Deck ID must be 1-64 characters: lowercase letters, digits, '-' or '_'."
          : "Enter a deck name first.",
        "error"
      );
      return;
    }
    setCreatingDeck(true);
    try {
      const res = await studioApi.saveDeck({
        id: safeId,
        main: [],
        extra: [],
        side: [],
        name: trimmedName || safeId,
      });
      setNewDeckModalOpen(false);
      setNewDeckIdInput("");
      setNewDeckNameInput("");
      setNewDeckIdTouched(false);
      applyDeckDetail(res.deck);
      await loadDecksList(res.deck.id);
      await onRefresh?.();
      emitNotify(
        `Created new deck "${res.deck.name || res.deck.id}".`,
        "success"
      );
    } catch (err) {
      emitNotify(
        err instanceof Error ? err.message : "Failed to create deck",
        "error"
      );
    } finally {
      setCreatingDeck(false);
    }
  };

  const handleDeleteDeck = async () => {
    if (!activeDeckId) return;
    setDeletingDeck(true);
    try {
      const deletedLabel = debugMode
        ? activeDeckId
        : deckName || activeDeckMeta?.name || activeDeckId;
      await studioApi.deleteDeck(activeDeckId);
      setDeleteConfirmOpen(false);
      await loadDecksList();
      await onRefresh?.();
      emitNotify(`Deleted deck "${deletedLabel}".`, "success");
    } catch (err) {
      emitNotify(
        err instanceof Error ? err.message : "Failed to delete deck",
        "error"
      );
    } finally {
      setDeletingDeck(false);
    }
  };

  const handleExportYdk = async () => {
    if (!activeDeckId) {
      emitNotify("Create or select a saved deck before exporting .ydk.", "info");
      return;
    }
    setExportingDeck(true);
    try {
      if (dirty) {
        const saved = await persistDeck(activeDeckId);
        if (!saved) return;
      }
      const res = await studioApi.exportYdk(activeDeckId);
      const blob = new Blob([res.ydk], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${res.id || activeDeckId}.ydk`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      emitNotify(`Exported ${res.id || activeDeckId}.ydk`, "success");
    } catch (err) {
      emitNotify(
        err instanceof Error ? err.message : "Failed to export .ydk",
        "error"
      );
    } finally {
      setExportingDeck(false);
    }
  };

  const handleYdkFilePick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      setImportYdkText(text);
      const stem = file.name.replace(/\.[^.]+$/, "");
      if (!importDeckNameInput.trim() && stem) {
        setImportDeckNameInput(stem);
      }
      if (!importDeckIdTouched && !importDeckIdInput.trim()) {
        setImportDeckIdInput(sanitizeDeckId(stem) || "imported-deck");
      }
    } catch {
      emitNotify("Could not read selected .ydk file.", "error");
    } finally {
      e.target.value = "";
    }
  };

  const handleImportYdkSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedName = importDeckNameInput.trim();
    const derivedId =
      sanitizeDeckId(trimmedName) ||
      importDeckIdInput.trim() ||
      `imported-deck-${Date.now().toString(36)}`;
    const safeId = debugMode ? importDeckIdInput.trim() : derivedId;
    if (!DECK_ID_REGEX.test(safeId)) {
      emitNotify(
        "Target Deck ID must match ^[a-z0-9_-]{1,64}$ (lowercase, digits, '-', '_').",
        "error"
      );
      return;
    }
    if (!importYdkText.trim()) {
      emitNotify("Paste .ydk contents or choose a .ydk file to import.", "error");
      return;
    }
    setImportingYdk(true);
    try {
      const res = await studioApi.importYdk({
        id: safeId,
        ydk_text: importYdkText,
      });
      let finalDeck = res.deck;
      if (trimmedName && trimmedName !== res.deck.name) {
        const renamed = await studioApi
          .saveDeck({
            id: res.deck.id,
            main: res.deck.main,
            extra: res.deck.extra,
            side: res.deck.side,
            name: trimmedName,
          })
          .catch(() => null);
        if (renamed?.deck) {
          finalDeck = renamed.deck;
        }
      }
      setImportModalOpen(false);
      setImportDeckNameInput("");
      setImportDeckIdInput("");
      setImportDeckIdTouched(false);
      setImportYdkText("");
      applyDeckDetail(finalDeck);
      await loadDecksList(finalDeck.id);
      await onRefresh?.();
      const warnCount = finalDeck.warnings?.length || 0;
      const deckLabel = debugMode ? finalDeck.id : finalDeck.name || finalDeck.id;
      emitNotify(
        warnCount > 0
          ? `Imported "${deckLabel}" with ${warnCount} warning(s).`
          : `Imported "${deckLabel}" (${finalDeck.main_count}/${finalDeck.extra_count}/${finalDeck.side_count}).`,
        warnCount > 0 ? "info" : "success"
      );
    } catch (err) {
      emitNotify(
        err instanceof Error ? err.message : "Failed to import .ydk",
        "error"
      );
    } finally {
      setImportingYdk(false);
    }
  };

  const handleLaunchDeckAction = async (
    action: "playtest" | "host"
  ) => {
    if (!activeDeckId) {
      emitNotify("Save or select a deck first.", "info");
      setNewDeckModalOpen(true);
      return;
    }
    if (dirty) {
      const saved = await persistDeck(activeDeckId);
      if (!saved) return;
    }
    if (action === "playtest") {
      if (onPlaytestDeck) {
        onPlaytestDeck(activeDeckId);
      } else {
        emitNotify(`Ready to playtest deck "${activeDeckId}".`, "info");
      }
    } else {
      if (onHostWithDeck) {
        onHostWithDeck(activeDeckId);
      } else {
        emitNotify(`Ready to host duel with deck "${activeDeckId}".`, "info");
      }
    }
  };

  const handleFetchOfficialDetails = async (passcode: number) => {
    setFetchingOfficialInspect(true);
    try {
      const res = await studioApi.inspectOfficialCard(passcode);
      const norm = normalizeOfficialCard(res.card);
      mergeCardCache([norm]);
      setSelectedCard(norm);
    } catch (err) {
      emitNotify(
        err instanceof Error ? err.message : "Could not fetch official card metadata",
        "error"
      );
    } finally {
      setFetchingOfficialInspect(false);
    }
  };

  // Inspector derived custom mechanics
  const selectedMechanics: MechanicsDescriptor | null = useMemo(() => {
    if (!selectedCard?.pack_key) return null;
    return mechanicsByPack[selectedCard.pack_key] ?? null;
  }, [mechanicsByPack, selectedCard]);

  const selectedIsCustom = Boolean(
    selectedCard &&
      (selectedCard.is_custom || isCustomPasscode(selectedCard.passcode))
  );

  const activeInspectorTab: InspectorTab =
    inspectorTab === "mechanics" && !selectedIsCustom ? "info" : inspectorTab;

  const selectedCustomSetcodes = useMemo(() => {
    if (!selectedCard?.setcode) return [];
    const chunks = unpackSetcodes(selectedCard.setcode);
    const mechSetcodes = selectedMechanics?.custom_setcodes || [];
    return chunks.map((code) => {
      const match = mechSetcodes.find(
        (item) => parseIntOrHex(item.value ?? item.hex ?? item.setcode) === code
      );
      return {
        code,
        hex: formatHex4(code),
        name: match ? String(match.name || match.label || "") : "",
        summary: match ? String(match.summary || match.description || "") : "",
      };
    });
  }, [selectedCard, selectedMechanics]);

  const selectedCustomRace = useMemo(() => {
    if (!selectedCard?.race || !selectedMechanics?.custom_races) return null;
    for (const item of selectedMechanics.custom_races) {
      if (raceValueFromDescriptor(item) === selectedCard.race) {
        return item;
      }
    }
    return null;
  }, [selectedCard, selectedMechanics]);

  const selectedCopyCount = selectedCard
    ? copyCountByCode.get(selectedCard.passcode) ?? 0
    : 0;

  return (
    <div className="db-page">
      <style>{DECK_BUILDER_CSS}</style>

      {/* Page Header */}
      <header className="page-header">
        <div>
          <h1 className="page-title">
            <Layers size={22} color="var(--accent-amber)" />
            <span>Deck Builder</span>
          </h1>
          <p className="page-subtitle">
            {debugMode ? (
              <>
                Build hybrid decks with official Yu-Gi-Oh! cards and custom pack
                cards, import or export <span className="mono">.ydk</span> files,
                inspect custom mechanics, and launch straight into playtest or
                friend rooms.
              </>
            ) : (
              "Build decks with official Yu-Gi-Oh! and custom cards, import or export deck files, and launch into playtest or friend rooms."
            )}
          </p>
        </div>

        <div className="header-actions">
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => {
              void loadDecksList(activeDeckId);
              void loadCustomCatalog();
            }}
            disabled={loadingDecks || loadingCustomCatalog}
            title="Reload decks and card catalog"
          >
            <RefreshCw
              size={14}
              className={loadingDecks || loadingCustomCatalog ? "spin" : ""}
            />
            <span>Refresh</span>
          </button>

          <button
            type="button"
            className="btn btn-primary"
            disabled={savingDeck}
            onClick={() => void persistDeck()}
          >
            <Save size={14} />
            <span>
              {savingDeck ? "Saving..." : dirty ? "Save Deck *" : "Save Deck"}
            </span>
          </button>

          <button
            type="button"
            className="btn"
            disabled={exportingDeck || !activeDeckId}
            onClick={() => void handleExportYdk()}
          >
            <Download size={14} />
            <span>Export .ydk</span>
          </button>

          <button
            type="button"
            className="btn btn-cyan"
            onClick={() => void handleLaunchDeckAction("playtest")}
          >
            <Play size={14} />
            <span>Playtest Deck</span>
          </button>

          <button
            type="button"
            className="btn btn-cyan"
            onClick={() => void handleLaunchDeckAction("host")}
          >
            <Radio size={14} />
            <span>Duel Friend with Deck</span>
          </button>
        </div>
      </header>

      {/* Fallback Toast Banner when parent does not supply notify */}
      {inlineToast ? (
        <div
          className={`callout ${
            inlineToast.tone === "success"
              ? "callout-emerald"
              : inlineToast.tone === "error"
                ? "callout-rose"
                : "callout-cyan"
          }`}
          style={{ marginBottom: 14, justifyContent: "space-between" }}
        >
          <span>{inlineToast.message}</span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setInlineToast(null)}
            aria-label="Dismiss notification"
            style={{ padding: "2px 5px" }}
          >
            <X size={13} />
          </button>
        </div>
      ) : null}

      {/* Deck Selector Bar */}
      <section className="toolbar-strip db-selector-bar" aria-label="Deck selector and file operations">
        <div className="db-selector-left">
          <div className="db-inline-field">
            <FieldLabel
              htmlFor="db-deck-select"
              label="Saved Deck"
              tooltip="Choose one of your saved decks to view or edit."
            />
            <select
              id="db-deck-select"
              className="select"
              style={{ minWidth: 230 }}
              value={activeDeckId}
              onChange={(e) => void loadDeckById(e.target.value)}
              aria-label="Select saved deck"
            >
              {decks.length === 0 ? (
                <option value="">No saved decks yet</option>
              ) : null}
              {decks.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                  {debugMode ? ` (${d.id})` : ""} · {d.main_count}/{d.extra_count}/
                  {d.side_count}
                  {d.has_custom_cards ? " [Custom]" : ""}
                </option>
              ))}
            </select>
          </div>

          <div className="db-inline-field db-name-field">
            <FieldLabel
              htmlFor="db-deck-name-input"
              label="Deck Name"
              tooltip="Friendly display name shown in your deck list and duel rooms."
            />
            <input
              id="db-deck-name-input"
              type="text"
              className="input"
              value={deckName}
              onChange={(e) => {
                setDeckName(e.target.value);
                setDirty(true);
              }}
              placeholder="Enter deck display name..."
              aria-label="Deck display name"
            />
          </div>

          {activeDeckId ? (
            debugMode ? (
              <span className="badge mono" title="Deck file ID">
                {activeDeckId}.ydk
              </span>
            ) : null
          ) : (
            <span className="badge badge-amber">Unsaved Draft</span>
          )}
        </div>

        <div className="toolbar-group">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => {
              setNewDeckIdInput("");
              setNewDeckNameInput("");
              setNewDeckIdTouched(false);
              setNewDeckModalOpen(true);
            }}
          >
            <FolderPlus size={14} />
            <span>+ New Deck</span>
          </button>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setImportDeckNameInput("");
              setImportDeckIdInput(activeDeckId || "");
              setImportDeckIdTouched(false);
              setImportModalOpen(true);
            }}
          >
            <FileUp size={14} />
            <span>Import .ydk</span>
          </button>

          <button
            type="button"
            className="btn btn-sm btn-danger"
            disabled={!activeDeckId || deletingDeck}
            onClick={() => setDeleteConfirmOpen(true)}
            aria-label="Delete selected deck"
          >
            <Trash2 size={14} />
            <span>Delete</span>
          </button>
        </div>
      </section>

      {/* Custom-Card Guard Banner */}
      <section
        className={`callout db-guard-banner ${
          customGuard.hasCustom ? "callout-amber" : "callout-emerald"
        }`}
        aria-live="polite"
      >
        {customGuard.hasCustom ? (
          <AlertTriangle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
        ) : (
          <ShieldCheck size={18} style={{ flexShrink: 0, marginTop: 2 }} />
        )}
        <div className="db-guard-body">
          <div className="db-guard-title-row">
            <span
              className={`badge ${
                customGuard.hasCustom ? "badge-amber" : "badge-emerald"
              }`}
            >
              {customGuard.hasCustom ? "Contains Custom Cards" : "Official Only"}
            </span>
            <span className="db-guard-summary">
              {customGuard.hasCustom
                ? "Cross-play room handshake will require & auto-sync the listed custom pack(s)."
                : "Uses only official Yu-Gi-Oh! cards — compatible with standard and vanilla rooms."}
            </span>
          </div>

          {customGuard.hasCustom &&
          (customGuard.customPackIds.length > 0 ||
            customGuard.unresolvedCustomCount > 0) ? (
            <div className="db-guard-packs">
              {customGuard.customPackIds.map((pid) => (
                <span
                  key={pid}
                  className={`badge badge-cyan${debugMode ? " mono" : ""}`}
                >
                  <Sparkles size={11} />
                  <span>
                    {debugMode ? pid : packDisplayNameByKey[pid] || pid}
                  </span>
                </span>
              ))}
              {customGuard.unresolvedCustomCount > 0 ? (
                <span className="badge badge-rose">
                  {customGuard.unresolvedCustomCount} custom card(s) from
                  uninstalled pack
                </span>
              ) : null}
            </div>
          ) : null}

          {deckWarnings.length > 0 ? (
            <div className="db-guard-warnings">
              {deckWarnings.map((w, i) => (
                <div key={i} className="db-warning-line">
                  • {w}
                </div>
              ))}
            </div>
          ) : null}
        </div>
      </section>

      {/* Main 3-Column Deck Builder Workspace */}
      <div className="db-workspace">
        {/* LEFT: Card Search Panel */}
        <section className="panel db-col-search" aria-label="Card Search Panel">
          <div className="panel-header" style={{ marginBottom: 10 }}>
            <h2 className="panel-title">
              <Search size={16} color="var(--accent-cyan)" />
              <span>Card Catalog</span>
            </h2>
            <span className="badge">
              {searchSource === "custom"
                ? `${filteredCustomCards.length} custom`
                : searchSource === "official"
                  ? `${officialTotal} official`
                  : `${filteredCustomCards.length} custom · ${officialTotal} official`}
            </span>
          </div>

          {/* Search Input & Source Filter */}
          <div className="db-search-controls">
            <div className="db-search-input-wrap">
              <Search size={14} className="db-search-icon" />
              <input
                type="text"
                className="input db-search-input"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search card name, effect, or passcode..."
                aria-label="Search official and custom cards"
              />
              {searchQuery ? (
                <button
                  type="button"
                  className="db-clear-btn"
                  onClick={() => setSearchQuery("")}
                  aria-label="Clear card search"
                >
                  <X size={12} />
                </button>
              ) : null}
            </div>

            <div className="db-source-tabs" role="tablist" aria-label="Card source filter">
              {(
                [
                  { id: "all", label: "All" },
                  { id: "official", label: "Official" },
                  { id: "custom", label: "Custom" },
                ] as Array<{ id: SearchSourceFilter; label: string }>
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={searchSource === tab.id}
                  className={`btn btn-sm ${
                    searchSource === tab.id ? "btn-primary" : "btn-ghost"
                  }`}
                  onClick={() => setSearchSource(tab.id)}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="db-filter-row">
              <select
                className="select"
                value={cardTypeFilter}
                onChange={(e) => setCardTypeFilter(e.target.value)}
                aria-label="Filter cards by type"
              >
                {CARD_TYPE_FILTERS.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>

              {searchSource !== "official" && customPackChoices.length > 0 ? (
                <select
                  className="select"
                  value={customPackFilter}
                  onChange={(e) => setCustomPackFilter(e.target.value)}
                  aria-label="Filter custom cards by pack"
                >
                  <option value="all">All Custom Packs</option>
                  {customPackChoices.map(([pkey, label]) => (
                    <option key={pkey} value={pkey}>
                      {label}
                    </option>
                  ))}
                </select>
              ) : null}
            </div>
          </div>

          {searchSource !== "custom" && !officialAvailable ? (
            <div className="callout callout-cyan" style={{ marginBottom: 10 }}>
              <span>
                {debugMode ? (
                  <>
                    Official <span className="mono">cards.cdb</span> is not loaded
                    in this environment. Custom cards and passcodes still work.
                  </>
                ) : (
                  "Official card database is not loaded yet."
                )}
              </span>
            </div>
          ) : null}

          {officialError && searchSource !== "custom" ? (
            <div className="callout callout-rose" style={{ marginBottom: 10 }}>
              <span>{officialError}</span>
            </div>
          ) : null}

          {/* Results List */}
          <div className="db-search-results">
            {searchingOfficial && visibleSearchResults.length === 0 ? (
              <div className="db-empty-mini">
                <RefreshCw size={18} className="spin" color="var(--accent-cyan)" />
                <span>Searching cards...</span>
              </div>
            ) : visibleSearchResults.length === 0 ? (
              <div className="db-empty-mini">
                <span>No matching cards found.</span>
              </div>
            ) : (
              visibleSearchResults.map((card) => {
                const countInDeck = copyCountByCode.get(card.passcode) ?? 0;
                const isSelected = selectedCard?.passcode === card.passcode;
                const isExtra = isExtraDeckCard(card.type);
                const mech = card.pack_key
                  ? mechanicsByPack[card.pack_key]
                  : undefined;

                return (
                  <div
                    key={`${card.is_custom ? "c" : "o"}-${card.passcode}`}
                    className={`db-search-row ${isSelected ? "is-selected" : ""}`}
                    onClick={() => handleInspectCard(card)}
                  >
                    <CardArtwork
                      card={card}
                      passcode={card.passcode}
                      size="small"
                      className="db-search-thumb"
                    />
                    <div className="db-search-meta">
                      <div className="db-search-name-row">
                        <span className="db-search-name" title={card.name}>
                          {card.name}
                        </span>
                        {countInDeck > 0 ? (
                          <span className="badge badge-amber">
                            x{countInDeck}
                          </span>
                        ) : null}
                      </div>

                      <div className="db-search-sub">
                        {formatQuickStats(card, mech, debugMode)}
                      </div>

                      <div className="db-search-badges">
                        {card.is_custom ? (
                          <span
                            className="badge badge-cyan"
                            title={debugMode ? card.pack_key || "" : undefined}
                          >
                            <Sparkles size={10} />
                            <span>
                              {card.source === "workspace" ? "Draft" : "Custom"} ·{" "}
                              {debugMode
                                ? card.pack_id || card.pack_key || "pack"
                                : card.pack_display_name ||
                                  (card.pack_key && packDisplayNameByKey[card.pack_key]) ||
                                  card.pack_id ||
                                  "Custom Pack"}
                            </span>
                          </span>
                        ) : debugMode ? (
                          <span className="badge mono">{card.passcode}</span>
                        ) : null}
                      </div>

                      <div
                        className="db-search-add-actions"
                        onClick={(e) => e.stopPropagation()}
                      >
                        {!isExtra ? (
                          <button
                            type="button"
                            className="btn btn-sm db-add-btn"
                            onClick={() => handleAddCard(card, "main")}
                            disabled={
                              countInDeck >= MAX_CARD_COPIES ||
                              mainCards.length >= MAX_MAIN_DECK
                            }
                            aria-label={`Add ${card.name} to Main Deck`}
                          >
                            + Main
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-sm btn-cyan db-add-btn"
                            onClick={() => handleAddCard(card, "extra")}
                            disabled={
                              countInDeck >= MAX_CARD_COPIES ||
                              extraCards.length >= MAX_EXTRA_DECK
                            }
                            aria-label={`Add ${card.name} to Extra Deck`}
                          >
                            + Extra
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost db-add-btn"
                          onClick={() => handleAddCard(card, "side")}
                          disabled={
                            countInDeck >= MAX_CARD_COPIES ||
                            sideCards.length >= MAX_SIDE_DECK
                          }
                          aria-label={`Add ${card.name} to Side Deck`}
                        >
                          + Side
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}

            {searchSource !== "custom" &&
            officialItems.length > 0 &&
            officialItems.length < officialTotal ? (
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                style={{ width: "100%", marginTop: 6 }}
                disabled={loadingMoreOfficial}
                onClick={() =>
                  void fetchOfficialCards({
                    offset: officialItems.length,
                    append: true,
                  })
                }
              >
                {loadingMoreOfficial
                  ? "Loading more..."
                  : `Load more official cards (${officialItems.length}/${officialTotal})`}
              </button>
            ) : null}
          </div>
        </section>

        {/* CENTER: Deck Grid (Main, Extra, Side) */}
        <section className="panel db-col-deck" aria-label="Deck Grid">
          <div className="panel-header" style={{ marginBottom: 12 }}>
            <h2 className="panel-title">
              <Layers size={16} color="var(--accent-amber)" />
              <span>Deck Contents</span>
            </h2>
            <div className="toolbar-group">
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={handleSortDeck}
                disabled={
                  mainCards.length + extraCards.length + sideCards.length === 0
                }
                title="Sort Main, Extra, and Side decks"
              >
                <ArrowUpDown size={13} />
                <span>Sort</span>
              </button>
              <span className="badge mono">
                Total {mainCards.length + extraCards.length + sideCards.length}
              </span>
            </div>
          </div>

          {/* Main Deck */}
          <div className="db-section-block">
            <div className="db-section-header">
              <span className="db-section-title">Main Deck</span>
              <div className="toolbar-group">
                <span
                  className={`badge mono ${
                    mainCards.length > MAX_MAIN_DECK
                      ? "badge-rose"
                      : mainCards.length >= 40
                        ? "badge-emerald"
                        : "badge-amber"
                  }`}
                >
                  {mainCards.length} / {MAX_MAIN_DECK}
                </span>
                {mainCards.length > 0 ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => {
                      setMainCards([]);
                      setDirty(true);
                    }}
                    aria-label="Clear Main Deck"
                  >
                    Clear
                  </button>
                ) : null}
              </div>
            </div>

            {mainCards.length === 0 ? (
              <div className="db-deck-empty">
                Main Deck is empty. Click <strong>+ Main</strong> in the Card
                Catalog to add cards (40–60 standard).
              </div>
            ) : (
              <div className="db-card-grid">
                {mainCards.map((code, idx) => {
                  const meta = resolveCard(code);
                  const isSelected = selectedCard?.passcode === code;
                  return (
                    <div
                      key={`main-${idx}-${code}`}
                      className={`db-card-tile ${isSelected ? "is-selected" : ""}`}
                      onClick={() => handleInspectPasscode(code)}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        handleRemoveAtIndex("main", idx);
                      }}
                      title={`${meta.name} (${code}) — Click to inspect, right-click or - to remove`}
                    >
                      <CardArtwork
                        card={meta}
                        passcode={code}
                        size="small"
                        className="db-tile-art"
                      />
                      {meta.is_custom ? (
                        <span
                          className="db-tile-custom-dot"
                          title={`Custom card (${meta.pack_key || "custom"})`}
                        >
                          C
                        </span>
                      ) : null}
                      <button
                        type="button"
                        className="db-tile-remove"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRemoveAtIndex("main", idx);
                        }}
                        aria-label={`Remove ${meta.name} from Main Deck`}
                        title="Remove 1 copy"
                      >
                        <Minus size={11} />
                      </button>
                      <div className="db-tile-caption">{meta.name}</div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Extra Deck */}
          <div className="db-section-block">
            <div className="db-section-header">
              <span className="db-section-title">Extra Deck</span>
              <div className="toolbar-group">
                <span
                  className={`badge mono ${
                    extraCards.length > MAX_EXTRA_DECK
                      ? "badge-rose"
                      : "badge-cyan"
                  }`}
                >
                  {extraCards.length} / {MAX_EXTRA_DECK}
                </span>
                {extraCards.length > 0 ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => {
                      setExtraCards([]);
                      setDirty(true);
                    }}
                    aria-label="Clear Extra Deck"
                  >
                    Clear
                  </button>
                ) : null}
              </div>
            </div>

            {extraCards.length === 0 ? (
              <div className="db-deck-empty">
                No Extra Deck monsters (Fusion, Synchro, Xyz, Link · max 15).
              </div>
            ) : (
              <div className="db-card-grid">
                {extraCards.map((code, idx) => {
                  const meta = resolveCard(code);
                  const isSelected = selectedCard?.passcode === code;
                  return (
                    <div
                      key={`extra-${idx}-${code}`}
                      className={`db-card-tile ${isSelected ? "is-selected" : ""}`}
                      onClick={() => handleInspectPasscode(code)}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        handleRemoveAtIndex("extra", idx);
                      }}
                      title={`${meta.name} (${code}) — Click to inspect, right-click or - to remove`}
                    >
                      <CardArtwork
                        card={meta}
                        passcode={code}
                        size="small"
                        className="db-tile-art"
                      />
                      {meta.is_custom ? (
                        <span
                          className="db-tile-custom-dot"
                          title={`Custom card (${meta.pack_key || "custom"})`}
                        >
                          C
                        </span>
                      ) : null}
                      <button
                        type="button"
                        className="db-tile-remove"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRemoveAtIndex("extra", idx);
                        }}
                        aria-label={`Remove ${meta.name} from Extra Deck`}
                        title="Remove 1 copy"
                      >
                        <Minus size={11} />
                      </button>
                      <div className="db-tile-caption">{meta.name}</div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Side Deck */}
          <div className="db-section-block">
            <div className="db-section-header">
              <span className="db-section-title">Side Deck</span>
              <div className="toolbar-group">
                <span
                  className={`badge mono ${
                    sideCards.length > MAX_SIDE_DECK
                      ? "badge-rose"
                      : "badge"
                  }`}
                >
                  {sideCards.length} / {MAX_SIDE_DECK}
                </span>
                {sideCards.length > 0 ? (
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => {
                      setSideCards([]);
                      setDirty(true);
                    }}
                    aria-label="Clear Side Deck"
                  >
                    Clear
                  </button>
                ) : null}
              </div>
            </div>

            {sideCards.length === 0 ? (
              <div className="db-deck-empty">
                No Side Deck cards (max 15).
              </div>
            ) : (
              <div className="db-card-grid">
                {sideCards.map((code, idx) => {
                  const meta = resolveCard(code);
                  const isSelected = selectedCard?.passcode === code;
                  return (
                    <div
                      key={`side-${idx}-${code}`}
                      className={`db-card-tile ${isSelected ? "is-selected" : ""}`}
                      onClick={() => handleInspectPasscode(code)}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        handleRemoveAtIndex("side", idx);
                      }}
                      title={`${meta.name} (${code}) — Click to inspect, right-click or - to remove`}
                    >
                      <CardArtwork
                        card={meta}
                        passcode={code}
                        size="small"
                        className="db-tile-art"
                      />
                      {meta.is_custom ? (
                        <span
                          className="db-tile-custom-dot"
                          title={`Custom card (${meta.pack_key || "custom"})`}
                        >
                          C
                        </span>
                      ) : null}
                      <button
                        type="button"
                        className="db-tile-remove"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRemoveAtIndex("side", idx);
                        }}
                        aria-label={`Remove ${meta.name} from Side Deck`}
                        title="Remove 1 copy"
                      >
                        <Minus size={11} />
                      </button>
                      <div className="db-tile-caption">{meta.name}</div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </section>

        {/* RIGHT: Card Inspector */}
        <section className="panel db-col-inspector" aria-label="Card Inspector">
          <div className="panel-header" style={{ marginBottom: 10 }}>
            <h2 className="panel-title">
              <BookOpen size={16} color="var(--accent-cyan)" />
              <span>Card Inspector</span>
            </h2>
            {debugMode && selectedCard ? (
              <span className="badge mono">#{selectedCard.passcode}</span>
            ) : null}
          </div>

          {!selectedCard ? (
            <div className="empty-state" style={{ padding: "36px 16px" }}>
              <BookOpen size={28} color="var(--text-muted)" />
              <h3>Select a Card</h3>
              <p>
                Click any card in the Card Catalog or Deck Grid to inspect full
                artwork, stats, PSCT text, and custom mechanics.
              </p>
            </div>
          ) : (
            <div className="db-inspector-body">
              {/* Tabs (Card Info + Custom Mechanics/Rules for custom cards) */}
              {selectedIsCustom ? (
                <div className="db-inspector-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeInspectorTab === "info"}
                    className={`btn btn-sm ${
                      activeInspectorTab === "info" ? "btn-primary" : "btn-ghost"
                    }`}
                    onClick={() => setInspectorTab("info")}
                  >
                    <BookOpen size={13} />
                    <span>Card Info</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeInspectorTab === "mechanics"}
                    className={`btn btn-sm ${
                      activeInspectorTab === "mechanics"
                        ? "btn-primary"
                        : "btn-ghost"
                    }`}
                    onClick={() => setInspectorTab("mechanics")}
                  >
                    <Cpu size={13} />
                    <span>Custom Mechanics / Rules</span>
                  </button>
                </div>
              ) : null}

              {activeInspectorTab === "info" ? (
                <>
                  <div className="db-inspector-top">
                    <CardArtwork
                      card={selectedCard}
                      passcode={selectedCard.passcode}
                      size="full"
                      className="db-inspector-art"
                    />
                    <div className="db-inspector-head">
                      <h3 className="db-inspector-name">{selectedCard.name}</h3>
                      <div className="pack-meta-row">
                        {selectedIsCustom ? (
                          <span className="badge badge-amber">
                            <Sparkles size={10} />
                            <span>
                              Custom ·{" "}
                              {debugMode
                                ? selectedCard.pack_key || "Custom Pack"
                                : selectedCard.pack_display_name ||
                                  (selectedCard.pack_key &&
                                    packDisplayNameByKey[selectedCard.pack_key]) ||
                                  "Custom Pack"}
                            </span>
                          </span>
                        ) : (
                          <span className="badge badge-emerald">Official</span>
                        )}
                        <span className="badge mono">
                          In Deck: {selectedCopyCount}/{MAX_CARD_COPIES}
                        </span>
                      </div>

                      <div className="db-inspector-actions">
                        {!isExtraDeckCard(selectedCard.type) ? (
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() => handleAddCard(selectedCard, "main")}
                            disabled={
                              selectedCopyCount >= MAX_CARD_COPIES ||
                              mainCards.length >= MAX_MAIN_DECK
                            }
                          >
                            <Plus size={12} />
                            <span>Main</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn-sm btn-cyan"
                            onClick={() => handleAddCard(selectedCard, "extra")}
                            disabled={
                              selectedCopyCount >= MAX_CARD_COPIES ||
                              extraCards.length >= MAX_EXTRA_DECK
                            }
                          >
                            <Plus size={12} />
                            <span>Extra</span>
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => handleAddCard(selectedCard, "side")}
                          disabled={
                            selectedCopyCount >= MAX_CARD_COPIES ||
                            sideCards.length >= MAX_SIDE_DECK
                          }
                        >
                          <Plus size={12} />
                          <span>Side</span>
                        </button>
                      </div>
                    </div>
                  </div>

                  {/* Stats Box */}
                  <div className="db-stats-grid">
                    <div className="db-stat-cell">
                      <span className="db-stat-label">Card Type</span>
                      <span className="db-stat-val">
                        {selectedCard.custom_type_label ||
                          formatFrameLabel(selectedCard.type)}
                      </span>
                    </div>

                    {(selectedCard.type & TYPE_MONSTER) !== 0 ? (
                      <>
                        <div className="db-stat-cell">
                          <span className="db-stat-label">Attribute</span>
                          <span className="db-stat-val">
                            {ATTRIBUTE_LABELS[selectedCard.attribute] || "—"}
                          </span>
                        </div>
                        <div className="db-stat-cell">
                          <span className="db-stat-label">Monster Type</span>
                          <span className="db-stat-val">
                            {resolveRaceName(
                              selectedCard.race,
                              selectedMechanics,
                              debugMode
                            ) || "—"}
                          </span>
                        </div>
                        <div className="db-stat-cell">
                          <span className="db-stat-label">
                            {(selectedCard.type & TYPE_LINK) !== 0
                              ? "Link Rating"
                              : (selectedCard.type & TYPE_XYZ) !== 0
                                ? "Rank"
                                : "Level"}
                          </span>
                          <span className="db-stat-val mono">
                            {selectedCard.level}
                          </span>
                        </div>
                        <div className="db-stat-cell">
                          <span className="db-stat-label">ATK / DEF</span>
                          <span className="db-stat-val mono">
                            {(selectedCard.type & TYPE_LINK) !== 0
                              ? `${formatAtkDef(selectedCard.atk)} / —`
                              : `${formatAtkDef(selectedCard.atk)} / ${formatAtkDef(selectedCard.def)}`}
                          </span>
                        </div>
                        {(selectedCard.type & TYPE_PENDULUM) !== 0 ? (
                          <div className="db-stat-cell">
                            <span className="db-stat-label">
                              Pendulum Scale
                            </span>
                            <span className="db-stat-val mono">
                              {selectedCard.lscale ?? 0} /{" "}
                              {selectedCard.rscale ?? 0}
                            </span>
                          </div>
                        ) : null}
                      </>
                    ) : null}
                  </div>

                  {/* Effect Text */}
                  <div className="db-effect-box">
                    <div className="db-stat-label" style={{ marginBottom: 6 }}>
                      Card Text / PSCT
                    </div>
                    {selectedCard.pendulum_effect ? (
                      <div className="db-effect-section">
                        <div className="db-effect-sublabel">
                          [ Pendulum Effect ]
                        </div>
                        <p className="db-effect-text">
                          {selectedCard.pendulum_effect}
                        </p>
                      </div>
                    ) : null}
                    <p className="db-effect-text">
                      {selectedCard.monster_effect ||
                        selectedCard.effect_text ||
                        selectedCard.desc ||
                        "No card text available."}
                    </p>
                  </div>

                  {!selectedIsCustom && selectedCard.type === 0 ? (
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={fetchingOfficialInspect}
                      onClick={() =>
                        void handleFetchOfficialDetails(selectedCard.passcode)
                      }
                    >
                      <RefreshCw
                        size={13}
                        className={fetchingOfficialInspect ? "spin" : ""}
                      />
                      <span>
                        {fetchingOfficialInspect
                          ? "Loading..."
                          : "Fetch Official Card Details"}
                      </span>
                    </button>
                  ) : null}
                </>
              ) : (
                /* Custom Mechanics / Rules Tab */
                <div className="db-mechanics-panel">
                  <div className="callout callout-amber">
                    <Sparkles size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                    <div>
                      <strong>
                        Pack:{" "}
                        <span className={debugMode ? "mono" : undefined}>
                          {debugMode
                            ? selectedCard.pack_key || "Unindexed Custom Pack"
                            : selectedCard.pack_display_name ||
                              (selectedCard.pack_key &&
                                packDisplayNameByKey[selectedCard.pack_key]) ||
                              "Custom Pack"}
                        </span>
                      </strong>
                      <div style={{ marginTop: 3 }}>
                        Source:{" "}
                        {selectedCard.source === "workspace"
                          ? "Local Creator Workspace Draft"
                          : "Subscribed / Installed Pack"}
                        . Friend duels automatically require &amp; sync this
                        pack.
                      </div>
                    </div>
                  </div>

                  {selectedCard.custom_type_label ? (
                    <div className="db-mech-block">
                      <div className="db-stat-label">Custom Type Label</div>
                      <div className="badge badge-cyan">
                        {selectedCard.custom_type_label}
                      </div>
                    </div>
                  ) : null}

                  {debugMode &&
                  selectedCard.functional_classes &&
                  selectedCard.functional_classes.length > 0 ? (
                    <div className="db-mech-block">
                      <div className="db-stat-label">Functional Classes</div>
                      <div className="pack-meta-row">
                        {selectedCard.functional_classes.map((fc) => (
                          <span key={fc} className="badge">
                            {fc}
                          </span>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {selectedCustomRace ? (
                    <div className="db-mech-block">
                      <div className="db-stat-label">Custom Monster Race</div>
                      <div className="db-mech-item">
                        <div className="db-mech-item-title">
                          <span>
                            {String(
                              selectedCustomRace.name ||
                                selectedCustomRace.label ||
                                "Custom Race"
                            )}
                          </span>
                          {debugMode ? (
                            <span className="badge mono">
                              {String(
                                selectedCustomRace.hex ||
                                  `bit ${selectedCustomRace.bit ?? "?"}`
                              )}
                            </span>
                          ) : null}
                        </div>
                        {selectedCustomRace.summary ? (
                          <p className="db-mech-item-desc">
                            {String(selectedCustomRace.summary)}
                          </p>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  {(debugMode
                    ? selectedCustomSetcodes
                    : selectedCustomSetcodes.filter((sc) => Boolean(sc.name))
                  ).length > 0 ? (
                    <div className="db-mech-block">
                      <div className="db-stat-label">Archetype Setcodes</div>
                      <div className="list-stack">
                        {(debugMode
                          ? selectedCustomSetcodes
                          : selectedCustomSetcodes.filter((sc) => Boolean(sc.name))
                        ).map((sc) => (
                          <div key={sc.code} className="db-mech-item">
                            <div className="db-mech-item-title">
                              <span>{sc.name || "Setcode"}</span>
                              {debugMode ? (
                                <span className="badge badge-amber mono">
                                  {sc.hex}
                                </span>
                              ) : null}
                            </div>
                            {sc.summary ? (
                              <p className="db-mech-item-desc">{sc.summary}</p>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}

                  {selectedMechanics ? (
                    <>
                      {selectedMechanics.custom_types.length > 0 ? (
                        <div className="db-mech-block">
                          <div className="db-stat-label">
                            Pack Custom Types (
                            {selectedMechanics.custom_types.length})
                          </div>
                          <div className="list-stack">
                            {selectedMechanics.custom_types.map((ct, idx) => (
                              <div key={idx} className="db-mech-item">
                                <div className="db-mech-item-title">
                                  <span>
                                    {String(
                                      ct.name || ct.label || `Custom Type ${idx + 1}`
                                    )}
                                  </span>
                                  {ct.category ? (
                                    <span className="badge">
                                      {String(ct.category)}
                                    </span>
                                  ) : null}
                                </div>
                                {ct.summary || ct.description ? (
                                  <p className="db-mech-item-desc">
                                    {String(ct.summary || ct.description)}
                                  </p>
                                ) : null}
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : null}

                      {selectedMechanics.keywords.length > 0 ? (
                        <div className="db-mech-block">
                          <div className="db-stat-label">
                            Pack Keywords &amp; Rules (
                            {selectedMechanics.keywords.length})
                          </div>
                          <div className="list-stack">
                            {selectedMechanics.keywords.map((kw, idx) => (
                              <div key={idx} className="db-mech-item">
                                <div className="db-mech-item-title">
                                  <span>
                                    {String(
                                      kw.name || kw.keyword || `Keyword ${idx + 1}`
                                    )}
                                  </span>
                                  {debugMode && kw.helper ? (
                                    <span className="badge mono">
                                      {String(kw.helper)}
                                    </span>
                                  ) : null}
                                </div>
                                {kw.summary || kw.description || kw.rules ? (
                                  <p className="db-mech-item-desc">
                                    {String(
                                      kw.summary || kw.description || kw.rules
                                    )}
                                  </p>
                                ) : null}
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : null}

                      {selectedMechanics.custom_counters.length > 0 ? (
                        <div className="db-mech-block">
                          <div className="db-stat-label">
                            Pack Custom Counters (
                            {selectedMechanics.custom_counters.length})
                          </div>
                          <div className="list-stack">
                            {selectedMechanics.custom_counters.map((cc, idx) => (
                              <div key={idx} className="db-mech-item">
                                <div className="db-mech-item-title">
                                  <span>
                                    {String(cc.name || `Counter ${idx + 1}`)}
                                  </span>
                                  {debugMode && (cc.hex || cc.id) ? (
                                    <span className="badge badge-emerald mono">
                                      {String(cc.hex || cc.id)}
                                    </span>
                                  ) : null}
                                </div>
                                {cc.summary || cc.description ? (
                                  <p className="db-mech-item-desc">
                                    {String(cc.summary || cc.description)}
                                  </p>
                                ) : null}
                              </div>
                            ))}
                          </div>
                        </div>
                      ) : null}

                      {selectedMechanics.custom_types.length === 0 &&
                      selectedMechanics.keywords.length === 0 &&
                      selectedMechanics.custom_counters.length === 0 &&
                      selectedMechanics.custom_races.length === 0 &&
                      selectedMechanics.custom_setcodes.length === 0 ? (
                        <div className="db-empty-mini">
                          This custom pack uses standard Yu-Gi-Oh! mechanics with
                          no extra custom types, races, counters, or keywords.
                        </div>
                      ) : null}
                    </>
                  ) : (
                    <div className="db-empty-mini">
                      {debugMode ? (
                        <>
                          No <span className="mono">mechanics.json</span> descriptor
                          found for this custom card&apos;s pack.
                        </>
                      ) : (
                        "No custom mechanic details found for this pack."
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      {/* Create New Deck Modal */}
      {newDeckModalOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="new-deck-modal-title"
          onClick={() => setNewDeckModalOpen(false)}
        >
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <h2 id="new-deck-modal-title" className="modal-title">
                  Create New Deck
                </h2>
                {debugMode ? (
                  <p
                    style={{
                      margin: "4px 0 0",
                      fontSize: 12,
                      color: "var(--text-secondary)",
                    }}
                  >
                    Deck IDs must match{" "}
                    <span className="mono">^[a-z0-9_-]&#123;1,64&#125;$</span>.
                  </p>
                ) : (
                  <p
                    style={{
                      margin: "4px 0 0",
                      fontSize: 12,
                      color: "var(--text-secondary)",
                    }}
                  >
                    Choose a name for your new deck.
                  </p>
                )}
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setNewDeckModalOpen(false)}
                aria-label="Close new deck modal"
              >
                <X size={15} />
              </button>
            </div>

            <form onSubmit={(e) => void handleCreateDeckSubmit(e)}>
              <div className="list-stack" style={{ gap: 12 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="new-deck-name-input"
                    label="Display Name"
                    tooltip="Name shown in your saved decks list and duel rooms."
                  />
                  <input
                    id="new-deck-name-input"
                    type="text"
                    className="input"
                    value={newDeckNameInput}
                    onChange={(e) => {
                      const val = e.target.value;
                      setNewDeckNameInput(val);
                      if (!newDeckIdTouched || !debugMode) {
                        setNewDeckIdInput(sanitizeDeckId(val));
                      }
                    }}
                    placeholder="e.g. Astral Knights Hybrid"
                    aria-label="New deck display name"
                    autoFocus
                    required={!debugMode}
                  />
                </div>

                {debugMode ? (
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="new-deck-id-input"
                      label="Safe Deck ID *"
                      tooltip="Unique slug used for the .ydk filename (lowercase letters, digits, hyphens, underscores)."
                    />
                    <input
                      id="new-deck-id-input"
                      type="text"
                      className="input mono"
                      value={newDeckIdInput}
                      onChange={(e) => {
                        setNewDeckIdTouched(true);
                        setNewDeckIdInput(e.target.value);
                      }}
                      placeholder="e.g. astral-knights-hybrid"
                      aria-label="New deck ID"
                      required
                    />
                    {newDeckIdInput && !DECK_ID_REGEX.test(newDeckIdInput.trim()) ? (
                      <span style={{ fontSize: 11.5, color: "var(--accent-rose)" }}>
                        Use only lowercase letters, digits, hyphens (-), or
                        underscores (_), 1–64 chars.
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </div>

              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setNewDeckModalOpen(false)}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={
                    creatingDeck ||
                    (debugMode
                      ? !DECK_ID_REGEX.test(newDeckIdInput.trim())
                      : !newDeckNameInput.trim())
                  }
                >
                  <FolderPlus size={14} />
                  <span>{creatingDeck ? "Creating..." : "Create Deck"}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}

      {/* Import .ydk Modal */}
      {importModalOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="import-ydk-modal-title"
          onClick={() => setImportModalOpen(false)}
        >
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <div>
                <h2 id="import-ydk-modal-title" className="modal-title">
                  Import .ydk Deck
                </h2>
                <p
                  style={{
                    margin: "4px 0 0",
                    fontSize: 12,
                    color: "var(--text-secondary)",
                  }}
                >
                  Upload a <span className="mono">.ydk</span> file or paste raw
                  passcode lines below.
                </p>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setImportModalOpen(false)}
                aria-label="Close import .ydk modal"
              >
                <X size={15} />
              </button>
            </div>

            <form onSubmit={(e) => void handleImportYdkSubmit(e)}>
              <div className="list-stack" style={{ gap: 12 }}>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="import-deck-name-input"
                    label="Deck Name"
                    optional
                    tooltip="Friendly display name for the imported deck."
                  />
                  <input
                    id="import-deck-name-input"
                    type="text"
                    className="input"
                    value={importDeckNameInput}
                    onChange={(e) => {
                      const val = e.target.value;
                      setImportDeckNameInput(val);
                      if (!importDeckIdTouched || !debugMode) {
                        setImportDeckIdInput(sanitizeDeckId(val));
                      }
                    }}
                    placeholder="e.g. Imported Tournament Deck"
                    aria-label="Import deck display name"
                  />
                </div>

                {debugMode ? (
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="import-deck-id-input"
                      label="Target Deck ID *"
                      tooltip="Safe filename slug matching ^[a-z0-9_-]{1,64}$."
                    />
                    <input
                      id="import-deck-id-input"
                      type="text"
                      className="input mono"
                      value={importDeckIdInput}
                      onChange={(e) => {
                        setImportDeckIdTouched(true);
                        setImportDeckIdInput(e.target.value);
                      }}
                      placeholder="e.g. imported-deck"
                      aria-label="Import deck ID"
                      required
                    />
                    {importDeckIdInput &&
                    !DECK_ID_REGEX.test(importDeckIdInput.trim()) ? (
                      <span style={{ fontSize: 11.5, color: "var(--accent-rose)" }}>
                        Deck ID must match ^[a-z0-9_-]&#123;1,64&#125;$.
                      </span>
                    ) : null}
                  </div>
                ) : null}

                <div className="field-group">
                  <FieldLabel
                    htmlFor="import-ydk-file-input"
                    label="Choose .ydk File"
                    optional
                    tooltip="Select a .ydk deck file from your computer to populate the contents below."
                  />
                  <input
                    id="import-ydk-file-input"
                    type="file"
                    accept=".ydk,.txt"
                    className="input"
                    onChange={(e) => void handleYdkFilePick(e)}
                    aria-label="Import .ydk file"
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="import-ydk-textarea"
                    label=".ydk Contents *"
                    tooltip="Paste .ydk deck lines or load a file above."
                  />
                  <textarea
                    id="import-ydk-textarea"
                    className="textarea mono"
                    rows={8}
                    value={importYdkText}
                    onChange={(e) => setImportYdkText(e.target.value)}
                    placeholder={"#created by EDOPro\n#main\n55144522\n#extra\n!side"}
                    aria-label="Paste .ydk deck contents"
                    required
                  />
                </div>
              </div>

              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setImportModalOpen(false)}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={
                    importingYdk ||
                    (debugMode &&
                      !DECK_ID_REGEX.test(importDeckIdInput.trim())) ||
                    !importYdkText.trim()
                  }
                >
                  <Upload size={14} />
                  <span>{importingYdk ? "Importing..." : "Import .ydk"}</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}

      {/* Delete Deck Confirmation Modal */}
      {deleteConfirmOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-deck-modal-title"
          onClick={() => setDeleteConfirmOpen(false)}
        >
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h2 id="delete-deck-modal-title" className="modal-title">
                Delete Deck &quot;
                {debugMode
                  ? activeDeckId
                  : deckName || activeDeckMeta?.name || activeDeckId}
                &quot;?
              </h2>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setDeleteConfirmOpen(false)}
                aria-label="Close delete confirmation"
              >
                <X size={15} />
              </button>
            </div>

            <p style={{ margin: 0, color: "var(--text-secondary)" }}>
              This permanently removes{" "}
              {debugMode ? (
                <span className="mono">{activeDeckId}.ydk</span>
              ) : (
                <strong>
                  &quot;{deckName || activeDeckMeta?.name || activeDeckId}&quot;
                </strong>
              )}{" "}
              from your Studio profile. This action cannot be undone.
            </p>

            <div className="modal-footer">
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setDeleteConfirmOpen(false)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={deletingDeck}
                onClick={() => void handleDeleteDeck()}
              >
                <Trash2 size={14} />
                <span>{deletingDeck ? "Deleting..." : "Delete Deck"}</span>
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

const DECK_BUILDER_CSS = `
.db-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.db-selector-bar {
  margin-bottom: 0;
}

.db-selector-left {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 10px;
  flex: 1 1 520px;
}

.db-inline-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.db-name-field {
  flex: 1 1 200px;
  min-width: 180px;
  max-width: 300px;
}

.db-guard-banner {
  align-items: flex-start;
}

.db-guard-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.db-guard-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.db-guard-summary {
  font-size: 12.5px;
}

.db-guard-packs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.db-guard-warnings {
  font-size: 11.5px;
  opacity: 0.92;
}

.db-warning-line + .db-warning-line {
  margin-top: 2px;
}

.db-workspace {
  display: grid;
  grid-template-columns: minmax(290px, 340px) minmax(0, 1fr) minmax(290px, 340px);
  gap: 14px;
  align-items: start;
}

.db-col-search,
.db-col-deck,
.db-col-inspector {
  margin-top: 0 !important;
  min-width: 0;
}

.db-search-controls {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 10px;
}

.db-search-input-wrap {
  position: relative;
}

.db-search-icon {
  position: absolute;
  left: 10px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--text-muted);
  pointer-events: none;
}

.db-search-input {
  padding-left: 31px;
  padding-right: 28px;
}

.db-clear-btn {
  position: absolute;
  right: 7px;
  top: 50%;
  transform: translateY(-50%);
  background: transparent;
  border: none;
  color: var(--text-muted);
  cursor: pointer;
  display: grid;
  place-items: center;
  padding: 3px;
}

.db-source-tabs {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
}

.db-filter-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 6px;
}

.db-search-results {
  display: flex;
  flex-direction: column;
  gap: 7px;
  max-height: 70vh;
  overflow-y: auto;
  padding-right: 2px;
}

.db-search-row {
  display: flex;
  gap: 10px;
  padding: 8px;
  border-radius: var(--radius-sm);
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
  cursor: pointer;
  transition: border-color 120ms ease, background 120ms ease;
}

.db-search-row:hover {
  border-color: var(--border-strong);
  background: var(--bg-hover);
}

.db-search-row.is-selected {
  border-color: var(--accent-cyan);
  background: rgba(34, 211, 238, 0.08);
}

.db-search-thumb {
  width: 48px;
  height: 70px;
  object-fit: cover;
  border-radius: 4px;
  border: 1px solid var(--border-strong);
  background: var(--bg-input);
  flex-shrink: 0;
}

.db-search-meta {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.db-search-name-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.db-search-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.db-search-sub {
  font-size: 11px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.db-search-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.db-search-add-actions {
  display: flex;
  gap: 6px;
  margin-top: 2px;
}

.db-add-btn {
  padding: 3px 8px;
  font-size: 11px;
}

.db-section-block + .db-section-block {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
}

.db-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.db-section-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.db-deck-empty {
  padding: 16px 12px;
  border-radius: var(--radius-sm);
  border: 1px dashed var(--border-subtle);
  background: var(--bg-input);
  color: var(--text-muted);
  font-size: 12px;
  text-align: center;
}

.db-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(66px, 1fr));
  gap: 8px;
}

.db-card-tile {
  position: relative;
  border-radius: 5px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
  overflow: hidden;
  cursor: pointer;
  transition: transform 110ms ease, border-color 110ms ease;
}

.db-card-tile:hover {
  border-color: var(--border-strong);
  transform: translateY(-1px);
}

.db-card-tile.is-selected {
  border-color: var(--accent-cyan);
  box-shadow: 0 0 0 1px var(--accent-cyan);
}

.db-tile-art {
  display: block;
  width: 100%;
  aspect-ratio: 59 / 86;
  object-fit: cover;
  background: var(--bg-input);
}

.db-tile-custom-dot {
  position: absolute;
  top: 4px;
  left: 4px;
  width: 16px;
  height: 16px;
  border-radius: 999px;
  display: grid;
  place-items: center;
  font-size: 9.5px;
  font-weight: 700;
  background: rgba(245, 158, 11, 0.92);
  color: #0b0f17;
  pointer-events: none;
}

.db-tile-remove {
  position: absolute;
  top: 3px;
  right: 3px;
  width: 19px;
  height: 19px;
  border-radius: 999px;
  border: 1px solid rgba(244, 63, 94, 0.65);
  background: rgba(11, 15, 23, 0.85);
  color: var(--accent-rose);
  display: grid;
  place-items: center;
  cursor: pointer;
  padding: 0;
  opacity: 0.86;
}

.db-tile-remove:hover {
  opacity: 1;
  background: rgba(244, 63, 94, 0.25);
}

.db-tile-caption {
  padding: 3px 4px;
  font-size: 10px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  background: rgba(11, 15, 23, 0.72);
}

.db-inspector-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.db-inspector-tabs {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 6px;
}

.db-inspector-top {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}

.db-inspector-art {
  width: 112px;
  aspect-ratio: 59 / 86;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: var(--bg-input);
  flex-shrink: 0;
}

.db-inspector-head {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.db-inspector-name {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  line-height: 1.3;
  color: var(--text-primary);
  word-break: break-word;
}

.db-inspector-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.db-stats-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.db-stat-cell {
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.db-stat-label {
  font-size: 10.5px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}

.db-stat-val {
  font-size: 12.5px;
  color: var(--text-primary);
  word-break: break-word;
}

.db-effect-box {
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 10px 11px;
}

.db-effect-section {
  margin-bottom: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border-subtle);
}

.db-effect-sublabel {
  font-size: 11px;
  font-weight: 600;
  color: var(--accent-cyan);
  margin-bottom: 3px;
}

.db-effect-text {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}

.db-mechanics-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.db-mech-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.db-mech-item {
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
}

.db-mech-item-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.db-mech-item-desc {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--text-secondary);
  white-space: pre-wrap;
}

.db-empty-mini {
  padding: 20px 12px;
  text-align: center;
  color: var(--text-muted);
  font-size: 12px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

@media (max-width: 1200px) {
  .db-workspace {
    grid-template-columns: minmax(260px, 310px) minmax(0, 1fr);
  }
  .db-col-inspector {
    grid-column: 1 / -1;
  }
}

@media (max-width: 820px) {
  .db-workspace {
    grid-template-columns: 1fr;
  }
}
`;

export default DeckBuilderPage;
