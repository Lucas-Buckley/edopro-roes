/// <reference types="vite/client" />

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
} from "react";
import {
  Download,
  Eye,
  FastForward,
  FileUp,
  LogOut,
  MessageSquare,
  Pause,
  Play,
  Radio,
  RotateCcw,
  Send,
  SkipBack,
  SkipForward,
  Sparkles,
  Swords,
} from "lucide-react";
import {
  studioApi,
  type CardRecord,
  type DeckDetail,
  type DeckSummary,
  type MechanicsDescriptor,
  type PackSubscription,
  type StudioStatus,
  type WorkspacePackSummary,
} from "../api/client";
import type { ToastKind } from "../components/ToastBanner";
import {
  CardInspectorPanel,
  type CardInspectorData,
  type CustomMechanicDefinition,
} from "../components/duel/CardInspectorPanel";
import { DuelField } from "../components/duel/DuelField";
import { PromptModal } from "../components/duel/PromptModal";
import { useDebugMode } from "../context/DebugModeContext";
import "../components/duel/duel.css";
import {
  STOC_CHAT,
  STOC_CHAT_2,
  STOC_DUEL_END,
  STOC_DUEL_START,
  STOC_ERROR_MSG,
  STOC_GAME_MSG,
  STOC_TYPE_CHANGE,
  decodeStocChat,
  decodeStocChat2,
  decodeStocErrorMsg,
  decodeStocTypeChange,
  encodeCtosChat,
  encodeCtosResponse,
  encodeCtosSurrender,
} from "../duel/edoproProtocol";
import {
  ATTRIBUTE_DARK,
  ATTRIBUTE_EARTH,
  ATTRIBUTE_LIGHT,
  ATTRIBUTE_WIND,
  DUEL_MODE_MR5,
  POS_FACEUP,
  TYPE_EFFECT,
  TYPE_MONSTER,
  TYPE_NORMAL,
  TYPE_QUICKPLAY,
  TYPE_SPELL,
  TYPE_TRAP,
  buildSelectChainResponse,
  createInitialDuelBoardState,
  parseOcgMessage,
  reduceDuelBoardState,
  type DuelBoardState,
} from "../duel/ocgMessages";
import {
  ReplayPlayer,
  ReplayRecorder,
  parseRecordedDuelReplay,
  type RecordedCustomCardInput,
  type RecordedDuelReplay,
} from "../duel/replayRecorder";
import type {
  BridgeWasmRoomHost,
  CrossPlayRoomClient,
} from "../duel/roomTransport";
import {
  WasmDuelHost,
  type CardRegistrationInput,
  type DeckList,
  type EmittedStocPacket,
} from "../duel/wasmDuelHost";

export interface CustomCardInspectorSeed {
  name?: string;
  desc?: string;
  artUrl?: string;
  packId?: string;
  packKey?: string;
  creatorId?: string;
  creatorAnchor?: string;
  sourceUrl?: string;
  customMechanics?: Array<{ name: string; summary: string }>;
  type?: number;
  atk?: number;
  def?: number;
  level?: number;
  lscale?: number | null;
  rscale?: number | null;
  race?: number | string;
  attribute?: number;
  strings?: string[];
  customTypeLabel?: string;
}

export interface ActiveMultiplayerDuelSession {
  mode: "multiplayer";
  roomClient: CrossPlayRoomClient;
  localPlayer: 0 | 1;
  playerNames: [string, string];
  wasmHost?: BridgeWasmRoomHost | null;
  initialBoardState?: DuelBoardState | null;
  customCardsMap?: Record<number, CustomCardInspectorSeed>;
  onLeaveDuel?: () => void;
}

export interface DuelPageProps {
  status?: StudioStatus | null;
  activeSession?: ActiveMultiplayerDuelSession | null;
  initialDeckId?: string;
  onRefreshStatus?: () => Promise<void>;
  notify?: (kind: ToastKind, title: string, message?: string) => void;
}

type DuelPageMode = "sandbox" | "multiplayer" | "replay";

interface BuiltInCardDef {
  code: number;
  name: string;
  type: number;
  atk: number;
  def: number;
  level: number;
  race: number;
  attribute: number;
  desc: string;
  strings?: string[];
  lua?: string;
  isCustom?: boolean;
  customTypeLabel?: string;
  customMechanics?: CustomMechanicDefinition[];
}

const BUILTIN_SAMPLE_CARDS: ReadonlyArray<BuiltInCardDef> = [
  {
    code: 46986414,
    name: "Dark Magician",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 2500,
    def: 2100,
    level: 7,
    race: 0x2, // Spellcaster
    attribute: ATTRIBUTE_DARK,
    desc: "The ultimate wizard in terms of attack and defense.",
  },
  {
    code: 89631139,
    name: "Blue-Eyes White Dragon",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 3000,
    def: 2500,
    level: 8,
    race: 0x2000, // Dragon
    attribute: ATTRIBUTE_LIGHT,
    desc: "This legendary dragon is a powerful engine of destruction.",
  },
  {
    code: 70781052,
    name: "Summoned Skull",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 2500,
    def: 1200,
    level: 6,
    race: 0x8, // Fiend
    attribute: ATTRIBUTE_DARK,
    desc: "A fiend with dark powers for confusing the enemy.",
  },
  {
    code: 43096270,
    name: "Alexandrite Dragon",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 2000,
    def: 100,
    level: 4,
    race: 0x2000, // Dragon
    attribute: ATTRIBUTE_LIGHT,
    desc: "Many of the Czars' lost jewels can be found in the scales of this priceless dragon.",
  },
  {
    code: 14898066,
    name: "Vorse Raider",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 1900,
    def: 1200,
    level: 4,
    race: 0x8000, // Beast-Warrior
    attribute: ATTRIBUTE_DARK,
    desc: "This wicked Beast-Warrior does every horrid thing imaginable.",
  },
  {
    code: 11091375,
    name: "Luster Dragon",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 1900,
    def: 1600,
    level: 4,
    race: 0x2000, // Dragon
    attribute: ATTRIBUTE_WIND,
    desc: "A very beautiful dragon covered with sapphire.",
  },
  {
    code: 97590288,
    name: "La Jinn the Mystical Genie of the Lamp",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 1800,
    def: 1000,
    level: 4,
    race: 0x8, // Fiend
    attribute: ATTRIBUTE_DARK,
    desc: "A genie of the lamp that's at the beck and call of its master.",
  },
  {
    code: 91152256,
    name: "Celtic Guardian",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 1400,
    def: 1200,
    level: 4,
    race: 0x1, // Warrior
    attribute: ATTRIBUTE_EARTH,
    desc: "An elf who learned to wield a sword, he baffles enemies with lightning-swift attacks.",
  },
  {
    code: 15025844,
    name: "Mystical Elf",
    type: TYPE_MONSTER | TYPE_NORMAL,
    atk: 800,
    def: 2000,
    level: 4,
    race: 0x2, // Spellcaster
    attribute: ATTRIBUTE_LIGHT,
    desc: "A delicate elf that lacks offense, but has a terrific defense backed by mystical power.",
  },
  {
    code: 990000101,
    name: "Aether Vanguard Scout",
    type: TYPE_MONSTER | TYPE_EFFECT,
    atk: 1700,
    def: 1200,
    level: 4,
    race: 0x1,
    attribute: ATTRIBUTE_LIGHT,
    isCustom: true,
    strings: ["Search 1 monster from your Deck"],
    desc: "If this card is Normal Summoned: You can add 1 monster from your Deck to your hand.",
    lua: `local s,id=GetID()
function s.initial_effect(c)
  local e1=Effect.CreateEffect(c)
  e1:SetDescription(aux.Stringid(id,0))
  e1:SetCategory(CATEGORY_TOHAND+CATEGORY_SEARCH)
  e1:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)
  e1:SetProperty(EFFECT_FLAG_DELAY)
  e1:SetCode(EVENT_SUMMON_SUCCESS)
  e1:SetTarget(s.thtg)
  e1:SetOperation(s.thop)
  c:RegisterEffect(e1)
end
function s.thfilter(c)
  return c:IsMonster() and c:IsAbleToHand()
end
function s.thtg(e,tp,eg,ep,ev,re,r,rp,chk)
  if chk==0 then return Duel.IsExistingMatchingCard(s.thfilter,tp,LOCATION_DECK,0,1,nil) end
  Duel.SetOperationInfo(0,CATEGORY_TOHAND,nil,1,tp,LOCATION_DECK)
end
function s.thop(e,tp,eg,ep,ev,re,r,rp)
  Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)
  local g=Duel.SelectMatchingCard(tp,s.thfilter,tp,LOCATION_DECK,0,1,1,nil)
  if #g>0 then
    Duel.SendtoHand(g,nil,REASON_EFFECT)
    Duel.ConfirmCards(1-tp,g)
  end
end`,
  },
  {
    code: 990000102,
    name: "Eternal Shore Blessing",
    type: TYPE_SPELL,
    atk: 0,
    def: 0,
    level: 0,
    race: 0,
    attribute: 0,
    isCustom: true,
    desc: "Draw 1 card, and if you do, gain 500 LP.",
    lua: `local s,id=GetID()
function s.initial_effect(c)
  local e1=Effect.CreateEffect(c)
  e1:SetCategory(CATEGORY_DRAW+CATEGORY_RECOVER)
  e1:SetType(EFFECT_TYPE_ACTIVATE)
  e1:SetCode(EVENT_FREE_CHAIN)
  e1:SetTarget(s.target)
  e1:SetOperation(s.activate)
  c:RegisterEffect(e1)
end
function s.target(e,tp,eg,ep,ev,re,r,rp,chk)
  if chk==0 then return Duel.IsPlayerCanDraw(tp,1) end
  Duel.SetOperationInfo(0,CATEGORY_DRAW,nil,0,tp,1)
  Duel.SetOperationInfo(0,CATEGORY_RECOVER,nil,0,tp,500)
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
  if Duel.Draw(tp,1,REASON_EFFECT)>0 then
    Duel.Recover(tp,500,REASON_EFFECT)
  end
end`,
  },
  {
    code: 990000103,
    name: "Mantle Surge",
    type: TYPE_SPELL | TYPE_QUICKPLAY,
    atk: 0,
    def: 0,
    level: 0,
    race: 0,
    attribute: 0,
    isCustom: true,
    customMechanics: [
      {
        name: "Mantle",
        summary:
          "Mantle spells empower monsters in battle and during chains with temporary combat buffs.",
        category: "Sample Mechanic",
      },
    ],
    desc: "Target 1 face-up monster on the field; it gains 600 ATK until the end of this turn.",
    lua: `local s,id=GetID()
function s.initial_effect(c)
  local e1=Effect.CreateEffect(c)
  e1:SetCategory(CATEGORY_ATKCHANGE)
  e1:SetType(EFFECT_TYPE_ACTIVATE)
  e1:SetProperty(EFFECT_FLAG_CARD_TARGET+EFFECT_FLAG_DAMAGE_STEP)
  e1:SetCode(EVENT_FREE_CHAIN)
  e1:SetHintTiming(TIMING_DAMAGE_STEP)
  e1:SetTarget(s.target)
  e1:SetOperation(s.activate)
  c:RegisterEffect(e1)
end
function s.target(e,tp,eg,ep,ev,re,r,rp,chk,chkc)
  if chkc then return chkc:IsLocation(LOCATION_MZONE) and chkc:IsFaceup() end
  if chk==0 then return Duel.IsExistingTarget(Card.IsFaceup,tp,LOCATION_MZONE,LOCATION_MZONE,1,nil) end
  Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATKDEF)
  Duel.SelectTarget(tp,Card.IsFaceup,tp,LOCATION_MZONE,LOCATION_MZONE,1,1,nil)
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
  local tc=Duel.GetFirstTarget()
  if tc and tc:IsRelateToEffect(e) and tc:IsFaceup() then
    local e1=Effect.CreateEffect(e:GetHandler())
    e1:SetType(EFFECT_TYPE_SINGLE)
    e1:SetCode(EFFECT_UPDATE_ATTACK)
    e1:SetValue(600)
    e1:SetReset(RESET_EVENT+RESETS_STANDARD+RESET_PHASE+PHASE_END)
    tc:RegisterEffect(e1)
  end
end`,
  },
  {
    code: 990000104,
    name: "Seal Break Snare",
    type: TYPE_TRAP,
    atk: 0,
    def: 0,
    level: 0,
    race: 0,
    attribute: 0,
    isCustom: true,
    customMechanics: [
      {
        name: "Seal",
        summary:
          "Sample counter-trap/disruption card demonstrating chain timing windows during battle and Main Phase.",
        category: "Sample Mechanic",
      },
    ],
    desc: "Target 1 monster your opponent controls; destroy it.",
    lua: `local s,id=GetID()
function s.initial_effect(c)
  local e1=Effect.CreateEffect(c)
  e1:SetCategory(CATEGORY_DESTROY)
  e1:SetType(EFFECT_TYPE_ACTIVATE)
  e1:SetProperty(EFFECT_FLAG_CARD_TARGET)
  e1:SetCode(EVENT_FREE_CHAIN)
  e1:SetTarget(s.target)
  e1:SetOperation(s.activate)
  c:RegisterEffect(e1)
end
function s.target(e,tp,eg,ep,ev,re,r,rp,chk,chkc)
  if chkc then return chkc:IsLocation(LOCATION_MZONE) and chkc:IsControler(1-tp) end
  if chk==0 then return Duel.IsExistingTarget(aux.TRUE,tp,0,LOCATION_MZONE,1,nil) end
  Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_DESTROY)
  local g=Duel.SelectTarget(tp,aux.TRUE,tp,0,LOCATION_MZONE,1,1,nil)
  Duel.SetOperationInfo(0,CATEGORY_DESTROY,g,1,0,0)
end
function s.activate(e,tp,eg,ep,ev,re,r,rp)
  local tc=Duel.GetFirstTarget()
  if tc and tc:IsRelateToEffect(e) then
    Duel.Destroy(tc,REASON_EFFECT)
  end
end`,
  },
  {
    code: 990000105,
    name: "Undying Shore Sentinel",
    type: TYPE_MONSTER | TYPE_EFFECT,
    atk: 1900,
    def: 1500,
    level: 4,
    race: 0x100000,
    attribute: ATTRIBUTE_DARK,
    isCustom: true,
    customTypeLabel: "[Psychic / Undying / Effect]",
    strings: ["Undying Revival: Special Summon from GY"],
    customMechanics: [
      {
        name: "Undying",
        summary:
          "Sample Undying showcase effect allowing a monster in the GY to Special Summon itself once per turn.",
        category: "Custom Mechanic",
      },
    ],
    desc: "Once per turn, if this card is in your GY: You can Special Summon this card.",
    lua: `local s,id=GetID()
function s.initial_effect(c)
  local e1=Effect.CreateEffect(c)
  e1:SetDescription(aux.Stringid(id,0))
  e1:SetCategory(CATEGORY_SPECIAL_SUMMON)
  e1:SetType(EFFECT_TYPE_IGNITION)
  e1:SetRange(LOCATION_GRAVE)
  e1:SetCountLimit(1,id)
  e1:SetTarget(s.sptg)
  e1:SetOperation(s.spop)
  c:RegisterEffect(e1)
end
function s.sptg(e,tp,eg,ep,ev,re,r,rp,chk)
  local c=e:GetHandler()
  if chk==0 then return Duel.GetLocationCount(tp,LOCATION_MZONE)>0 and c:IsCanBeSpecialSummoned(e,0,tp,false,false) end
  Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,c,1,0,0)
end
function s.spop(e,tp,eg,ep,ev,re,r,rp)
  local c=e:GetHandler()
  if c:IsRelateToEffect(e) then
    Duel.SpecialSummon(c,0,tp,tp,false,false,POS_FACEUP)
  end
end`,
  },
];

const SAMPLE_DECK_ARCANE: DeckList = {
  main: [
    990000101, 990000101, 990000101,
    990000105, 990000105, 990000105,
    46986414, 46986414, 46986414,
    70781052, 70781052, 70781052,
    97590288, 97590288, 97590288,
    91152256, 91152256, 91152256,
    15025844, 15025844, 15025844,
    990000102, 990000102, 990000102,
    990000103, 990000103, 990000103,
    990000104, 990000104, 990000104,
    14898066, 14898066, 14898066,
    43096270, 43096270, 43096270,
    11091375, 11091375, 11091375,
    990000101,
  ],
  extra: [],
  side: [],
};

const SAMPLE_DECK_DRAGON: DeckList = {
  main: [
    89631139, 89631139, 89631139,
    43096270, 43096270, 43096270,
    11091375, 11091375, 11091375,
    14898066, 14898066, 14898066,
    990000101, 990000101, 990000101,
    990000105, 990000105, 990000105,
    97590288, 97590288, 97590288,
    990000102, 990000102, 990000102,
    990000103, 990000103, 990000103,
    990000104, 990000104, 990000104,
    91152256, 91152256, 91152256,
    15025844, 15025844, 15025844,
    70781052, 70781052, 70781052,
    46986414,
  ],
  extra: [],
  side: [],
};

let cachedLuaCoreZip: Uint8Array | null = null;

function resolveWebAssetUrl(relPath: string): string {
  if (typeof window === "undefined") return relPath;
  const baseHref =
    typeof document !== "undefined" && document.baseURI
      ? document.baseURI
      : window.location.href;
  const envBase = import.meta.env.BASE_URL || "./";
  const relBase = envBase === "/" ? "/" : "./";
  const appBase = new URL(relBase, baseHref).href;
  return new URL(relPath, appBase).href;
}

async function loadLuaCoreZipBytes(): Promise<Uint8Array> {
  if (cachedLuaCoreZip) return cachedLuaCoreZip;
  const url = resolveWebAssetUrl("assets/official/lua-core.zip");
  const resp = await fetch(url, { credentials: "same-origin" });
  if (!resp.ok) {
    throw new Error(`Failed to fetch lua-core.zip (${resp.status})`);
  }
  const bytes = new Uint8Array(await resp.arrayBuffer());
  cachedLuaCoreZip = bytes;
  return bytes;
}

function randomSeed64(): bigint {
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    const arr = new Uint32Array(2);
    crypto.getRandomValues(arr);
    return (BigInt(arr[1]!) << 32n) | BigInt(arr[0]!);
  }
  return BigInt(Date.now());
}

function extractMechanicsFromDescriptor(
  mech?: MechanicsDescriptor
): CustomMechanicDefinition[] {
  if (!mech) return [];
  const defs: CustomMechanicDefinition[] = [];
  for (const kw of mech.keywords ?? []) {
    const name = String(kw.name ?? kw.label ?? "").trim();
    if (name) {
      defs.push({
        name,
        summary: String(kw.summary ?? kw.description ?? ""),
        category: "Keyword",
        helper: typeof kw.call === "string" ? kw.call : undefined,
      });
    }
  }
  for (const ct of mech.custom_types ?? []) {
    const name = String(ct.name ?? ct.label ?? "").trim();
    if (name) {
      defs.push({
        name,
        summary: String(ct.summary ?? ct.description ?? ""),
        category: "Custom Type",
      });
    }
  }
  for (const cr of mech.custom_races ?? []) {
    const name = String(cr.name ?? "").trim();
    if (name) {
      defs.push({
        name,
        summary: String(cr.summary ?? cr.description ?? ""),
        category: "Custom Race",
      });
    }
  }
  for (const cc of mech.custom_counters ?? []) {
    const name = String(cc.name ?? "").trim();
    if (name) {
      defs.push({
        name,
        summary: String(cc.summary ?? cc.description ?? ""),
        category: "Counter",
      });
    }
  }
  return defs;
}

function buildPackShowcaseDeck(cards: CardRecord[]): DeckList {
  const main: number[] = [];
  const extra: number[] = [];
  const extraMask = 0x40 | 0x2000 | 0x800000 | 0x4000000;
  for (const c of cards) {
    if ((c.type & extraMask) !== 0) {
      for (let i = 0; i < 2 && extra.length < 15; i++) extra.push(c.passcode);
    } else {
      for (let i = 0; i < 3 && main.length < 40; i++) main.push(c.passcode);
    }
  }
  let idx = 0;
  while (main.length < 40) {
    main.push(SAMPLE_DECK_ARCANE.main[idx % SAMPLE_DECK_ARCANE.main.length]!);
    idx++;
  }
  return { main, extra, side: [] };
}

interface ChatLogLine {
  id: string;
  sender: string;
  text: string;
  system?: boolean;
}

export function DuelPage({
  status,
  activeSession,
  initialDeckId,
  onRefreshStatus,
  notify,
}: DuelPageProps) {
  const { debugMode } = useDebugMode();
  const [mode, setMode] = useState<DuelPageMode>(() =>
    activeSession ? "multiplayer" : "sandbox"
  );

  // Catalog & saved decks for sandbox
  const [savedDecks, setSavedDecks] = useState<DeckSummary[]>([]);
  const [subscribedPacks, setSubscribedPacks] = useState<PackSubscription[]>([]);
  const [workspacePacks, setWorkspacePacks] = useState<WorkspacePackSummary[]>([]);
  const [p1DeckChoice, setP1DeckChoice] = useState(() =>
    initialDeckId ? `saved:${initialDeckId}` : "sample:arcane-roes"
  );

  useEffect(() => {
    if (initialDeckId) {
      setP1DeckChoice(`saved:${initialDeckId}`);
    }
  }, [initialDeckId]);
  const [p2DeckChoice, setP2DeckChoice] = useState("sample:dragon-vanguard");
  const [p1NameInput, setP1NameInput] = useState("Player 1");
  const [p2NameInput, setP2NameInput] = useState("Player 2");

  // Card metadata registry for CardInspectorPanel & PromptModal
  const [cardMetadata, setCardMetadata] = useState<Record<number, CardInspectorData>>(() => {
    const initial: Record<number, CardInspectorData> = {};
    for (const c of BUILTIN_SAMPLE_CARDS) {
      initial[c.code] = {
        code: c.code,
        name: c.name,
        desc: c.desc,
        type: c.type,
        atk: c.atk,
        def: c.def,
        level: c.level,
        race: c.race,
        attribute: c.attribute,
        strings: c.strings,
        isCustom: c.isCustom,
        customTypeLabel: c.customTypeLabel,
        customMechanics: c.customMechanics,
      };
    }
    return initial;
  });
  const officialFetchInFlight = useRef<Set<number>>(new Set());

  // Inspector & Subscribe state
  const [inspectedCard, setInspectedCard] = useState<CardInspectorData | null>(null);
  const [subscribedOverrideKeys, setSubscribedOverrideKeys] = useState<Set<string>>(
    () => new Set()
  );
  const [subscribingPackKey, setSubscribingPackKey] = useState<string | null>(null);

  // Sandbox state
  const sandboxHostRef = useRef<WasmDuelHost | null>(null);
  const sandboxHandleRef = useRef<ReturnType<WasmDuelHost["runDualSeatSandbox"]> | null>(null);
  const sandboxRecorderRef = useRef<ReplayRecorder | null>(null);
  const [sandboxRunning, setSandboxRunning] = useState(false);
  const [sandboxLoading, setSandboxLoading] = useState(false);
  const [sandboxSeatStates, setSandboxSeatStates] = useState<
    [DuelBoardState, DuelBoardState]
  >(() => [createInitialDuelBoardState(0), createInitialDuelBoardState(1)]);
  const [sandboxAwaiting, setSandboxAwaiting] = useState<number | null>(null);
  const [seatViewMode, setSeatViewMode] = useState<"auto" | 0 | 1>("auto");
  const [autoPassChains, setAutoPassChains] = useState(false);
  const [recordedReplay, setRecordedReplay] = useState<RecordedDuelReplay | null>(null);

  // Multiplayer state
  const [mpBoardState, setMpBoardState] = useState<DuelBoardState>(() =>
    activeSession?.initialBoardState ?? createInitialDuelBoardState(activeSession?.localPlayer ?? 0)
  );
  const [mpLocalSeat, setMpLocalSeat] = useState<0 | 1>(activeSession?.localPlayer ?? 0);
  const [mpEnded, setMpEnded] = useState(false);
  const [mpChatLog, setMpChatLog] = useState<ChatLogLine[]>([]);
  const [mpChatInput, setMpChatInput] = useState("");

  // Replay state
  const replayPlayerRef = useRef<ReplayPlayer | null>(null);
  const [loadedReplay, setLoadedReplay] = useState<RecordedDuelReplay | null>(null);
  const [replayBoardState, setReplayBoardState] = useState<DuelBoardState>(() =>
    createInitialDuelBoardState(0)
  );
  const [replayPerspective, setReplayPerspective] = useState<0 | 1>(0);
  const [replayStep, setReplayStep] = useState(0);
  const [replayTotalSteps, setReplayTotalSteps] = useState(0);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState<1 | 2 | 4>(1);
  const [replayLoading, setReplayLoading] = useState(false);

  const emitToast = useCallback(
    (kind: ToastKind, title: string, message?: string) => {
      if (notify) notify(kind, title, message);
    },
    [notify]
  );

  // Switch to multiplayer tab automatically when an active session is passed in.
  useEffect(() => {
    if (activeSession) {
      setMode("multiplayer");
      setMpLocalSeat(activeSession.localPlayer);
      setMpEnded(false);
      if (activeSession.initialBoardState) {
        setMpBoardState(activeSession.initialBoardState);
      } else if (activeSession.wasmHost) {
        setMpBoardState(
          activeSession.wasmHost.duelHost.getBoardState(activeSession.localPlayer)
        );
      } else {
        setMpBoardState(createInitialDuelBoardState(activeSession.localPlayer));
      }
      if (activeSession.customCardsMap) {
        setCardMetadata((prev) => {
          const next = { ...prev };
          for (const [rawCode, seed] of Object.entries(activeSession.customCardsMap ?? {})) {
            const code = Number(rawCode);
            if (!Number.isFinite(code) || code <= 0) continue;
            next[code] = {
              ...next[code],
              code,
              name: seed.name ?? next[code]?.name,
              desc: seed.desc ?? next[code]?.desc,
              artUrl: seed.artUrl ?? next[code]?.artUrl,
              packId: seed.packId ?? next[code]?.packId,
              packKey: seed.packKey ?? next[code]?.packKey,
              creatorId: seed.creatorId ?? next[code]?.creatorId,
              creatorAnchor: seed.creatorAnchor ?? next[code]?.creatorAnchor,
              sourceUrl: seed.sourceUrl ?? next[code]?.sourceUrl,
              customMechanics: seed.customMechanics ?? next[code]?.customMechanics,
              type: seed.type ?? next[code]?.type,
              atk: seed.atk ?? next[code]?.atk,
              def: seed.def ?? next[code]?.def,
              level: seed.level ?? next[code]?.level,
              lscale: seed.lscale ?? next[code]?.lscale,
              rscale: seed.rscale ?? next[code]?.rscale,
              race: seed.race ?? next[code]?.race,
              attribute: seed.attribute ?? next[code]?.attribute,
              strings: seed.strings ?? next[code]?.strings,
              customTypeLabel: seed.customTypeLabel ?? next[code]?.customTypeLabel,
              isCustom: true,
            };
          }
          return next;
        });
      }
    }
  }, [activeSession]);

  // Load saved decks, subscribed packs, and workspace packs for sandbox & subscription checks.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [decksRes, packsRes, wsRes] = await Promise.allSettled([
        studioApi.listDecks(),
        studioApi.listPacks(),
        studioApi.listWorkspace(),
      ]);
      if (cancelled) return;
      if (decksRes.status === "fulfilled") {
        setSavedDecks(decksRes.value.decks ?? []);
      }
      if (packsRes.status === "fulfilled") {
        setSubscribedPacks(packsRes.value.packs ?? []);
      }
      if (wsRes.status === "fulfilled") {
        setWorkspacePacks(wsRes.value.packs ?? []);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [status]);

  // Cleanup WASM hosts on unmount.
  useEffect(() => {
    return () => {
      sandboxHostRef.current?.dispose();
      sandboxHostRef.current = null;
      replayPlayerRef.current?.dispose();
      replayPlayerRef.current = null;
    };
  }, []);

  const subscribedPackKeys = useMemo(() => {
    const set = new Set<string>(subscribedOverrideKeys);
    for (const p of subscribedPacks) {
      if (p.pack_key) set.add(p.pack_key);
      if (p.pack_id) set.add(p.pack_id);
    }
    if (status?.subscriptions) {
      for (const [k, s] of Object.entries(status.subscriptions)) {
        set.add(k);
        if (s.pack_key) set.add(s.pack_key);
        if (s.pack_id) set.add(s.pack_id);
      }
    }
    return set;
  }, [status, subscribedOverrideKeys, subscribedPacks]);

  const workspacePackKeys = useMemo(() => {
    const set = new Set<string>();
    for (const w of workspacePacks) {
      if (w.pack_key) set.add(w.pack_key);
      if (w.pack_id) set.add(w.pack_id);
    }
    return set;
  }, [workspacePacks]);

  const lookupCard = useCallback(
    (code: number): CardInspectorData | undefined => {
      const entry = cardMetadata[code];
      if (!entry) return undefined;
      const isSubscribed = Boolean(
        (entry.packKey && subscribedPackKeys.has(entry.packKey)) ||
          (entry.packId && subscribedPackKeys.has(entry.packId))
      );
      const isWorkspace = Boolean(
        (entry.packKey && workspacePackKeys.has(entry.packKey)) ||
          (entry.packId && workspacePackKeys.has(entry.packId))
      );
      return { ...entry, isSubscribed, isWorkspace };
    },
    [cardMetadata, subscribedPackKeys, workspacePackKeys]
  );

  // Lazy-fetch official card metadata when inspecting or viewing unknown passcodes.
  const ensureOfficialCardMetadata = useCallback(async (code: number) => {
    if (code <= 0 || code >= 990000000) return;
    if (officialFetchInFlight.current.has(code)) return;
    officialFetchInFlight.current.add(code);
    try {
      const inspected = await studioApi.inspectOfficialCard(code);
      const c = inspected.card;
      setCardMetadata((prev) => ({
        ...prev,
        [code]: {
          ...prev[code],
          code: c.passcode,
          name: c.name,
          desc: c.effect_text || c.desc,
          type: c.type,
          atk: c.atk,
          def: c.def,
          level: c.level,
          lscale: c.lscale,
          rscale: c.rscale,
          race: c.race,
          attribute: c.attribute,
          strings: c.strings,
          isCustom: false,
        },
      }));
    } catch {
      // Official CDB may be unavailable for some codes; ignore silently.
    }
  }, []);

  const handleInspectCard = useCallback(
    (card: CardInspectorData) => {
      setInspectedCard(card);
      if (!card.isFaceDown && card.code > 0 && !cardMetadata[card.code]?.name) {
        void ensureOfficialCardMetadata(card.code);
      }
    },
    [cardMetadata, ensureOfficialCardMetadata]
  );

  const handleSubscribePack = useCallback(
    async (card: CardInspectorData) => {
      const key = card.packKey || card.packId || "";
      const source =
        card.sourceUrl ||
        card.packKey ||
        (card.creatorAnchor && card.packId
          ? `${card.creatorAnchor}/${card.packId}`
          : card.packId || "");
      if (!source && !key) {
        emitToast("warning", "Cannot subscribe", "Missing pack source URL or pack key.");
        return;
      }
      setSubscribingPackKey(key || source);
      try {
        await studioApi.subscribePack({
          source,
          creator_id: card.creatorId ?? undefined,
          pack_id: card.packId ?? undefined,
        });
        setSubscribedOverrideKeys((prev) => {
          const next = new Set(prev);
          if (card.packKey) next.add(card.packKey);
          if (card.packId) next.add(card.packId);
          return next;
        });
        if (onRefreshStatus) {
          await onRefreshStatus();
        }
        emitToast(
          "success",
          "Subscribed to pack",
          `${card.packKey || card.packId || "Custom pack"} permanently added to your profile.`
        );
      } catch (err) {
        emitToast(
          "error",
          "Pack subscription failed",
          err instanceof Error ? err.message : "Could not subscribe to pack"
        );
      } finally {
        setSubscribingPackKey(null);
      }
    },
    [emitToast, onRefreshStatus]
  );

  // =========================================================================
  // Sandbox Execution & Controls
  // =========================================================================

  const resolveDeckChoice = useCallback(
    async (
      choice: string
    ): Promise<{
      deck: DeckList;
      packKeys: string[];
      deckDetail?: DeckDetail;
    }> => {
      if (choice === "sample:arcane-roes") {
        return { deck: SAMPLE_DECK_ARCANE, packKeys: [] };
      }
      if (choice === "sample:dragon-vanguard") {
        return { deck: SAMPLE_DECK_DRAGON, packKeys: [] };
      }
      if (choice.startsWith("pack:")) {
        const packKey = choice.slice("pack:".length);
        const info = await studioApi.getPackInfo(packKey);
        return {
          deck: buildPackShowcaseDeck(info.cards ?? []),
          packKeys: [packKey],
        };
      }
      if (choice.startsWith("deck:")) {
        const deckId = choice.slice("deck:".length);
        const res = await studioApi.getDeck(deckId);
        const d = res.deck;
        return {
          deck: { main: d.main, extra: d.extra, side: d.side },
          packKeys: (d.custom_packs ?? []).map((p) => p.pack_key).filter(Boolean),
          deckDetail: d,
        };
      }
      return { deck: SAMPLE_DECK_ARCANE, packKeys: [] };
    },
    []
  );

  const startSandboxDuel = useCallback(async () => {
    setSandboxLoading(true);
    try {
      sandboxHostRef.current?.dispose();
      sandboxHostRef.current = null;
      sandboxHandleRef.current = null;

      const [res0, res1, luaCoreZip] = await Promise.all([
        resolveDeckChoice(p1DeckChoice),
        resolveDeckChoice(p2DeckChoice),
        loadLuaCoreZipBytes(),
      ]);

      const wasmUrl = resolveWebAssetUrl("runtime/ocgcore.mjs");
      const seed = randomSeed64();
      const host = await WasmDuelHost.create({
        wasmUrl,
        seed,
        hostInfo: {
          duelFlagLow: DUEL_MODE_MR5,
          noCheckDeckContent: true,
        },
      });
      await host.registerLuaCoreZip(luaCoreZip);

      const registeredMeta: Record<number, CardInspectorData> = {};
      const customSnapshots: RecordedCustomCardInput[] = [];

      // 1. Register built-in sample cards & scripts
      for (const c of BUILTIN_SAMPLE_CARDS) {
        host.registerCard({
          code: c.code,
          type: c.type,
          atk: c.atk,
          def: c.def,
          level: c.level,
          race: c.race,
          attribute: c.attribute,
        });
        if (c.lua) {
          host.registerScript(`c${c.code}.lua`, c.lua);
        }
        registeredMeta[c.code] = {
          code: c.code,
          name: c.name,
          desc: c.desc,
          type: c.type,
          atk: c.atk,
          def: c.def,
          level: c.level,
          race: c.race,
          attribute: c.attribute,
          strings: c.strings,
          isCustom: c.isCustom,
          customTypeLabel: c.customTypeLabel,
          customMechanics: c.customMechanics,
        };
        if (c.isCustom) {
          customSnapshots.push({
            code: c.code,
            type: c.type,
            atk: c.atk,
            def: c.def,
            level: c.level,
            race: c.race,
            attribute: c.attribute,
            name: c.name,
            effectText: c.desc,
            strings: c.strings,
            script: c.lua,
          });
        }
      }

      // 2. Register workspace & subscribed packs referenced by decks (or already loaded)
      const allPackKeys = new Set<string>([
        ...res0.packKeys,
        ...res1.packKeys,
        ...workspacePacks.map((w) => w.pack_key),
        ...subscribedPacks.map((s) => s.pack_key),
      ]);

      const packInfos = await Promise.allSettled(
        Array.from(allPackKeys).map((pk) => studioApi.getPackInfo(pk))
      );

      for (const result of packInfos) {
        if (result.status !== "fulfilled") continue;
        const info = result.value;
        const mechDefs = extractMechanicsFromDescriptor(info.mechanics);
        const creatorId = info.subscription?.creator_id ?? info.pack_key.split("/")[0] ?? "";
        const packId = info.subscription?.pack_id ?? info.pack_key.split("/")[1] ?? "";
        const sourceUrl = info.subscription?.source_url ?? "";

        for (const card of info.cards ?? []) {
          const reg: CardRegistrationInput = {
            code: card.passcode,
            alias: card.alias,
            setcode: card.setcode,
            type: card.type,
            atk: card.atk,
            def: card.def,
            level: card.level,
            lscale: card.lscale,
            rscale: card.rscale,
            race: card.race,
            attribute: card.attribute,
          };
          host.registerCard(reg);
          if (card.lua_source) {
            host.registerScript(`c${card.passcode}.lua`, card.lua_source);
          }
          registeredMeta[card.passcode] = {
            code: card.passcode,
            name: card.name,
            desc: card.effect_text,
            artUrl: card.has_art ? `/api/art/preview/${encodeURIComponent(info.pack_key)}/${card.passcode}.png` : undefined,
            packKey: info.pack_key,
            packId,
            packDisplayName: info.subscription?.display_name,
            creatorId,
            creatorAnchor: info.subscription?.creator_anchor,
            sourceUrl,
            type: card.type,
            atk: card.atk,
            def: card.def,
            level: card.level,
            lscale: card.lscale,
            rscale: card.rscale,
            race: card.race,
            attribute: card.attribute,
            strings: card.strings,
            customTypeLabel:
              typeof card.custom_type_label === "string"
                ? card.custom_type_label
                : undefined,
            customMechanics: mechDefs,
            isCustom: true,
          };
          customSnapshots.push({
            code: card.passcode,
            alias: card.alias,
            setcode: card.setcode,
            type: card.type,
            atk: card.atk,
            def: card.def,
            level: card.level,
            lscale: card.lscale,
            rscale: card.rscale,
            race: card.race,
            attribute: card.attribute,
            name: card.name,
            effectText: card.effect_text,
            strings: card.strings,
            script: card.lua_source,
            pack: {
              packKey: info.pack_key,
              creatorId,
              packId,
              displayName: info.subscription?.display_name,
              packVersion: info.subscription?.pack_version,
              sourceUrl,
            },
          });
        }
      }

      // 3. Register deck card metadata and lazy-load any missing official cards + scripts
      const deckMetaRecords = {
        ...(res0.deckDetail?.cards ?? {}),
        ...(res1.deckDetail?.cards ?? {}),
      };
      for (const meta of Object.values(deckMetaRecords)) {
        if (!registeredMeta[meta.passcode]) {
          host.registerCard({
            code: meta.passcode,
            alias: meta.alias,
            setcode: meta.setcode,
            type: meta.type,
            atk: meta.atk,
            def: meta.def,
            level: meta.level,
            lscale: meta.lscale,
            rscale: meta.rscale,
            race: meta.race,
            attribute: meta.attribute,
          });
          registeredMeta[meta.passcode] = {
            code: meta.passcode,
            name: meta.name,
            desc: meta.effect_text || meta.desc,
            artUrl: meta.art_url,
            packKey: meta.pack_key,
            packId: meta.pack_id,
            creatorId: meta.creator_id,
            type: meta.type,
            atk: meta.atk,
            def: meta.def,
            level: meta.level,
            lscale: meta.lscale,
            rscale: meta.rscale,
            race: meta.race,
            attribute: meta.attribute,
            isCustom: meta.is_custom,
          };
        }
      }

      const uniqueCodes = new Set<number>([
        ...res0.deck.main,
        ...res0.deck.extra,
        ...res1.deck.main,
        ...res1.deck.extra,
      ]);
      const officialToLoad = Array.from(uniqueCodes).filter(
        (code) =>
          code > 0 &&
          code < 990000000 &&
          !BUILTIN_SAMPLE_CARDS.some((b) => b.code === code)
      );

      if (officialToLoad.length > 0) {
        const officialRes = await Promise.allSettled(
          officialToLoad.map((c) => studioApi.inspectOfficialCard(c))
        );
        for (const r of officialRes) {
          if (r.status !== "fulfilled") continue;
          const c = r.value.card;
          host.registerCard({
            code: c.passcode,
            alias: c.alias,
            setcode: c.setcode,
            type: c.type,
            atk: c.atk,
            def: c.def,
            level: c.level,
            lscale: c.lscale,
            rscale: c.rscale,
            race: c.race,
            attribute: c.attribute,
          });
          if (r.value.has_script && r.value.lua_source) {
            host.registerScript(`c${c.passcode}.lua`, r.value.lua_source);
          }
          registeredMeta[c.passcode] = {
            ...registeredMeta[c.passcode],
            code: c.passcode,
            name: c.name,
            desc: c.effect_text || c.desc,
            type: c.type,
            atk: c.atk,
            def: c.def,
            level: c.level,
            lscale: c.lscale,
            rscale: c.rscale,
            race: c.race,
            attribute: c.attribute,
            strings: c.strings,
            isCustom: false,
          };
        }
      }

      setCardMetadata((prev) => ({ ...prev, ...registeredMeta }));

      const name0 = p1NameInput.trim() || "Player 1";
      const name1 = p2NameInput.trim() || "Player 2";
      const recorder = new ReplayRecorder({
        seed,
        flags: DUEL_MODE_MR5,
        firstPlayer: 0,
        players: [
          { name: name0, deck: res0.deck },
          { name: name1, deck: res1.deck },
        ],
        customCards: customSnapshots,
      });

      const handle = host.runDualSeatSandbox(res0.deck, res1.deck, {
        name0,
        name1,
        seed,
      });

      const openingPackets = handle.drainPackets();
      for (const pkt of openingPackets) {
        if (pkt.target === handle.peer0Id) {
          recorder.observeStocPacket(pkt);
        }
      }

      sandboxHostRef.current = host;
      sandboxHandleRef.current = handle;
      sandboxRecorderRef.current = recorder;

      const s0 = handle.getBoardState(0);
      const s1 = handle.getBoardState(1);
      setSandboxSeatStates([s0, s1]);
      setSandboxAwaiting(handle.getAwaitingPlayer());
      setSandboxRunning(true);
      setRecordedReplay(null);
      emitToast("success", "Playtest sandbox started", `${name0} vs ${name1}`);
    } catch (err) {
      emitToast(
        "error",
        "Failed to start playtest sandbox",
        err instanceof Error
          ? err.message
          : debugMode
            ? "Could not initialize ocgcore.wasm"
            : "Could not start playtest duel"
      );
    } finally {
      setSandboxLoading(false);
    }
  }, [
    debugMode,
    emitToast,
    p1DeckChoice,
    p1NameInput,
    p2DeckChoice,
    p2NameInput,
    resolveDeckChoice,
    subscribedPacks,
    workspacePacks,
  ]);

  const submitSandboxResponse = useCallback(
    (player: 0 | 1, responseBytes: Uint8Array) => {
      const handle = sandboxHandleRef.current;
      const recorder = sandboxRecorderRef.current;
      const host = sandboxHostRef.current;
      if (!handle || !host) return;

      recorder?.recordOcgResponse(player, responseBytes);
      handle.submitResponse(player, responseBytes);
      const pkts = handle.drainPackets();
      for (const pkt of pkts) {
        if (pkt.target === handle.peer0Id) {
          recorder?.observeStocPacket(pkt);
        }
      }

      const s0 = handle.getBoardState(0);
      const s1 = handle.getBoardState(1);
      setSandboxSeatStates([s0, s1]);
      setSandboxAwaiting(handle.getAwaitingPlayer());

      if (!host.isDuelActive() && recorder) {
        recorder.finalizeFromBoardState(s0);
        setRecordedReplay(recorder.toJSON());
      }
    },
    []
  );

  const handleSandboxSurrender = useCallback((seat: 0 | 1) => {
    const handle = sandboxHandleRef.current;
    const recorder = sandboxRecorderRef.current;
    if (!handle) return;
    recorder?.recordSurrender(seat);
    handle.surrender(seat);
    const pkts = handle.drainPackets();
    for (const pkt of pkts) {
      if (pkt.target === handle.peer0Id) {
        recorder?.observeStocPacket(pkt);
      }
    }
    const s0 = handle.getBoardState(0);
    const s1 = handle.getBoardState(1);
    setSandboxSeatStates([s0, s1]);
    setSandboxAwaiting(null);
    if (recorder) {
      recorder.finalizeFromBoardState(s0, "Surrender");
      setRecordedReplay(recorder.toJSON());
    }
  }, []);

  const sandboxDisplaySeat: 0 | 1 = useMemo(() => {
    if (seatViewMode === 0 || seatViewMode === 1) return seatViewMode;
    if (sandboxAwaiting === 0 || sandboxAwaiting === 1) return sandboxAwaiting;
    return 0;
  }, [sandboxAwaiting, seatViewMode]);

  const activeSandboxBoard = sandboxSeatStates[sandboxDisplaySeat];

  // Auto-pass optional chains in Sandbox when enabled.
  useEffect(() => {
    if (mode !== "sandbox" || !sandboxRunning || !autoPassChains) return;
    if (sandboxAwaiting !== 0 && sandboxAwaiting !== 1) return;
    const awaitingState = sandboxSeatStates[sandboxAwaiting];
    const prompt = awaitingState.activePrompt;
    if (prompt && prompt.type === "MSG_SELECT_CHAIN" && !prompt.forced) {
      const timer = window.setTimeout(() => {
        submitSandboxResponse(sandboxAwaiting, buildSelectChainResponse(null));
      }, 90);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [
    autoPassChains,
    mode,
    sandboxAwaiting,
    sandboxRunning,
    sandboxSeatStates,
    submitSandboxResponse,
  ]);

  // =========================================================================
  // Live Multiplayer Cross-Play Duel
  // =========================================================================

  useEffect(() => {
    if (!activeSession) return;

    const handleStocPacket = (proto: number, payload: Uint8Array) => {
      switch (proto) {
        case STOC_DUEL_START:
          setMpEnded(false);
          setMpBoardState(createInitialDuelBoardState(mpLocalSeat));
          break;
        case STOC_DUEL_END:
          setMpEnded(true);
          break;
        case STOC_TYPE_CHANGE: {
          try {
            const decoded = decodeStocTypeChange(payload);
            if (decoded.selfType === 0 || decoded.selfType === 1) {
              setMpLocalSeat(decoded.selfType);
            }
          } catch {
            // Ignore malformed packet.
          }
          break;
        }
        case STOC_GAME_MSG: {
          if (payload.byteLength === 0) break;
          const parsed = parseOcgMessage(payload);
          setMpBoardState((prev) => reduceDuelBoardState(prev, parsed, mpLocalSeat));
          break;
        }
        case STOC_CHAT: {
          try {
            const c = decodeStocChat(payload);
            const sender =
              c.player <= 1
                ? activeSession.playerNames[c.player] ?? `Player ${c.player + 1}`
                : "System";
            setMpChatLog((prev) => [
              ...prev.slice(-80),
              { id: `${Date.now()}-${prev.length}`, sender, text: c.message },
            ]);
          } catch {
            // Ignore.
          }
          break;
        }
        case STOC_CHAT_2: {
          try {
            const c = decodeStocChat2(payload);
            setMpChatLog((prev) => [
              ...prev.slice(-80),
              {
                id: `${Date.now()}-${prev.length}`,
                sender: c.clientName || "Player",
                text: c.message,
              },
            ]);
          } catch {
            // Ignore.
          }
          break;
        }
        case STOC_ERROR_MSG: {
          try {
            const err = decodeStocErrorMsg(payload);
            if (debugMode) {
              emitToast("error", "Room Error", `Protocol error type ${err.type}`);
            } else {
              emitToast("error", "Connection Error", "A room connection error occurred.");
            }
          } catch {
            // Ignore.
          }
          break;
        }
        default:
          break;
      }
    };

    const unsubs: Array<() => void> = [];
    if (activeSession.wasmHost) {
      unsubs.push(
        activeSession.wasmHost.onLocalPacket((pkt: EmittedStocPacket) => {
          handleStocPacket(pkt.proto, pkt.payload);
        })
      );
    } else {
      unsubs.push(
        activeSession.roomClient.onPacket((pkt) => {
          handleStocPacket(pkt.proto, pkt.payload);
        })
      );
    }

    return () => {
      for (const unsub of unsubs) unsub();
    };
  }, [activeSession, debugMode, emitToast, mpLocalSeat]);

  // Lazy-fetch unknown official card metadata seen on multiplayer board.
  useEffect(() => {
    if (mode !== "multiplayer") return;
    for (const p of mpBoardState.players) {
      for (const card of [...p.hand, ...p.grave, ...p.removed, ...p.mzone, ...p.szone]) {
        if (
          card &&
          card.code > 0 &&
          card.code < 990000000 &&
          (card.position & POS_FACEUP || card.isPublic) &&
          !cardMetadata[card.code]
        ) {
          void ensureOfficialCardMetadata(card.code);
        }
      }
    }
  }, [cardMetadata, ensureOfficialCardMetadata, mode, mpBoardState]);

  const sendMultiplayerPacket = useCallback(
    (framed: Uint8Array) => {
      if (!activeSession) return;
      if (activeSession.wasmHost) {
        activeSession.wasmHost.sendLocalPacket(framed);
      } else {
        activeSession.roomClient.sendBinary(framed);
      }
    },
    [activeSession]
  );

  const handleSendChat = () => {
    const trimmed = mpChatInput.trim();
    if (!trimmed || !activeSession) return;
    try {
      sendMultiplayerPacket(encodeCtosChat(trimmed));
      setMpChatInput("");
    } catch (err) {
      emitToast(
        "error",
        "Could not send chat",
        err instanceof Error ? err.message : "Room disconnected"
      );
    }
  };

  // =========================================================================
  // Replay Playback Engine
  // =========================================================================

  const initReplayPlayer = useCallback(
    async (replay: RecordedDuelReplay, perspective: 0 | 1) => {
      setReplayLoading(true);
      setReplayPlaying(false);
      try {
        replayPlayerRef.current?.dispose();
        replayPlayerRef.current = null;

        const luaCoreZip = await loadLuaCoreZipBytes();
        const wasmUrl = resolveWebAssetUrl("runtime/ocgcore.mjs");

        // Gather all official passcodes referenced in the replay so ocgcore can load them.
        const customSet = new Set(replay.customCards.map((c) => c.code));
        const allCodes = new Set<number>([
          ...replay.players[0].main,
          ...replay.players[0].extra,
          ...replay.players[1].main,
          ...replay.players[1].extra,
        ]);

        const officialCards: CardRegistrationInput[] = [];
        const officialScripts: Array<{ name: string; content: string }> = [];
        const metaAdditions: Record<number, CardInspectorData> = {};

        for (const c of replay.customCards) {
          metaAdditions[c.code] = {
            code: c.code,
            name: c.name,
            desc: c.effectText,
            artUrl: c.art?.dataUrl || c.art?.sourceUrl,
            packKey: c.pack?.packKey,
            packId: c.pack?.packId,
            packDisplayName: c.pack?.displayName,
            creatorId: c.pack?.creatorId,
            sourceUrl: c.pack?.sourceUrl,
            type: c.type,
            atk: c.atk,
            def: c.def,
            level: c.level,
            lscale: c.lscale,
            rscale: c.rscale,
            race: c.race,
            attribute: c.attribute,
            strings: c.strings,
            isCustom: true,
          };
        }

        const missingOfficial: number[] = [];
        for (const code of allCodes) {
          if (code <= 0 || customSet.has(code)) continue;
          const builtin = BUILTIN_SAMPLE_CARDS.find((b) => b.code === code);
          if (builtin) {
            officialCards.push({
              code: builtin.code,
              type: builtin.type,
              atk: builtin.atk,
              def: builtin.def,
              level: builtin.level,
              race: builtin.race,
              attribute: builtin.attribute,
            });
            if (builtin.lua) {
              officialScripts.push({ name: `c${builtin.code}.lua`, content: builtin.lua });
            }
          } else {
            missingOfficial.push(code);
          }
        }

        if (missingOfficial.length > 0) {
          const fetched = await Promise.allSettled(
            missingOfficial.map((c) => studioApi.inspectOfficialCard(c))
          );
          for (const res of fetched) {
            if (res.status !== "fulfilled") continue;
            const c = res.value.card;
            officialCards.push({
              code: c.passcode,
              alias: c.alias,
              setcode: c.setcode,
              type: c.type,
              atk: c.atk,
              def: c.def,
              level: c.level,
              lscale: c.lscale,
              rscale: c.rscale,
              race: c.race,
              attribute: c.attribute,
            });
            if (res.value.has_script && res.value.lua_source) {
              officialScripts.push({
                name: `c${c.passcode}.lua`,
                content: res.value.lua_source,
              });
            }
            metaAdditions[c.passcode] = {
              code: c.passcode,
              name: c.name,
              desc: c.effect_text || c.desc,
              type: c.type,
              atk: c.atk,
              def: c.def,
              level: c.level,
              lscale: c.lscale,
              rscale: c.rscale,
              race: c.race,
              attribute: c.attribute,
              strings: c.strings,
              isCustom: false,
            };
          }
        }

        setCardMetadata((prev) => ({ ...prev, ...metaAdditions }));

        const player = await ReplayPlayer.create(replay, {
          wasmUrl,
          luaCoreZip,
          officialCards,
          officialScripts,
          perspective,
        });

        replayPlayerRef.current = player;
        setLoadedReplay(replay);
        setReplayPerspective(perspective);
        setReplayBoardState(player.getBoardState());
        setReplayStep(player.currentStep);
        setReplayTotalSteps(player.totalSteps);
        setMode("replay");
      } catch (err) {
        emitToast(
          "error",
          "Failed to initialize replay",
          err instanceof Error
            ? err.message
            : debugMode
              ? "Invalid replay or WASM error"
              : "Could not load duel replay"
        );
      } finally {
        setReplayLoading(false);
      }
    },
    [debugMode, emitToast]
  );

  // Auto-play timer for Replay Playback
  useEffect(() => {
    if (mode !== "replay" || !replayPlaying) return;
    const intervalMs = Math.round(900 / replaySpeed);
    const id = window.setInterval(() => {
      const player = replayPlayerRef.current;
      if (!player || player.isFinished) {
        setReplayPlaying(false);
        return;
      }
      try {
        player.step();
        setReplayBoardState(player.getBoardState());
        setReplayStep(player.currentStep);
        if (player.isFinished) {
          setReplayPlaying(false);
        }
      } catch (err) {
        setReplayPlaying(false);
        emitToast(
          "error",
          "Replay playback error",
          err instanceof Error ? err.message : "Desync during replay"
        );
      }
    }, intervalMs);
    return () => window.clearInterval(id);
  }, [emitToast, mode, replayPlaying, replaySpeed]);

  const handleImportReplayFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = parseRecordedDuelReplay(text);
      await initReplayPlayer(parsed, 0);
      emitToast("success", "Replay loaded", `${file.name} (${parsed.responses.length} steps)`);
    } catch (err) {
      emitToast(
        "error",
        debugMode ? "Invalid replay JSON" : "Invalid Replay File",
        err instanceof Error ? err.message : "Could not parse replay file"
      );
    }
  };

  const handleExportReplayJson = (replayToExport: RecordedDuelReplay | null) => {
    if (!replayToExport) return;
    const json = JSON.stringify(replayToExport, null, 2);
    const blob = new Blob([json], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `edopro-duel-${replayToExport.recordedAt.slice(0, 19).replace(/[:T]/g, "-")}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  // Determine active board, player names, and prompt handling for the current mode
  const activeBoard: DuelBoardState | null =
    mode === "sandbox"
      ? sandboxRunning
        ? activeSandboxBoard
        : null
      : mode === "multiplayer"
        ? activeSession
          ? mpBoardState
          : null
        : loadedReplay
          ? replayBoardState
          : null;

  const activePlayerNames: [string, string] =
    mode === "sandbox"
      ? [p1NameInput.trim() || "Player 1", p2NameInput.trim() || "Player 2"]
      : mode === "multiplayer" && activeSession
        ? activeSession.playerNames
        : loadedReplay
          ? [loadedReplay.players[0].name, loadedReplay.players[1].name]
          : ["Player 1", "Player 2"];

  const canActOnBoard =
    mode === "sandbox"
      ? sandboxRunning &&
        activeSandboxBoard.activePrompt !== null &&
        sandboxAwaiting === sandboxDisplaySeat
      : mode === "multiplayer"
        ? Boolean(
            activeSession &&
              !mpEnded &&
              mpBoardState.activePrompt !== null &&
              mpBoardState.activePrompt.player === mpLocalSeat
          )
        : false;

  const handleBoardSubmitResponse = useCallback(
    (responseBytes: Uint8Array) => {
      if (mode === "sandbox" && (sandboxDisplaySeat === 0 || sandboxDisplaySeat === 1)) {
        submitSandboxResponse(sandboxDisplaySeat, responseBytes);
      } else if (mode === "multiplayer" && activeSession) {
        sendMultiplayerPacket(encodeCtosResponse(responseBytes));
      }
    },
    [activeSession, mode, sandboxDisplaySeat, sendMultiplayerPacket, submitSandboxResponse]
  );

  const deckSelectOptions = useMemo(() => {
    const opts: Array<{ value: string; label: string }> = [
      { value: "sample:arcane-roes", label: "Starter: Arcane & ROES Showcase (40)" },
      { value: "sample:dragon-vanguard", label: "Starter: Dragon & Warrior Vanguard (40)" },
    ];
    for (const d of savedDecks) {
      opts.push({
        value: `deck:${d.id}`,
        label: `Saved Deck: ${d.name} (${d.main_count}/${d.extra_count})`,
      });
    }
    for (const w of workspacePacks) {
      opts.push({
        value: `pack:${w.pack_key}`,
        label: `Workspace Pack: ${w.display_name || w.pack_id} (${w.card_count} cards)`,
      });
    }
    for (const s of subscribedPacks) {
      opts.push({
        value: `pack:${s.pack_key}`,
        label: `Subscribed Pack: ${s.display_name || s.pack_id} (${s.passcodes.length} cards)`,
      });
    }
    return opts;
  }, [savedDecks, subscribedPacks, workspacePacks]);

  return (
    <div className="duel-page">
      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h1 className="page-title">
            <Swords size={22} color="var(--accent-amber)" />
            <span>Interactive Duel Arena &amp; Replay Lab</span>
          </h1>
          <p className="page-subtitle">
            {debugMode
              ? "Playtest decks in dual-seat WASM sandbox, battle live over WebSocket/WebRTC cross-play, inspect custom mechanics, and play back portable JSON duel replays."
              : "Playtest decks locally, battle friends in cross-play rooms, and watch saved duel replays."}
          </p>
        </div>
      </div>

      {/* Mode Switcher Bar */}
      <div className="duel-mode-bar">
        <div className="duel-mode-tabs" role="tablist" aria-label="Duel Mode">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "sandbox"}
            className={`duel-tab-btn ${mode === "sandbox" ? "active" : ""}`}
            onClick={() => setMode("sandbox")}
          >
            <Sparkles size={14} />
            <span>Solo / Dual-Seat Sandbox</span>
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={mode === "multiplayer"}
            disabled={!activeSession}
            className={`duel-tab-btn ${mode === "multiplayer" ? "active" : ""}`}
            onClick={() => setMode("multiplayer")}
            title={
              activeSession
                ? "Switch to live multiplayer room duel"
                : "Join or host a room in Play & Host Room to start a live duel"
            }
          >
            <Radio size={14} />
            <span>Live Cross-Play Duel</span>
            {activeSession && !mpEnded ? (
              <span className="badge badge-emerald">LIVE</span>
            ) : null}
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={mode === "replay"}
            className={`duel-tab-btn ${mode === "replay" ? "active" : ""}`}
            onClick={() => setMode("replay")}
          >
            <Eye size={14} />
            <span>Replay Playback</span>
          </button>
        </div>

        {/* Contextual Mode Quick Controls */}
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
          {mode === "sandbox" && sandboxRunning ? (
            <>
              <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                <button
                  type="button"
                  className={`btn btn-sm ${seatViewMode === "auto" ? "btn-cyan" : "btn-ghost"}`}
                  onClick={() => setSeatViewMode("auto")}
                >
                  Auto-Follow Priority
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${seatViewMode === 0 ? "btn-primary" : "btn-ghost"}`}
                  onClick={() => setSeatViewMode(0)}
                >
                  Seat 1
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${seatViewMode === 1 ? "btn-primary" : "btn-ghost"}`}
                  onClick={() => setSeatViewMode(1)}
                >
                  Seat 2
                </button>
              </div>
              <label className="checkbox-row" style={{ fontSize: 12 }}>
                <input
                  type="checkbox"
                  checked={autoPassChains}
                  onChange={(e) => setAutoPassChains(e.target.checked)}
                  aria-label="Auto-pass optional chain prompts"
                />
                <span>Auto-Pass Chains</span>
              </label>
            </>
          ) : null}

          {mode === "sandbox" && recordedReplay ? (
            <>
              <button
                type="button"
                className="btn btn-sm btn-cyan"
                onClick={() => handleExportReplayJson(recordedReplay)}
              >
                <Download size={13} />
                <span>{debugMode ? "Export Replay JSON" : "Export Replay"}</span>
              </button>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={() => void initReplayPlayer(recordedReplay, 0)}
              >
                <Play size={13} />
                <span>Watch Replay</span>
              </button>
            </>
          ) : null}

          {mode === "multiplayer" && activeSession?.onLeaveDuel ? (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={activeSession.onLeaveDuel}
            >
              <LogOut size={13} />
              <span>Leave Duel</span>
            </button>
          ) : null}
        </div>
      </div>

      {/* Mode 1: Sandbox Setup Panel */}
      {mode === "sandbox" ? (
        <div className="panel" style={{ padding: 14 }}>
          <div className="duel-setup-grid">
            <div className="duel-setup-card">
              <div className="duel-setup-title">
                <span>Seat 1 (First Player)</span>
                <span className="badge badge-amber">P1</span>
              </div>
              <input
                type="text"
                className="input"
                value={p1NameInput}
                onChange={(e) => setP1NameInput(e.target.value)}
                placeholder="Player 1 Name"
                aria-label="Player 1 name"
              />
              <select
                className="select"
                value={p1DeckChoice}
                onChange={(e) => setP1DeckChoice(e.target.value)}
                aria-label="Select Player 1 deck"
              >
                {deckSelectOptions.map((opt) => (
                  <option key={`p1-${opt.value}`} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="duel-setup-card">
              <div className="duel-setup-title">
                <span>Seat 2 (Second Player)</span>
                <span className="badge badge-cyan">P2</span>
              </div>
              <input
                type="text"
                className="input"
                value={p2NameInput}
                onChange={(e) => setP2NameInput(e.target.value)}
                placeholder="Player 2 Name"
                aria-label="Player 2 name"
              />
              <select
                className="select"
                value={p2DeckChoice}
                onChange={(e) => setP2DeckChoice(e.target.value)}
                aria-label="Select Player 2 deck"
              >
                {deckSelectOptions.map((opt) => (
                  <option key={`p2-${opt.value}`} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 10,
              marginTop: 12,
            }}
          >
            <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              {debugMode ? (
                <>
                  Runs live in-browser <span className="mono">ocgcore.wasm</span> with full chain
                  timing, zones, and <span className="mono">ReplayRecorder</span> capture.
                </>
              ) : (
                "Test your decks locally with full duel rules, chain timing, and automatic replay saving."
              )}
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              {debugMode && sandboxRunning && sandboxRecorderRef.current ? (
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  onClick={() => {
                    if (sandboxRecorderRef.current) {
                      sandboxRecorderRef.current.finalizeFromBoardState(sandboxSeatStates[0]);
                      handleExportReplayJson(sandboxRecorderRef.current.toJSON());
                    }
                  }}
                >
                  <Download size={13} />
                  <span>Snapshot Replay JSON</span>
                </button>
              ) : null}
              <button
                type="button"
                className="btn btn-primary"
                disabled={sandboxLoading}
                onClick={() => void startSandboxDuel()}
              >
                <Play size={15} />
                <span>
                  {sandboxLoading
                    ? debugMode
                      ? "Booting ocgcore.wasm..."
                      : "Starting duel..."
                    : sandboxRunning
                      ? "Restart Playtest Duel"
                      : "Start Dual-Seat Playtest"}
                </span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Mode 3: Replay Controls Bar */}
      {mode === "replay" ? (
        <div className="duel-replay-controls">
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
            <label className="btn btn-sm btn-cyan" style={{ cursor: "pointer" }}>
              <FileUp size={14} />
              <span>{debugMode ? "Import Replay JSON" : "Import Replay"}</span>
              <input
                type="file"
                accept=".json,application/json"
                onChange={(e) => void handleImportReplayFile(e)}
                aria-label="Import duel replay JSON file"
                style={{ display: "none" }}
              />
            </label>

            {loadedReplay ? (
              <>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={replayLoading}
                  onClick={() => {
                    const p = replayPlayerRef.current;
                    if (!p) return;
                    setReplayPlaying(false);
                    p.reset();
                    setReplayBoardState(p.getBoardState());
                    setReplayStep(p.currentStep);
                  }}
                  title="Restart Replay"
                >
                  <RotateCcw size={13} />
                  <span>Restart</span>
                </button>

                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={replayLoading || replayStep <= 0}
                  onClick={() => {
                    const p = replayPlayerRef.current;
                    if (!p) return;
                    setReplayPlaying(false);
                    p.stepTo(Math.max(0, p.currentStep - 1));
                    setReplayBoardState(p.getBoardState());
                    setReplayStep(p.currentStep);
                  }}
                  title="Step Back"
                >
                  <SkipBack size={13} />
                </button>

                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={replayLoading || replayStep >= replayTotalSteps}
                  onClick={() => setReplayPlaying((prev) => !prev)}
                >
                  {replayPlaying ? <Pause size={13} /> : <Play size={13} />}
                  <span>{replayPlaying ? "Pause" : "Play"}</span>
                </button>

                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={replayLoading || replayStep >= replayTotalSteps}
                  onClick={() => {
                    const p = replayPlayerRef.current;
                    if (!p) return;
                    setReplayPlaying(false);
                    p.step();
                    setReplayBoardState(p.getBoardState());
                    setReplayStep(p.currentStep);
                  }}
                  title="Step Forward"
                >
                  <SkipForward size={13} />
                </button>

                <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
                  <FastForward size={13} color="var(--text-muted)" />
                  {([1, 2, 4] as const).map((spd) => (
                    <button
                      key={spd}
                      type="button"
                      className={`btn btn-sm ${replaySpeed === spd ? "btn-cyan" : "btn-ghost"}`}
                      onClick={() => setReplaySpeed(spd)}
                    >
                      {spd}x
                    </button>
                  ))}
                </div>
              </>
            ) : null}
          </div>

          {loadedReplay ? (
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
              <span className="badge badge-amber">
                Step {replayStep} / {replayTotalSteps}
              </span>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() =>
                  void initReplayPlayer(loadedReplay, replayPerspective === 0 ? 1 : 0)
                }
              >
                Perspective: {loadedReplay.players[replayPerspective].name}
              </button>
              <button
                type="button"
                className="btn btn-sm btn-cyan"
                onClick={() => handleExportReplayJson(loadedReplay)}
              >
                <Download size={13} />
                <span>{debugMode ? "Export JSON" : "Export Replay"}</span>
              </button>
            </div>
          ) : (
            <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              {debugMode ? (
                <>
                  Load a <span className="mono">.json</span> replay file or finish a Sandbox duel to
                  watch it here.
                </>
              ) : (
                "Load a saved replay file or finish a playtest duel to watch it here."
              )}
            </span>
          )}
        </div>
      ) : null}

      {/* Seat Priority Hint Banner when Sandbox seat is locked to non-active seat */}
      {mode === "sandbox" &&
      sandboxRunning &&
      (sandboxAwaiting === 0 || sandboxAwaiting === 1) &&
      sandboxAwaiting !== sandboxDisplaySeat ? (
        <div className="callout callout-amber" style={{ justifyContent: "space-between" }}>
          <span>
            Waiting for <strong>{activePlayerNames[sandboxAwaiting]}</strong> to respond.
          </span>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => setSeatViewMode(sandboxAwaiting)}
          >
            Switch to Seat {sandboxAwaiting + 1}
          </button>
        </div>
      ) : null}

      {/* Main Arena + Right Sidebar */}
      {activeBoard ? (
        <div className="duel-workspace">
          <div className="duel-arena-col">
            <DuelField
              boardState={activeBoard}
              playerNames={activePlayerNames}
              canAct={canActOnBoard}
              lookupCard={lookupCard}
              selectedCard={inspectedCard}
              onInspectCard={handleInspectCard}
              onSubmitResponse={handleBoardSubmitResponse}
              onSurrender={
                mode === "sandbox"
                  ? () => handleSandboxSurrender(sandboxDisplaySeat)
                  : mode === "multiplayer" && activeSession
                    ? () => sendMultiplayerPacket(encodeCtosSurrender())
                    : undefined
              }
              surrenderDisabled={mode === "multiplayer" && mpEnded}
            />

            {/* Duel Event Log (Debug Mode only) */}
            {debugMode ? (
              <div className="duel-log-box">
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                  }}
                >
                  <strong style={{ fontSize: 12.5 }}>Duel Activity Log</strong>
                  <span className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {activeBoard.logs.length} events
                  </span>
                </div>
                <div className="duel-log-scroll">
                  {activeBoard.logs
                    .slice(-40)
                    .reverse()
                    .map((entry, idx) => (
                      <div key={`${entry.msgId}-${idx}`} className="duel-log-entry">
                        {entry.summary}
                      </div>
                    ))}
                </div>
              </div>
            ) : null}
          </div>

          <div className="duel-sidebar-col">
            <CardInspectorPanel
              card={inspectedCard}
              lookupCard={lookupCard}
              onInspectCode={(code) => {
                const info = lookupCard(code);
                handleInspectCard(info ?? { code });
              }}
              onSubscribePack={handleSubscribePack}
              subscribingPackKey={subscribingPackKey}
            />

            {/* Live Multiplayer Chat Box */}
            {mode === "multiplayer" && activeSession ? (
              <div className="duel-log-box">
                <strong
                  style={{
                    fontSize: 12.5,
                    display: "flex",
                    alignItems: "center",
                    gap: 6,
                  }}
                >
                  <MessageSquare size={14} color="var(--accent-cyan)" />
                  <span>Room Chat</span>
                </strong>
                <div className="duel-log-scroll" style={{ maxHeight: 140 }}>
                  {mpChatLog.length === 0 ? (
                    <div style={{ color: "var(--text-muted)" }}>No chat messages yet.</div>
                  ) : (
                    mpChatLog.map((m) => (
                      <div key={m.id} className="duel-log-entry">
                        <strong style={{ color: "var(--accent-cyan)" }}>{m.sender}: </strong>
                        <span>{m.text}</span>
                      </div>
                    ))
                  )}
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  <input
                    type="text"
                    className="input"
                    value={mpChatInput}
                    onChange={(e) => setMpChatInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") handleSendChat();
                    }}
                    placeholder="Send message..."
                    aria-label="Send duel chat message"
                    style={{ padding: "6px 9px", fontSize: 12.5 }}
                  />
                  <button
                    type="button"
                    className="btn btn-sm btn-cyan"
                    disabled={!mpChatInput.trim()}
                    onClick={handleSendChat}
                    aria-label="Send chat"
                  >
                    <Send size={13} />
                  </button>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="empty-state">
          <Swords size={28} color="var(--accent-amber)" />
          <h3>
            {mode === "replay"
              ? "No Replay Loaded"
              : mode === "multiplayer"
                ? "No Active Multiplayer Duel"
                : "Ready to Playtest"}
          </h3>
          <p>
            {mode === "replay"
              ? debugMode
                ? "Import a portable RecordedDuelReplay JSON file above, or run a Sandbox duel and click Watch Replay."
                : "Import a saved duel replay file above, or finish a playtest duel and click Watch Replay."
              : mode === "multiplayer"
                ? "Start or join a cross-play duel from Play & Host Room to view the live board here."
                : "Select Player 1 and Player 2 decks above (or use the built-in Starter decks) and click Start Dual-Seat Playtest."}
          </p>
        </div>
      )}

      {/* Active Prompt Modal (only when user can respond to a modal prompt) */}
      {activeBoard?.activePrompt && canActOnBoard ? (
        <PromptModal
          prompt={activeBoard.activePrompt}
          playerName={
            activePlayerNames[activeBoard.activePrompt.player] ??
            `Player ${activeBoard.activePrompt.player + 1}`
          }
          lastHint={activeBoard.lastHint}
          lookupCard={lookupCard}
          knownCards={Object.values(cardMetadata)}
          onInspectCard={handleInspectCard}
          onSubmitResponse={handleBoardSubmitResponse}
        />
      ) : null}
    </div>
  );
}
