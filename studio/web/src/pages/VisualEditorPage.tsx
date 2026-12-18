import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Blocks,
  BookOpenText,
  CheckCircle2,
  Columns3,
  CopyPlus,
  FileCode2,
  FlaskConical,
  Library,
  Play,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  X,
} from "lucide-react";
import {
  ApiError,
  studioApi,
  type BlockDescriptor,
  type CardRecord,
  type OfficialCardInspection,
  type OfficialCloneResponse,
  type PackSubscription,
  type WorkspacePackSummary,
} from "../api/client";
import { createArtErrorHandler, useArtUrl } from "../api/useArtUrl";
import { BlockPalette } from "../components/visual/BlockPalette";
import { CustomBlockModal } from "../components/visual/CustomBlockModal";
import { OfficialCardExplorerModal } from "../components/visual/OfficialCardExplorerModal";
import {
  blockCanonicalId,
  buildDefaultStepFromBlock,
  HybridCanvas,
  normalizeInputs,
  updateStepListAt,
  type ActiveInsertionTarget,
  type EffectCategory,
  type VisualCardProgram,
  type VisualEffectGraph,
  type VisualLaneKind,
  type VisualStep,
  type VisualValueNode,
} from "../components/visual/HybridCanvas";
import { LuaSplitPane } from "../components/visual/LuaSplitPane";
import {
  PsctSplitPane,
  type PsctFallbackHighlight,
} from "../components/visual/PsctSplitPane";
import { useDebugMode } from "../context/DebugModeContext";

export interface VisualEditorPageProps {
  onToast?: (kind: "success" | "error" | "info", msg: string) => void;
  activeWorkspaceKey?: string;
  activePasscode?: number;
}

type EditorViewMode = "three_way" | "psct_visual" | "visual_lua";

interface VerificationResultState {
  ok: boolean;
  engine_tested: boolean;
  trace_events: number;
  errors: string[];
  warnings: string[];
}

interface PresetProgramDef {
  id: string;
  label: string;
  program: VisualCardProgram;
}

const TEST_PRESETS: PresetProgramDef[] = [
  {
    id: "preset_ignition_branch",
    label: "Test: Ignition Draw + Conditional Damage",
    program: {
      version: 1,
      passcode: 990999001,
      name: "Chronicle Seeker",
      helpers: [],
      effects: [
        {
          effect_id: "e1",
          description_index: 0,
          category: "ignition",
          range: "LOCATION_MZONE",
          opt: "hard",
          count: 1,
          conditions: [{ block_id: "builtin:cond_phase_main", params: {} }],
          costs: [{ block_id: "builtin:cost_pay_lp", params: { amount: 500 } }],
          targets: [],
          operations: [
            {
              block_id: "builtin:act_draw_cards",
              params: { player: "tp", count: 1 },
            },
            {
              block_id: "builtin:branch_if",
              params: {},
              condition_socket: {
                block_id: "builtin:cond_lp_below",
                params: { lp: 4000 },
              },
              then_steps: [
                {
                  block_id: "builtin:act_damage_opponent",
                  params: { player: "1-tp", amount: 800 },
                },
              ],
              else_steps: [
                {
                  block_id: "builtin:act_gain_lp",
                  params: { player: "tp", amount: 400 },
                },
              ],
            },
          ],
          value_nodes: [],
          data_edges: [],
        },
      ],
    },
  },
  {
    id: "preset_roes_undying_choice",
    label: "Test: ROES Undying + Player Choice",
    program: {
      version: 1,
      passcode: 990999002,
      name: "Eternal Herald",
      helpers: ["roes_mantle.lua"],
      effects: [
        {
          effect_id: "c1",
          description_index: null,
          category: "custom",
          range: "",
          opt: "none",
          count: 1,
          conditions: [],
          costs: [],
          targets: [],
          operations: [
            {
              block_id: "lucas-buckley/roes:undying",
              params: { target: "c", delay_turns: 2, unnegatable: true },
            },
          ],
          value_nodes: [],
          data_edges: [],
        },
        {
          effect_id: "e1",
          description_index: 0,
          category: "quick",
          range: "LOCATION_MZONE",
          opt: "hard",
          count: 1,
          event_code: "EVENT_FREE_CHAIN",
          conditions: [],
          costs: [],
          targets: [],
          operations: [
            {
              block_id: "builtin:player_choice",
              params: {},
              options: [
                {
                  prompt_idx: 1,
                  label: "Draw 1 card",
                  steps: [
                    {
                      block_id: "builtin:act_draw_cards",
                      params: { player: "tp", count: 1 },
                    },
                  ],
                },
                {
                  prompt_idx: 2,
                  label: "Gain 1000 ATK",
                  steps: [
                    {
                      block_id: "builtin:act_apply_atk_boost",
                      params: {
                        amount: 1000,
                        reset:
                          "RESET_EVENT|RESETS_STANDARD_DISABLE|RESET_PHASE|PHASE_END",
                      },
                    },
                  ],
                },
              ],
            },
          ],
          value_nodes: [],
          data_edges: [],
        },
      ],
    },
  },
  {
    id: "preset_value_wire",
    label: "Test: Blender Value Wires (ATK Compare)",
    program: {
      version: 1,
      passcode: 990999003,
      name: "Resonant Blade",
      helpers: [],
      effects: [
        {
          effect_id: "e1",
          description_index: 0,
          category: "ignition",
          range: "LOCATION_MZONE",
          opt: "soft",
          count: 1,
          conditions: [],
          costs: [],
          targets: [],
          operations: [
            {
              block_id: "builtin:branch_if",
              node_id: "branch_1",
              params: {},
              condition_socket: {
                block_id: "builtin:expr_higher_atk_than",
                params: { lhs: "e:GetHandler():GetAttack()", rhs: "2000" },
              },
              then_steps: [
                {
                  block_id: "builtin:act_damage_opponent",
                  node_id: "dmg_1",
                  params: { player: "1-tp", amount: 1000 },
                },
              ],
              else_steps: [
                {
                  block_id: "builtin:act_apply_atk_boost",
                  params: {
                    amount: 500,
                    reset:
                      "RESET_EVENT|RESETS_STANDARD_DISABLE|RESET_PHASE|PHASE_END",
                  },
                },
              ],
            },
          ],
          value_nodes: [
            {
              node_id: "my_atk",
              kind: "atk_of_card",
              block_id: "builtin:atk_of_card",
              params: { target: "e:GetHandler()" },
            },
            {
              node_id: "thresh",
              kind: "constant",
              block_id: "builtin:constant",
              params: { value: 2000 },
            },
            {
              node_id: "cmp_atk",
              kind: "expr_higher_atk_than",
              block_id: "builtin:expr_higher_atk_than",
              params: { lhs: "e:GetHandler():GetAttack()", rhs: "2000" },
            },
          ],
          data_edges: [
            {
              from_node: "my_atk",
              from_port: "atk",
              to_node: "cmp_atk",
              to_port: "lhs",
            },
            {
              from_node: "thresh",
              from_port: "value",
              to_node: "cmp_atk",
              to_port: "rhs",
            },
          ],
        },
      ],
    },
  },
];

function createEmptyProgram(
  passcode = 990999001,
  name = "Custom Test Card"
): VisualCardProgram {
  return {
    version: 1,
    passcode,
    name,
    helpers: [],
    effects: [
      {
        effect_id: "e1",
        description_index: 0,
        category: "ignition",
        range: "LOCATION_MZONE",
        opt: "soft",
        count: 1,
        conditions: [],
        costs: [],
        targets: [],
        operations: [],
        value_nodes: [],
        data_edges: [],
      },
    ],
  };
}

function normalizeLoadedProgram(
  raw: Record<string, unknown>,
  fallbackPasscode: number,
  fallbackName: string
): VisualCardProgram {
  const rawEffects = Array.isArray(raw.effects) ? raw.effects : [];
  const effects: VisualEffectGraph[] = rawEffects.map((item, idx) => {
    const e = (item || {}) as Record<string, unknown>;
    return {
      effect_id:
        typeof e.effect_id === "string" && e.effect_id
          ? e.effect_id
          : `e${idx + 1}`,
      description_index:
        typeof e.description_index === "number" || e.description_index === null
          ? (e.description_index as number | null)
          : 0,
      category:
        typeof e.category === "string"
          ? (e.category as EffectCategory)
          : "ignition",
      range: typeof e.range === "string" ? e.range : "",
      opt:
        e.opt === "soft" || e.opt === "hard" || e.opt === "none"
          ? e.opt
          : "none",
      count: typeof e.count === "number" && e.count >= 1 ? e.count : 1,
      event_code: typeof e.event_code === "string" ? e.event_code : undefined,
      property_flags: Array.isArray(e.property_flags)
        ? (e.property_flags as string[])
        : undefined,
      category_flags: Array.isArray(e.category_flags)
        ? (e.category_flags as string[])
        : undefined,
      hint_timing: Array.isArray(e.hint_timing)
        ? (e.hint_timing as string[])
        : undefined,
      conditions: Array.isArray(e.conditions)
        ? (e.conditions as VisualStep[])
        : [],
      costs: Array.isArray(e.costs) ? (e.costs as VisualStep[]) : [],
      targets: Array.isArray(e.targets) ? (e.targets as VisualStep[]) : [],
      operations: Array.isArray(e.operations)
        ? (e.operations as VisualStep[])
        : [],
      value_nodes: Array.isArray(e.value_nodes)
        ? (e.value_nodes as VisualValueNode[])
        : [],
      data_edges: Array.isArray(e.data_edges)
        ? (e.data_edges as VisualEffectGraph["data_edges"])
        : [],
      raw_lua: typeof e.raw_lua === "string" ? e.raw_lua : undefined,
      helper_functions:
        e.helper_functions && typeof e.helper_functions === "object"
          ? (e.helper_functions as Record<string, string>)
          : undefined,
      effect_text_psct:
        typeof e.effect_text_psct === "string" ? e.effect_text_psct : undefined,
      psct_fallback_highlights: Array.isArray(e.psct_fallback_highlights)
        ? (e.psct_fallback_highlights as PsctFallbackHighlight[])
        : undefined,
    };
  });

  return {
    version: 1,
    passcode:
      typeof raw.passcode === "number" && raw.passcode > 0
        ? raw.passcode
        : fallbackPasscode,
    name:
      typeof raw.name === "string" && raw.name ? raw.name : fallbackName,
    helpers: Array.isArray(raw.helpers) ? (raw.helpers as string[]) : [],
    effects,
    blocks_used: Array.isArray(raw.blocks_used)
      ? (raw.blocks_used as string[])
      : undefined,
    derived_blocks: Array.isArray(raw.derived_blocks)
      ? (raw.derived_blocks as Array<Record<string, unknown>>)
      : undefined,
    prelude_lua:
      typeof raw.prelude_lua === "string" ? raw.prelude_lua : undefined,
    effect_text_psct:
      typeof raw.effect_text_psct === "string"
        ? raw.effect_text_psct
        : undefined,
    psct_fallback_highlights: Array.isArray(raw.psct_fallback_highlights)
      ? (raw.psct_fallback_highlights as PsctFallbackHighlight[])
      : undefined,
  };
}

function collectProgramFallbackHighlights(
  prog: VisualCardProgram,
  renderedPsct: string
): PsctFallbackHighlight[] {
  const out: PsctFallbackHighlight[] = [];
  let searchFrom = 0;

  const visitSteps = (steps: VisualStep[], defaultLane: VisualLaneKind) => {
    for (const s of steps) {
      if (
        s.block_id === "builtin:psct_fallback" ||
        s.block_id === "psct_fallback"
      ) {
        const clause = String(s.params?.text || "").trim();
        const lane = String(s.params?.lane || defaultLane);
        const reason = String(s.params?.reason || "");
        const suggested = Array.isArray(s.params?.suggested)
          ? (s.params.suggested as string[])
          : [];
        let start: number | undefined;
        let end: number | undefined;
        if (clause && renderedPsct) {
          const idx = renderedPsct.indexOf(clause, searchFrom);
          if (idx >= 0) {
            start = idx;
            end = idx + clause.length;
            searchFrom = end;
          }
        }
        out.push({ start, end, lane, clause, reason, suggested });
      }
      if (s.then_steps) visitSteps(s.then_steps, defaultLane);
      if (s.else_steps) visitSteps(s.else_steps, defaultLane);
      if (s.first_steps) visitSteps(s.first_steps, defaultLane);
      if (s.next_steps) visitSteps(s.next_steps, defaultLane);
      if (s.steps) visitSteps(s.steps, defaultLane);
      if (s.options) {
        for (const o of s.options) {
          if (o.steps) visitSteps(o.steps, defaultLane);
        }
      }
    }
  };

  for (const eff of prog.effects) {
    visitSteps(eff.conditions || [], "conditions");
    visitSteps(eff.costs || [], "costs");
    visitSteps(eff.targets || [], "targets");
    visitSteps(eff.operations || [], "operations");
  }
  return out;
}

function triggerBlockToCategory(shortId: string): EffectCategory {
  switch (shortId) {
    case "spell_activate":
      return "activate_spell";
    case "trap_activate":
      return "activate_trap";
    case "quick_effect":
    case "trig_chain_activated":
      return "quick";
    case "on_summon_trigger":
    case "trig_destroyed_battle_or_effect":
    case "trig_sent_to_gy":
    case "trig_banished":
    case "trig_leaves_field":
    case "trig_attack_declared":
    case "trig_battle_damage":
    case "trig_flip_summon":
    case "trig_phase_start_end":
    case "trig_card_drawn":
    case "trig_lingering_end_phase":
      return "trigger_o";
    case "continuous_aura":
      return "continuous";
    case "pendulum_activate":
    case "proc_pendulum_scales":
      return "pendulum_ignition";
    case "trap_counter_negate":
      return "activate_trap";
    default:
      return "ignition";
  }
}

function inferCardTypeHint(
  card: CardRecord | null,
  prog: VisualCardProgram
): string {
  if (card && typeof card.type === "number") {
    if (card.type & 0x4) return "Trap";
    if (card.type & 0x2) return "Spell";
    if (card.type & 0x1000000) return "Pendulum Monster";
    return "Monster";
  }
  if (prog.effects.some((e) => e.category === "pendulum_ignition")) {
    return "Pendulum Monster";
  }
  if (prog.effects.some((e) => e.category === "activate_trap")) {
    return "Trap";
  }
  if (prog.effects.some((e) => e.category === "activate_spell")) {
    return "Spell";
  }
  return "Monster";
}

function findBlockDescriptor(
  blocks: BlockDescriptor[],
  blockId: string
): BlockDescriptor | undefined {
  const short = blockId.includes(":") ? blockId.split(":", 2)[1] : blockId;
  return blocks.find(
    (b) =>
      blockCanonicalId(b) === blockId ||
      b.block_id === blockId ||
      b.short_id === short
  );
}

function extractGeneratedPsctInfo(
  generated: OfficialCardInspection["generated_psct"]
): {
  psctText: string;
  pendulumPsct: string;
  monsterPsct: string;
  warnings: string[];
} {
  if (typeof generated === "string") {
    return {
      psctText: generated,
      pendulumPsct: "",
      monsterPsct: "",
      warnings: [],
    };
  }
  if (generated && typeof generated === "object") {
    return {
      psctText: typeof generated.psct_text === "string" ? generated.psct_text : "",
      pendulumPsct:
        typeof generated.pendulum_psct === "string" ? generated.pendulum_psct : "",
      monsterPsct:
        typeof generated.monster_psct === "string" ? generated.monster_psct : "",
      warnings: Array.isArray(generated.warnings)
        ? (generated.warnings as string[])
        : [],
    };
  }
  return { psctText: "", pendulumPsct: "", monsterPsct: "", warnings: [] };
}

export function VisualEditorPage({
  onToast,
  activeWorkspaceKey,
  activePasscode,
}: VisualEditorPageProps): JSX.Element {
  const { debugMode } = useDebugMode();
  const [viewMode, setViewMode] = useState<EditorViewMode>("three_way");

  const [workspacePacks, setWorkspacePacks] = useState<WorkspacePackSummary[]>(
    []
  );
  const [subscribedPacks, setSubscribedPacks] = useState<PackSubscription[]>(
    []
  );
  const [sourceMode, setSourceMode] = useState<
    "workspace" | "subscribed" | "preset"
  >("preset");
  const [selectedPackKey, setSelectedPackKey] = useState<string>("");
  const [cardsInPack, setCardsInPack] = useState<CardRecord[]>([]);
  const [selectedPasscode, setSelectedPasscode] = useState<number>(990999001);
  const [activeCard, setActiveCard] = useState<CardRecord | null>(null);
  const [selectedPresetId, setSelectedPresetId] = useState<string>(
    TEST_PRESETS[0].id
  );

  const [blocks, setBlocks] = useState<BlockDescriptor[]>([]);
  const [loadingBlocks, setLoadingBlocks] = useState<boolean>(true);
  const [loadingTarget, setLoadingTarget] = useState<boolean>(false);

  const [program, setProgram] = useState<VisualCardProgram>(
    TEST_PRESETS[0].program
  );
  const [activeTarget, setActiveTarget] = useState<ActiveInsertionTarget>({
    effectIndex: 0,
    lane: "operations",
  });

  // PSCT 3-way state
  const [psctText, setPsctText] = useState<string>("");
  const [pendulumPsct, setPendulumPsct] = useState<string>("");
  const [monsterPsct, setMonsterPsct] = useState<string>("");
  const [psctWarnings, setPsctWarnings] = useState<string[]>([]);
  const [fallbackHighlights, setFallbackHighlights] = useState<
    PsctFallbackHighlight[]
  >([]);
  const [coverageRatio, setCoverageRatio] = useState<number | null>(null);
  const [isDirtyPsct, setIsDirtyPsct] = useState<boolean>(false);
  const [translatingPsct, setTranslatingPsct] = useState<boolean>(false);
  const [parsingPsct, setParsingPsct] = useState<boolean>(false);

  // Lua 3-way state
  const [luaSource, setLuaSource] = useState<string>("");
  const [derivedBlocks, setDerivedBlocks] = useState<BlockDescriptor[]>([]);
  const [syntaxErrors, setSyntaxErrors] = useState<string[]>([]);
  const [isDirtyLua, setIsDirtyLua] = useState<boolean>(false);
  const [compiling, setCompiling] = useState<boolean>(false);
  const [parsing, setParsing] = useState<boolean>(false);

  const [saving, setSaving] = useState<boolean>(false);
  const [verifying, setVerifying] = useState<boolean>(false);
  const [verifyResult, setVerifyResult] =
    useState<VerificationResultState | null>(null);
  const [customModalOpen, setCustomModalOpen] = useState<boolean>(false);
  const [officialExplorerOpen, setOfficialExplorerOpen] =
    useState<boolean>(false);
  const [inspectedOfficial, setInspectedOfficial] =
    useState<OfficialCardInspection | null>(null);
  const [cloningOfficial, setCloningOfficial] = useState<boolean>(false);
  const [officialCdnTemplate, setOfficialCdnTemplate] = useState<
    string | undefined
  >(undefined);

  useEffect(() => {
    let cancelled = false;
    studioApi
      .getSettings()
      .then((res) => {
        if (cancelled) return;
        const tpl = res.settings?.officialArtCdnTemplate?.trim();
        if (tpl) {
          setOfficialCdnTemplate(tpl);
        }
      })
      .catch(() => {
        // Optional setting; fall back to default CDN template
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const syncTimerRef = useRef<number | null>(null);
  const skipNextCompileRef = useRef<boolean>(false);
  const skipNextPsctSyncRef = useRef<boolean>(false);
  const syncEpochRef = useRef<number>(0);
  const onToastRef = useRef(onToast);
  onToastRef.current = onToast;

  const toast = useCallback(
    (kind: "success" | "error" | "info", msg: string) => {
      onToastRef.current?.(kind, msg);
    },
    []
  );

  const loadBlocks = useCallback(
    async (packRef?: string) => {
      setLoadingBlocks(true);
      try {
        const res = await studioApi.listBlocks(
          packRef ? { pack: packRef } : undefined
        );
        setBlocks(res.blocks || []);
      } catch (err) {
        toast(
          "error",
          err instanceof Error
            ? err.message
            : "Failed to load visual block palette"
        );
      } finally {
        setLoadingBlocks(false);
      }
    },
    [toast]
  );

  // Compile Visual Program -> Lua
  const compileProgram = useCallback(
    async (prog: VisualCardProgram, packRef?: string, epoch?: number) => {
      setCompiling(true);
      try {
        const res = await studioApi.visualCompile(
          prog as unknown as Record<string, unknown>,
          packRef || undefined
        );
        if (epoch !== undefined && epoch !== syncEpochRef.current) return;
        setLuaSource(res.lua || "");
        setDerivedBlocks(res.derived_blocks || []);
        setSyntaxErrors(res.syntax_errors || []);
        setIsDirtyLua(false);
      } catch (err) {
        if (epoch !== undefined && epoch !== syncEpochRef.current) return;
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
            ? err.message
            : "Compile error";
        setSyntaxErrors([msg]);
      } finally {
        if (epoch === undefined || epoch === syncEpochRef.current) {
          setCompiling(false);
        }
      }
    },
    []
  );

  // Translate Visual Program -> PSCT Card Text
  const translateProgramToPsct = useCallback(
    async (
      prog: VisualCardProgram,
      packRef?: string,
      card?: CardRecord | null,
      fallbackRawText?: string,
      epoch?: number
    ) => {
      setTranslatingPsct(true);
      try {
        const res = await studioApi.visualToPsct({
          program: prog as unknown as Record<string, unknown>,
          pack: packRef || undefined,
          card: card || undefined,
        });
        if (epoch !== undefined && epoch !== syncEpochRef.current) return;
        const nextText =
          (res.psct_text || res.psct || res.text || "").trim() ||
          (fallbackRawText ? fallbackRawText.trim() : "");
        setPsctText(nextText);
        setPendulumPsct(
          typeof res.pendulum_psct === "string" ? res.pendulum_psct : ""
        );
        setMonsterPsct(
          typeof res.monster_psct === "string" ? res.monster_psct : ""
        );
        setPsctWarnings(
          Array.isArray(res.warnings) ? (res.warnings as string[]) : []
        );
        const liveFallbacks = collectProgramFallbackHighlights(prog, nextText);
        setFallbackHighlights(liveFallbacks);
        setCoverageRatio(liveFallbacks.length === 0 ? 1 : null);
        setIsDirtyPsct(false);
      } catch (err) {
        if (epoch !== undefined && epoch !== syncEpochRef.current) return;
        const msg =
          err instanceof Error ? err.message : "PSCT translation failed";
        setPsctWarnings([msg]);
      } finally {
        if (epoch === undefined || epoch === syncEpochRef.current) {
          setTranslatingPsct(false);
        }
      }
    },
    []
  );

  // Visual -> (Lua + PSCT) debounced non-looping synchronization
  useEffect(() => {
    const runCompile = !skipNextCompileRef.current;
    const runPsct = !skipNextPsctSyncRef.current;
    skipNextCompileRef.current = false;
    skipNextPsctSyncRef.current = false;

    if (!runCompile && !runPsct) return;

    if (syncTimerRef.current) window.clearTimeout(syncTimerRef.current);
    const packArg =
      !inspectedOfficial && sourceMode === "workspace"
        ? selectedPackKey
        : undefined;
    const epoch = ++syncEpochRef.current;

    syncTimerRef.current = window.setTimeout(() => {
      if (runCompile) {
        void compileProgram(program, packArg, epoch);
      }
      if (runPsct) {
        void translateProgramToPsct(
          program,
          packArg,
          inspectedOfficial
            ? (inspectedOfficial.card as unknown as CardRecord)
            : activeCard,
          undefined,
          epoch
        );
      }
    }, 180);

    return () => {
      if (syncTimerRef.current) window.clearTimeout(syncTimerRef.current);
    };
  }, [
    program,
    sourceMode,
    selectedPackKey,
    activeCard,
    inspectedOfficial,
    compileProgram,
    translateProgramToPsct,
  ]);

  // Parse PSCT -> Visual Blocks + Compile Lua (non-looping)
  const handleParsePsct = useCallback(
    async (text: string) => {
      if (!text.trim()) return;
      setParsingPsct(true);
      const epoch = ++syncEpochRef.current;
      try {
        const packArg =
          !inspectedOfficial && sourceMode === "workspace"
            ? selectedPackKey
            : undefined;
        const cardForHint = inspectedOfficial
          ? (inspectedOfficial.card as unknown as CardRecord)
          : activeCard;
        const cardHint = inferCardTypeHint(cardForHint, program);
        const res = await studioApi.visualFromPsct({
          psct: text,
          passcode: program.passcode,
          name: program.name,
          card_type_hint: cardHint,
          pack: packArg,
          card: cardForHint || undefined,
        });
        if (epoch !== syncEpochRef.current) return;

        const nextProg = normalizeLoadedProgram(
          res.program,
          program.passcode,
          program.name
        );
        const rawHighlights = (res.fallback_highlights ??
          res.highlights ??
          nextProg.psct_fallback_highlights ??
          []) as PsctFallbackHighlight[];
        const cov =
          typeof res.coverage_ratio === "number" ? res.coverage_ratio : null;

        skipNextPsctSyncRef.current = true;
        skipNextCompileRef.current = true;
        setProgram(nextProg);
        setFallbackHighlights(rawHighlights);
        setCoverageRatio(cov);
        setPsctWarnings(
          Array.isArray(res.warnings) ? (res.warnings as string[]) : []
        );
        setIsDirtyPsct(false);
        setActiveTarget((prev) => ({
          effectIndex: Math.min(
            prev.effectIndex,
            Math.max(0, nextProg.effects.length - 1)
          ),
          lane: prev.lane,
        }));

        await compileProgram(nextProg, packArg, epoch);
        toast(
          rawHighlights.length > 0 ? "info" : "success",
          rawHighlights.length > 0
            ? `Parsed PSCT with ${rawHighlights.length} highlighted fallback(s)`
            : "Parsed PSCT into Visual Blocks & Lua"
        );
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
            ? err.message
            : "Failed to parse PSCT";
        setPsctWarnings([msg]);
        toast("error", msg);
      } finally {
        setParsingPsct(false);
      }
    },
    [
      activeCard,
      compileProgram,
      inspectedOfficial,
      program,
      selectedPackKey,
      sourceMode,
      toast,
    ]
  );

  // Parse Lua -> Visual Blocks + Regenerate PSCT (non-looping)
  const handleParseLua = useCallback(
    async (luaText: string) => {
      setParsing(true);
      const epoch = ++syncEpochRef.current;
      try {
        const packArg =
          !inspectedOfficial && sourceMode === "workspace"
            ? selectedPackKey
            : undefined;
        const res = await studioApi.visualParse(luaText, {
          passcode: program.passcode,
          name: program.name,
          pack: packArg,
        });
        if (epoch !== syncEpochRef.current) return;

        setSyntaxErrors(res.syntax_errors || []);
        const nextProg = normalizeLoadedProgram(
          res.program,
          program.passcode,
          program.name
        );
        skipNextCompileRef.current = true;
        skipNextPsctSyncRef.current = true;
        setProgram(nextProg);
        setIsDirtyLua(false);
        setActiveTarget((prev) => ({
          effectIndex: Math.min(
            prev.effectIndex,
            Math.max(0, nextProg.effects.length - 1)
          ),
          lane: prev.lane,
        }));

        await translateProgramToPsct(
          nextProg,
          packArg,
          inspectedOfficial
            ? (inspectedOfficial.card as unknown as CardRecord)
            : activeCard,
          undefined,
          epoch
        );
        toast("info", "Parsed Lua into Visual Blocks & PSCT");
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
            ? err.message
            : "Failed to parse Lua";
        setSyntaxErrors([msg]);
        toast("error", msg);
      } finally {
        setParsing(false);
      }
    },
    [
      activeCard,
      inspectedOfficial,
      program.name,
      program.passcode,
      selectedPackKey,
      sourceMode,
      toast,
      translateProgramToPsct,
    ]
  );

  const loadCardFromPack = useCallback(
    async (
      mode: "workspace" | "subscribed",
      packKey: string,
      passcode: number,
      cardList: CardRecord[]
    ) => {
      setLoadingTarget(true);
      setVerifyResult(null);
      const epoch = ++syncEpochRef.current;
      try {
        let card: CardRecord | null = null;
        if (mode === "workspace") {
          const res = await studioApi.getCard(packKey, passcode);
          card = res.card;
        } else {
          card =
            cardList.find((c) => Number(c.passcode) === passcode) ||
            cardList[0] ||
            null;
        }
        if (epoch !== syncEpochRef.current) return;

        if (!card) {
          setActiveCard(null);
          return;
        }
        setSelectedPasscode(card.passcode);

        const packArg = mode === "workspace" ? packKey : undefined;

        if (card.visual_program && typeof card.visual_program === "object") {
          const norm = normalizeLoadedProgram(
            card.visual_program,
            card.passcode,
            card.name
          );
          const hasLua =
            typeof card.lua_source === "string" && Boolean(card.lua_source.trim());
          skipNextCompileRef.current = hasLua;
          skipNextPsctSyncRef.current = true;
          setActiveCard(card);
          setProgram(norm);
          setActiveTarget({ effectIndex: 0, lane: "operations" });
          if (hasLua && card.lua_source) {
            setLuaSource(card.lua_source);
            setIsDirtyLua(false);
          } else {
            await compileProgram(norm, packArg, epoch);
          }
          await translateProgramToPsct(
            norm,
            packArg,
            card,
            card.effect_text,
            epoch
          );
        } else if (
          typeof card.lua_source === "string" &&
          card.lua_source.trim()
        ) {
          const parsed = await studioApi.visualParse(card.lua_source, {
            passcode: card.passcode,
            name: card.name,
            pack: packArg,
          });
          if (epoch !== syncEpochRef.current) return;
          const norm = normalizeLoadedProgram(
            parsed.program,
            card.passcode,
            card.name
          );
          skipNextCompileRef.current = true;
          skipNextPsctSyncRef.current = true;
          setActiveCard(card);
          setProgram(norm);
          setLuaSource(card.lua_source);
          setSyntaxErrors(parsed.syntax_errors || []);
          setIsDirtyLua(false);
          setActiveTarget({ effectIndex: 0, lane: "operations" });
          await translateProgramToPsct(
            norm,
            packArg,
            card,
            card.effect_text,
            epoch
          );
        } else if (
          typeof card.effect_text === "string" &&
          card.effect_text.trim()
        ) {
          const parsed = await studioApi.visualFromPsct({
            psct: card.effect_text,
            passcode: card.passcode,
            name: card.name,
            card_type_hint: inferCardTypeHint(card, createEmptyProgram()),
            pack: packArg,
            card,
          });
          if (epoch !== syncEpochRef.current) return;
          const norm = normalizeLoadedProgram(
            parsed.program,
            card.passcode,
            card.name
          );
          const hls = (parsed.fallback_highlights ??
            parsed.highlights ??
            norm.psct_fallback_highlights ??
            []) as PsctFallbackHighlight[];
          skipNextPsctSyncRef.current = true;
          skipNextCompileRef.current = true;
          setActiveCard(card);
          setProgram(norm);
          setPsctText(card.effect_text);
          setFallbackHighlights(hls);
          setCoverageRatio(
            typeof parsed.coverage_ratio === "number"
              ? parsed.coverage_ratio
              : null
          );
          setIsDirtyPsct(false);
          setActiveTarget({ effectIndex: 0, lane: "operations" });
          await compileProgram(norm, packArg, epoch);
        } else {
          skipNextPsctSyncRef.current = true;
          skipNextCompileRef.current = true;
          setActiveCard(card);
          setFallbackHighlights([]);
          setCoverageRatio(1);
          setProgram(createEmptyProgram(card.passcode, card.name));
          setActiveTarget({ effectIndex: 0, lane: "operations" });
        }
      } catch (err) {
        toast(
          "error",
          err instanceof Error ? err.message : "Failed to load card script"
        );
      } finally {
        setLoadingTarget(false);
      }
    },
    [compileProgram, toast, translateProgramToPsct]
  );

  const selectPackSource = useCallback(
    async (
      mode: "workspace" | "subscribed",
      packKey: string,
      preferredPasscode?: number
    ) => {
      setSourceMode(mode);
      setSelectedPackKey(packKey);
      setLoadingTarget(true);
      try {
        if (mode === "workspace") {
          await loadBlocks(packKey);
          const res = await studioApi.listCards(packKey);
          const cards = res.cards || [];
          setCardsInPack(cards);
          const targetCode =
            preferredPasscode &&
            cards.some((c) => Number(c.passcode) === preferredPasscode)
              ? preferredPasscode
              : cards[0]?.passcode;
          if (targetCode) {
            await loadCardFromPack("workspace", packKey, targetCode, cards);
          } else {
            setActiveCard(null);
            setFallbackHighlights([]);
            setProgram(
              createEmptyProgram(990999001, `${packKey} Draft Card`)
            );
          }
        } else {
          await loadBlocks();
          const info = await studioApi.getPackInfo(packKey);
          const cards = info.cards || [];
          setCardsInPack(cards);
          const targetCode =
            preferredPasscode &&
            cards.some((c) => Number(c.passcode) === preferredPasscode)
              ? preferredPasscode
              : cards[0]?.passcode;
          if (targetCode) {
            await loadCardFromPack("subscribed", packKey, targetCode, cards);
          } else {
            setActiveCard(null);
          }
        }
      } catch (err) {
        toast(
          "error",
          err instanceof Error ? err.message : "Failed to load pack cards"
        );
      } finally {
        setLoadingTarget(false);
      }
    },
    [loadBlocks, loadCardFromPack, toast]
  );

  // Initial load of workspace packs, subscribed packs, and blocks
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [wsRes, packsRes] = await Promise.all([
          studioApi.listWorkspace(),
          studioApi.listPacks(),
        ]);
        if (cancelled) return;
        const wsList = wsRes.packs || [];
        const subList = packsRes.packs || [];
        setWorkspacePacks(wsList);
        setSubscribedPacks(subList);

        if (activeWorkspaceKey) {
          await selectPackSource(
            "workspace",
            activeWorkspaceKey,
            activePasscode
          );
        } else if (wsList.length > 0) {
          await selectPackSource(
            "workspace",
            wsList[0].pack_key,
            activePasscode
          );
        } else {
          await loadBlocks();
        }
      } catch {
        if (!cancelled) {
          await loadBlocks();
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activeWorkspaceKey, activePasscode, loadBlocks, selectPackSource]);

  const handleAddEffect = useCallback(
    (category: EffectCategory = "ignition") => {
      const nextIdx = program.effects.length;
      const prefix = category === "custom" ? "c" : "e";
      const usedIds = new Set(program.effects.map((e) => e.effect_id));
      let num = nextIdx + 1;
      while (usedIds.has(`${prefix}${num}`)) num += 1;

      const newEff: VisualEffectGraph = {
        effect_id: `${prefix}${num}`,
        description_index: category === "custom" ? null : Math.min(15, nextIdx),
        category,
        range:
          category === "ignition" ||
          category === "quick" ||
          category === "continuous"
            ? "LOCATION_MZONE"
            : category === "pendulum_ignition"
            ? "LOCATION_PZONE"
            : "",
        opt: category === "custom" || category === "continuous" ? "none" : "soft",
        count: 1,
        event_code:
          category === "quick" ||
          category === "activate_spell" ||
          category === "activate_trap"
            ? "EVENT_FREE_CHAIN"
            : category === "trigger_o" || category === "trigger_f"
            ? "EVENT_SUMMON_SUCCESS"
            : undefined,
        conditions: [],
        costs: [],
        targets: [],
        operations: [],
        value_nodes: [],
        data_edges: [],
      };

      setProgram((prev) => ({
        ...prev,
        effects: [...prev.effects, newEff],
      }));
      setActiveTarget({ effectIndex: nextIdx, lane: "operations" });
    },
    [program.effects]
  );

  const handleInsertBlock = useCallback(
    (blk: BlockDescriptor) => {
      const canonicalId = blockCanonicalId(blk);
      const inputs = normalizeInputs(blk.inputs);
      const defaults: Record<string, unknown> = { ...(blk.defaults || {}) };
      for (const inp of inputs) {
        if (!(inp.name in defaults) && inp.default !== undefined) {
          defaults[inp.name] = inp.default;
        }
      }

      // 1. Trigger block -> create new effect pipeline
      if (blk.category === "trigger") {
        const cat = triggerBlockToCategory(blk.short_id || blk.block_id);
        const nextIdx = program.effects.length;
        const usedIds = new Set(program.effects.map((e) => e.effect_id));
        let num = nextIdx + 1;
        while (usedIds.has(`e${num}`)) num += 1;
        const newEff: VisualEffectGraph = {
          effect_id: `e${num}`,
          description_index: Math.min(15, nextIdx),
          category: cat,
          range:
            typeof defaults.range === "string"
              ? defaults.range
              : cat === "pendulum_ignition"
              ? "LOCATION_PZONE"
              : cat === "activate_spell" || cat === "activate_trap"
              ? ""
              : "LOCATION_MZONE",
          opt:
            defaults.opt === "hard" ||
            defaults.opt === "soft" ||
            defaults.opt === "none"
              ? defaults.opt
              : "soft",
          count: typeof defaults.count === "number" ? defaults.count : 1,
          event_code:
            typeof defaults.event_code === "string"
              ? defaults.event_code
              : undefined,
          conditions: [],
          costs: [],
          targets: [],
          operations: [],
          value_nodes: [],
          data_edges: [],
        };
        setProgram((prev) => ({
          ...prev,
          effects: [...prev.effects, newEff],
        }));
        setActiveTarget({ effectIndex: nextIdx, lane: "operations" });
        return;
      }

      // Ensure at least one effect exists
      let targetEffIdx = activeTarget.effectIndex;
      let baseEffects = [...program.effects];
      if (baseEffects.length === 0) {
        const initCat: EffectCategory =
          blk.category === "custom_mechanic" || blk.category === "modifier"
            ? "custom"
            : "ignition";
        baseEffects = [
          {
            effect_id: initCat === "custom" ? "c1" : "e1",
            description_index: initCat === "custom" ? null : 0,
            category: initCat,
            range: initCat === "custom" ? "" : "LOCATION_MZONE",
            opt: initCat === "custom" ? "none" : "soft",
            count: 1,
            conditions: [],
            costs: [],
            targets: [],
            operations: [],
            value_nodes: [],
            data_edges: [],
          },
        ];
        targetEffIdx = 0;
      }

      // 2. Expression / Filter / ValueNode -> add to active effect's Blender value_nodes
      if (blk.category === "expression" || blk.shape === "value_expr") {
        const kind = blk.short_id || blk.block_id;
        const eff = baseEffects[targetEffIdx] || baseEffects[0];
        const existing = new Set((eff.value_nodes || []).map((v) => v.node_id));
        let i = 1;
        const prefix = kind.replace(/^expr_/, "");
        while (existing.has(`${prefix}_${i}`)) i += 1;
        const newNode: VisualValueNode = {
          node_id: `${prefix}_${i}`,
          kind,
          block_id: canonicalId,
          params:
            kind === "filter_pipeline" ? { combinator: "and" } : defaults,
        };
        baseEffects[targetEffIdx] = {
          ...eff,
          value_nodes: [...(eff.value_nodes || []), newNode],
        };
        setProgram((prev) => ({ ...prev, effects: baseEffects }));
        return;
      }

      // 3. Custom Mechanic / Modifier (e.g. ROES Undying, Mantle, Seal, Transcendent)
      const sid = blk.short_id || blk.block_id.replace(/^builtin:/, "");
      const semCat = String(
        (blk as { semantic_category?: unknown }).semantic_category || blk.category
      );
      if (
        (blk.category === "custom_mechanic" || blk.category === "modifier") &&
        sid !== "raw_lua" &&
        sid !== "psct_fallback" &&
        semCat !== "fallback"
      ) {
        const existingCustomIdx = baseEffects.findIndex(
          (e) => e.category === "custom"
        );
        const step: VisualStep = buildDefaultStepFromBlock(blk);
        const helperMod = (blk as { helper_module?: unknown }).helper_module;
        const nextHelpers =
          typeof helperMod === "string" &&
          helperMod &&
          !program.helpers.includes(helperMod)
            ? [...program.helpers, helperMod]
            : program.helpers;

        if (existingCustomIdx !== -1) {
          const eff = baseEffects[existingCustomIdx];
          baseEffects[existingCustomIdx] = {
            ...eff,
            operations: [...eff.operations, step],
          };
          setProgram((prev) => ({
            ...prev,
            helpers: nextHelpers,
            effects: baseEffects,
          }));
          setActiveTarget({
            effectIndex: existingCustomIdx,
            lane: "operations",
          });
        } else {
          const usedIds = new Set(baseEffects.map((e) => e.effect_id));
          let num = 1;
          while (usedIds.has(`c${num}`)) num += 1;
          const customEff: VisualEffectGraph = {
            effect_id: `c${num}`,
            description_index: null,
            category: "custom",
            range: "",
            opt: "none",
            count: 1,
            conditions: [],
            costs: [],
            targets: [],
            operations: [step],
            value_nodes: [],
            data_edges: [],
          };
          const nextEffects = [customEff, ...baseEffects];
          setProgram((prev) => ({
            ...prev,
            helpers: nextHelpers,
            effects: nextEffects,
          }));
          setActiveTarget({ effectIndex: 0, lane: "operations" });
        }
        return;
      }

      // 4. Linear / Branch / Conjunction / Condition / Cost / Target / Action / Fallback step
      const newStep = buildDefaultStepFromBlock(blk);

      let targetLane: VisualLaneKind = activeTarget.lane;
      let branchPath = activeTarget.branchPath;
      if (blk.category === "condition") {
        targetLane = "conditions";
        branchPath = undefined;
      } else if (blk.category === "cost") {
        targetLane = "costs";
        branchPath = undefined;
      } else if (blk.category === "target") {
        targetLane = "targets";
        branchPath = undefined;
      } else if (sid === "psct_fallback" || semCat === "fallback") {
        newStep.params = {
          text: "draw 1 card",
          lane: targetLane,
          reason: "Inserted PSCT fallback fragment",
          suggested: ["builtin:act_draw_cards"],
        };
      } else if (targetLane !== "operations" && sid !== "raw_lua") {
        targetLane = "operations";
        branchPath = undefined;
      }

      const eff = baseEffects[targetEffIdx] || baseEffects[0];
      baseEffects[targetEffIdx] = updateStepListAt(
        eff,
        targetLane,
        branchPath,
        (list) => [...list, newStep]
      );
      setProgram((prev) => ({ ...prev, effects: baseEffects }));
      setActiveTarget({
        effectIndex: targetEffIdx,
        lane: targetLane,
        branchPath,
      });
    },
    [activeTarget, program.effects, program.helpers]
  );

  // Replace a fallback directly from PsctSplitPane suggestion chip
  const handleReplaceFallbackFromPsct = useCallback(
    (hl: PsctFallbackHighlight, suggestedBlockId: string) => {
      const targetClause = (hl.clause || hl.text || "").trim();
      const targetBlk = findBlockDescriptor(blocks, suggestedBlockId);
      let replaced = false;

      const replaceInSteps = (steps: VisualStep[]): VisualStep[] =>
        steps.map((s) => {
          if (
            !replaced &&
            (s.block_id === "builtin:psct_fallback" ||
              s.block_id === "psct_fallback") &&
            (!targetClause ||
              String(s.params?.text || "").trim() === targetClause)
          ) {
            replaced = true;
            return targetBlk
              ? buildDefaultStepFromBlock(targetBlk, s.conjunction)
              : {
                  block_id: suggestedBlockId,
                  params: {},
                  ...(s.conjunction ? { conjunction: s.conjunction } : {}),
                };
          }
          const copy: VisualStep = { ...s };
          if (copy.then_steps) copy.then_steps = replaceInSteps(copy.then_steps);
          if (copy.else_steps) copy.else_steps = replaceInSteps(copy.else_steps);
          if (copy.first_steps) {
            copy.first_steps = replaceInSteps(copy.first_steps);
          }
          if (copy.next_steps) copy.next_steps = replaceInSteps(copy.next_steps);
          if (copy.steps) copy.steps = replaceInSteps(copy.steps);
          if (copy.options) {
            copy.options = copy.options.map((o) => ({
              ...o,
              steps: replaceInSteps(o.steps || []),
            }));
          }
          return copy;
        });

      const nextEffects = program.effects.map((eff) => ({
        ...eff,
        conditions: replaceInSteps(eff.conditions || []),
        costs: replaceInSteps(eff.costs || []),
        targets: replaceInSteps(eff.targets || []),
        operations: replaceInSteps(eff.operations || []),
      }));

      if (replaced) {
        setProgram((prev) => ({ ...prev, effects: nextEffects }));
        toast(
          "success",
          `Replaced fallback with ${
            targetBlk ? targetBlk.name || targetBlk.label : suggestedBlockId
          }`
        );
      } else {
        toast("info", "Fallback block not found in current visual graph");
      }
    },
    [blocks, program.effects, toast]
  );

  const handleCopyPsctToCard = useCallback(
    async (text: string) => {
      if (
        !inspectedOfficial &&
        sourceMode === "workspace" &&
        selectedPackKey &&
        activeCard
      ) {
        try {
          await studioApi.updateCard(selectedPackKey, activeCard.passcode, {
            effect_text: text,
          });
          setActiveCard((prev) =>
            prev ? { ...prev, effect_text: text } : prev
          );
          toast(
            "success",
            `Updated Card Form effect_text for ${activeCard.name}`
          );
          return;
        } catch (err) {
          toast(
            "error",
            err instanceof Error
              ? err.message
              : "Failed to update workspace card effect_text"
          );
          return;
        }
      }
      try {
        await navigator.clipboard.writeText(text);
      } catch {
        // Ignore clipboard errors in headless environments
      }
      toast(
        "info",
        "Copied PSCT text (select a Workspace Pack card to save directly into Card Form)"
      );
    },
    [activeCard, inspectedOfficial, selectedPackKey, sourceMode, toast]
  );

  const handleVerifyInEngine = async () => {
    setVerifying(true);
    setVerifyResult(null);
    try {
      const targetCard = inspectedOfficial
        ? (inspectedOfficial.card as unknown as CardRecord)
        : activeCard;
      const cardPayload: Partial<CardRecord> = targetCard
        ? {
            ...targetCard,
            passcode: program.passcode,
            name: program.name,
            effect_text: psctText || targetCard.effect_text || "",
          }
        : {
            passcode: program.passcode || 990999001,
            name: program.name || "Visual Test Card",
            type: 33, // Effect Monster
            atk: 1800,
            def: 1200,
            level: 4,
            race: 1,
            attribute: 1,
            effect_text: psctText || "",
          };

      const res = await studioApi.verifyCard({
        pack:
          !inspectedOfficial && sourceMode === "workspace"
            ? selectedPackKey
            : undefined,
        passcode: program.passcode,
        card: cardPayload,
        lua_source: luaSource || undefined,
        visual_program: program as unknown as Record<string, unknown>,
      });

      const ok = Boolean(res.ok);
      const engineTested = Boolean(res.engine_tested);
      const traceEvents =
        typeof res.trace_events === "number" ? res.trace_events : 0;
      const errors = Array.isArray(res.errors)
        ? (res.errors as string[])
        : [];
      const warnings = Array.isArray(res.warnings)
        ? (res.warnings as string[])
        : [];

      setVerifyResult({
        ok,
        engine_tested: engineTested,
        trace_events: traceEvents,
        errors,
        warnings,
      });

      if (ok) {
        toast(
          "success",
          debugMode
            ? engineTested
              ? `ocgcore verification passed (${traceEvents} trace events)`
              : "Syntax verification passed"
            : "Card verified"
        );
      } else {
        toast("error", `Verification failed with ${errors.length} error(s)`);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
          ? err.message
          : "Verification request failed";
      setVerifyResult({
        ok: false,
        engine_tested: false,
        trace_events: 0,
        errors: [msg],
        warnings: [],
      });
      toast("error", msg);
    } finally {
      setVerifying(false);
    }
  };

  const handleSaveToWorkspace = async () => {
    if (
      inspectedOfficial ||
      sourceMode !== "workspace" ||
      !selectedPackKey ||
      !activeCard
    ) {
      toast(
        "info",
        inspectedOfficial
          ? "Official examples are read-only. Clone this card into your pack to save edits."
          : "Select a Workspace Pack card to save directly, or create one in Card Creator."
      );
      return;
    }
    setSaving(true);
    try {
      await studioApi.updateCard(
        selectedPackKey,
        activeCard.passcode,
        {
          effect_text: psctText,
          visual_program: program as unknown as Record<string, unknown>,
        },
        luaSource
      );
      skipNextCompileRef.current = true;
      skipNextPsctSyncRef.current = true;
      setActiveCard((prev) =>
        prev
          ? {
              ...prev,
              effect_text: psctText,
              visual_program: program as unknown as Record<string, unknown>,
              lua_source: luaSource,
            }
          : prev
      );
      toast(
        "success",
        debugMode
          ? `Saved PSCT, Lua & visual graph for ${activeCard.name} (${activeCard.passcode})`
          : `Saved changes for ${activeCard.name}`
      );
    } catch (err) {
      toast(
        "error",
        err instanceof Error ? err.message : "Failed to save card script"
      );
    } finally {
      setSaving(false);
    }
  };

  const handleQuickTestCard = () => {
    const preset = TEST_PRESETS[0];
    setInspectedOfficial(null);
    setSourceMode("preset");
    setSelectedPresetId(preset.id);
    setActiveCard(null);
    setVerifyResult(null);
    setFallbackHighlights([]);
    setCoverageRatio(1);
    setProgram(preset.program);
    setActiveTarget({ effectIndex: 0, lane: "operations" });
    toast("info", "Loaded quick test visual program");
  };

  const handleInspectOfficial = useCallback(
    (inspection: OfficialCardInspection) => {
      syncEpochRef.current += 1;
      setInspectedOfficial(inspection);
      setVerifyResult(null);

      const norm = normalizeLoadedProgram(
        inspection.program,
        inspection.card.passcode,
        inspection.card.name
      );
      const genInfo = extractGeneratedPsctInfo(inspection.generated_psct);
      const officialPsct = (
        inspection.card.desc ||
        inspection.card.effect_text ||
        genInfo.psctText ||
        ""
      ).trim();

      skipNextCompileRef.current = true;
      skipNextPsctSyncRef.current = true;
      setProgram(norm);
      setLuaSource(inspection.lua_source || "");
      setPsctText(officialPsct);
      setPendulumPsct(genInfo.pendulumPsct);
      setMonsterPsct(genInfo.monsterPsct);
      setPsctWarnings(genInfo.warnings);
      setFallbackHighlights(
        collectProgramFallbackHighlights(norm, officialPsct)
      );
      setCoverageRatio(
        inspection.coverage
          ? inspection.coverage.visual_coverage_pct / 100
          : null
      );
      setDerivedBlocks([]);
      setSyntaxErrors([]);
      setIsDirtyLua(false);
      setIsDirtyPsct(false);
      setActiveTarget({ effectIndex: 0, lane: "operations" });
      toast(
        "info",
        debugMode
          ? `Inspecting official card: ${inspection.card.name} (${inspection.card.passcode})`
          : `Inspecting official card: ${inspection.card.name}`
      );
    },
    [debugMode, toast]
  );

  const handleExitOfficialExample = useCallback(() => {
    setInspectedOfficial(null);
    setVerifyResult(null);
    if (sourceMode === "workspace" && selectedPackKey) {
      void selectPackSource("workspace", selectedPackKey, selectedPasscode);
    } else if (sourceMode === "subscribed" && selectedPackKey) {
      void selectPackSource("subscribed", selectedPackKey, selectedPasscode);
    } else {
      const found =
        TEST_PRESETS.find((p) => p.id === selectedPresetId) || TEST_PRESETS[0];
      setActiveCard(null);
      setFallbackHighlights([]);
      setCoverageRatio(1);
      setProgram(found.program);
      setActiveTarget({ effectIndex: 0, lane: "operations" });
    }
  }, [
    selectPackSource,
    selectedPackKey,
    selectedPasscode,
    selectedPresetId,
    sourceMode,
  ]);

  const handleOfficialCloned = useCallback(
    async (cloneRes: OfficialCloneResponse) => {
      setInspectedOfficial(null);
      setOfficialExplorerOpen(false);
      try {
        const wsRes = await studioApi.listWorkspace();
        setWorkspacePacks(wsRes.packs || []);
      } catch {
        // Non-fatal if pack list refresh fails; still select cloned card
      }
      await selectPackSource(
        "workspace",
        cloneRes.workspace_key,
        cloneRes.passcode
      );
      toast(
        "success",
        debugMode
          ? `Cloned "${cloneRes.card.name}" (${cloneRes.passcode}) into ${cloneRes.workspace_key}`
          : `Cloned "${cloneRes.card.name}" into your pack`
      );
    },
    [debugMode, selectPackSource, toast]
  );

  const quickCloneTargetPack = useMemo(() => {
    if (sourceMode === "workspace" && selectedPackKey) return selectedPackKey;
    if (
      activeWorkspaceKey &&
      workspacePacks.some((wp) => wp.pack_key === activeWorkspaceKey)
    ) {
      return activeWorkspaceKey;
    }
    return workspacePacks[0]?.pack_key || "";
  }, [activeWorkspaceKey, selectedPackKey, sourceMode, workspacePacks]);

  const quickCloneTargetPackLabel = useMemo(() => {
    if (!quickCloneTargetPack) return "";
    if (debugMode) return quickCloneTargetPack;
    return (
      workspacePacks.find((wp) => wp.pack_key === quickCloneTargetPack)
        ?.display_name || "My Pack"
    );
  }, [debugMode, quickCloneTargetPack, workspacePacks]);

  const selectedWorkspaceDisplayName = useMemo(
    () =>
      workspacePacks.find((wp) => wp.pack_key === selectedPackKey)
        ?.display_name || "Workspace Pack",
    [selectedPackKey, workspacePacks]
  );

  const selectedSubscribedDisplayName = useMemo(
    () =>
      subscribedPacks.find((sp) => sp.pack_key === selectedPackKey)
        ?.display_name || "Subscribed Pack",
    [selectedPackKey, subscribedPacks]
  );

  const activeEffectSteps = useMemo(() => {
    const eff = program.effects[activeTarget.effectIndex] || program.effects[0];
    if (!eff) return [];
    return [
      ...(eff.conditions || []),
      ...(eff.costs || []),
      ...(eff.targets || []),
      ...(eff.operations || []),
    ];
  }, [program.effects, activeTarget.effectIndex]);

  const handleQuickCloneFromBanner = useCallback(async () => {
    if (!inspectedOfficial) return;
    if (!quickCloneTargetPack) {
      setOfficialExplorerOpen(true);
      toast(
        "info",
        "Create a Workspace Pack in Creator & Publish first to clone cards into it."
      );
      return;
    }
    setCloningOfficial(true);
    try {
      const res = await studioApi.cloneOfficialCard({
        passcode: inspectedOfficial.card.passcode,
        workspace_key: quickCloneTargetPack,
      });
      await handleOfficialCloned(res);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
          ? err.message
          : "Failed to clone official card";
      toast("error", msg);
    } finally {
      setCloningOfficial(false);
    }
  }, [handleOfficialCloned, inspectedOfficial, quickCloneTargetPack, toast]);

  const canSaveWorkspace =
    !inspectedOfficial &&
    sourceMode === "workspace" &&
    Boolean(selectedPackKey) &&
    Boolean(activeCard);

  const selectedSourceValue = useMemo(() => {
    if (sourceMode === "workspace") return `ws:${selectedPackKey}`;
    if (sourceMode === "subscribed") return `sub:${selectedPackKey}`;
    return `preset:${selectedPresetId}`;
  }, [sourceMode, selectedPackKey, selectedPresetId]);

  const activeCardExistsInPack = useMemo(
    () =>
      cardsInPack.some(
        (c) => Number(c.passcode) === Number(program.passcode)
      ),
    [cardsInPack, program.passcode]
  );

  const activeOfficialCode = inspectedOfficial
    ? inspectedOfficial.card.passcode
    : null;

  const activeArtPreviewPath = useMemo(() => {
    if (inspectedOfficial) {
      const cardWithUrl = inspectedOfficial.card as { art_url?: string };
      const trimmed = cardWithUrl.art_url?.trim();
      return trimmed ? trimmed : undefined;
    }
    if (
      (sourceMode === "workspace" || sourceMode === "subscribed") &&
      selectedPackKey &&
      program.passcode > 0 &&
      activeCardExistsInPack
    ) {
      return `/api/art/preview/${encodeURIComponent(selectedPackKey)}/${
        program.passcode
      }.png?fallback=1`;
    }
    return undefined;
  }, [
    activeCardExistsInPack,
    inspectedOfficial,
    program.passcode,
    selectedPackKey,
    sourceMode,
  ]);

  const activeCardArtUrl = useArtUrl(
    activeArtPreviewPath,
    activeOfficialCode,
    { template: officialCdnTemplate }
  );

  const handleActiveCardArtError = useMemo(
    () =>
      createArtErrorHandler({
        pathOrEndpoint: activeArtPreviewPath,
        officialCode: activeOfficialCode,
        packRef:
          !inspectedOfficial &&
          (sourceMode === "workspace" || sourceMode === "subscribed") &&
          activeCardExistsInPack
            ? selectedPackKey
            : undefined,
      }),
    [
      activeArtPreviewPath,
      activeCardExistsInPack,
      activeOfficialCode,
      inspectedOfficial,
      selectedPackKey,
      sourceMode,
    ]
  );

  return (
    <div className="ve-root">
      <style>{VISUAL_EDITOR_CSS}</style>

      {/* Top Page Header + Action Toolbar */}
      <header className="ve-topbar">
        <div className="ve-topbar-title">
          <h1 className="page-title" style={{ fontSize: 20 }}>
            <Blocks size={20} color="var(--accent-cyan)" />
            <span>Visual Effect Studio</span>
            {debugMode && (
              <span className="badge badge-cyan">3-Way PSCT ↔ Nodes ↔ Lua</span>
            )}
          </h1>
          <p className="ve-topbar-sub">
            {debugMode ? (
              <>
                Live-sync PSCT card text, Scratch + Blender nodes (150+
                blocks), and YGOPro Lua with 1-click{" "}
                <span className="mono">ocgcore</span> verification.
              </>
            ) : (
              "Build card effects visually with live card text, script preview, and 1-click duel engine testing."
            )}
          </p>
        </div>

        <div className="ve-topbar-controls">
          {/* 3-Way View Mode Switcher */}
          <div className="ve-view-switcher" role="group" aria-label="Editor View Mode">
            <button
              type="button"
              className={`ve-view-btn ${viewMode === "three_way" ? "is-active" : ""}`}
              onClick={() => setViewMode("three_way")}
              title="Show PSCT + Visual Canvas + Lua simultaneously"
            >
              <Columns3 size={12} />
              <span>3-Way (PSCT + Visual + Lua)</span>
            </button>
            <button
              type="button"
              className={`ve-view-btn ${viewMode === "psct_visual" ? "is-active" : ""}`}
              onClick={() => setViewMode("psct_visual")}
              title="Show PSCT + Visual Canvas"
            >
              <BookOpenText size={12} />
              <span>PSCT + Visual</span>
            </button>
            <button
              type="button"
              className={`ve-view-btn ${viewMode === "visual_lua" ? "is-active" : ""}`}
              onClick={() => setViewMode("visual_lua")}
              title="Show Visual Canvas + Lua"
            >
              <FileCode2 size={12} />
              <span>Visual + Lua</span>
            </button>
          </div>

          {/* Source / Pack Selector */}
          <select
            className="select ve-top-select"
            value={selectedSourceValue}
            onChange={(e) => {
              const val = e.target.value;
              setInspectedOfficial(null);
              if (val.startsWith("ws:")) {
                void selectPackSource("workspace", val.slice(3));
              } else if (val.startsWith("sub:")) {
                void selectPackSource("subscribed", val.slice(4));
              } else if (val.startsWith("preset:")) {
                const pid = val.slice(7);
                const found = TEST_PRESETS.find((p) => p.id === pid);
                if (found) {
                  setSourceMode("preset");
                  setSelectedPresetId(found.id);
                  setActiveCard(null);
                  setVerifyResult(null);
                  setFallbackHighlights([]);
                  setCoverageRatio(1);
                  setProgram(found.program);
                  setActiveTarget({ effectIndex: 0, lane: "operations" });
                }
              }
            }}
          >
            {debugMode ? (
              <optgroup label="Quick Test Visual Programs">
                {TEST_PRESETS.map((p) => (
                  <option key={p.id} value={`preset:${p.id}`}>
                    {p.label}
                  </option>
                ))}
              </optgroup>
            ) : sourceMode === "preset" ? (
              <option value={selectedSourceValue}>Draft Card</option>
            ) : null}
            {workspacePacks.length > 0 && (
              <optgroup label="Workspace Packs (Editable & Saveable)">
                {workspacePacks.map((wp) => (
                  <option key={wp.pack_key} value={`ws:${wp.pack_key}`}>
                    Workspace: {wp.display_name} ({wp.card_count} cards)
                  </option>
                ))}
              </optgroup>
            )}
            {subscribedPacks.length > 0 && (
              <optgroup
                label={
                  debugMode
                    ? "Subscribed Packs (e.g. ROES)"
                    : "Subscribed Packs"
                }
              >
                {subscribedPacks.map((sp) => (
                  <option key={sp.pack_key} value={`sub:${sp.pack_key}`}>
                    Pack: {sp.display_name || sp.pack_key} (
                    {sp.passcodes?.length || 0} cards)
                  </option>
                ))}
              </optgroup>
            )}
          </select>

          {/* Card Selector within Pack */}
          {sourceMode !== "preset" && (
            <select
              className="select ve-top-select"
              disabled={loadingTarget || cardsInPack.length === 0}
              value={String(selectedPasscode)}
              onChange={(e) => {
                const code = Number(e.target.value);
                if (code) {
                  setInspectedOfficial(null);
                  void loadCardFromPack(
                    sourceMode,
                    selectedPackKey,
                    code,
                    cardsInPack
                  );
                }
              }}
            >
              {cardsInPack.length === 0 ? (
                <option value="">No cards in pack</option>
              ) : (
                cardsInPack.map((c) => (
                  <option key={c.passcode} value={String(c.passcode)}>
                    {debugMode ? `${c.name} (${c.passcode})` : c.name}
                  </option>
                ))
              )}
            </select>
          )}

          <button
            type="button"
            className="btn btn-sm btn-cyan"
            onClick={() => setOfficialExplorerOpen(true)}
            title="Browse official EDOPro cards, inspect visual block graphs, or clone into your pack"
          >
            <Library size={13} />
            <span>Browse Official Cards</span>
          </button>

          {debugMode && (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={handleQuickTestCard}
              title="Reset to a runnable quick test visual program"
            >
              <FlaskConical size={13} />
              <span>Quick Test</span>
            </button>
          )}

          <button
            type="button"
            className="btn btn-sm btn-cyan"
            onClick={() => setCustomModalOpen(true)}
          >
            <Plus size={13} />
            <span>New Custom Block</span>
          </button>

          <button
            type="button"
            className="btn btn-sm ve-btn-verify"
            disabled={verifying}
            aria-label="Verify in ocgcore"
            title={
              debugMode ? "Verify in ocgcore" : "Verify card in duel engine"
            }
            onClick={() => void handleVerifyInEngine()}
          >
            {verifying ? (
              <RefreshCw size={13} className="spin" />
            ) : (
              <Play size={13} />
            )}
            <span>
              {verifying
                ? "Verifying..."
                : debugMode
                ? "Verify in ocgcore"
                : "Test Card"}
            </span>
          </button>

          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={saving || !canSaveWorkspace}
            title={
              canSaveWorkspace
                ? debugMode
                  ? "Save PSCT effect_text, c<passcode>.lua, and visual_program to workspace"
                  : "Save card effect text, visual blocks, and script to your pack"
                : "Select a Workspace Pack card to save directly"
            }
            onClick={() => void handleSaveToWorkspace()}
          >
            <Save size={13} />
            <span>
              {saving ? "Saving..." : "Save PSCT, Lua & Graph"}
            </span>
          </button>
        </div>
      </header>

      {/* Official Example Banner (Read-Only / Learn by Example Mode) */}
      {inspectedOfficial && (
        <div className="ve-official-banner">
          <div className="ve-official-banner-left">
            <img
              key={`official-${inspectedOfficial.card.passcode}`}
              className="ve-card-thumb"
              src={activeCardArtUrl}
              onError={handleActiveCardArtError}
              alt={inspectedOfficial.card.name}
            />
            <span className="badge badge-cyan">
              <Library size={12} />
              <span>Official Example</span>
            </span>
            <strong className="ve-official-banner-name">
              {inspectedOfficial.card.name}
            </strong>
            {debugMode && (
              <span className="badge mono">
                id: {inspectedOfficial.card.passcode}
              </span>
            )}
            {debugMode &&
              (inspectedOfficial.coverage.is_fully_visual ? (
                <span className="badge badge-emerald">
                  <CheckCircle2 size={12} />
                  <span>100% Visual Blocks</span>
                </span>
              ) : !inspectedOfficial.has_script &&
                inspectedOfficial.coverage.total_steps === 0 ? (
                <span className="badge">Normal / No Script</span>
              ) : (
                <span className="badge badge-amber">
                  <AlertTriangle size={12} />
                  <span>
                    {inspectedOfficial.coverage.visual_coverage_pct}% Visual
                    Blocks
                    {inspectedOfficial.coverage.raw_lua_count > 0
                      ? ` · ${inspectedOfficial.coverage.raw_lua_count} raw Lua`
                      : ""}
                  </span>
                </span>
              ))}
          </div>

          <div className="ve-official-banner-actions">
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={cloningOfficial}
              onClick={() => void handleQuickCloneFromBanner()}
              title={
                quickCloneTargetPack
                  ? `Clone into ${quickCloneTargetPackLabel} and switch to editing`
                  : "Open Official Card Explorer to choose a pack"
              }
            >
              {cloningOfficial ? (
                <RefreshCw size={13} className="spin" />
              ) : (
                <CopyPlus size={13} />
              )}
              <span>
                {cloningOfficial
                  ? "Cloning..."
                  : quickCloneTargetPack
                  ? `Clone into ${quickCloneTargetPackLabel}`
                  : "Clone into My Pack"}
              </span>
            </button>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={handleExitOfficialExample}
            >
              <X size={13} />
              <span>Exit Example</span>
            </button>
          </div>
        </div>
      )}

      {/* Active Card Info + Verification Status Strip */}
      <div className="ve-status-strip">
        <div className="ve-card-meta-pill">
          {activeCardArtUrl &&
          (Boolean(inspectedOfficial) || activeCardExistsInPack) ? (
            <img
              key={`${activeArtPreviewPath ?? "official"}-${activeOfficialCode ?? 0}`}
              className="ve-card-thumb ve-card-thumb-sm"
              src={activeCardArtUrl}
              onError={handleActiveCardArtError}
              alt={program.name || `Card ${program.passcode}`}
            />
          ) : null}
          <Sparkles size={13} color="var(--accent-amber)" />
          <input
            type="text"
            className="ve-card-name-input"
            value={program.name}
            onChange={(e) =>
              setProgram((prev) => ({ ...prev, name: e.target.value }))
            }
            aria-label="Card Name"
          />
          {debugMode && (
            <span className="badge mono">id: {program.passcode}</span>
          )}
          {inspectedOfficial ? (
            <span className="badge badge-cyan">
              Official Example (Read-Only)
            </span>
          ) : sourceMode === "workspace" ? (
            <span className="badge badge-emerald">
              {debugMode
                ? `Workspace: ${selectedPackKey}`
                : selectedWorkspaceDisplayName}
            </span>
          ) : sourceMode === "subscribed" ? (
            <span className="badge badge-amber">
              {debugMode
                ? `Read-only Pack (${selectedPackKey})`
                : `Read-only: ${selectedSubscribedDisplayName}`}
            </span>
          ) : debugMode ? (
            <span className="badge badge-cyan">Sandbox Preset</span>
          ) : null}
          {debugMode && fallbackHighlights.length > 0 && (
            <span className="badge ve-badge-fallback">
              <AlertTriangle size={11} />
              <span>{fallbackHighlights.length} PSCT Fallback(s)</span>
            </span>
          )}
        </div>

        {verifyResult && (
          <div
            className={`ve-verify-pill ${
              verifyResult.ok ? "is-pass" : "is-fail"
            }`}
          >
            {verifyResult.ok ? (
              <CheckCircle2 size={14} />
            ) : (
              <AlertTriangle size={14} />
            )}
            <span>
              {debugMode
                ? verifyResult.ok
                  ? verifyResult.engine_tested
                    ? `ocgcore PASS · ${verifyResult.trace_events} trace events`
                    : "Syntax PASS (engine bridge offline)"
                  : `Verify FAIL · ${verifyResult.errors.length} error(s)`
                : verifyResult.ok
                ? "Verified"
                : `Verification Failed (${verifyResult.errors.length})`}
            </span>
            {verifyResult.warnings.length > 0 && (
              <span className="ve-verify-warn">
                ({verifyResult.warnings[0]})
              </span>
            )}
          </div>
        )}
      </div>

      {/* Main 3-Way IDE Grid */}
      <div className={`ve-workspace-grid ve-grid-${viewMode}`}>
        <BlockPalette
          blocks={blocks}
          activeTarget={activeTarget}
          onInsertBlock={handleInsertBlock}
          onAddEffectPipeline={() => handleAddEffect("ignition")}
          onOpenCustomBlockModal={() => setCustomModalOpen(true)}
          loading={loadingBlocks}
        />

        {viewMode === "psct_visual" && (
          <PsctSplitPane
            psctText={psctText}
            onChangePsct={(next) => {
              setPsctText(next);
              if (!/\[\s*Pendulum Effect\s*\]/i.test(next)) {
                setPendulumPsct("");
              }
              setIsDirtyPsct(true);
            }}
            onParsePsct={handleParsePsct}
            onCopyPsctToCard={handleCopyPsctToCard}
            fallbackHighlights={fallbackHighlights}
            blocks={blocks}
            coverageRatio={coverageRatio}
            pendulumPsct={pendulumPsct}
            monsterPsct={monsterPsct}
            warnings={psctWarnings}
            translating={translatingPsct}
            parsing={parsingPsct}
            isDirtyPsct={isDirtyPsct}
            canSaveToCard={canSaveWorkspace}
            onReplaceSuggestedBlock={handleReplaceFallbackFromPsct}
          />
        )}

        <HybridCanvas
          program={program}
          blocks={blocks}
          activeTarget={activeTarget}
          onSelectTarget={setActiveTarget}
          onChangeProgram={setProgram}
          onAddEffect={handleAddEffect}
        />

        {viewMode === "three_way" && (
          <div className="ve-right-dual-stack">
            <PsctSplitPane
              psctText={psctText}
              onChangePsct={(next) => {
                setPsctText(next);
                if (!/\[\s*Pendulum Effect\s*\]/i.test(next)) {
                  setPendulumPsct("");
                }
                setIsDirtyPsct(true);
              }}
              onParsePsct={handleParsePsct}
              onCopyPsctToCard={handleCopyPsctToCard}
              fallbackHighlights={fallbackHighlights}
              blocks={blocks}
              coverageRatio={coverageRatio}
              pendulumPsct={pendulumPsct}
              monsterPsct={monsterPsct}
              warnings={psctWarnings}
              translating={translatingPsct}
              parsing={parsingPsct}
              isDirtyPsct={isDirtyPsct}
              canSaveToCard={canSaveWorkspace}
              onReplaceSuggestedBlock={handleReplaceFallbackFromPsct}
            />
            <LuaSplitPane
              luaSource={luaSource}
              onChangeLua={(next) => {
                setLuaSource(next);
                setIsDirtyLua(true);
              }}
              onParseLua={handleParseLua}
              helpers={program.helpers}
              derivedBlocks={derivedBlocks}
              syntaxErrors={syntaxErrors}
              engineErrors={verifyResult?.errors || []}
              compiling={compiling}
              parsing={parsing}
              isDirtyLua={isDirtyLua}
            />
          </div>
        )}

        {viewMode === "visual_lua" && (
          <LuaSplitPane
            luaSource={luaSource}
            onChangeLua={(next) => {
              setLuaSource(next);
              setIsDirtyLua(true);
            }}
            onParseLua={handleParseLua}
            helpers={program.helpers}
            derivedBlocks={derivedBlocks}
            syntaxErrors={syntaxErrors}
            engineErrors={verifyResult?.errors || []}
            compiling={compiling}
            parsing={parsing}
            isDirtyLua={isDirtyLua}
          />
        )}
      </div>

      <CustomBlockModal
        open={customModalOpen}
        workspacePacks={workspacePacks}
        defaultPackKey={
          sourceMode === "workspace" && selectedPackKey
            ? selectedPackKey
            : workspacePacks[0]?.pack_key || ""
        }
        blocks={blocks}
        activeEffectSteps={activeEffectSteps}
        onClose={() => setCustomModalOpen(false)}
        onCreated={(_blk, packKey) => {
          void loadBlocks(packKey);
        }}
        onToast={toast}
      />

      <OfficialCardExplorerModal
        open={officialExplorerOpen}
        workspacePacks={workspacePacks}
        activeWorkspaceKey={
          sourceMode === "workspace" && selectedPackKey
            ? selectedPackKey
            : activeWorkspaceKey
        }
        onClose={() => setOfficialExplorerOpen(false)}
        onInspect={handleInspectOfficial}
        onCloned={handleOfficialCloned}
        onToast={toast}
      />
    </div>
  );
}

export default VisualEditorPage;

const VISUAL_EDITOR_CSS = `
.ve-root {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: calc(100vh - 76px);
}

.ve-topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
}

.ve-topbar-title {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.ve-topbar-sub {
  margin: 0;
  font-size: 12px;
  color: var(--text-secondary);
}

.ve-topbar-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ve-view-switcher {
  display: inline-flex;
  align-items: center;
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 2px;
  gap: 2px;
}

.ve-view-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background 120ms ease, color 120ms ease, border-color 120ms ease;
}

.ve-view-btn:hover {
  color: var(--text-primary);
  background: var(--bg-hover);
}

.ve-view-btn.is-active {
  background: var(--accent-cyan-dim);
  border-color: var(--accent-cyan-border);
  color: var(--accent-cyan);
  font-weight: 600;
}

.ve-top-select {
  width: auto;
  min-width: 185px;
  max-width: 250px;
  padding: 6px 10px;
  font-size: 12px;
}

.ve-btn-verify {
  background: var(--accent-emerald-dim);
  border-color: var(--accent-emerald-border);
  color: var(--accent-emerald);
}

.ve-btn-verify:hover:not(:disabled) {
  background: rgba(16, 185, 129, 0.24);
}

.ve-official-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 14px;
  background: linear-gradient(
    90deg,
    rgba(34, 211, 238, 0.1),
    rgba(16, 185, 129, 0.06) 55%,
    var(--bg-elevated)
  );
  border: 1px solid var(--accent-cyan-border);
  border-radius: var(--radius-md);
}

.ve-official-banner-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ve-official-banner-name {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-primary);
}

.ve-official-banner-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ve-status-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 14px;
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
}

.ve-card-meta-pill {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.ve-card-thumb {
  width: 30px;
  height: 44px;
  object-fit: cover;
  border-radius: 4px;
  border: 1px solid var(--border-strong);
  background: var(--bg-input);
  flex-shrink: 0;
}

.ve-card-thumb-sm {
  width: 24px;
  height: 35px;
}

.ve-card-name-input {
  background: transparent;
  border: 1px solid transparent;
  border-radius: 5px;
  padding: 2px 7px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  min-width: 160px;
}

.ve-card-name-input:hover,
.ve-card-name-input:focus {
  background: var(--bg-input);
  border-color: var(--border-strong);
  outline: none;
}

.ve-verify-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
}

.ve-verify-pill.is-pass {
  background: var(--accent-emerald-dim);
  border: 1px solid var(--accent-emerald-border);
  color: var(--accent-emerald);
}

.ve-verify-pill.is-fail {
  background: var(--accent-rose-dim);
  border: 1px solid var(--accent-rose-border);
  color: var(--accent-rose);
}

.ve-verify-warn {
  font-weight: 400;
  opacity: 0.85;
}

.ve-badge-fallback {
  background: rgba(245, 158, 11, 0.18);
  border: 1px dashed var(--accent-amber);
  color: #fbbf24;
}

/* 3-Way / 2-Way IDE Grids */
.ve-workspace-grid {
  display: grid;
  gap: 12px;
  align-items: start;
}

.ve-grid-three_way {
  grid-template-columns: 220px minmax(320px, 1.25fr) minmax(300px, 1fr);
}

.ve-grid-psct_visual {
  grid-template-columns: 255px minmax(330px, 0.95fr) minmax(420px, 1.35fr);
}

.ve-grid-visual_lua {
  grid-template-columns: 265px minmax(420px, 1.35fr) minmax(350px, 1fr);
}

.ve-right-dual-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  position: sticky;
  top: 12px;
  max-height: calc(100vh - 190px);
  overflow-y: auto;
}

.ve-right-dual-stack .ve-psct-pane,
.ve-right-dual-stack .ve-lua-pane {
  position: static;
  max-height: none;
  flex-shrink: 0;
}

/* Block Palette */
.ve-palette {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  display: flex;
  flex-direction: column;
  max-height: calc(100vh - 190px);
  position: sticky;
  top: 12px;
  overflow: hidden;
  min-width: 0;
}

.ve-palette-head {
  padding: 12px;
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ve-palette-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.ve-palette-title {
  font-size: 13px;
  font-weight: 700;
  letter-spacing: -0.01em;
}

.ve-palette-target-hint {
  font-size: 11px;
  color: var(--text-muted);
}

.ve-palette-quick-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.ve-search-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

.ve-search-icon {
  position: absolute;
  left: 9px;
  color: var(--text-muted);
  pointer-events: none;
}

.ve-search-input {
  padding: 6px 9px 6px 28px;
  font-size: 12px;
}

.ve-filter-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ve-filter-pill {
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-input);
  color: var(--text-secondary);
  font-size: 10.5px;
  cursor: pointer;
}

.ve-filter-pill.is-active {
  background: var(--accent-cyan-dim);
  border-color: var(--accent-cyan-border);
  color: var(--accent-cyan);
  font-weight: 600;
}

.ve-palette-scroll {
  overflow-y: auto;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ve-palette-group {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ve-palette-group-hdr {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-secondary);
  padding: 3px 4px;
}

.ve-group-toggle {
  width: 100%;
  background: transparent;
  border: none;
  border-radius: 4px;
  cursor: pointer;
  text-align: left;
}

.ve-group-toggle:hover {
  background: rgba(255, 255, 255, 0.04);
  color: var(--text-primary);
}

.ve-group-pack {
  color: var(--accent-cyan);
}

.ve-group-hdr-left {
  display: flex;
  align-items: center;
  gap: 5px;
}

.ve-group-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  flex-shrink: 0;
}

.ve-group-count {
  font-family: var(--font-mono);
  font-size: 10px;
  color: var(--text-muted);
}

.ve-palette-group-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ve-palette-item {
  width: 100%;
  text-align: left;
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 7px 9px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: border-color 120ms ease, background 120ms ease, transform 120ms ease;
}

.ve-palette-item:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
  transform: translateY(-1px);
}

.ve-palette-item.is-pack {
  border-left: 3px solid var(--accent-cyan);
}

.ve-palette-item.is-fallback-item {
  border: 1px dashed var(--accent-amber-border);
  background: rgba(245, 158, 11, 0.06);
}

.ve-palette-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.ve-palette-item-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-primary);
}

.ve-palette-cat {
  font-size: 10px;
  color: var(--text-muted);
  font-family: var(--font-mono);
}

.ve-palette-item-desc {
  font-size: 11px;
  color: var(--text-secondary);
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.ve-palette-item-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ve-palette-empty {
  padding: 20px 10px;
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
}

/* Hybrid Canvas */
.ve-canvas {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.ve-canvas-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ve-canvas-title-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
}

.ve-canvas-title {
  font-size: 13.5px;
  font-weight: 700;
}

.ve-effects-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.ve-effect-card {
  background: var(--bg-elevated);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: border-color 140ms ease;
}

.ve-effect-card.is-active {
  border-color: var(--accent-cyan-border);
  box-shadow: 0 0 0 1px rgba(34, 211, 238, 0.14);
}

.ve-effect-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border-subtle);
}

.ve-effect-id-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-effect-badge {
  padding: 2px 8px;
  border-radius: 5px;
  background: var(--accent-amber-dim);
  border: 1px solid var(--accent-amber-border);
  color: var(--accent-amber);
  font-size: 11px;
  font-weight: 700;
}

.ve-desc-pill,
.ve-strid-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 6px;
  border-radius: 5px;
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  font-size: 11px;
  color: var(--text-secondary);
}

.ve-strid-num {
  width: 34px;
  background: transparent;
  border: none;
  color: var(--text-primary);
  font-family: var(--font-mono);
  font-size: 11px;
  text-align: center;
  outline: none;
}

/* Scratch Lanes */
.ve-lanes-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ve-lane {
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: rgba(11, 15, 23, 0.55);
  padding: 8px;
  border-left-width: 3px;
}

.ve-lane-wrap-conditions {
  border-left-color: #eab308;
}
.ve-lane-wrap-costs {
  border-left-color: #f97316;
}
.ve-lane-wrap-targets {
  border-left-color: #22d3ee;
}
.ve-lane-wrap-operations {
  border-left-color: #10b981;
}

.ve-lane.is-lane-active {
  background: rgba(34, 211, 238, 0.04);
}

.ve-lane-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 6px;
  cursor: pointer;
}

.ve-lane-label {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-secondary);
}

.ve-lane-count {
  font-size: 10.5px;
  color: var(--text-muted);
}

.ve-step-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-height: 28px;
  border-radius: 5px;
  padding: 2px;
}

.ve-step-stack.is-target {
  outline: 1px dashed rgba(34, 211, 238, 0.45);
  outline-offset: 2px;
}

.ve-stack-empty {
  padding: 7px 10px;
  border: 1px dashed var(--border-subtle);
  border-radius: 5px;
  font-size: 11px;
  color: var(--text-muted);
  text-align: center;
}

/* Scratch Block Cards */
.ve-scratch-block {
  background: var(--bg-panel);
  border: 1px solid var(--border-strong);
  border-radius: 7px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  position: relative;
}

.ve-scratch-block.ve-lane-conditions {
  border-left: 4px solid #eab308;
}
.ve-scratch-block.ve-lane-costs {
  border-left: 4px solid #f97316;
}
.ve-scratch-block.ve-lane-targets {
  border-left: 4px solid #22d3ee;
}
.ve-scratch-block.ve-lane-operations {
  border-left: 4px solid #10b981;
}
.ve-scratch-block.is-pack-block {
  border-left: 4px solid var(--accent-cyan);
  background: linear-gradient(90deg, rgba(34, 211, 238, 0.06), var(--bg-panel) 45%);
}
.ve-scratch-block.ve-block-raw {
  border-left: 4px solid var(--accent-amber);
}

/* Highlighted In-Place PSCT Fallback Block */
.ve-scratch-block.ve-block-psct-fallback {
  border: 2px dashed #f59e0b;
  background: linear-gradient(
    135deg,
    rgba(245, 158, 11, 0.14),
    rgba(245, 158, 11, 0.04) 55%,
    var(--bg-panel)
  );
  box-shadow: 0 0 14px rgba(245, 158, 11, 0.22), inset 0 0 0 1px rgba(245, 158, 11, 0.16);
}

.ve-fallback-lane-badge {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 9.5px;
  font-weight: 700;
  letter-spacing: 0.05em;
  background: rgba(245, 158, 11, 0.2);
  border: 1px dashed rgba(245, 158, 11, 0.6);
  color: #fbbf24;
}

.ve-fallback-clause-box {
  background: rgba(8, 12, 19, 0.72);
  border: 1px dashed rgba(245, 158, 11, 0.4);
  border-radius: 5px;
  padding: 4px 8px;
}

.ve-fallback-clause-input {
  width: 100%;
  background: transparent;
  border: none;
  color: #fde68a;
  font-size: 12px;
  font-style: italic;
  outline: none;
}

.ve-fallback-reason-line {
  font-size: 11px;
  color: #fcd34d;
  opacity: 0.88;
}

.ve-fallback-replace-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-replace-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 5px;
  border: 1px solid var(--accent-cyan-border);
  background: var(--accent-cyan-dim);
  color: var(--accent-cyan);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.ve-replace-chip:hover {
  background: rgba(34, 211, 238, 0.22);
}

.ve-convert-lua-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 5px;
  border: 1px solid var(--accent-amber-border);
  background: var(--accent-amber-dim);
  color: #fbbf24;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.ve-convert-lua-chip:hover {
  background: rgba(245, 158, 11, 0.25);
}

/* PSCT Conjunction Badges & Wrappers */
.ve-step-conj-divider {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 2px 4px;
}

.ve-conj-line {
  flex: 1;
  height: 1px;
  background: linear-gradient(90deg, transparent, rgba(168, 85, 247, 0.45), transparent);
}

.ve-conj-pill {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: 999px;
  background: rgba(168, 85, 247, 0.16);
  border: 1px solid rgba(168, 85, 247, 0.45);
  color: #d8b4fe;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.05em;
}

.ve-conj-mini-select {
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  border-radius: 4px;
  padding: 1px 5px;
  font-size: 10px;
  color: var(--text-secondary);
  outline: none;
}

.ve-branch-conjunction {
  border-top: 3px solid #a855f7;
}

.ve-branch-conj-slot {
  border-top: 2px solid rgba(168, 85, 247, 0.55);
}

.ve-tag-conj-a {
  background: rgba(34, 211, 238, 0.14);
  color: var(--accent-cyan);
}

.ve-tag-conj-b {
  background: rgba(168, 85, 247, 0.18);
  color: #d8b4fe;
}

.ve-conj-bridge {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 2px 0;
}

.ve-conj-bridge-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ve-conj-choice-pill {
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid rgba(168, 85, 247, 0.35);
  background: var(--bg-input);
  color: var(--text-secondary);
  font-size: 9.5px;
  font-weight: 700;
  letter-spacing: 0.04em;
  cursor: pointer;
}

.ve-conj-choice-pill.is-active {
  background: rgba(168, 85, 247, 0.24);
  border-color: #a855f7;
  color: #e9d5ff;
}

/* Filter Pipeline Builder */
.ve-add-filter-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 4px;
  border: 1px solid var(--accent-cyan-border);
  background: var(--accent-cyan-dim);
  color: var(--accent-cyan);
  font-size: 10.5px;
  font-weight: 600;
  cursor: pointer;
}

.ve-filter-builder {
  border: 1px solid rgba(34, 211, 238, 0.28);
  border-radius: 6px;
  background: rgba(8, 12, 19, 0.68);
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.ve-filter-builder-hdr {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
}

.ve-filter-toggle-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  background: transparent;
  border: none;
  color: var(--accent-cyan);
  font-size: 11px;
  font-weight: 700;
  cursor: pointer;
  padding: 0;
}

.ve-filter-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ve-filter-chip {
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(34, 211, 238, 0.12);
  border: 1px solid rgba(34, 211, 238, 0.3);
  color: #a5f3fc;
  font-size: 10px;
  font-family: var(--font-mono);
}

.ve-filter-chip-empty {
  font-size: 10.5px;
  color: var(--text-muted);
}

.ve-filter-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(130px, 1fr));
  gap: 6px;
  padding-top: 4px;
  border-top: 1px solid var(--border-subtle);
}

.ve-filter-field {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 10px;
  color: var(--text-muted);
}

.ve-filter-field .ve-pill-select,
.ve-filter-field .ve-pill-input {
  width: 100%;
}

.ve-comb-pills {
  display: inline-flex;
  gap: 3px;
}

.ve-comb-pill {
  flex: 1;
  padding: 2px 5px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-input);
  color: var(--text-secondary);
  font-size: 10px;
  font-weight: 700;
  cursor: pointer;
}

.ve-comb-pill.is-active {
  background: var(--accent-cyan-dim);
  border-color: var(--accent-cyan-border);
  color: var(--accent-cyan);
}

.ve-range-pair {
  display: flex;
  align-items: center;
  gap: 4px;
}

.ve-range-pair .ve-pill-num {
  width: 100%;
  min-width: 44px;
}

.ve-block-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.ve-block-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-scratch-dot {
  width: 8px;
  height: 8px;
  border-radius: 2px;
}
.ve-dot-conditions { background: #eab308; }
.ve-dot-costs { background: #f97316; }
.ve-dot-targets { background: #22d3ee; }
.ve-dot-operations { background: #10b981; }

.ve-block-name {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.ve-node-id-tag {
  font-size: 10px;
  color: var(--accent-cyan);
  opacity: 0.85;
}

.ve-block-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.ve-icon-btn {
  display: inline-grid;
  place-items: center;
  width: 22px;
  height: 22px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-input);
  color: var(--text-secondary);
  cursor: pointer;
}

.ve-icon-btn:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.ve-icon-btn:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.ve-icon-btn.ve-icon-danger:hover:not(:disabled) {
  border-color: var(--accent-rose-border);
  color: var(--accent-rose);
}

.ve-param-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.ve-param-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 7px;
  border-radius: 999px;
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  font-size: 11px;
}

.ve-param-key {
  color: var(--text-muted);
  font-weight: 500;
}

.ve-pill-input,
.ve-pill-select {
  background: var(--bg-elevated);
  border: 1px solid var(--border-strong);
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 11px;
  color: var(--text-primary);
  outline: none;
}

.ve-pill-input {
  width: 105px;
}

.ve-pill-num {
  width: 64px;
  font-family: var(--font-mono);
}

.ve-bool-pill {
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  font-family: var(--font-mono);
  font-size: 11px;
  cursor: pointer;
}
.ve-bool-pill.is-true {
  background: var(--accent-emerald-dim);
  border-color: var(--accent-emerald-border);
  color: var(--accent-emerald);
}
.ve-bool-pill.is-false {
  background: var(--accent-rose-dim);
  border-color: var(--accent-rose-border);
  color: var(--accent-rose);
}

.ve-param-wired {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--accent-cyan-dim);
  border: 1px solid var(--accent-cyan-border);
  color: var(--accent-cyan);
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.ve-wire-target-btn {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--accent-amber-dim);
  border: 1px solid var(--accent-amber-border);
  color: var(--accent-amber);
  font-size: 10px;
  cursor: pointer;
}

.ve-inline-lua-box {
  width: 100%;
  background: #080c13;
  border: 1px solid var(--border-strong);
  border-radius: 5px;
  padding: 7px 9px;
  font-size: 12px;
  line-height: 1.45;
  color: #e2e8f0;
  resize: vertical;
}

/* Blender Branching Nodes */
.ve-branch-node {
  background: linear-gradient(180deg, rgba(23, 31, 48, 0.96), rgba(14, 20, 32, 0.96));
  border: 1px solid var(--border-strong);
  border-radius: 9px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ve-branch-if {
  border-top: 3px solid var(--accent-cyan);
}
.ve-branch-choice {
  border-top: 3px solid var(--accent-amber);
}
.ve-branch-loop {
  border-top: 3px solid var(--accent-emerald);
}

.ve-cond-socket-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 7px 9px;
  border-radius: 6px;
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
}

.ve-socket-label {
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.06em;
  color: var(--accent-cyan);
}

.ve-cond-socket-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-branch-svg-connector {
  width: 100%;
  height: 22px;
  display: block;
}

.ve-branch-columns {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.ve-choice-grid {
  display: grid;
  gap: 8px;
}

.ve-branch-col {
  border: 1px solid var(--border-subtle);
  border-radius: 6px;
  padding: 7px;
  background: rgba(11, 15, 23, 0.65);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ve-branch-then {
  border-top: 2px solid var(--accent-emerald);
}
.ve-branch-else {
  border-top: 2px solid var(--accent-rose);
}
.ve-branch-opt {
  border-top: 2px solid var(--accent-amber);
}

.ve-branch-col-hdr {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.ve-branch-tag {
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 4px;
  letter-spacing: 0.05em;
}
.ve-tag-then {
  background: var(--accent-emerald-dim);
  color: var(--accent-emerald);
}
.ve-tag-else {
  background: var(--accent-rose-dim);
  color: var(--accent-rose);
}
.ve-tag-opt {
  background: var(--accent-amber-dim);
  color: var(--accent-amber);
}

.ve-opt-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.ve-opt-label-input {
  width: 92px;
}

.ve-loop-body {
  padding-left: 10px;
  border-left: 2px dashed var(--accent-emerald-border);
}

/* Blender Value Node & Data-Flow Canvas */
.ve-dataflow-section {
  border-top: 1px solid var(--border-subtle);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ve-dataflow-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ve-dataflow-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: transparent;
  border: none;
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  padding: 2px 4px;
}

.ve-dataflow-toggle:hover {
  color: var(--text-primary);
}

.ve-dataflow-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-inline-cancel {
  background: transparent;
  border: none;
  color: var(--text-primary);
  text-decoration: underline;
  cursor: pointer;
  padding: 0;
  font-size: 11px;
}

.ve-node-board {
  position: relative;
  border-radius: 8px;
  border: 1px solid var(--border-strong);
  background-color: #090d14;
  background-image: radial-gradient(rgba(148, 163, 184, 0.16) 1px, transparent 1px);
  background-size: 18px 18px;
  overflow: auto;
  padding: 12px;
}

.ve-wire-svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 1;
}

.ve-node-board-empty {
  font-size: 11.5px;
  color: var(--text-muted);
  padding: 28px 16px;
  text-align: center;
}

.ve-blender-node {
  position: absolute;
  width: 222px;
  background: rgba(18, 24, 38, 0.96);
  border: 1px solid var(--border-strong);
  border-top-width: 3px;
  border-radius: 8px;
  box-shadow: 0 10px 25px rgba(0, 0, 0, 0.45);
  z-index: 2;
  cursor: grab;
  user-select: none;
}

.ve-blender-node-wide {
  width: 318px;
}

.ve-blender-node:active {
  cursor: grabbing;
}

.ve-blender-node-hdr {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px;
  border-bottom: 1px solid var(--border-subtle);
  background: rgba(255, 255, 255, 0.02);
}

.ve-blender-node-title {
  font-size: 11.5px;
  font-weight: 700;
}

.ve-blender-node-body {
  padding: 7px 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ve-socket-out-row {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.ve-socket-in-row {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.ve-socket-port-name {
  font-size: 10.5px;
  color: var(--text-secondary);
  font-family: var(--font-mono);
}

.ve-socket-dot {
  width: 11px;
  height: 11px;
  border-radius: 999px;
  border: 2px solid var(--accent-cyan);
  background: #0b0f17;
  cursor: pointer;
  padding: 0;
  flex-shrink: 0;
}

.ve-socket-out {
  border-color: var(--accent-cyan);
}
.ve-socket-out.is-active {
  background: var(--accent-amber);
  border-color: var(--accent-amber);
  box-shadow: 0 0 8px rgba(245, 158, 11, 0.8);
}

.ve-socket-in {
  border-color: var(--accent-amber);
}
.ve-socket-in.is-connected {
  background: var(--accent-amber);
}

.ve-step-wires-bar {
  position: absolute;
  left: 10px;
  bottom: 8px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  z-index: 3;
}

/* PSCT Split Pane */
.ve-psct-pane {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  display: flex;
  flex-direction: column;
  position: sticky;
  top: 12px;
  max-height: calc(100vh - 190px);
  overflow: hidden;
  min-width: 0;
}

.ve-psct-editor-wrap {
  position: relative;
  display: block;
  height: 210px;
  min-height: 160px;
  max-height: 460px;
  flex: 0 0 auto;
  resize: vertical;
  background: #090d16;
  overflow: hidden;
}

.ve-grid-psct_visual .ve-psct-pane .ve-psct-editor-wrap {
  flex: 1 1 240px;
  height: auto;
  min-height: 190px;
  max-height: none;
  resize: none;
}

.ve-psct-backdrop,
.ve-psct-textarea {
  box-sizing: border-box;
  display: block;
  font-family: var(--font-sans);
  font-size: 12.5px;
  line-height: 1.55;
  padding: 10px 12px;
  margin: 0;
  border: none;
  width: 100%;
  height: 100%;
  min-height: 0;
  white-space: pre-wrap;
  word-wrap: break-word;
  overflow-wrap: break-word;
  letter-spacing: normal;
}

.ve-psct-backdrop {
  position: absolute;
  inset: 0;
  color: transparent;
  overflow: hidden;
  pointer-events: none;
  z-index: 1;
}

.ve-psct-fallback-mark {
  background: rgba(245, 158, 11, 0.25);
  color: transparent;
  border-bottom: 2px dashed #f59e0b;
  border-radius: 3px;
}

.ve-psct-textarea {
  position: relative;
  z-index: 2;
  background: transparent;
  color: #f1f5f9;
  caret-color: #22d3ee;
  overflow-y: auto;
  overflow-x: hidden;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  resize: none;
  outline: none;
}

.ve-psct-fallbacks-panel {
  border-top: 1px dashed var(--accent-amber-border);
  background: rgba(245, 158, 11, 0.06);
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  gap: 7px;
  max-height: 190px;
  overflow-y: auto;
}

.ve-psct-fallbacks-hdr {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.ve-psct-fallbacks-title {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  font-weight: 700;
  color: #fbbf24;
}

.ve-psct-fallbacks-sub {
  font-size: 10.5px;
  color: var(--text-muted);
}

.ve-psct-fallback-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ve-psct-fallback-item {
  border: 1px dashed rgba(245, 158, 11, 0.5);
  border-radius: 6px;
  background: rgba(11, 15, 23, 0.72);
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ve-psct-fallback-item.is-focused {
  border-color: var(--accent-cyan);
  box-shadow: 0 0 0 1px rgba(34, 211, 238, 0.25);
}

.ve-psct-fallback-top {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-span-jump-btn {
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--border-strong);
  background: var(--bg-input);
  color: var(--accent-cyan);
  font-size: 10px;
  cursor: pointer;
}

.ve-psct-clause-preview {
  font-size: 11.5px;
  color: #fde68a;
  font-style: italic;
}

.ve-psct-fallback-reason {
  font-size: 10.5px;
  color: var(--text-secondary);
}

.ve-psct-suggested-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.ve-psct-sugg-lbl {
  font-size: 10px;
  color: var(--text-muted);
  font-weight: 600;
}

.ve-psct-warnings {
  padding: 7px 12px;
  border-top: 1px solid var(--accent-amber-border);
  background: rgba(245, 158, 11, 0.08);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ve-psct-warn-row {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: #fde68a;
}

/* Lua Split Pane */
.ve-lua-pane {
  background: var(--bg-panel);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  display: flex;
  flex-direction: column;
  position: sticky;
  top: 12px;
  max-height: calc(100vh - 190px);
  overflow: hidden;
  min-width: 0;
}

.ve-lua-header {
  padding: 10px 12px;
  border-bottom: 1px solid var(--border-subtle);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  gap: 7px;
}

.ve-lua-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
}

.ve-lua-title {
  font-size: 13px;
  font-weight: 700;
}

.ve-lua-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.ve-autosync-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--text-secondary);
  cursor: pointer;
  margin-right: auto;
}

.ve-autosync-toggle input {
  accent-color: var(--accent-cyan);
}

.ve-lua-badges-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 7px 12px;
  background: rgba(16, 185, 129, 0.05);
  border-bottom: 1px solid var(--border-subtle);
}

.ve-lua-editor-wrap {
  display: grid;
  grid-template-columns: 40px minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  height: 280px;
  min-height: 200px;
  max-height: 520px;
  flex: 0 0 auto;
  resize: vertical;
  background: #080c13;
  overflow: hidden;
}

.ve-grid-visual_lua .ve-lua-pane .ve-lua-editor-wrap {
  flex: 1 1 320px;
  height: auto;
  min-height: 240px;
  max-height: calc(100vh - 300px);
  resize: none;
}

.ve-lua-gutter {
  height: 100%;
  min-height: 0;
  box-sizing: border-box;
  padding: 10px 6px;
  background: #0c111b;
  border-right: 1px solid var(--border-subtle);
  text-align: right;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-muted);
  overflow: hidden;
  user-select: none;
}

.ve-gutter-line.is-error {
  color: var(--accent-rose);
  font-weight: 700;
  background: rgba(244, 63, 94, 0.14);
  border-radius: 3px;
}

.ve-lua-textarea {
  box-sizing: border-box;
  display: block;
  width: 100%;
  height: 100%;
  min-height: 0;
  background: transparent;
  border: none;
  padding: 10px 12px;
  font-size: 12px;
  line-height: 1.5;
  color: #e2e8f0;
  resize: none;
  outline: none;
  overflow: auto;
  overscroll-behavior: contain;
  white-space: pre;
  tab-size: 4;
}

.ve-lua-errors {
  padding: 8px 12px;
  background: rgba(244, 63, 94, 0.1);
  border-top: 1px solid var(--accent-rose-border);
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 140px;
  overflow-y: auto;
}

.ve-lua-error-row {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 11.5px;
  color: #fecdd3;
}

/* Custom Block Modal extras */
.ve-modal-section {
  margin-top: 12px;
  padding: 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
}

.ve-modal-section-hdr {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.ve-inputs-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ve-input-builder-row {
  display: grid;
  grid-template-columns: 1.2fr 1fr 1.2fr auto;
  gap: 6px;
  align-items: center;
}

.ve-placeholder-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ve-chip-btn {
  padding: 2px 7px;
  border-radius: 4px;
  border: 1px solid var(--accent-cyan-border);
  background: var(--accent-cyan-dim);
  color: var(--accent-cyan);
  font-size: 11px;
  cursor: pointer;
}

@media (max-width: 1260px) {
  .ve-grid-three_way,
  .ve-grid-psct_visual,
  .ve-grid-visual_lua {
    grid-template-columns: 245px 1fr;
  }
  .ve-right-dual-stack,
  .ve-grid-psct_visual .ve-psct-pane,
  .ve-grid-visual_lua .ve-lua-pane {
    grid-column: 1 / -1;
    position: static;
    max-height: none;
  }
}

@media (max-width: 820px) {
  .ve-grid-three_way,
  .ve-grid-psct_visual,
  .ve-grid-visual_lua {
    grid-template-columns: 1fr;
  }
  .ve-palette {
    position: static;
    max-height: 360px;
  }
  .ve-branch-columns {
    grid-template-columns: 1fr;
  }
}
`;
