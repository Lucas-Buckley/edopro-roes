import { useEffect, useMemo, useState } from "react";
import {
  Blocks,
  CheckCircle2,
  FlaskConical,
  Plus,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import {
  studioApi,
  type CardRecord,
  type MechanicsDescriptor,
} from "../../api/client";
import { createArtErrorHandler, useArtUrl } from "../../api/useArtUrl";
import { useDebugMode } from "../../context/DebugModeContext";
import { FieldLabel } from "../../components/FieldLabel";
import { ArtDropzone } from "./ArtDropzone";
import type { BlockRange } from "./MechanicsEditor";
import type { CardVerifyResult } from "./PublishPanel";

export interface CardFormEditorProps {
  packKey: string;
  setCodePrefix?: string;
  passcodeBlock?: BlockRange;
  cards: CardRecord[];
  mechanics: MechanicsDescriptor;
  allMechanicsByPack: Record<string, MechanicsDescriptor>;
  selectedPasscode: number | null;
  onSelectPasscode: (passcode: number | null) => void;
  onCardsChanged: () => Promise<void>;
  verifyResults: Record<number, CardVerifyResult>;
  onVerifyResult: (result: CardVerifyResult) => void;
  artRevisions: Record<number, number>;
  onArtUpdated: (passcode: number, kind: "uploaded" | "fallback") => void;
  artSubstantive: boolean;
  artChangeNote: string;
  onArtSubstantiveChange: (next: boolean) => void;
  onArtChangeNoteChange: (next: string) => void;
  onOpenVisualEditor?: (workspaceKey: string, passcode: number) => void;
  onToast: (kind: "success" | "error" | "info", msg: string) => void;
}

type FrameTypeLabel =
  | "Monster"
  | "Effect"
  | "Pendulum"
  | "Ritual"
  | "Fusion"
  | "Synchro"
  | "Xyz"
  | "Link"
  | "Normal Spell"
  | "Quick-Play Spell"
  | "Equip Spell"
  | "Field Spell"
  | "Continuous Spell"
  | "Normal Trap"
  | "Continuous Trap"
  | "Counter Trap";

const FRAME_TYPES: Array<{
  label: FrameTypeLabel;
  bitmask: number;
  kind: "monster" | "spell" | "trap";
}> = [
  { label: "Monster", bitmask: 0x11, kind: "monster" },
  { label: "Effect", bitmask: 0x21, kind: "monster" },
  { label: "Pendulum", bitmask: 0x1000021, kind: "monster" },
  { label: "Ritual", bitmask: 0xa1, kind: "monster" },
  { label: "Fusion", bitmask: 0x61, kind: "monster" },
  { label: "Synchro", bitmask: 0x2021, kind: "monster" },
  { label: "Xyz", bitmask: 0x800021, kind: "monster" },
  { label: "Link", bitmask: 0x4000021, kind: "monster" },
  { label: "Normal Spell", bitmask: 0x2, kind: "spell" },
  { label: "Quick-Play Spell", bitmask: 0x10002, kind: "spell" },
  { label: "Equip Spell", bitmask: 0x40002, kind: "spell" },
  { label: "Field Spell", bitmask: 0x80002, kind: "spell" },
  { label: "Continuous Spell", bitmask: 0x20002, kind: "spell" },
  { label: "Normal Trap", bitmask: 0x4, kind: "trap" },
  { label: "Continuous Trap", bitmask: 0x20004, kind: "trap" },
  { label: "Counter Trap", bitmask: 0x100004, kind: "trap" },
];

const MONSTER_SUBFLAGS: Array<{ label: string; bit: number }> = [
  { label: "Effect", bit: 0x20 },
  { label: "Tuner", bit: 0x1000 },
  { label: "Pendulum", bit: 0x1000000 },
  { label: "Special Summon", bit: 0x2000000 },
  { label: "Flip", bit: 0x200000 },
  { label: "Spirit", bit: 0x200 },
  { label: "Union", bit: 0x400 },
  { label: "Gemini", bit: 0x800 },
  { label: "Toon", bit: 0x400000 },
];

const ATTRIBUTES: Array<{ value: number; label: string }> = [
  { value: 0x01, label: "EARTH" },
  { value: 0x02, label: "WATER" },
  { value: 0x04, label: "FIRE" },
  { value: 0x08, label: "WIND" },
  { value: 0x10, label: "LIGHT" },
  { value: 0x20, label: "DARK" },
  { value: 0x40, label: "DIVINE" },
];

const STANDARD_RACES: Array<{ value: number; label: string }> = [
  { value: 0x1, label: "Warrior" },
  { value: 0x2, label: "Spellcaster" },
  { value: 0x4, label: "Fairy" },
  { value: 0x8, label: "Fiend" },
  { value: 0x10, label: "Zombie" },
  { value: 0x20, label: "Machine" },
  { value: 0x40, label: "Aqua" },
  { value: 0x80, label: "Pyro" },
  { value: 0x100, label: "Rock" },
  { value: 0x200, label: "Winged Beast" },
  { value: 0x400, label: "Plant" },
  { value: 0x800, label: "Insect" },
  { value: 0x1000, label: "Thunder" },
  { value: 0x2000, label: "Dragon" },
  { value: 0x4000, label: "Beast" },
  { value: 0x8000, label: "Beast-Warrior" },
  { value: 0x10000, label: "Dinosaur" },
  { value: 0x20000, label: "Fish" },
  { value: 0x40000, label: "Sea Serpent" },
  { value: 0x80000, label: "Reptile" },
  { value: 0x100000, label: "Psychic" },
  { value: 0x200000, label: "Divine-Beast" },
  { value: 0x400000, label: "Creator God" },
  { value: 0x800000, label: "Wyrm" },
  { value: 0x1000000, label: "Cyberse" },
  { value: 0x2000000, label: "Illusion" },
];

function inferFrameType(typeVal: number): FrameTypeLabel {
  if ((typeVal & 0x2) !== 0) {
    if ((typeVal & 0x10000) !== 0) return "Quick-Play Spell";
    if ((typeVal & 0x40000) !== 0) return "Equip Spell";
    if ((typeVal & 0x80000) !== 0) return "Field Spell";
    if ((typeVal & 0x20000) !== 0) return "Continuous Spell";
    return "Normal Spell";
  }
  if ((typeVal & 0x4) !== 0) {
    if ((typeVal & 0x100000) !== 0) return "Counter Trap";
    if ((typeVal & 0x20000) !== 0) return "Continuous Trap";
    return "Normal Trap";
  }
  if ((typeVal & 0x4000000) !== 0) return "Link";
  if ((typeVal & 0x800000) !== 0) return "Xyz";
  if ((typeVal & 0x2000) !== 0) return "Synchro";
  if ((typeVal & 0x40) !== 0) return "Fusion";
  if ((typeVal & 0x80) !== 0) return "Ritual";
  if ((typeVal & 0x1000000) !== 0) return "Pendulum";
  if ((typeVal & 0x10) !== 0 && (typeVal & 0x20) === 0) return "Monster";
  return "Effect";
}

function summarizeCardLine(card: CardRecord): string {
  const t = Number(card.type || 0);
  const frame = inferFrameType(t);
  if ((t & 0x2) !== 0 || (t & 0x4) !== 0) {
    return frame;
  }
  if ((t & 0x4000000) !== 0) {
    return `${frame} · ATK ${card.atk} · LINK-${card.level}`;
  }
  return `${frame} · Lv${card.level} · ${card.atk}/${card.def}`;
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

function packSetcodes(codes: number[]): number {
  const unique = Array.from(
    new Set(codes.filter((c) => Number.isInteger(c) && c > 0 && c <= 0xffff))
  ).slice(0, 4);
  let acc = 0n;
  unique.forEach((c, idx) => {
    acc |= BigInt(c) << BigInt(idx * 16);
  });
  return Number(acc);
}

function formatSetcodeHex(raw: number): string {
  if (!raw) return "0x0000";
  return `0x${BigInt(Math.trunc(raw)).toString(16).padStart(4, "0")}`;
}

function computeNextFreePasscode(
  cards: CardRecord[],
  passcodeBlock?: BlockRange
): number {
  const used = new Set(cards.map((c) => Number(c.passcode)));
  const start = passcodeBlock?.start ?? 990000000;
  const end = passcodeBlock?.end ?? start + 999;
  for (let code = start; code <= end; code += 1) {
    if (!used.has(code)) return code;
  }
  return start;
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

interface CardDraft {
  passcode: string;
  name: string;
  set_id: string;
  type: number;
  attribute: number;
  race: number;
  level: number;
  lscale: number;
  rscale: number;
  atk: number;
  def: number;
  limit: number;
  setcode: number;
  custom_type_label: string;
  functional_classes: string[];
  effect_text: string;
  pendulum_effect: string;
  monster_effect: string;
  strings: string[];
}

function cardToDraft(card: CardRecord): CardDraft {
  const isPendulum = (Number(card.type || 0) & 0x1000000) !== 0;
  const rawMonsterEff =
    typeof card.monster_effect === "string"
      ? card.monster_effect
      : card.effect_text || "";
  const rawPendEff =
    typeof card.pendulum_effect === "string" ? card.pendulum_effect : "";
  const funcClasses = Array.isArray(card.functional_classes)
    ? card.functional_classes.map(String)
    : [];

  return {
    passcode: String(card.passcode),
    name: card.name || "",
    set_id: typeof card.set_id === "string" ? card.set_id : "",
    type: Number(card.type ?? 0x21),
    attribute: Number(card.attribute ?? 0x01),
    race: Number(card.race ?? 0x1),
    level: Number(card.level ?? 4),
    lscale: card.lscale !== null && card.lscale !== undefined ? Number(card.lscale) : 0,
    rscale: card.rscale !== null && card.rscale !== undefined ? Number(card.rscale) : 0,
    atk: Number(card.atk ?? 0),
    def: Number(card.def ?? 0),
    limit: card.limit !== undefined && card.limit !== null ? Number(card.limit) : 3,
    setcode: Number(card.setcode ?? 0),
    custom_type_label:
      typeof card.custom_type_label === "string" ? card.custom_type_label : "",
    functional_classes: funcClasses,
    effect_text: isPendulum ? card.effect_text || rawMonsterEff : card.effect_text || "",
    pendulum_effect: rawPendEff,
    monster_effect: rawMonsterEff,
    strings: Array.isArray(card.strings) ? card.strings.map(String).slice(0, 16) : [],
  };
}

function createEmptyDraft(
  nextPasscode: number,
  nextIndex: number,
  setCodePrefix?: string
): CardDraft {
  const prefix = (setCodePrefix || "CUST").toUpperCase();
  const padded = String(nextIndex).padStart(3, "0");
  return {
    passcode: String(nextPasscode),
    name: "",
    set_id: `${prefix}-EN${padded}`,
    type: 0x21,
    attribute: 0x10,
    race: 0x1,
    level: 4,
    lscale: 1,
    rscale: 1,
    atk: 1800,
    def: 1200,
    limit: 3,
    setcode: 0,
    custom_type_label: "",
    functional_classes: [],
    effect_text: "",
    pendulum_effect: "",
    monster_effect: "",
    strings: [],
  };
}

function CardListThumb({
  packKey,
  passcode,
  alt,
  rev,
}: {
  packKey: string;
  passcode: number;
  alt: string;
  rev: number;
}) {
  const rawSrc = useArtUrl(packKey, passcode, { fallback: true });
  const src =
    rev > 0 && rawSrc && !rawSrc.startsWith("blob:") && !rawSrc.startsWith("data:")
      ? `${rawSrc}${rawSrc.includes("?") ? "&" : "?"}v=${rev}`
      : rawSrc;
  const handleError = createArtErrorHandler({ packRef: packKey, officialCode: passcode });
  return (
    <img
      src={src}
      alt={alt}
      onError={handleError}
      style={{
        width: 38,
        height: 55,
        objectFit: "cover",
        borderRadius: 3,
        border: "1px solid var(--border-strong)",
        background: "var(--bg-input)",
        flexShrink: 0,
      }}
    />
  );
}

export function CardFormEditor({
  packKey,
  setCodePrefix,
  passcodeBlock,
  cards,
  mechanics,
  allMechanicsByPack,
  selectedPasscode,
  onSelectPasscode,
  onCardsChanged,
  verifyResults,
  onVerifyResult,
  artRevisions,
  onArtUpdated,
  artSubstantive,
  artChangeNote,
  onArtSubstantiveChange,
  onArtChangeNoteChange,
  onOpenVisualEditor,
  onToast,
}: CardFormEditorProps) {
  const { debugMode } = useDebugMode();
  const [searchQuery, setSearchQuery] = useState("");
  const [isNewDraft, setIsNewDraft] = useState(false);
  const [draft, setDraft] = useState<CardDraft>(() =>
    createEmptyDraft(
      computeNextFreePasscode(cards, passcodeBlock),
      cards.length + 1,
      setCodePrefix
    )
  );
  const [saving, setSaving] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [setcodeHexInput, setSetcodeHexInput] = useState("0x0000");
  const [numericInputs, setNumericInputs] = useState<
    Partial<Record<"level" | "atk" | "def" | "lscale" | "rscale", string>>
  >({});

  const selectedCard = useMemo(
    () => cards.find((c) => c.passcode === selectedPasscode) ?? null,
    [cards, selectedPasscode]
  );

  const handleNumericChange = (
    field: "level" | "atk" | "def" | "lscale" | "rscale",
    raw: string
  ) => {
    setNumericInputs((prev) => ({ ...prev, [field]: raw }));
    if (raw.trim() !== "") {
      const parsed = Number(raw);
      if (Number.isFinite(parsed)) {
        setDraft((p) => ({ ...p, [field]: parsed }));
      }
    }
  };

  const handleNumericBlur = (
    field: "level" | "atk" | "def" | "lscale" | "rscale"
  ) => {
    setNumericInputs((prev) => {
      if (!(field in prev)) return prev;
      const raw = (prev[field] ?? "").trim();
      const next = { ...prev };
      delete next[field];
      if (raw === "") {
        setDraft((p) => ({ ...p, [field]: 0 }));
      }
      return next;
    });
  };

  // Sync draft when selected card or pack changes
  useEffect(() => {
    setConfirmDelete(false);
    if (isNewDraft) return;
    if (selectedCard) {
      const next = cardToDraft(selectedCard);
      setDraft(next);
      setNumericInputs({});
      setSetcodeHexInput(formatSetcodeHex(next.setcode));
    } else if (cards.length > 0) {
      onSelectPasscode(cards[0].passcode);
    } else {
      const nextCode = computeNextFreePasscode([], passcodeBlock);
      const empty = createEmptyDraft(nextCode, 1, setCodePrefix);
      setDraft(empty);
      setNumericInputs({});
      setSetcodeHexInput("0x0000");
      setIsNewDraft(true);
    }
  }, [
    selectedCard,
    isNewDraft,
    cards,
    passcodeBlock,
    setCodePrefix,
    onSelectPasscode,
  ]);

  // Combined custom races from current pack + all subscribed/workspace packs
  const raceOptions = useMemo(() => {
    const map = new Map<number, { value: number; label: string; badge?: string }>();
    for (const r of STANDARD_RACES) {
      map.set(r.value, { value: r.value, label: r.label });
    }
    const addCustomRaces = (
      list: Array<Record<string, unknown>> | undefined,
      sourceLabel: string
    ) => {
      if (!Array.isArray(list)) return;
      for (const item of list) {
        const val = raceValueFromDescriptor(item);
        const name = String(item.name || "").trim();
        if (val && name && !map.has(val)) {
          map.set(val, {
            value: val,
            label: `${name} (Custom · ${sourceLabel})`,
            badge: sourceLabel,
          });
        }
      }
    };
    addCustomRaces(mechanics?.custom_races, "This Pack");
    for (const [pkey, mech] of Object.entries(allMechanicsByPack)) {
      addCustomRaces(mech?.custom_races, pkey.replace(/^workspace:/, ""));
    }
    return Array.from(map.values());
  }, [mechanics, allMechanicsByPack]);

  // Combined custom types & custom setcodes for dynamic pills
  const customTypeOptions = useMemo(() => {
    const out: Array<{
      key: string;
      name: string;
      setcodeVal: number | null;
      typeMask: number | null;
      label: string;
      source: string;
    }> = [];
    const seen = new Set<string>();
    const collect = (mech: MechanicsDescriptor | undefined, source: string) => {
      for (const item of mech?.custom_types || []) {
        const name = String(item.name || "").trim();
        if (!name || seen.has(name.toLowerCase())) continue;
        seen.add(name.toLowerCase());
        const scVal = parseIntOrHex(item.setcode ?? item.setcode_int);
        const typeMask = parseIntOrHex(item.type_mask);
        out.push({
          key: `${source}:${name}`,
          name,
          setcodeVal: scVal,
          typeMask,
          label: typeof item.label === "string" ? item.label : "",
          source,
        });
      }
    };
    collect(mechanics, "pack");
    for (const [pkey, mech] of Object.entries(allMechanicsByPack)) {
      collect(mech, pkey.replace(/^workspace:/, ""));
    }
    return out;
  }, [mechanics, allMechanicsByPack]);

  const customSetcodeOptions = useMemo(() => {
    const out: Array<{
      key: string;
      name: string;
      value: number;
      hex: string;
      source: string;
    }> = [];
    const seen = new Set<number>();
    const collect = (mech: MechanicsDescriptor | undefined, source: string) => {
      for (const item of mech?.custom_setcodes || []) {
        const name = String(item.name || "").trim();
        const val = parseIntOrHex(item.setcode ?? item.value ?? item.id);
        if (!name || !val || val <= 0 || seen.has(val)) continue;
        seen.add(val);
        out.push({
          key: `${source}:${val}`,
          name,
          value: val,
          hex: `0x${val.toString(16).padStart(4, "0")}`,
          source,
        });
      }
    };
    collect(mechanics, "pack");
    for (const [pkey, mech] of Object.entries(allMechanicsByPack)) {
      collect(mech, pkey.replace(/^workspace:/, ""));
    }
    return out;
  }, [mechanics, allMechanicsByPack]);

  const filteredCards = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return cards;
    return cards.filter(
      (c) =>
        c.name.toLowerCase().includes(q) ||
        String(c.passcode).includes(q) ||
        (typeof c.set_id === "string" && c.set_id.toLowerCase().includes(q))
    );
  }, [cards, searchQuery]);

  const currentFrame = inferFrameType(draft.type);
  const isSpellOrTrap = (draft.type & 0x6) !== 0;
  const isMonster = !isSpellOrTrap;
  const isPendulum = isMonster && (draft.type & 0x1000000) !== 0;
  const isLink = isMonster && (draft.type & 0x4000000) !== 0;
  const activeSetcodes = useMemo(
    () => unpackSetcodes(draft.setcode),
    [draft.setcode]
  );

  const handleStartNewCard = () => {
    const nextCode = computeNextFreePasscode(cards, passcodeBlock);
    const empty = createEmptyDraft(nextCode, cards.length + 1, setCodePrefix);
    setDraft(empty);
    setSetcodeHexInput("0x0000");
    setIsNewDraft(true);
    setConfirmDelete(false);
    onSelectPasscode(null);
  };

  const handleSelectExistingCard = (passcode: number) => {
    setIsNewDraft(false);
    setConfirmDelete(false);
    onSelectPasscode(passcode);
  };

  const handleFrameTypeChange = (label: FrameTypeLabel) => {
    const spec = FRAME_TYPES.find((f) => f.label === label);
    if (!spec) return;
    setDraft((prev) => {
      if (spec.kind === "spell" || spec.kind === "trap") {
        return {
          ...prev,
          type: spec.bitmask,
          attribute: 0,
          race: 0,
          level: 0,
          atk: 0,
          def: 0,
        };
      }
      // Preserve compatible monster flags like Tuner / SPSummon / Flip / Spirit / Union / Gemini / Toon
      const preservedFlags =
        prev.type & (0x1000 | 0x2000000 | 0x200000 | 0x200 | 0x400 | 0x800 | 0x400000);
      const nextType = spec.bitmask | preservedFlags;
      return {
        ...prev,
        type: nextType,
        attribute: prev.attribute || 0x10,
        race: prev.race || 0x1,
        level: prev.level || 4,
      };
    });
  };

  const toggleMonsterSubflag = (bit: number) => {
    setDraft((prev) => {
      const hasBit = (prev.type & bit) !== 0;
      let nextType = hasBit ? prev.type & ~bit : prev.type | bit;
      if (bit === 0x20) {
        // Toggle Normal (0x10) inversely when toggling Effect (0x20) on basic monsters
        if (!hasBit) {
          nextType = nextType & ~0x10;
        } else if ((nextType & (0x40 | 0x80 | 0x2000 | 0x800000 | 0x4000000)) === 0) {
          nextType = nextType | 0x10;
        }
      }
      return { ...prev, type: nextType };
    });
  };

  const toggleCustomTypePill = (opt: {
    name: string;
    setcodeVal: number | null;
    typeMask: number | null;
    label: string;
  }) => {
    setDraft((prev) => {
      const exists = prev.functional_classes.includes(opt.name);
      const nextClasses = exists
        ? prev.functional_classes.filter((x) => x !== opt.name)
        : [...prev.functional_classes, opt.name];

      let nextSetcode = prev.setcode;
      if (opt.setcodeVal && opt.setcodeVal > 0) {
        const current = unpackSetcodes(prev.setcode);
        const updated = exists
          ? current.filter((c) => c !== opt.setcodeVal)
          : [...current, opt.setcodeVal];
        nextSetcode = packSetcodes(updated);
      }
      setSetcodeHexInput(formatSetcodeHex(nextSetcode));

      let nextType = prev.type;
      if (!exists && opt.typeMask && opt.typeMask > 0) {
        nextType = opt.typeMask;
      }

      const nextLabel =
        !exists && !prev.custom_type_label && opt.label
          ? opt.label
          : prev.custom_type_label;

      return {
        ...prev,
        functional_classes: nextClasses,
        setcode: nextSetcode,
        type: nextType,
        custom_type_label: nextLabel,
      };
    });
  };

  const toggleSetcodePill = (val: number) => {
    setDraft((prev) => {
      const current = unpackSetcodes(prev.setcode);
      const exists = current.includes(val);
      const updated = exists
        ? current.filter((c) => c !== val)
        : [...current, val];
      const packed = packSetcodes(updated);
      setSetcodeHexInput(formatSetcodeHex(packed));
      return { ...prev, setcode: packed };
    });
  };

  const buildPayload = (): Partial<CardRecord> & { passcode: number } => {
    const parsedPasscode = parseIntOrHex(draft.passcode);
    if (!parsedPasscode || parsedPasscode <= 0) {
      throw new Error("Passcode must be a positive integer.");
    }
    if (!draft.name.trim()) {
      throw new Error("Card name cannot be empty.");
    }

    const base: Partial<CardRecord> & { passcode: number } = {
      passcode: parsedPasscode,
      name: draft.name.trim(),
      set_id: draft.set_id.trim() || undefined,
      ot: 3,
      alias: 0,
      setcode: draft.setcode,
      type: draft.type,
      atk: isMonster ? draft.atk : 0,
      def: isMonster && !isLink ? draft.def : 0,
      level: isMonster ? draft.level : 0,
      lscale: isPendulum ? draft.lscale : null,
      rscale: isPendulum ? draft.rscale : null,
      race: isMonster ? draft.race : 0,
      attribute: isMonster ? draft.attribute : 0,
      category: 0,
      limit: draft.limit,
      functional_classes: draft.functional_classes,
      custom_type_label: draft.custom_type_label.trim() || undefined,
      strings: draft.strings.slice(0, 16),
      effect_text: isPendulum
        ? draft.monster_effect || draft.effect_text
        : draft.effect_text,
    };

    if (isPendulum) {
      base.pendulum_effect = draft.pendulum_effect;
      base.monster_effect = draft.monster_effect;
    }

    return base;
  };

  const handleSaveCard = async (e?: React.FormEvent) => {
    e?.preventDefault();
    let payload: Partial<CardRecord> & { passcode: number };
    try {
      payload = buildPayload();
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "Invalid card data");
      return;
    }

    setSaving(true);
    try {
      if (isNewDraft || !selectedCard) {
        const res = await studioApi.createCard(packKey, payload);
        setIsNewDraft(false);
        await onCardsChanged();
        onSelectPasscode(res.passcode);
        onToast("success", `Created "${res.card.name}" (${res.passcode}).`);
      } else {
        const res = await studioApi.updateCard(
          packKey,
          selectedCard.passcode,
          payload
        );
        await onCardsChanged();
        onSelectPasscode(res.passcode);
        onToast("success", `Saved changes to "${res.card.name}".`);
      }
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to save card"
      );
    } finally {
      setSaving(false);
    }
  };

  const handleVerifyCurrentCard = async () => {
    let payload: Partial<CardRecord> & { passcode: number };
    try {
      payload = buildPayload();
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "Invalid card data");
      return;
    }

    setVerifying(true);
    try {
      const res = await studioApi.verifyCard({
        pack: packKey,
        passcode: payload.passcode,
        card: payload,
      });
      const ok = Boolean(res.ok);
      const result: CardVerifyResult = {
        passcode: payload.passcode,
        name: payload.name,
        ok,
        engine_tested: Boolean(res.engine_tested),
        errors: Array.isArray(res.errors) ? res.errors.map(String) : [],
        warnings: Array.isArray(res.warnings) ? res.warnings.map(String) : [],
        trace_events:
          typeof res.trace_events === "number" ? res.trace_events : 0,
      };
      onVerifyResult(result);
      if (ok) {
        onToast(
          "success",
          debugMode
            ? `Verified "${payload.name}" (${
                result.engine_tested ? "ocgcore engine pass" : "Lua syntax pass"
              }).`
            : `Verified "${payload.name}" cleanly.`
        );
      } else {
        onToast(
          "error",
          `${debugMode ? "Verification failed" : "Check failed"}: ${
            result.errors[0] || "Check script/metadata"
          }`
        );
      }
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to verify card"
      );
    } finally {
      setVerifying(false);
    }
  };

  const handleDeleteCard = async () => {
    if (!selectedCard) return;
    if (!confirmDelete) {
      setConfirmDelete(true);
      return;
    }
    setDeleting(true);
    try {
      await studioApi.deleteCard(packKey, selectedCard.passcode);
      setConfirmDelete(false);
      onSelectPasscode(null);
      await onCardsChanged();
      onToast("info", `Deleted "${selectedCard.name}" (${selectedCard.passcode}).`);
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to delete card"
      );
    } finally {
      setDeleting(false);
    }
  };

  const activeVerify =
    !isNewDraft && selectedCard ? verifyResults[selectedCard.passcode] : undefined;

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "280px minmax(0, 1fr)",
        gap: 16,
        alignItems: "start",
      }}
    >
      {/* Left Sidebar: Pack Cards List */}
      <aside
        className="panel"
        style={{
          padding: 12,
          display: "flex",
          flexDirection: "column",
          gap: 10,
          maxHeight: "calc(100vh - 210px)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <div style={{ position: "relative", flex: 1 }}>
            <Search
              size={13}
              color="var(--text-muted)"
              style={{
                position: "absolute",
                left: 9,
                top: "50%",
                transform: "translateY(-50%)",
                pointerEvents: "none",
              }}
            />
            <input
              type="text"
              className="input"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Filter cards..."
              style={{ paddingLeft: 28, fontSize: 12.5 }}
            />
          </div>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={handleStartNewCard}
            title="Create a new custom card"
          >
            <Plus size={14} />
            <span>New</span>
          </button>
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: 6,
            overflowY: "auto",
            paddingRight: 2,
          }}
        >
          {isNewDraft ? (
            <div
              style={{
                padding: "9px 10px",
                borderRadius: "var(--radius-sm)",
                background: "var(--accent-amber-dim)",
                border: "1px solid var(--accent-amber-border)",
                fontSize: 12.5,
              }}
            >
              <div style={{ fontWeight: 600, color: "var(--accent-amber)" }}>
                + New Card Draft
              </div>
              {debugMode ? (
                <div className="mono" style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                  Passcode {draft.passcode}
                </div>
              ) : null}
            </div>
          ) : null}

          {filteredCards.length === 0 ? (
            <div
              style={{
                padding: 18,
                textAlign: "center",
                color: "var(--text-muted)",
                fontSize: 12,
              }}
            >
              {cards.length === 0
                ? "No cards in pack yet. Fill out the form to create your first card."
                : "No cards match your filter."}
            </div>
          ) : (
            filteredCards.map((card) => {
              const isSelected =
                !isNewDraft && selectedPasscode === card.passcode;
              const vres = verifyResults[card.passcode];
              const rev = artRevisions[card.passcode] || 0;
              return (
                <button
                  key={card.passcode}
                  type="button"
                  onClick={() => handleSelectExistingCard(card.passcode)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 9,
                    padding: 8,
                    borderRadius: "var(--radius-sm)",
                    border: `1px solid ${
                      isSelected
                        ? "var(--accent-cyan-border)"
                        : "var(--border-subtle)"
                    }`,
                    background: isSelected
                      ? "var(--accent-cyan-dim)"
                      : "var(--bg-elevated)",
                    textAlign: "left",
                    cursor: "pointer",
                    width: "100%",
                  }}
                >
                  <CardListThumb
                    packKey={packKey}
                    passcode={card.passcode}
                    alt={card.name}
                    rev={rev}
                  />
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div
                      style={{
                        fontSize: 12.5,
                        fontWeight: 600,
                        color: "var(--text-primary)",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {card.name}
                    </div>
                    <div
                      style={{
                        fontSize: 11,
                        color: "var(--text-secondary)",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                      }}
                    >
                      {summarizeCardLine(card)}
                    </div>
                    {(debugMode || vres) ? (
                      <div
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 5,
                          marginTop: 4,
                          flexWrap: "wrap",
                        }}
                      >
                        {debugMode ? (
                          <span
                            className="badge mono"
                            style={{ padding: "1px 6px", fontSize: 10 }}
                          >
                            {card.passcode}
                          </span>
                        ) : null}
                        {vres ? (
                          <span
                            className={`badge ${
                              vres.ok ? "badge-emerald" : "badge-rose"
                            }`}
                            style={{ padding: "1px 6px", fontSize: 10 }}
                          >
                            {vres.ok ? (
                              <CheckCircle2 size={10} />
                            ) : (
                              <XCircle size={10} />
                            )}
                            <span>
                              {vres.ok
                                ? "Verified"
                                : debugMode
                                ? "Error"
                                : "Check Failed"}
                            </span>
                          </span>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                </button>
              );
            })
          )}
        </div>
      </aside>

      {/* Main Editor + Art Dropzone Grid */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "minmax(0, 1fr) 310px",
          gap: 16,
          alignItems: "start",
        }}
      >
        {/* Main Card Metadata Form */}
        <form className="panel" onSubmit={handleSaveCard}>
          <div className="panel-header">
            <div>
              <h3 className="panel-title">
                <span>
                  {isNewDraft || !selectedCard
                    ? "New Custom Card"
                    : selectedCard.name}
                </span>
                {debugMode ? (
                  <span className="badge badge-cyan mono">
                    #{draft.passcode || "auto"}
                  </span>
                ) : null}
                {activeVerify ? (
                  <span
                    className={`badge ${
                      activeVerify.ok ? "badge-emerald" : "badge-rose"
                    }`}
                  >
                    {activeVerify.ok ? (
                      <CheckCircle2 size={11} />
                    ) : (
                      <XCircle size={11} />
                    )}
                    <span>
                      {debugMode
                        ? activeVerify.ok
                          ? activeVerify.engine_tested
                            ? "ocgcore Verified"
                            : "Syntax Verified"
                          : "Verify Failed"
                        : activeVerify.ok
                        ? "Verified"
                        : "Check Failed"}
                    </span>
                  </span>
                ) : null}
              </h3>
            </div>

            <div style={{ display: "flex", flexWrap: "wrap", gap: 7 }}>
              {!isNewDraft && selectedCard && onOpenVisualEditor ? (
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  onClick={() =>
                    onOpenVisualEditor(packKey, selectedCard.passcode)
                  }
                >
                  <Blocks size={13} />
                  <span>Edit Effects Visually / Lua →</span>
                </button>
              ) : null}

              <button
                type="button"
                className="btn btn-sm"
                disabled={verifying}
                onClick={handleVerifyCurrentCard}
              >
                {verifying ? (
                  <RefreshCw size={13} className="spin" />
                ) : (
                  <FlaskConical size={13} color="var(--accent-cyan)" />
                )}
                <span>Verify Card</span>
              </button>

              <button
                type="submit"
                className="btn btn-primary btn-sm"
                disabled={saving}
              >
                {saving ? (
                  <RefreshCw size={13} className="spin" />
                ) : (
                  <Save size={13} />
                )}
                <span>
                  {saving
                    ? "Saving..."
                    : isNewDraft || !selectedCard
                    ? "Create Card"
                    : "Save Card"}
                </span>
              </button>

              {!isNewDraft && selectedCard ? (
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  disabled={deleting}
                  onClick={handleDeleteCard}
                >
                  <Trash2 size={13} />
                  <span>{confirmDelete ? "Confirm Delete?" : "Delete"}</span>
                </button>
              ) : null}
            </div>
          </div>

          {activeVerify && !activeVerify.ok && activeVerify.errors.length > 0 ? (
            <div className="callout callout-rose" style={{ marginBottom: 14 }}>
              <XCircle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <div style={{ fontSize: 12 }}>
                <strong>Verification Errors:</strong>{" "}
                {activeVerify.errors.join(" | ")}
              </div>
            </div>
          ) : null}

          {/* Identity Row */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: debugMode
                ? "minmax(180px, 2fr) 130px 135px 110px"
                : "minmax(180px, 2fr) 140px 130px",
              gap: 10,
              marginBottom: 12,
            }}
          >
            <div className="field-group">
              <FieldLabel
                htmlFor="card-name-input"
                label="Card Name"
                optional={false}
                tooltip="Display name printed at the top of the card."
              />
              <input
                id="card-name-input"
                type="text"
                className="input"
                value={draft.name}
                onChange={(e) =>
                  setDraft((p) => ({ ...p, name: e.target.value }))
                }
                placeholder="e.g. Astral Vanguard"
                required
              />
            </div>

            <div className="field-group">
              <FieldLabel
                htmlFor="card-set-id-input"
                label="Set ID"
                optional={true}
                tooltip="Optional collector set code shown on the card (e.g. ASTR-EN001)."
              />
              <input
                id="card-set-id-input"
                type="text"
                className="input mono"
                value={draft.set_id}
                onChange={(e) =>
                  setDraft((p) => ({ ...p, set_id: e.target.value }))
                }
                placeholder={`${(setCodePrefix || "CUST").toUpperCase()}-EN001`}
              />
            </div>

            {debugMode ? (
              <div className="field-group">
                <FieldLabel
                  htmlFor="card-passcode-input"
                  label="Passcode"
                  optional={false}
                  tooltip="Unique 9-digit card ID in EDOPro, auto-assigned from your pack's reserved block."
                />
                <input
                  id="card-passcode-input"
                  type="number"
                  className="input mono"
                  value={draft.passcode}
                  readOnly={!isNewDraft && Boolean(selectedCard)}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, passcode: e.target.value }))
                  }
                />
              </div>
            ) : null}

            <div className="field-group">
              <FieldLabel
                htmlFor="card-limit-select"
                label="Copy Limit"
                optional={false}
                tooltip="Maximum copies allowed per deck (3 Unlimited, 2 Semi-Limited, 1 Limited, 0 Forbidden)."
              />
              <select
                id="card-limit-select"
                className="select"
                value={draft.limit}
                onChange={(e) =>
                  setDraft((p) => ({ ...p, limit: Number(e.target.value) }))
                }
              >
                <option value={3}>3 (Unlimited)</option>
                <option value={2}>2 (Semi-Limited)</option>
                <option value={1}>1 (Limited)</option>
                <option value={0}>0 (Forbidden)</option>
              </select>
            </div>
          </div>

          {/* Frame, Attribute, Race */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: isMonster
                ? "1fr 1fr 1.3fr"
                : "1fr",
              gap: 10,
              marginBottom: 12,
            }}
          >
            <div className="field-group">
              <FieldLabel
                htmlFor="card-frame-select"
                label="Frame Type"
                optional={false}
                tooltip="Card border and category (Monster, Fusion, Synchro, Xyz, Link, Spell, or Trap)."
              />
              <select
                id="card-frame-select"
                className="select"
                value={currentFrame}
                onChange={(e) =>
                  handleFrameTypeChange(e.target.value as FrameTypeLabel)
                }
              >
                <optgroup label="Monsters">
                  {FRAME_TYPES.filter((f) => f.kind === "monster").map((f) => (
                    <option key={f.label} value={f.label}>
                      {f.label}
                    </option>
                  ))}
                </optgroup>
                <optgroup label="Spells">
                  {FRAME_TYPES.filter((f) => f.kind === "spell").map((f) => (
                    <option key={f.label} value={f.label}>
                      {f.label}
                    </option>
                  ))}
                </optgroup>
                <optgroup label="Traps">
                  {FRAME_TYPES.filter((f) => f.kind === "trap").map((f) => (
                    <option key={f.label} value={f.label}>
                      {f.label}
                    </option>
                  ))}
                </optgroup>
              </select>
            </div>

            {isMonster ? (
              <>
                <div className="field-group">
                  <FieldLabel
                    htmlFor="card-attribute-select"
                    label="Attribute"
                    optional={false}
                    tooltip="Monster Elemental Attribute (EARTH, WATER, FIRE, WIND, LIGHT, DARK, or DIVINE)."
                  />
                  <select
                    id="card-attribute-select"
                    className="select"
                    value={draft.attribute}
                    onChange={(e) =>
                      setDraft((p) => ({
                        ...p,
                        attribute: Number(e.target.value),
                      }))
                    }
                  >
                    {ATTRIBUTES.map((a) => (
                      <option key={a.value} value={a.value}>
                        {a.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="card-race-select"
                    label="Monster Type"
                    optional={false}
                    tooltip="Monster Type / Race (standard types or custom Monster Types defined in Mechanics)."
                  />
                  <select
                    id="card-race-select"
                    className="select"
                    value={draft.race}
                    onChange={(e) =>
                      setDraft((p) => ({
                        ...p,
                        race: Number(e.target.value),
                      }))
                    }
                  >
                    {raceOptions.map((r) => (
                      <option key={r.value} value={r.value}>
                        {r.label}
                      </option>
                    ))}
                  </select>
                </div>
              </>
            ) : null}
          </div>

          {/* Monster Stats + Subtypes */}
          {isMonster ? (
            <>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: isPendulum
                    ? "repeat(5, minmax(0, 1fr))"
                    : "repeat(3, minmax(0, 1fr))",
                  gap: 10,
                  marginBottom: 12,
                }}
              >
                <div className="field-group">
                  <FieldLabel
                    htmlFor="card-level-input"
                    label={
                      currentFrame === "Xyz"
                        ? "Rank"
                        : isLink
                        ? "Link Rating"
                        : "Level"
                    }
                    optional={false}
                    tooltip={
                      currentFrame === "Xyz"
                        ? "Xyz Monster Rank (1–13)."
                        : isLink
                        ? "Link Monster Rating (1–8)."
                        : "Monster Level (1–13)."
                    }
                  />
                  <input
                    id="card-level-input"
                    type="number"
                    min={0}
                    max={13}
                    className="input mono"
                    value={numericInputs.level ?? String(draft.level)}
                    onChange={(e) => handleNumericChange("level", e.target.value)}
                    onBlur={() => handleNumericBlur("level")}
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="card-atk-input"
                    label="ATK"
                    optional={false}
                    tooltip="Monster Attack points (use -2 for ? ATK)."
                  />
                  <input
                    id="card-atk-input"
                    type="number"
                    className="input mono"
                    value={numericInputs.atk ?? String(draft.atk)}
                    onChange={(e) => handleNumericChange("atk", e.target.value)}
                    onBlur={() => handleNumericBlur("atk")}
                  />
                </div>

                {!isLink ? (
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="card-def-input"
                      label="DEF"
                      optional={false}
                      tooltip="Monster Defense points (use -2 for ? DEF)."
                    />
                    <input
                      id="card-def-input"
                      type="number"
                      className="input mono"
                      value={numericInputs.def ?? String(draft.def)}
                      onChange={(e) => handleNumericChange("def", e.target.value)}
                      onBlur={() => handleNumericBlur("def")}
                    />
                  </div>
                ) : (
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="card-def-link-input"
                      label="DEF (Link)"
                      optional={false}
                      tooltip="Link Monsters do not have a DEF stat."
                    />
                    <input
                      id="card-def-link-input"
                      type="text"
                      className="input mono"
                      value="—"
                      disabled
                    />
                  </div>
                )}

                {isPendulum ? (
                  <>
                    <div className="field-group">
                      <FieldLabel
                        htmlFor="card-lscale-input"
                        label="Left Scale"
                        optional={false}
                        tooltip="Left Pendulum Scale value (0–13)."
                      />
                      <input
                        id="card-lscale-input"
                        type="number"
                        min={0}
                        max={13}
                        className="input mono"
                        value={numericInputs.lscale ?? String(draft.lscale)}
                        onChange={(e) =>
                          handleNumericChange("lscale", e.target.value)
                        }
                        onBlur={() => handleNumericBlur("lscale")}
                      />
                    </div>
                    <div className="field-group">
                      <FieldLabel
                        htmlFor="card-rscale-input"
                        label="Right Scale"
                        optional={false}
                        tooltip="Right Pendulum Scale value (0–13)."
                      />
                      <input
                        id="card-rscale-input"
                        type="number"
                        min={0}
                        max={13}
                        className="input mono"
                        value={numericInputs.rscale ?? String(draft.rscale)}
                        onChange={(e) =>
                          handleNumericChange("rscale", e.target.value)
                        }
                        onBlur={() => handleNumericBlur("rscale")}
                      />
                    </div>
                  </>
                ) : null}
              </div>

              <div className="field-group" style={{ marginBottom: 14 }}>
                <FieldLabel
                  label="Monster Subtype Flags"
                  optional={true}
                  tooltip="Optional secondary monster traits like Effect, Tuner, Pendulum, Flip, or Spirit."
                />
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {MONSTER_SUBFLAGS.map((flag) => {
                    const active = (draft.type & flag.bit) !== 0;
                    return (
                      <button
                        key={flag.bit}
                        type="button"
                        className={`btn btn-sm ${
                          active ? "btn-cyan" : "btn-ghost"
                        }`}
                        onClick={() => toggleMonsterSubflag(flag.bit)}
                      >
                        {flag.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            </>
          ) : null}

          {/* Dynamic Custom Types / Setcodes / Mechanics Pills */}
          <div
            style={{
              padding: 12,
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-subtle)",
              marginBottom: 14,
              display: "flex",
              flexDirection: "column",
              gap: 10,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 6 }}>
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  fontSize: 12.5,
                  fontWeight: 600,
                }}
              >
                <Sparkles size={14} color="var(--accent-amber)" />
                <span>Custom Abilities, Subtypes &amp; Archetype Setcodes</span>
              </span>
              {debugMode ? (
                <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  Setcode: {formatSetcodeHex(draft.setcode)}
                </span>
              ) : null}
            </div>

            {customTypeOptions.length > 0 ? (
              <div className="field-group">
                <FieldLabel
                  label="Custom Types"
                  optional={true}
                  tooltip="Assign custom abilities or sub-properties defined in your pack's Mechanics tab."
                />
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {customTypeOptions.map((opt) => {
                    const checked = draft.functional_classes.includes(opt.name);
                    return (
                      <label
                        key={opt.key}
                        className={`badge ${
                          checked ? "badge-amber" : ""
                        }`}
                        style={{ cursor: "pointer", padding: "5px 10px" }}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleCustomTypePill(opt)}
                          style={{ accentColor: "var(--accent-amber)" }}
                        />
                        <span>{opt.name}</span>
                        {debugMode && opt.setcodeVal ? (
                          <span className="mono" style={{ opacity: 0.8 }}>
                            0x{opt.setcodeVal.toString(16).padStart(4, "0")}
                          </span>
                        ) : null}
                      </label>
                    );
                  })}
                </div>
              </div>
            ) : null}

            {customSetcodeOptions.length > 0 ? (
              <div className="field-group">
                <FieldLabel
                  label="Archetype / Custom Setcodes"
                  optional={true}
                  tooltip="Tag this card as part of one or more custom archetypes defined in your pack."
                />
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {customSetcodeOptions.map((sc) => {
                    const checked = activeSetcodes.includes(sc.value);
                    return (
                      <label
                        key={sc.key}
                        className={`badge ${checked ? "badge-cyan" : ""}`}
                        style={{ cursor: "pointer", padding: "5px 10px" }}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleSetcodePill(sc.value)}
                          style={{ accentColor: "var(--accent-cyan)" }}
                        />
                        <span>{sc.name}</span>
                        {debugMode ? (
                          <span className="mono" style={{ opacity: 0.8 }}>
                            {sc.hex}
                          </span>
                        ) : null}
                      </label>
                    );
                  })}
                </div>
              </div>
            ) : null}

            <div
              style={{
                display: "grid",
                gridTemplateColumns: debugMode ? "160px 1fr" : "1fr",
                gap: 10,
              }}
            >
              {debugMode ? (
                <div className="field-group">
                  <FieldLabel
                    htmlFor="card-raw-setcode-input"
                    label="Raw Setcode (Hex)"
                    optional={true}
                    tooltip="Raw packed hexadecimal setcode value stored in the card database."
                  />
                  <input
                    id="card-raw-setcode-input"
                    type="text"
                    className="input mono"
                    value={setcodeHexInput}
                    onChange={(e) => {
                      const txt = e.target.value;
                      setSetcodeHexInput(txt);
                      const parsed = parseIntOrHex(txt);
                      if (parsed !== null && parsed >= 0) {
                        setDraft((p) => ({ ...p, setcode: parsed }));
                      }
                    }}
                    placeholder="0x0000"
                  />
                </div>
              ) : null}
              <div className="field-group">
                <FieldLabel
                  htmlFor="card-custom-type-label-input"
                  label="Custom Type Box Label"
                  optional={true}
                  tooltip="Optional custom bracketed type line shown on generated card frames (e.g. [Celestial / Transcendent / Effect])."
                />
                <input
                  id="card-custom-type-label-input"
                  type="text"
                  className="input"
                  value={draft.custom_type_label}
                  onChange={(e) =>
                    setDraft((p) => ({
                      ...p,
                      custom_type_label: e.target.value,
                    }))
                  }
                  placeholder="e.g. [Celestial / Pendulum / Transcendent / Effect]"
                />
              </div>
            </div>
          </div>

          {/* Card Effect Text */}
          {isPendulum ? (
            <div className="grid-2" style={{ marginBottom: 14 }}>
              <div className="field-group">
                <FieldLabel
                  htmlFor="card-pend-effect-input"
                  label="Pendulum Effect"
                  optional={true}
                  tooltip="Effect text shown in the Pendulum Scale box."
                />
                <textarea
                  id="card-pend-effect-input"
                  className="textarea"
                  rows={5}
                  value={draft.pendulum_effect}
                  onChange={(e) =>
                    setDraft((p) => ({ ...p, pendulum_effect: e.target.value }))
                  }
                  placeholder="Enter Pendulum Scale effect text..."
                />
              </div>
              <div className="field-group">
                <FieldLabel
                  htmlFor="card-monster-effect-input"
                  label="Monster Effect"
                  optional={true}
                  tooltip="Monster effect or flavor text shown in the main card text box."
                />
                <textarea
                  id="card-monster-effect-input"
                  className="textarea"
                  rows={5}
                  value={draft.monster_effect}
                  onChange={(e) =>
                    setDraft((p) => ({
                      ...p,
                      monster_effect: e.target.value,
                      effect_text: e.target.value,
                    }))
                  }
                  placeholder="Enter Monster effect text..."
                />
              </div>
            </div>
          ) : (
            <div className="field-group" style={{ marginBottom: 14 }}>
              <FieldLabel
                htmlFor="card-effect-text-input"
                label="Card Effect / Flavor Text"
                optional={true}
                tooltip="Card rules text or flavor text displayed on the card."
              />
              <textarea
                id="card-effect-text-input"
                className="textarea"
                rows={5}
                value={draft.effect_text}
                onChange={(e) =>
                  setDraft((p) => ({ ...p, effect_text: e.target.value }))
                }
                placeholder="Write PSCT card effect text..."
              />
            </div>
          )}

          {/* UI Prompt Strings (str1..str16) — Debug Mode only */}
          {debugMode ? (
            <div className="field-group">
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  marginBottom: 4,
                }}
              >
                <FieldLabel
                  label={`UI Prompt Strings (str1..str16 — ${draft.strings.length}/16)`}
                  optional={true}
                  tooltip="In-game prompt strings referenced by card Lua scripts via aux.Stringid(id, 0..15)."
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={draft.strings.length >= 16}
                  onClick={() =>
                    setDraft((p) => ({
                      ...p,
                      strings: [...p.strings, ""],
                    }))
                  }
                >
                  <Plus size={12} />
                  <span>Add String</span>
                </button>
              </div>

              {draft.strings.length === 0 ? (
                <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  No prompt strings defined (used by <span className="mono">aux.Stringid(id, 0..15)</span>).
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  {draft.strings.map((s, idx) => (
                    <div
                      key={idx}
                      style={{ display: "flex", alignItems: "center", gap: 8 }}
                    >
                      <span
                        className="badge mono"
                        style={{ minWidth: 52, justifyContent: "center" }}
                      >
                        str{idx + 1}
                      </span>
                      <input
                        type="text"
                        className="input"
                        value={s}
                        onChange={(e) => {
                          const val = e.target.value;
                          setDraft((p) => ({
                            ...p,
                            strings: p.strings.map((item, i) =>
                              i === idx ? val : item
                            ),
                          }));
                        }}
                        placeholder={`Prompt string #${idx} for aux.Stringid`}
                      />
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() =>
                          setDraft((p) => ({
                            ...p,
                            strings: p.strings.filter((_, i) => i !== idx),
                          }))
                        }
                        aria-label={`Remove str${idx + 1}`}
                      >
                        <X size={13} />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : null}
        </form>

        {/* Right Column: Drag-and-Drop Art Importer & Live Preview */}
        <ArtDropzone
          packKey={packKey}
          passcode={
            !isNewDraft && selectedCard ? selectedCard.passcode : null
          }
          cardName={draft.name}
          hasArt={Boolean(!isNewDraft && selectedCard?.has_art)}
          artRevision={
            !isNewDraft && selectedCard
              ? artRevisions[selectedCard.passcode] || 0
              : 0
          }
          artSubstantive={artSubstantive}
          artChangeNote={artChangeNote}
          onArtSubstantiveChange={onArtSubstantiveChange}
          onArtChangeNoteChange={onArtChangeNoteChange}
          onArtUpdated={onArtUpdated}
          onToast={onToast}
        />
      </div>
    </div>
  );
}
