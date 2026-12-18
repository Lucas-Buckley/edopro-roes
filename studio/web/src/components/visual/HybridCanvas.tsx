import React, { useCallback, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeftRight,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  Code2,
  Filter,
  GitBranch,
  Link2,
  Plus,
  Repeat,
  Sliders,
  Sparkles,
  Split,
  Trash2,
  Unlink,
  Wand2,
  Zap,
} from "lucide-react";
import type { BlockDescriptor } from "../../api/client";
import { useDebugMode } from "../../context/DebugModeContext";
import type { PsctFallbackHighlight } from "./PsctSplitPane";

export type EffectCategory =
  | "ignition"
  | "trigger_o"
  | "trigger_f"
  | "quick"
  | "activate_spell"
  | "activate_trap"
  | "pendulum_ignition"
  | "continuous"
  | "custom";

export type OptMode = "none" | "soft" | "hard";

export type VisualLaneKind = "conditions" | "costs" | "targets" | "operations";

export interface FilterPipelineSpec {
  location?: string;
  controller?: string;
  card_type?: string;
  subtype?: string;
  attribute?: string;
  race?: string;
  setcode?: string | number;
  exact_code?: string | number;
  mentions_name?: string | number;
  min_level?: number | null;
  max_level?: number | null;
  min_atk?: number | null;
  max_atk?: number | null;
  min_def?: number | null;
  max_def?: number | null;
  position?: string;
  has_counter?: string | number;
  summoned_this_turn?: boolean | null;
  combinator?: "and" | "or" | "not" | string;
  clauses?: FilterPipelineSpec[];
  [key: string]: unknown;
}

export interface VisualChoiceOption {
  prompt_idx?: number;
  label?: string;
  steps: VisualStep[];
}

export interface VisualStep {
  block_id: string;
  node_id?: string;
  params: Record<string, unknown>;
  conjunction?: string;
  condition_socket?: {
    block_id: string;
    params: Record<string, unknown>;
  } | null;
  then_steps?: VisualStep[];
  else_steps?: VisualStep[];
  first_steps?: VisualStep[];
  next_steps?: VisualStep[];
  steps?: VisualStep[];
  branches?: Record<string, VisualStep[]>;
  options?: VisualChoiceOption[];
}

export interface VisualValueNode {
  node_id: string;
  kind: string;
  params: Record<string, unknown>;
  block_id?: string;
}

export interface VisualDataEdge {
  from_node: string;
  from_port: string;
  to_node: string;
  to_port: string;
}

export interface VisualEffectGraph {
  effect_id: string;
  description_index: number | null;
  category: EffectCategory;
  range: string;
  opt: OptMode;
  count: number;
  event_code?: string;
  property_flags?: string[];
  category_flags?: string[];
  hint_timing?: string[];
  conditions: VisualStep[];
  costs: VisualStep[];
  targets: VisualStep[];
  operations: VisualStep[];
  value_nodes: VisualValueNode[];
  data_edges: VisualDataEdge[];
  raw_lua?: string;
  helper_functions?: Record<string, string>;
  effect_text_psct?: string;
  psct_fallback_highlights?: PsctFallbackHighlight[];
}

export interface VisualCardProgram {
  version: 1;
  passcode: number;
  name: string;
  helpers: string[];
  effects: VisualEffectGraph[];
  blocks_used?: string[];
  derived_blocks?: Array<Record<string, unknown>>;
  nodes?: Array<Record<string, unknown>>;
  edges?: VisualDataEdge[];
  prelude_lua?: string;
  effect_text_psct?: string;
  psct_fallback_highlights?: PsctFallbackHighlight[];
}

export interface ActiveInsertionTarget {
  effectIndex: number;
  lane: VisualLaneKind;
  /** Path into nested branches: e.g. [stepIdx, "then" | "else" | "first" | "next" | "body" | "opt:0", ...] */
  branchPath?: Array<string | number>;
}

export interface BlockInputSpec {
  name: string;
  type?: string;
  default?: unknown;
}

interface HybridCanvasProps {
  program: VisualCardProgram;
  blocks: BlockDescriptor[];
  activeTarget: ActiveInsertionTarget;
  onSelectTarget: (target: ActiveInsertionTarget) => void;
  onChangeProgram: (next: VisualCardProgram) => void;
  onAddEffect: (category?: EffectCategory) => void;
}

const EFFECT_CATEGORY_LABELS: Array<{ value: EffectCategory; label: string }> = [
  { value: "ignition", label: "Ignition (Main Phase)" },
  { value: "quick", label: "Quick Effect (Spell Speed 2)" },
  { value: "trigger_o", label: "Trigger (Optional)" },
  { value: "trigger_f", label: "Trigger (Mandatory)" },
  { value: "activate_spell", label: "Spell Activation" },
  { value: "activate_trap", label: "Trap Activation" },
  { value: "pendulum_ignition", label: "Pendulum Ignition" },
  { value: "continuous", label: "Continuous / Aura" },
  { value: "custom", label: "Card Mechanic / Setup" },
];

const LOCATION_PRESETS = [
  "0",
  "LOCATION_MZONE",
  "LOCATION_SZONE",
  "LOCATION_ONFIELD",
  "LOCATION_HAND",
  "LOCATION_DECK",
  "LOCATION_GRAVE",
  "LOCATION_REMOVED",
  "LOCATION_EXTRA",
  "LOCATION_PZONE",
  "LOCATION_HAND|LOCATION_GRAVE",
  "LOCATION_DECK|LOCATION_GRAVE",
  "LOCATION_HAND|LOCATION_DECK|LOCATION_GRAVE",
  "LOCATION_ONFIELD|LOCATION_GRAVE",
];

const EVENT_PRESETS = [
  "EVENT_FREE_CHAIN",
  "EVENT_SUMMON_SUCCESS",
  "EVENT_SPSUMMON_SUCCESS",
  "EVENT_DESTROYED",
  "EVENT_TO_GRAVE",
  "EVENT_REMOVE",
  "EVENT_LEAVE_FIELD",
  "EVENT_ATTACK_ANNOUNCE",
  "EVENT_BATTLE_DAMAGE",
  "EVENT_FLIP_SUMMON_SUCCESS",
  "EVENT_CHAINING",
  "EVENT_DRAW",
  "EVENT_PHASE+PHASE_END",
  "EVENT_PHASE+PHASE_STANDBY",
];

const POSITION_PRESETS = [
  "POS_FACEUP",
  "POS_FACEUP_ATTACK",
  "POS_FACEDOWN",
  "POS_FACEUP_DEFENSE",
  "POS_FACEDOWN_DEFENSE",
];

const ATTRIBUTE_OPTIONS = [
  { value: "", label: "Any Attribute" },
  { value: "ATTRIBUTE_DARK", label: "DARK" },
  { value: "ATTRIBUTE_LIGHT", label: "LIGHT" },
  { value: "ATTRIBUTE_EARTH", label: "EARTH" },
  { value: "ATTRIBUTE_WATER", label: "WATER" },
  { value: "ATTRIBUTE_FIRE", label: "FIRE" },
  { value: "ATTRIBUTE_WIND", label: "WIND" },
  { value: "ATTRIBUTE_DIVINE", label: "DIVINE" },
];

const RACE_OPTIONS = [
  { value: "", label: "Any Monster Type" },
  { value: "RACE_DRAGON", label: "Dragon" },
  { value: "RACE_SPELLCASTER", label: "Spellcaster" },
  { value: "RACE_WARRIOR", label: "Warrior" },
  { value: "RACE_FIEND", label: "Fiend" },
  { value: "RACE_MACHINE", label: "Machine" },
  { value: "RACE_FAIRY", label: "Fairy" },
  { value: "RACE_ZOMBIE", label: "Zombie" },
  { value: "RACE_BEAST", label: "Beast" },
  { value: "RACE_BEASTWARRIOR", label: "Beast-Warrior" },
  { value: "RACE_WINDBEAST", label: "Winged Beast" },
  { value: "RACE_AQUA", label: "Aqua" },
  { value: "RACE_PYRO", label: "Pyro" },
  { value: "RACE_THUNDER", label: "Thunder" },
  { value: "RACE_ROCK", label: "Rock" },
  { value: "RACE_PLANT", label: "Plant" },
  { value: "RACE_INSECT", label: "Insect" },
  { value: "RACE_DINOSAUR", label: "Dinosaur" },
  { value: "RACE_REPTILE", label: "Reptile" },
  { value: "RACE_FISH", label: "Fish" },
  { value: "RACE_SEASERPENT", label: "Sea Serpent" },
  { value: "RACE_PSYCHIC", label: "Psychic" },
  { value: "RACE_WYRM", label: "Wyrm" },
  { value: "RACE_CYBERSE", label: "Cyberse" },
  { value: "RACE_ILLUSION", label: "Illusion" },
  { value: "RACE_DIVINE", label: "Divine-Beast" },
];

const SUBTYPE_OPTIONS = [
  { value: "", label: "Any Subtype" },
  { value: "TYPE_EFFECT", label: "Effect" },
  { value: "TYPE_NORMAL", label: "Normal" },
  { value: "TYPE_TUNER", label: "Tuner" },
  { value: "TYPE_FUSION", label: "Fusion" },
  { value: "TYPE_SYNCHRO", label: "Synchro" },
  { value: "TYPE_XYZ", label: "Xyz" },
  { value: "TYPE_LINK", label: "Link" },
  { value: "TYPE_RITUAL", label: "Ritual" },
  { value: "TYPE_PENDULUM", label: "Pendulum" },
  { value: "TYPE_QUICKPLAY", label: "Quick-Play" },
  { value: "TYPE_CONTINUOUS", label: "Continuous" },
  { value: "TYPE_EQUIP", label: "Equip" },
  { value: "TYPE_FIELD", label: "Field" },
  { value: "TYPE_COUNTER", label: "Counter" },
];

const CATEGORY_PRESETS = [
  "CATEGORY_DESTROY",
  "CATEGORY_REMOVE",
  "CATEGORY_TOHAND",
  "CATEGORY_SEARCH",
  "CATEGORY_SPECIAL_SUMMON",
  "CATEGORY_TOGRAVE",
  "CATEGORY_TODECK",
  "CATEGORY_DRAW",
  "CATEGORY_DAMAGE",
  "CATEGORY_RECOVER",
  "CATEGORY_NEGATE",
  "CATEGORY_ATKCHANGE",
  "CATEGORY_CONTROL",
];

const LOCATION_FRIENDLY: Record<string, string> = {
  "0": "None",
  LOCATION_MZONE: "Monster Zone",
  LOCATION_SZONE: "Spell & Trap Zone",
  LOCATION_ONFIELD: "On Field",
  LOCATION_HAND: "Hand",
  LOCATION_DECK: "Deck",
  LOCATION_GRAVE: "Graveyard",
  LOCATION_REMOVED: "Banished",
  LOCATION_EXTRA: "Extra Deck",
  LOCATION_PZONE: "Pendulum Zone",
  "LOCATION_HAND|LOCATION_GRAVE": "Hand or GY",
  "LOCATION_DECK|LOCATION_GRAVE": "Deck or GY",
  "LOCATION_HAND|LOCATION_DECK|LOCATION_GRAVE": "Hand, Deck, or GY",
  "LOCATION_ONFIELD|LOCATION_GRAVE": "Field or GY",
};

const EVENT_FRIENDLY: Record<string, string> = {
  EVENT_FREE_CHAIN: "Free Chain / Quick Effect",
  EVENT_SUMMON_SUCCESS: "When Normal Summoned",
  EVENT_SPSUMMON_SUCCESS: "When Special Summoned",
  EVENT_DESTROYED: "When Destroyed",
  EVENT_TO_GRAVE: "When Sent to GY",
  EVENT_REMOVE: "When Banished",
  EVENT_LEAVE_FIELD: "When Leaving the Field",
  EVENT_ATTACK_ANNOUNCE: "When Attack Declared",
  EVENT_BATTLE_DAMAGE: "When Battle Damage Inflicted",
  EVENT_FLIP_SUMMON_SUCCESS: "When Flip Summoned",
  EVENT_CHAINING: "When Card/Effect Activated",
  EVENT_DRAW: "When Card(s) Drawn",
  "EVENT_PHASE+PHASE_END": "During End Phase",
  "EVENT_PHASE+PHASE_STANDBY": "During Standby Phase",
};

const POSITION_FRIENDLY: Record<string, string> = {
  POS_FACEUP: "Face-Up",
  POS_FACEUP_ATTACK: "Face-Up Attack",
  POS_FACEDOWN: "Face-Down",
  POS_FACEUP_DEFENSE: "Face-Up Defense",
  POS_FACEDOWN_DEFENSE: "Face-Down Defense",
};

const CATEGORY_FRIENDLY: Record<string, string> = {
  CATEGORY_DESTROY: "Destroy",
  CATEGORY_REMOVE: "Banish",
  CATEGORY_TOHAND: "Return to Hand",
  CATEGORY_SEARCH: "Add from Deck",
  CATEGORY_SPECIAL_SUMMON: "Special Summon",
  CATEGORY_TOGRAVE: "Send to GY",
  CATEGORY_TODECK: "Return to Deck",
  CATEGORY_DRAW: "Draw",
  CATEGORY_DAMAGE: "Inflict Damage",
  CATEGORY_RECOVER: "Gain LP",
  CATEGORY_NEGATE: "Negate",
  CATEGORY_ATKCHANGE: "Modify ATK",
  CATEGORY_CONTROL: "Take Control",
};

function formatLocationLabel(loc: string, debugMode: boolean): string {
  if (debugMode) return loc;
  return LOCATION_FRIENDLY[loc] || loc.replace(/LOCATION_/g, "");
}

function formatEventLabel(ev: string, debugMode: boolean): string {
  if (debugMode) return ev;
  return EVENT_FRIENDLY[ev] || ev;
}

function formatPositionLabel(pos: string, debugMode: boolean): string {
  if (debugMode) return pos;
  return POSITION_FRIENDLY[pos] || pos.replace(/POS_/g, "");
}

function formatCategoryLabel(cat: string, debugMode: boolean): string {
  if (debugMode) return cat;
  return CATEGORY_FRIENDLY[cat] || cat.replace(/CATEGORY_/g, "");
}

const CONJUNCTION_OPTIONS: Array<{
  value: string;
  badge: string;
  label: string;
  plainLabel: string;
}> = [
  {
    value: "and_if_you_do",
    badge: "AND IF YOU DO",
    label: "and if you do (sequential, dependent)",
    plainLabel: "and if you do (sequential, dependent)",
  },
  {
    value: "then",
    badge: "THEN",
    label: "then (sequential, BreakEffect)",
    plainLabel: "then (sequential, independent)",
  },
  {
    value: "also",
    badge: "ALSO",
    label: "also (simultaneous, independent)",
    plainLabel: "also (simultaneous, independent)",
  },
  {
    value: "also_after_that",
    badge: "ALSO, AFTER THAT",
    label: "also, after that (independent, BreakEffect)",
    plainLabel: "also, after that (sequential, independent)",
  },
  {
    value: "",
    badge: "AND",
    label: "and (simultaneous)",
    plainLabel: "and (simultaneous)",
  },
];

const CONJUNCTION_BADGE_MAP: Record<string, string> = {
  "": "AND",
  and_if_you_do: "AND IF YOU DO",
  then: "THEN",
  also: "ALSO",
  also_after_that: "ALSO, AFTER THAT",
};

const FILTERABLE_STEP_IDS = new Set([
  "target_card",
  "target_select_field",
  "target_select_gy",
  "target_select_banished",
  "target_all_matching",
  "act_search_deck_to_hand",
  "act_special_summon",
  "act_special_summon_negated",
  "act_destroy_targets",
  "act_banish_targets",
  "act_send_to_gy",
  "act_return_to_hand",
  "cost_discard_exact",
  "cost_tribute_monster",
  "cost_banish_gy",
  "cost_banish_hand_or_gy",
  "cost_reveal_hand",
  "cost_send_field_to_gy",
  "mod_atk_gain_per_count",
]);

const VALUE_NODE_SPECS: Record<
  string,
  { label: string; inputs: string[]; output: string; color: string }
> = {
  constant: {
    label: "Constant Value",
    inputs: [],
    output: "value",
    color: "#94a3b8",
  },
  setcode_ref: {
    label: "Setcode Ref",
    inputs: [],
    output: "setcode",
    color: "#f59e0b",
  },
  atk_of_card: {
    label: "ATK of Card",
    inputs: ["target"],
    output: "atk",
    color: "#22d3ee",
  },
  expr_card_atk: {
    label: "Card ATK Expr",
    inputs: ["target"],
    output: "atk",
    color: "#22d3ee",
  },
  expr_card_def: {
    label: "Card DEF Expr",
    inputs: ["target"],
    output: "def",
    color: "#22d3ee",
  },
  expr_card_level: {
    label: "Card Level / Rank",
    inputs: ["target"],
    output: "level",
    color: "#22d3ee",
  },
  expr_lp_diff: {
    label: "LP Difference",
    inputs: [],
    output: "lp_diff",
    color: "#10b981",
  },
  expr_multiply: {
    label: "Multiply Expr",
    inputs: ["lhs", "rhs"],
    output: "value",
    color: "#a855f7",
  },
  count_matching: {
    label: "Count Matching",
    inputs: ["filter_expr", "location_self", "location_opp"],
    output: "count",
    color: "#10b981",
  },
  expr_count_matching: {
    label: "Count Matching Expr",
    inputs: ["filter_expr", "location_self", "location_opp"],
    output: "count",
    color: "#10b981",
  },
  expr_higher_atk_than: {
    label: "Compare Higher ATK",
    inputs: ["lhs", "rhs"],
    output: "bool",
    color: "#a855f7",
  },
  filter_pipeline: {
    label: "Filter Pipeline",
    inputs: [],
    output: "filter",
    color: "#22d3ee",
  },
  filter_is_type: {
    label: "Filter: Card Type",
    inputs: ["card_type"],
    output: "filter",
    color: "#38bdf8",
  },
  filter_is_setcode: {
    label: "Filter: Setcode",
    inputs: ["setcode"],
    output: "filter",
    color: "#f59e0b",
  },
  filter_level_range: {
    label: "Filter: Level Range",
    inputs: ["min_level", "max_level"],
    output: "filter",
    color: "#10b981",
  },
  filter_atk_compare: {
    label: "Filter: ATK Compare",
    inputs: ["op", "value"],
    output: "filter",
    color: "#a855f7",
  },
  filter_boolean_combine: {
    label: "Filter: AND / OR / NOT",
    inputs: ["combinator", "lhs", "rhs"],
    output: "filter",
    color: "#22d3ee",
  },
};

export function blockDisplayName(blk: BlockDescriptor): string {
  const rawName = (blk as { name?: unknown }).name;
  if (typeof rawName === "string" && rawName.trim()) return rawName;
  if (typeof blk.label === "string" && blk.label.trim()) return blk.label;
  return blk.short_id || blk.block_id;
}

export function blockCanonicalId(blk: BlockDescriptor): string {
  if (blk.full_id && blk.full_id.trim()) return blk.full_id;
  if (blk.block_id.includes(":")) return blk.block_id;
  if (blk.source_pack && blk.source_pack !== "builtin") {
    return `${blk.source_pack}:${blk.short_id || blk.block_id}`;
  }
  return `builtin:${blk.short_id || blk.block_id}`;
}

export function normalizeInputs(raw: unknown[] | undefined): BlockInputSpec[] {
  if (!Array.isArray(raw)) return [];
  const out: BlockInputSpec[] = [];
  for (const item of raw) {
    if (typeof item === "string" && item.trim()) {
      out.push({ name: item.trim(), type: "any" });
    } else if (item && typeof item === "object") {
      const obj = item as Record<string, unknown>;
      const name = typeof obj.name === "string" ? obj.name : "";
      if (name) {
        out.push({
          name,
          type: typeof obj.type === "string" ? obj.type : "any",
          default: obj.default,
        });
      }
    }
  }
  return out;
}

export function buildDefaultStepFromBlock(
  blk: BlockDescriptor,
  preserveConjunction?: string
): VisualStep {
  const canonicalId = blockCanonicalId(blk);
  const inputs = normalizeInputs(blk.inputs);
  const defaults: Record<string, unknown> = { ...(blk.defaults || {}) };
  for (const inp of inputs) {
    if (!(inp.name in defaults) && inp.default !== undefined) {
      defaults[inp.name] = inp.default;
    }
  }
  const sid = blk.short_id || canonicalId.replace(/^builtin:/, "");
  const step: VisualStep = {
    block_id: canonicalId,
    params: defaults,
  };
  if (preserveConjunction) {
    step.conjunction = preserveConjunction;
  }
  if (sid === "branch_if") {
    step.condition_socket = {
      block_id: "builtin:cond_phase_main",
      params: {},
    };
    step.then_steps = [];
    step.else_steps = [];
  } else if (sid === "player_choice") {
    step.options = [
      { prompt_idx: 1, label: "Option 1", steps: [] },
      { prompt_idx: 2, label: "Option 2", steps: [] },
    ];
  } else if (
    sid === "for_each_matching" ||
    sid === "loop_for_each_card" ||
    sid === "loop_numeric"
  ) {
    step.steps = [];
  } else if (sid === "psct_conjunction") {
    step.first_steps = [];
    step.next_steps = [];
  }
  return step;
}

function findBlock(
  blocks: BlockDescriptor[],
  blockId: string
): BlockDescriptor | undefined {
  if (!blockId) return undefined;
  const short = blockId.includes(":") ? blockId.split(":", 2)[1] : blockId;
  return blocks.find(
    (b) =>
      b.full_id === blockId ||
      b.block_id === blockId ||
      b.short_id === short ||
      b.block_id === short
  );
}

function isShortId(blockId: string, shortId: string): boolean {
  return blockId === `builtin:${shortId}` || blockId === shortId;
}

function pathKey(
  effectIndex: number,
  lane: VisualLaneKind,
  branchPath?: Array<string | number>
): string {
  return `${effectIndex}:${lane}:${(branchPath || []).join("/")}`;
}

function getStepListAt(
  eff: VisualEffectGraph,
  lane: VisualLaneKind,
  branchPath?: Array<string | number>
): VisualStep[] {
  let list: VisualStep[] = eff[lane] || [];
  if (!branchPath || branchPath.length === 0) return list;
  let i = 0;
  while (i < branchPath.length) {
    const idx = branchPath[i];
    const slot = branchPath[i + 1];
    if (typeof idx !== "number" || typeof slot !== "string") break;
    const step = list[idx];
    if (!step) break;
    if (slot === "then") {
      list = step.then_steps || step.branches?.then || [];
    } else if (slot === "else") {
      list = step.else_steps || step.branches?.else || [];
    } else if (slot === "first") {
      list =
        step.first_steps ||
        step.branches?.first_steps ||
        step.branches?.first ||
        [];
    } else if (slot === "next") {
      list =
        step.next_steps ||
        step.branches?.next_steps ||
        step.branches?.next ||
        [];
    } else if (slot === "body" || slot === "steps") {
      list = step.steps || step.branches?.steps || step.branches?.body || [];
    } else if (slot.startsWith("opt:")) {
      const optIdx = Number(slot.slice(4));
      list = step.options?.[optIdx]?.steps || [];
    } else if (step.branches && Array.isArray(step.branches[slot])) {
      list = step.branches[slot];
    } else {
      break;
    }
    i += 2;
  }
  return list;
}

export function updateStepListAt(
  eff: VisualEffectGraph,
  lane: VisualLaneKind,
  branchPath: Array<string | number> | undefined,
  updater: (list: VisualStep[]) => VisualStep[]
): VisualEffectGraph {
  const applyRecursive = (
    list: VisualStep[],
    path: Array<string | number>
  ): VisualStep[] => {
    if (path.length < 2) {
      return updater([...list]);
    }
    const idx = path[0];
    const slot = path[1];
    if (typeof idx !== "number" || typeof slot !== "string") {
      return updater([...list]);
    }
    const target = list[idx];
    if (!target) return list;
    const nextStep: VisualStep = { ...target };
    const rest = path.slice(2);

    if (slot === "then") {
      const cur = target.then_steps ?? target.branches?.then ?? [];
      nextStep.then_steps = applyRecursive(cur, rest);
    } else if (slot === "else") {
      const cur = target.else_steps ?? target.branches?.else ?? [];
      nextStep.else_steps = applyRecursive(cur, rest);
    } else if (slot === "first") {
      const cur =
        target.first_steps ??
        target.branches?.first_steps ??
        target.branches?.first ??
        [];
      nextStep.first_steps = applyRecursive(cur, rest);
    } else if (slot === "next") {
      const cur =
        target.next_steps ??
        target.branches?.next_steps ??
        target.branches?.next ??
        [];
      nextStep.next_steps = applyRecursive(cur, rest);
    } else if (slot === "body" || slot === "steps") {
      const cur =
        target.steps ??
        target.branches?.steps ??
        target.branches?.body ??
        [];
      nextStep.steps = applyRecursive(cur, rest);
    } else if (slot.startsWith("opt:")) {
      const optIdx = Number(slot.slice(4));
      const opts = [...(target.options || [])];
      if (opts[optIdx]) {
        opts[optIdx] = {
          ...opts[optIdx],
          steps: applyRecursive(opts[optIdx].steps || [], rest),
        };
        nextStep.options = opts;
      }
    } else if (target.branches && target.branches[slot]) {
      nextStep.branches = {
        ...target.branches,
        [slot]: applyRecursive(target.branches[slot], rest),
      };
    }
    const nextList = [...list];
    nextList[idx] = nextStep;
    return nextList;
  };

  return {
    ...eff,
    [lane]: applyRecursive(eff[lane] || [], branchPath || []),
  };
}

function makeUniqueNodeId(eff: VisualEffectGraph, prefix: string): string {
  const existing = new Set<string>();
  for (const vn of eff.value_nodes || []) existing.add(vn.node_id);
  const scan = (steps: VisualStep[]) => {
    for (const s of steps) {
      if (s.node_id) existing.add(s.node_id);
      if (s.then_steps) scan(s.then_steps);
      if (s.else_steps) scan(s.else_steps);
      if (s.first_steps) scan(s.first_steps);
      if (s.next_steps) scan(s.next_steps);
      if (s.steps) scan(s.steps);
      if (s.branches) {
        Object.values(s.branches).forEach((b) => {
          if (Array.isArray(b)) scan(b);
        });
      }
      if (s.options) s.options.forEach((o) => scan(o.steps || []));
    }
  };
  scan(eff.conditions);
  scan(eff.costs);
  scan(eff.targets);
  scan(eff.operations);
  let i = 1;
  while (existing.has(`${prefix}_${i}`)) i += 1;
  return `${prefix}_${i}`;
}

function summarizeFilterChips(
  fp: FilterPipelineSpec,
  debugMode: boolean
): string[] {
  const chips: string[] = [];
  if (fp.combinator && fp.combinator !== "and") {
    chips.push(String(fp.combinator).toUpperCase());
  }
  if (fp.controller === "tp") chips.push("You");
  else if (fp.controller === "1-tp") chips.push("Opponent");
  else if (fp.controller === "both") chips.push("Either Player");
  if (fp.location) {
    chips.push(
      debugMode
        ? fp.location.replace(/LOCATION_/g, "")
        : formatLocationLabel(fp.location, false)
    );
  }
  if (fp.position) {
    chips.push(
      debugMode
        ? fp.position.replace(/POS_/g, "")
        : formatPositionLabel(fp.position, false)
    );
  }
  if (fp.card_type) chips.push(fp.card_type.replace(/TYPE_/g, ""));
  if (fp.subtype) chips.push(fp.subtype.replace(/TYPE_/g, ""));
  if (fp.attribute) chips.push(fp.attribute.replace(/ATTRIBUTE_/g, ""));
  if (fp.race) chips.push(fp.race.replace(/RACE_/g, ""));
  if (fp.setcode !== undefined && fp.setcode !== "") {
    chips.push(`${debugMode ? "Set" : "Archetype"}:${fp.setcode}`);
  }
  if (fp.min_level != null || fp.max_level != null) {
    chips.push(`Lv ${fp.min_level ?? "0"}–${fp.max_level ?? "∞"}`);
  }
  if (fp.min_atk != null || fp.max_atk != null) {
    chips.push(`ATK ${fp.min_atk ?? "0"}–${fp.max_atk ?? "∞"}`);
  }
  return chips;
}

interface FilterPipelineBuilderProps {
  value: FilterPipelineSpec;
  onChange: (next: FilterPipelineSpec) => void;
  compact?: boolean;
  defaultOpen?: boolean;
}

function FilterPipelineBuilder({
  value,
  onChange,
  compact = false,
  defaultOpen = false,
}: FilterPipelineBuilderProps): JSX.Element {
  const { debugMode } = useDebugMode();
  const [open, setOpen] = useState<boolean>(defaultOpen);
  const fp = value || {};
  const chips = summarizeFilterChips(fp, debugMode);

  const patch = (updates: Partial<FilterPipelineSpec>) => {
    const next: FilterPipelineSpec = {
      combinator: fp.combinator || "and",
      ...fp,
      ...updates,
    };
    // Ensure min <= max when both are numeric bounds
    if (
      typeof next.min_level === "number" &&
      typeof next.max_level === "number" &&
      next.min_level > next.max_level
    ) {
      if ("min_level" in updates) next.max_level = next.min_level;
      else next.min_level = next.max_level;
    }
    if (
      typeof next.min_atk === "number" &&
      typeof next.max_atk === "number" &&
      next.min_atk > next.max_atk
    ) {
      if ("min_atk" in updates) next.max_atk = next.min_atk;
      else next.min_atk = next.max_atk;
    }
    onChange(next);
  };

  const parseOptionalInt = (raw: string): number | null => {
    if (!raw.trim()) return null;
    const n = Math.trunc(Number(raw));
    if (!Number.isFinite(n) || n < 0) return 0;
    return n;
  };

  const locVal = fp.location || "";
  const hasLocPreset =
    locVal === "" || LOCATION_PRESETS.includes(locVal);

  return (
    <div
      className={`ve-filter-builder ${compact ? "is-compact" : ""}`}
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      <div className="ve-filter-builder-hdr">
        <button
          type="button"
          className="ve-filter-toggle-btn"
          onClick={() => setOpen((o) => !o)}
        >
          {open ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
          <Filter size={11} color="var(--accent-cyan)" />
          <span>Filter Pipeline</span>
        </button>

        <div className="ve-filter-chips">
          {chips.length === 0 ? (
            <span className="ve-filter-chip-empty">Any Card</span>
          ) : (
            chips.map((c, i) => (
              <span key={i} className="ve-filter-chip">
                {c}
              </span>
            ))
          )}
        </div>
      </div>

      {open && (
        <div className="ve-filter-grid">
          <label className="ve-filter-field">
            <span>Combinator</span>
            <div className="ve-comb-pills">
              {(["and", "or", "not"] as const).map((comb) => (
                <button
                  key={comb}
                  type="button"
                  className={`ve-comb-pill ${
                    (fp.combinator || "and") === comb ? "is-active" : ""
                  }`}
                  onClick={() => patch({ combinator: comb })}
                >
                  {comb.toUpperCase()}
                </button>
              ))}
            </div>
          </label>

          <label className="ve-filter-field">
            <span>Controller</span>
            <select
              className="ve-pill-select"
              value={fp.controller || ""}
              onChange={(e) => patch({ controller: e.target.value })}
            >
              <option value="">Any</option>
              <option value="tp">{debugMode ? "You (tp)" : "You"}</option>
              <option value="1-tp">
                {debugMode ? "Opponent (1-tp)" : "Opponent"}
              </option>
              <option value="both">
                {debugMode ? "Either (both)" : "Either Player"}
              </option>
            </select>
          </label>

          <label className="ve-filter-field">
            <span>Location</span>
            <select
              className="ve-pill-select"
              value={hasLocPreset ? locVal : "__custom__"}
              onChange={(e) => {
                if (e.target.value !== "__custom__") {
                  patch({ location: e.target.value });
                }
              }}
            >
              <option value="">Any Location</option>
              {LOCATION_PRESETS.filter((l) => l !== "0").map((l) => (
                <option key={l} value={l}>
                  {debugMode
                    ? l.replace(/LOCATION_/g, "")
                    : formatLocationLabel(l, false)}
                </option>
              ))}
              {!hasLocPreset && <option value="__custom__">{locVal}</option>}
            </select>
          </label>

          <label className="ve-filter-field">
            <span>Card Type</span>
            <select
              className="ve-pill-select"
              value={fp.card_type || ""}
              onChange={(e) => patch({ card_type: e.target.value })}
            >
              <option value="">Any Card</option>
              <option value="TYPE_MONSTER">Monster</option>
              <option value="TYPE_SPELL">Spell</option>
              <option value="TYPE_TRAP">Trap</option>
              <option value="TYPE_SPELL|TYPE_TRAP">Spell / Trap</option>
            </select>
          </label>

          <label className="ve-filter-field">
            <span>Subtype</span>
            <select
              className="ve-pill-select"
              value={fp.subtype || ""}
              onChange={(e) => patch({ subtype: e.target.value })}
            >
              {SUBTYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="ve-filter-field">
            <span>Attribute</span>
            <select
              className="ve-pill-select"
              value={fp.attribute || ""}
              onChange={(e) => patch({ attribute: e.target.value })}
            >
              {ATTRIBUTE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="ve-filter-field">
            <span>Monster Type</span>
            <select
              className="ve-pill-select"
              value={fp.race || ""}
              onChange={(e) => patch({ race: e.target.value })}
            >
              {RACE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="ve-filter-field">
            <span>Position</span>
            <select
              className="ve-pill-select"
              value={fp.position || ""}
              onChange={(e) => patch({ position: e.target.value })}
            >
              <option value="">Any Position</option>
              {POSITION_PRESETS.map((p) => (
                <option key={p} value={p}>
                  {debugMode
                    ? p.replace(/POS_/g, "")
                    : formatPositionLabel(p, false)}
                </option>
              ))}
            </select>
          </label>

          <label className="ve-filter-field">
            <span>{debugMode ? "Setcode / Archetype" : "Archetype"}</span>
            <input
              type="text"
              className={`ve-pill-input ${debugMode ? "mono" : ""}`}
              value={fp.setcode !== undefined && fp.setcode !== null ? String(fp.setcode) : ""}
              placeholder={debugMode ? "0x0e00 or Name" : "Archetype name or code"}
              onChange={(e) => patch({ setcode: e.target.value })}
            />
          </label>

          <div className="ve-filter-field">
            <span>Level / Rank</span>
            <div className="ve-range-pair">
              <input
                type="number"
                min={0}
                className="ve-pill-input ve-pill-num"
                placeholder="Min"
                value={fp.min_level ?? ""}
                onChange={(e) =>
                  patch({ min_level: parseOptionalInt(e.target.value) })
                }
              />
              <span>–</span>
              <input
                type="number"
                min={0}
                className="ve-pill-input ve-pill-num"
                placeholder="Max"
                value={fp.max_level ?? ""}
                onChange={(e) =>
                  patch({ max_level: parseOptionalInt(e.target.value) })
                }
              />
            </div>
          </div>

          <div className="ve-filter-field">
            <span>ATK Bounds</span>
            <div className="ve-range-pair">
              <input
                type="number"
                min={0}
                step={100}
                className="ve-pill-input ve-pill-num"
                placeholder="Min"
                value={fp.min_atk ?? ""}
                onChange={(e) =>
                  patch({ min_atk: parseOptionalInt(e.target.value) })
                }
              />
              <span>–</span>
              <input
                type="number"
                min={0}
                step={100}
                className="ve-pill-input ve-pill-num"
                placeholder="Max"
                value={fp.max_atk ?? ""}
                onChange={(e) =>
                  patch({ max_atk: parseOptionalInt(e.target.value) })
                }
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function HybridCanvas({
  program,
  blocks,
  activeTarget,
  onSelectTarget,
  onChangeProgram,
  onAddEffect,
}: HybridCanvasProps): JSX.Element {
  const { debugMode } = useDebugMode();
  const [nodePositions, setNodePositions] = useState<
    Record<string, { x: number; y: number }>
  >({});
  const [wiringFrom, setWiringFrom] = useState<{
    effectIndex: number;
    nodeId: string;
    port: string;
  } | null>(null);
  const [openDataGraphEffects, setOpenDataGraphEffects] = useState<
    Record<string, boolean>
  >({});

  const dragState = useRef<{
    nodeId: string;
    startMouseX: number;
    startMouseY: number;
    startX: number;
    startY: number;
  } | null>(null);

  const conditionBlocks = useMemo(
    () =>
      blocks.filter(
        (b) => b.category === "condition" || b.shape === "condition_pill"
      ),
    [blocks]
  );

  const valueExprBlocks = useMemo(
    () =>
      blocks.filter(
        (b) => b.category === "expression" || b.shape === "value_expr"
      ),
    [blocks]
  );

  const updateEffect = useCallback(
    (effectIndex: number, fn: (eff: VisualEffectGraph) => VisualEffectGraph) => {
      const nextEffects = program.effects.map((eff, i) =>
        i === effectIndex ? fn(eff) : eff
      );
      onChangeProgram({ ...program, effects: nextEffects });
    },
    [program, onChangeProgram]
  );

  const removeEffect = useCallback(
    (effectIndex: number) => {
      const nextEffects = program.effects.filter((_, i) => i !== effectIndex);
      onChangeProgram({ ...program, effects: nextEffects });
      onSelectTarget({
        effectIndex: Math.max(0, effectIndex - 1),
        lane: "operations",
      });
    },
    [program, onChangeProgram, onSelectTarget]
  );

  const getNodePos = useCallback(
    (nodeId: string, fallbackIndex: number): { x: number; y: number } => {
      if (nodePositions[nodeId]) return nodePositions[nodeId];
      const col = fallbackIndex % 2;
      const row = Math.floor(fallbackIndex / 2);
      return { x: 20 + col * 330, y: 20 + row * 175 };
    },
    [nodePositions]
  );

  const startDragNode = (
    e: React.MouseEvent,
    nodeId: string,
    fallbackIndex: number
  ) => {
    if (
      (e.target as HTMLElement).closest("input, select, button, textarea, label")
    ) {
      return;
    }
    e.preventDefault();
    const cur = getNodePos(nodeId, fallbackIndex);
    dragState.current = {
      nodeId,
      startMouseX: e.clientX,
      startMouseY: e.clientY,
      startX: cur.x,
      startY: cur.y,
    };

    const onMove = (ev: MouseEvent) => {
      if (!dragState.current) return;
      const dx = ev.clientX - dragState.current.startMouseX;
      const dy = ev.clientY - dragState.current.startMouseY;
      const nid = dragState.current.nodeId;
      const nx = Math.max(8, dragState.current.startX + dx);
      const ny = Math.max(8, dragState.current.startY + dy);
      setNodePositions((prev) => ({
        ...prev,
        [nid]: { x: nx, y: ny },
      }));
    };

    const onUp = () => {
      dragState.current = null;
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };

    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const renderParamInput = (
    spec: BlockInputSpec,
    value: unknown,
    onChange: (nextVal: unknown) => void,
    wiredSourceLabel?: string
  ) => {
    const t = spec.type || "any";
    const strVal = value === undefined || value === null ? "" : String(value);

    if (wiredSourceLabel) {
      return (
        <span className="ve-param-wired" title={`Wired from ${wiredSourceLabel}`}>
          <Link2 size={11} />
          <span>{wiredSourceLabel}</span>
        </span>
      );
    }

    if (t === "bool") {
      const checked = Boolean(value);
      return (
        <button
          type="button"
          className={`ve-bool-pill ${checked ? "is-true" : "is-false"}`}
          onClick={() => onChange(!checked)}
        >
          {debugMode ? (checked ? "true" : "false") : checked ? "Yes" : "No"}
        </button>
      );
    }

    if (t === "int") {
      return (
        <input
          type="number"
          className="ve-pill-input ve-pill-num"
          value={strVal === "" ? "0" : strVal}
          onChange={(e) => {
            const parsed = Number(e.target.value);
            onChange(Number.isFinite(parsed) ? Math.trunc(parsed) : 0);
          }}
        />
      );
    }

    if (t === "player") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "tp"}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="tp">{debugMode ? "You (tp)" : "You"}</option>
          <option value="1-tp">
            {debugMode ? "Opponent (1-tp)" : "Opponent"}
          </option>
          <option value="both">{debugMode ? "Both (both)" : "Both Players"}</option>
          <option value="PLAYER_ALL">
            {debugMode ? "PLAYER_ALL" : "All Players"}
          </option>
        </select>
      );
    }

    if (t === "opt_mode") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "soft"}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="none">No OPT</option>
          <option value="soft">
            {debugMode ? "Soft OPT" : "Once per turn (this copy)"}
          </option>
          <option value="hard">
            {debugMode ? "Hard OPT (id)" : "Once per turn (by card name)"}
          </option>
        </select>
      );
    }

    if (t === "position") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "POS_FACEUP"}
          onChange={(e) => onChange(e.target.value)}
        >
          {POSITION_PRESETS.map((p) => (
            <option key={p} value={p}>
              {formatPositionLabel(p, debugMode)}
            </option>
          ))}
        </select>
      );
    }

    if (t === "card_type") {
      return (
        <select
          className="ve-pill-select"
          value={strVal}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">Any Type</option>
          <option value="TYPE_MONSTER">
            {debugMode ? "Monster (TYPE_MONSTER)" : "Monster"}
          </option>
          <option value="TYPE_SPELL">
            {debugMode ? "Spell (TYPE_SPELL)" : "Spell"}
          </option>
          <option value="TYPE_TRAP">
            {debugMode ? "Trap (TYPE_TRAP)" : "Trap"}
          </option>
          <option value="TYPE_SPELL|TYPE_TRAP">Spell/Trap</option>
          {(debugMode || strVal === "monster") && (
            <option value="monster">monster</option>
          )}
          {(debugMode || strVal === "spell") && (
            <option value="spell">spell</option>
          )}
          {(debugMode || strVal === "trap") && (
            <option value="trap">trap</option>
          )}
        </select>
      );
    }

    if (t === "attribute") {
      return (
        <select
          className="ve-pill-select"
          value={strVal}
          onChange={(e) => onChange(e.target.value)}
        >
          {ATTRIBUTE_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      );
    }

    if (t === "race") {
      return (
        <select
          className="ve-pill-select"
          value={strVal}
          onChange={(e) => onChange(e.target.value)}
        >
          {RACE_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      );
    }

    if (t === "combinator") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "and"}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="and">AND</option>
          <option value="or">OR</option>
          <option value="not">NOT</option>
        </select>
      );
    }

    if (t === "conjunction") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "and_if_you_do"}
          onChange={(e) => onChange(e.target.value)}
        >
          {CONJUNCTION_OPTIONS.map((opt) => (
            <option key={opt.value || "and"} value={opt.value}>
              {opt.badge}
            </option>
          ))}
        </select>
      );
    }

    if (t === "comparison") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "<="}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="<=">&le;</option>
          <option value=">=">&ge;</option>
          <option value="==">==</option>
          <option value="<">&lt;</option>
          <option value=">">&gt;</option>
        </select>
      );
    }

    if (t === "location") {
      const hasPreset = LOCATION_PRESETS.includes(strVal);
      return (
        <div className="ve-combo-pill">
          <select
            className="ve-pill-select"
            value={hasPreset ? strVal : "__custom__"}
            onChange={(e) => {
              if (e.target.value !== "__custom__") {
                onChange(e.target.value);
              }
            }}
          >
            {LOCATION_PRESETS.map((loc) => (
              <option key={loc} value={loc}>
                {formatLocationLabel(loc, debugMode)}
              </option>
            ))}
            {!hasPreset && (
              <option value="__custom__">{strVal || "Custom"}</option>
            )}
          </select>
        </div>
      );
    }

    if (t === "category") {
      return (
        <select
          className="ve-pill-select"
          value={strVal || "CATEGORY_DESTROY"}
          onChange={(e) => onChange(e.target.value)}
        >
          {CATEGORY_PRESETS.map((cat) => (
            <option key={cat} value={cat}>
              {formatCategoryLabel(cat, debugMode)}
            </option>
          ))}
        </select>
      );
    }

    if (t === "event") {
      const hasEv = EVENT_PRESETS.includes(strVal);
      return (
        <select
          className="ve-pill-select"
          value={hasEv ? strVal : "__custom__"}
          onChange={(e) => {
            if (e.target.value !== "__custom__") {
              onChange(e.target.value);
            }
          }}
        >
          {EVENT_PRESETS.map((ev) => (
            <option key={ev} value={ev}>
              {formatEventLabel(ev, debugMode)}
            </option>
          ))}
          {!hasEv && <option value="__custom__">{strVal || "Custom"}</option>}
        </select>
      );
    }

    return (
      <input
        type="text"
        className="ve-pill-input mono"
        value={strVal}
        placeholder={spec.default !== undefined ? String(spec.default) : spec.name}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  };

  const renderStepList = (
    effectIndex: number,
    eff: VisualEffectGraph,
    lane: VisualLaneKind,
    steps: VisualStep[],
    branchPath: Array<string | number>,
    depth = 0
  ): JSX.Element => {
    const isSelectedTarget =
      activeTarget.effectIndex === effectIndex &&
      activeTarget.lane === lane &&
      pathKey(effectIndex, lane, activeTarget.branchPath) ===
        pathKey(effectIndex, lane, branchPath);

    const mutateList = (fn: (list: VisualStep[]) => VisualStep[]) => {
      updateEffect(effectIndex, (prev) =>
        updateStepListAt(prev, lane, branchPath, fn)
      );
    };

    const incomingEdgesForStep = (step: VisualStep) =>
      (eff.data_edges || []).filter(
        (ed) => step.node_id && ed.to_node === step.node_id
      );

    return (
      <div
        className={`ve-step-stack ${isSelectedTarget ? "is-target" : ""}`}
        onClick={(e) => {
          e.stopPropagation();
          onSelectTarget({ effectIndex, lane, branchPath });
        }}
      >
        {steps.length === 0 ? (
          <div className="ve-stack-empty">
            <span>
              Empty{" "}
              {lane === "conditions"
                ? "condition"
                : lane === "costs"
                ? "cost"
                : lane === "targets"
                ? "target"
                : "step"}{" "}
              stack — click a block in the palette to insert here
            </span>
          </div>
        ) : null}

        {steps.map((step, idx) => {
          const blk = findBlock(blocks, step.block_id);
          const displayName = blk
            ? blockDisplayName(blk)
            : step.block_id.replace(/^builtin:/, "");
          const isPackBlock = Boolean(
            blk && blk.source_pack && blk.source_pack !== "builtin"
          );
          const inputSpecs = normalizeInputs(blk?.inputs);
          const stepEdges = incomingEdgesForStep(step);
          const stepConj =
            typeof step.conjunction === "string" && step.conjunction
              ? step.conjunction
              : "";

          const moveStep = (dir: -1 | 1) => {
            const targetIdx = idx + dir;
            if (targetIdx < 0 || targetIdx >= steps.length) return;
            mutateList((list) => {
              const copy = [...list];
              const tmp = copy[idx];
              copy[idx] = copy[targetIdx];
              copy[targetIdx] = tmp;
              return copy;
            });
          };

          const deleteStep = () => {
            mutateList((list) => list.filter((_, j) => j !== idx));
          };

          const updateStep = (patch: Partial<VisualStep>) => {
            mutateList((list) =>
              list.map((it, j) => (j === idx ? { ...it, ...patch } : it))
            );
          };

          const replaceWholeStep = (nextStep: VisualStep) => {
            mutateList((list) =>
              list.map((it, j) => (j === idx ? nextStep : it))
            );
          };

          const updateStepParam = (key: string, val: unknown) => {
            mutateList((list) =>
              list.map((it, j) =>
                j === idx
                  ? { ...it, params: { ...(it.params || {}), [key]: val } }
                  : it
              )
            );
          };

          // Ensure step has a node_id so data wires can attach
          const attachWireToStepPort = (portName: string) => {
            if (!wiringFrom || wiringFrom.effectIndex !== effectIndex) return;
            const ensuredNodeId =
              step.node_id || makeUniqueNodeId(eff, `step_${lane}`);
            updateEffect(effectIndex, (prev) => {
              const withNodeId = updateStepListAt(
                prev,
                lane,
                branchPath,
                (list) =>
                  list.map((it, j) =>
                    j === idx ? { ...it, node_id: ensuredNodeId } : it
                  )
              );
              const filteredEdges = (withNodeId.data_edges || []).filter(
                (ed) =>
                  !(ed.to_node === ensuredNodeId && ed.to_port === portName)
              );
              return {
                ...withNodeId,
                data_edges: [
                  ...filteredEdges,
                  {
                    from_node: wiringFrom.nodeId,
                    from_port: wiringFrom.port,
                    to_node: ensuredNodeId,
                    to_port: portName,
                  },
                ],
              };
            });
            setWiringFrom(null);
          };

          const renderConjunctionDivider = () => {
            if (lane !== "operations" || idx === 0 || !stepConj) return null;
            const badgeText =
              CONJUNCTION_BADGE_MAP[stepConj] || stepConj.toUpperCase();
            return (
              <div
                className="ve-step-conj-divider"
                onClick={(e) => e.stopPropagation()}
              >
                <span className="ve-conj-line" />
                <span className="ve-conj-pill">{badgeText}</span>
                <select
                  className="ve-conj-mini-select"
                  value={stepConj}
                  onChange={(e) =>
                    updateStep({ conjunction: e.target.value || undefined })
                  }
                  title="Change PSCT conjunction semantics"
                >
                  {CONJUNCTION_OPTIONS.map((opt) => (
                    <option key={opt.value || "and"} value={opt.value}>
                      {opt.badge}
                    </option>
                  ))}
                </select>
                <span className="ve-conj-line" />
              </div>
            );
          };

          // 0. Highlighted In-Place PSCT Fallback Block
          if (isShortId(step.block_id, "psct_fallback")) {
            const rawClause = String(step.params?.text ?? "");
            const reason = String(
              step.params?.reason ??
                "Clause could not be translated deterministically to a built-in block."
            );
            const fallbackLane = String(step.params?.lane ?? lane);
            const suggested = Array.isArray(step.params?.suggested)
              ? (step.params.suggested as string[])
              : [];

            const handleReplaceWithBlock = (targetBlockId: string) => {
              const targetBlk = findBlock(blocks, targetBlockId);
              if (targetBlk) {
                replaceWholeStep(
                  buildDefaultStepFromBlock(targetBlk, step.conjunction)
                );
              } else {
                replaceWholeStep({
                  block_id: targetBlockId,
                  params: {},
                  ...(step.conjunction ? { conjunction: step.conjunction } : {}),
                });
              }
            };

            const handleConvertToCustomLua = () => {
              const targetBid =
                lane === "conditions" || fallbackLane === "conditions"
                  ? "builtin:cond_custom_lua"
                  : "builtin:raw_lua";
              const luaSeed =
                targetBid === "builtin:cond_custom_lua"
                  ? `true -- PSCT: ${rawClause}`
                  : `-- PSCT: ${rawClause}\n`;
              replaceWholeStep({
                block_id: targetBid,
                params: { code: luaSeed },
                ...(step.conjunction ? { conjunction: step.conjunction } : {}),
              });
            };

            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div
                  className="ve-scratch-block ve-block-psct-fallback"
                  title={debugMode ? reason : undefined}
                >
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <AlertTriangle size={14} color="var(--accent-amber)" />
                      <span className="ve-block-name">
                        {debugMode ? "PSCT Fallback" : "Unrecognized Card Text"}
                      </span>
                      {debugMode && (
                        <span className="ve-fallback-lane-badge">
                          {fallbackLane.toUpperCase()}
                        </span>
                      )}
                      {debugMode && (
                        <span className="badge ve-badge-fallback">
                          Unparsed Fragment
                        </span>
                      )}
                    </div>
                    <div className="ve-block-actions">
                      <button
                        type="button"
                        className="ve-icon-btn"
                        title="Move Up"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        title="Move Down"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        title="Delete Fallback Block"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>

                  <div
                    className="ve-fallback-clause-box"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <input
                      type="text"
                      className="ve-fallback-clause-input"
                      value={rawClause}
                      onChange={(e) => updateStepParam("text", e.target.value)}
                      title={debugMode ? reason : undefined}
                      placeholder="Preserved card text fragment..."
                    />
                  </div>

                  {debugMode && reason && (
                    <div className="ve-fallback-reason-line" title={reason}>
                      {reason}
                    </div>
                  )}

                  <div
                    className="ve-fallback-replace-row"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {suggested
                      .filter(
                        (s) =>
                          !isShortId(s, "raw_lua") &&
                          !isShortId(s, "cond_custom_lua")
                      )
                      .map((sugId) => {
                        const sugBlk = findBlock(blocks, sugId);
                        const sugLabel = sugBlk
                          ? blockDisplayName(sugBlk)
                          : sugId.replace(/^builtin:/, "");
                        return (
                          <button
                            key={sugId}
                            type="button"
                            className="ve-replace-chip"
                            onClick={() => handleReplaceWithBlock(sugId)}
                            title={
                              debugMode
                                ? `Replace in-place with ${sugId}`
                                : `Replace with ${sugLabel}`
                            }
                          >
                            <Wand2 size={11} />
                            <span>Replace with {sugLabel}</span>
                          </button>
                        );
                      })}

                    <button
                      type="button"
                      className="ve-convert-lua-chip"
                      onClick={handleConvertToCustomLua}
                      title="Convert this fallback into an editable Custom Lua block"
                    >
                      <Code2 size={11} />
                      <span>Convert to Custom Lua</span>
                    </button>
                  </div>
                </div>
              </React.Fragment>
            );
          }

          // 1. Raw Lua / Escape Hatch Block
          if (
            isShortId(step.block_id, "raw_lua") ||
            isShortId(step.block_id, "cond_custom_lua")
          ) {
            const codeVal = String(step.params?.code ?? "");
            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div className="ve-scratch-block ve-block-raw">
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <Code2 size={13} color="var(--accent-amber)" />
                      <span className="ve-block-name">{displayName}</span>
                      <span className="badge badge-amber">
                        {debugMode ? "Lua Escape Hatch" : "Custom Script"}
                      </span>
                    </div>
                    <div className="ve-block-actions">
                      <button
                        type="button"
                        className="ve-icon-btn"
                        title="Move Up"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        title="Move Down"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        title="Delete Block"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                  <textarea
                    className="ve-inline-lua-box mono"
                    rows={Math.max(2, Math.min(8, codeVal.split("\n").length))}
                    value={codeVal}
                    placeholder="-- Raw YGOPro Lua statement or expression"
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => updateStepParam("code", e.target.value)}
                  />
                </div>
              </React.Fragment>
            );
          }

          // 1b. PSCT Conjunction Wrapper Node
          if (isShortId(step.block_id, "psct_conjunction")) {
            const kind = String(
              step.params?.kind || step.conjunction || "and_if_you_do"
            );
            const firstSteps =
              step.first_steps ??
              step.branches?.first_steps ??
              step.branches?.first ??
              [];
            const nextSteps =
              step.next_steps ??
              step.branches?.next_steps ??
              step.branches?.next ??
              [];
            const badgeText =
              CONJUNCTION_BADGE_MAP[kind] || kind.toUpperCase();

            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div className="ve-branch-node ve-branch-conjunction">
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <ArrowLeftRight size={14} color="#a855f7" />
                      <span className="ve-block-name">
                        PSCT Conjunction Wrapper
                      </span>
                      <span className="ve-conj-pill">{badgeText}</span>
                    </div>
                    <div className="ve-block-actions">
                      <select
                        className="ve-pill-select"
                        value={kind}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => updateStepParam("kind", e.target.value)}
                      >
                        {CONJUNCTION_OPTIONS.map((opt) => (
                          <option key={opt.value || "and"} value={opt.value}>
                            {opt.badge}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>

                  <div className="ve-branch-col ve-branch-conj-slot">
                    <div className="ve-branch-col-hdr">
                      <span className="ve-branch-tag ve-tag-conj-a">
                        CLAUSE A (FIRST)
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectTarget({
                            effectIndex,
                            lane,
                            branchPath: [...branchPath, idx, "first"],
                          });
                        }}
                      >
                        <Plus size={11} />
                        <span>Target Clause A</span>
                      </button>
                    </div>
                    {renderStepList(
                      effectIndex,
                      eff,
                      lane,
                      firstSteps,
                      [...branchPath, idx, "first"],
                      depth + 1
                    )}
                  </div>

                  <div
                    className="ve-conj-bridge"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <span className="ve-conj-line" />
                    <div className="ve-conj-bridge-pills">
                      {CONJUNCTION_OPTIONS.filter((o) => o.value !== "").map(
                        (opt) => (
                          <button
                            key={opt.value}
                            type="button"
                            className={`ve-conj-choice-pill ${
                              kind === opt.value ? "is-active" : ""
                            }`}
                            onClick={() => updateStepParam("kind", opt.value)}
                            title={debugMode ? opt.label : opt.plainLabel}
                          >
                            {opt.badge}
                          </button>
                        )
                      )}
                    </div>
                    <span className="ve-conj-line" />
                  </div>

                  <div className="ve-branch-col ve-branch-conj-slot">
                    <div className="ve-branch-col-hdr">
                      <span className="ve-branch-tag ve-tag-conj-b">
                        CLAUSE B (NEXT)
                      </span>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectTarget({
                            effectIndex,
                            lane,
                            branchPath: [...branchPath, idx, "next"],
                          });
                        }}
                      >
                        <Plus size={11} />
                        <span>Target Clause B</span>
                      </button>
                    </div>
                    {renderStepList(
                      effectIndex,
                      eff,
                      lane,
                      nextSteps,
                      [...branchPath, idx, "next"],
                      depth + 1
                    )}
                  </div>
                </div>
              </React.Fragment>
            );
          }

          // 2. Blender-style If / Then / Else Branch Node
          if (isShortId(step.block_id, "branch_if")) {
            const thenSteps = step.then_steps ?? step.branches?.then ?? [];
            const elseSteps = step.else_steps ?? step.branches?.else ?? [];
            const condSock = step.condition_socket || {
              block_id: "builtin:cond_custom_lua",
              params: { code: String(step.params?.condition ?? "true") },
            };
            const condEdge = stepEdges.find(
              (ed) => ed.to_port === "condition_socket"
            );

            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div className="ve-branch-node ve-branch-if">
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <GitBranch size={14} color="var(--accent-cyan)" />
                      <span className="ve-block-name">If / Then / Else</span>
                      <span className="badge badge-cyan">
                        {debugMode ? "Branch Node" : "Conditional"}
                      </span>
                    </div>
                    <div className="ve-block-actions">
                      {wiringFrom && wiringFrom.effectIndex === effectIndex && (
                        <button
                          type="button"
                          className="btn btn-sm btn-cyan"
                          onClick={(e) => {
                            e.stopPropagation();
                            attachWireToStepPort("condition_socket");
                          }}
                        >
                          <Link2 size={11} />
                          <span>Wire Condition</span>
                        </button>
                      )}
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>

                  {/* Condition Socket */}
                  <div className="ve-cond-socket-bar">
                    <span className="ve-socket-label">
                      {debugMode ? "CONDITION SOCKET" : "IF CONDITION"}
                    </span>
                    {condEdge ? (
                      <span className="ve-param-wired">
                        <Link2 size={11} />
                        <span>
                          {debugMode
                            ? `Wired from ${condEdge.from_node}.${condEdge.from_port}`
                            : "Linked from Value Node"}
                        </span>
                      </span>
                    ) : (
                      <div className="ve-cond-socket-controls">
                        <select
                          className="ve-pill-select"
                          value={condSock.block_id}
                          onChange={(e) => {
                            const cblk = findBlock(blocks, e.target.value);
                            updateStep({
                              condition_socket: {
                                block_id: e.target.value,
                                params: { ...(cblk?.defaults || {}) },
                              },
                            });
                          }}
                        >
                          {conditionBlocks.map((cb) => {
                            const cid = blockCanonicalId(cb);
                            return (
                              <option key={cid} value={cid}>
                                {blockDisplayName(cb)}
                              </option>
                            );
                          })}
                          <option value="builtin:expr_higher_atk_than">
                            Compare Higher ATK
                          </option>
                        </select>

                        {(() => {
                          const cblk = findBlock(blocks, condSock.block_id);
                          const cinputs = normalizeInputs(cblk?.inputs);
                          if (cinputs.length === 0) return null;
                          return cinputs.map((cin) => (
                            <div key={cin.name} className="ve-param-pill">
                              <span className="ve-param-key">{cin.name}:</span>
                              {renderParamInput(
                                cin,
                                condSock.params?.[cin.name] ?? cin.default,
                                (val) =>
                                  updateStep({
                                    condition_socket: {
                                      ...condSock,
                                      params: {
                                        ...(condSock.params || {}),
                                        [cin.name]: val,
                                      },
                                    },
                                  })
                              )}
                            </div>
                          ));
                        })()}
                      </div>
                    )}
                  </div>

                  {/* SVG Flow Splitter */}
                  <svg
                    className="ve-branch-svg-connector"
                    viewBox="0 0 400 26"
                    preserveAspectRatio="none"
                  >
                    <path
                      d="M 200 0 C 200 13, 100 10, 100 26"
                      fill="none"
                      stroke="#10b981"
                      strokeWidth="2"
                      strokeOpacity="0.7"
                    />
                    <path
                      d="M 200 0 C 200 13, 300 10, 300 26"
                      fill="none"
                      stroke="#f43f5e"
                      strokeWidth="2"
                      strokeOpacity="0.6"
                    />
                    <circle cx="200" cy="2" r="3" fill="#22d3ee" />
                    <circle cx="100" cy="24" r="3" fill="#10b981" />
                    <circle cx="300" cy="24" r="3" fill="#f43f5e" />
                  </svg>

                  {/* Side-by-side THEN and ELSE sub-stacks */}
                  <div className="ve-branch-columns">
                    <div className="ve-branch-col ve-branch-then">
                      <div className="ve-branch-col-hdr">
                        <span className="ve-branch-tag ve-tag-then">THEN</span>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectTarget({
                              effectIndex,
                              lane,
                              branchPath: [...branchPath, idx, "then"],
                            });
                          }}
                        >
                          <Plus size={11} />
                          <span>Target THEN</span>
                        </button>
                      </div>
                      {renderStepList(
                        effectIndex,
                        eff,
                        lane,
                        thenSteps,
                        [...branchPath, idx, "then"],
                        depth + 1
                      )}
                    </div>

                    <div className="ve-branch-col ve-branch-else">
                      <div className="ve-branch-col-hdr">
                        <span className="ve-branch-tag ve-tag-else">ELSE</span>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          onClick={(e) => {
                            e.stopPropagation();
                            onSelectTarget({
                              effectIndex,
                              lane,
                              branchPath: [...branchPath, idx, "else"],
                            });
                          }}
                        >
                          <Plus size={11} />
                          <span>Target ELSE</span>
                        </button>
                      </div>
                      {renderStepList(
                        effectIndex,
                        eff,
                        lane,
                        elseSteps,
                        [...branchPath, idx, "else"],
                        depth + 1
                      )}
                    </div>
                  </div>
                </div>
              </React.Fragment>
            );
          }

          // 3. Player Choice (SelectOption) Multi-Branch Node
          if (isShortId(step.block_id, "player_choice")) {
            const options: VisualChoiceOption[] =
              step.options && step.options.length > 0
                ? step.options
                : Object.entries(step.branches || {}).map(([lbl, bsteps], oIdx) => ({
                    prompt_idx: oIdx + 1,
                    label: lbl,
                    steps: bsteps,
                  }));

            const addOption = () => {
              const nextIdx = options.length;
              const nextOpts: VisualChoiceOption[] = [
                ...options,
                {
                  prompt_idx: nextIdx + 1,
                  label: `Option ${nextIdx + 1}`,
                  steps: [],
                },
              ];
              updateStep({ options: nextOpts });
            };

            const removeOption = (optIdx: number) => {
              if (options.length <= 1) return;
              updateStep({
                options: options.filter((_, j) => j !== optIdx),
              });
            };

            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div className="ve-branch-node ve-branch-choice">
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <Split size={14} color="var(--accent-amber)" />
                      <span className="ve-block-name">
                        {debugMode
                          ? "Player Choice (Duel.SelectOption)"
                          : "Player Choice"}
                      </span>
                      <span className="badge badge-amber">
                        {options.length} Options
                      </span>
                    </div>
                    <div className="ve-block-actions">
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          addOption();
                        }}
                      >
                        <Plus size={11} />
                        <span>Add Option</span>
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>

                  <div
                    className="ve-choice-grid"
                    style={{
                      gridTemplateColumns: `repeat(${Math.min(
                        Math.max(options.length, 1),
                        3
                      )}, minmax(220px, 1fr))`,
                    }}
                  >
                    {options.map((opt, optIdx) => (
                      <div key={optIdx} className="ve-branch-col ve-branch-opt">
                        <div className="ve-branch-col-hdr">
                          <div className="ve-opt-meta">
                            <span className="ve-branch-tag ve-tag-opt">
                              {debugMode ? `OP ${optIdx}` : `Option ${optIdx + 1}`}
                            </span>
                            <input
                              type="text"
                              className="ve-pill-input ve-opt-label-input"
                              value={opt.label || `Option ${optIdx + 1}`}
                              onClick={(e) => e.stopPropagation()}
                              onChange={(e) => {
                                const nextOpts = options.map((o, j) =>
                                  j === optIdx
                                    ? { ...o, label: e.target.value }
                                    : o
                                );
                                updateStep({ options: nextOpts });
                              }}
                            />
                            {debugMode && (
                              <span
                                className="ve-strid-pill"
                                title="aux.Stringid(id, prompt_idx)"
                              >
                                str#
                                <input
                                  type="number"
                                  min={0}
                                  max={15}
                                  className="ve-strid-num"
                                  value={opt.prompt_idx ?? optIdx + 1}
                                  onClick={(e) => e.stopPropagation()}
                                  onChange={(e) => {
                                    const nextOpts = options.map((o, j) =>
                                      j === optIdx
                                        ? {
                                            ...o,
                                            prompt_idx: Math.max(
                                              0,
                                              Math.min(
                                                15,
                                                Number(e.target.value) || 0
                                              )
                                            ),
                                          }
                                        : o
                                    );
                                    updateStep({ options: nextOpts });
                                  }}
                                />
                              </span>
                            )}
                          </div>
                          <div className="ve-block-actions">
                            <button
                              type="button"
                              className="btn btn-sm btn-ghost"
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectTarget({
                                  effectIndex,
                                  lane,
                                  branchPath: [...branchPath, idx, `opt:${optIdx}`],
                                });
                              }}
                            >
                              <Plus size={11} />
                            </button>
                            {options.length > 1 && (
                              <button
                                type="button"
                                className="ve-icon-btn ve-icon-danger"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  removeOption(optIdx);
                                }}
                              >
                                <Trash2 size={11} />
                              </button>
                            )}
                          </div>
                        </div>
                        {renderStepList(
                          effectIndex,
                          eff,
                          lane,
                          opt.steps || [],
                          [...branchPath, idx, `opt:${optIdx}`],
                          depth + 1
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              </React.Fragment>
            );
          }

          // 4. For Each Matching Card Loop Node
          if (isShortId(step.block_id, "for_each_matching")) {
            const bodySteps = step.steps ?? step.branches?.body ?? [];
            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div className="ve-branch-node ve-branch-loop">
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <Repeat size={14} color="var(--accent-emerald)" />
                      <span className="ve-block-name">For Each Matching Card</span>
                      <span className="badge badge-emerald">Loop</span>
                    </div>
                    <div className="ve-block-actions">
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectTarget({
                            effectIndex,
                            lane,
                            branchPath: [...branchPath, idx, "body"],
                          });
                        }}
                      >
                        <Plus size={11} />
                        <span>Target Loop Body</span>
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                  <div className="ve-param-row">
                    {inputSpecs.map((spec) => (
                      <div key={spec.name} className="ve-param-pill">
                        <span className="ve-param-key">{spec.name}:</span>
                        {renderParamInput(
                          spec,
                          step.params?.[spec.name] ?? spec.default,
                          (v) => updateStepParam(spec.name, v)
                        )}
                      </div>
                    ))}
                  </div>
                  <div className="ve-loop-body">
                    {renderStepList(
                      effectIndex,
                      eff,
                      lane,
                      bodySteps,
                      [...branchPath, idx, "body"],
                      depth + 1
                    )}
                  </div>
                </div>
              </React.Fragment>
            );
          }

          // 4b. Structured Card Iterator / Numeric Loops
          if (
            isShortId(step.block_id, "loop_for_each_card") ||
            isShortId(step.block_id, "loop_numeric")
          ) {
            const isCardLoop = isShortId(step.block_id, "loop_for_each_card");
            const bodySteps =
              step.steps ?? step.branches?.steps ?? step.branches?.body ?? [];
            const varName = String(
              step.params?.var_name ?? (isCardLoop ? "tc" : "i")
            );
            const loopTitle = isCardLoop
              ? `For each ${varName} in ${String(
                  step.params?.iter_expr ?? "aux.Next(g)"
                )}`
              : `For ${varName} = ${String(
                  step.params?.start_expr ?? "1"
                )} to ${String(step.params?.end_expr ?? "1")}`;
            const fallbackLoopInputs: BlockInputSpec[] = isCardLoop
              ? [
                  { name: "var_name", type: "string", default: "tc" },
                  {
                    name: "iter_expr",
                    type: "lua_expr",
                    default: "aux.Next(g)",
                  },
                ]
              : [
                  { name: "var_name", type: "string", default: "i" },
                  { name: "start_expr", type: "int_expr", default: "1" },
                  { name: "end_expr", type: "int_expr", default: "1" },
                  { name: "step_expr", type: "int_expr", default: "1" },
                ];
            const loopInputs =
              inputSpecs.length > 0 ? inputSpecs : fallbackLoopInputs;

            return (
              <React.Fragment key={`${idx}-${step.block_id}`}>
                {renderConjunctionDivider()}
                <div className="ve-branch-node ve-branch-loop">
                  <div className="ve-block-head">
                    <div className="ve-block-title-row">
                      <Repeat size={14} color="var(--accent-emerald)" />
                      <span className="ve-block-name">{loopTitle}</span>
                      <span className="badge badge-emerald">
                        {isCardLoop ? "Card Loop" : "Numeric Loop"}
                      </span>
                    </div>
                    <div className="ve-block-actions">
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSelectTarget({
                            effectIndex,
                            lane,
                            branchPath: [...branchPath, idx, "body"],
                          });
                        }}
                      >
                        <Plus size={11} />
                        <span>Target Loop Body</span>
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        title="Move Up"
                        disabled={idx === 0}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(-1);
                        }}
                      >
                        <ArrowUp size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn"
                        title="Move Down"
                        disabled={idx === steps.length - 1}
                        onClick={(e) => {
                          e.stopPropagation();
                          moveStep(1);
                        }}
                      >
                        <ArrowDown size={12} />
                      </button>
                      <button
                        type="button"
                        className="ve-icon-btn ve-icon-danger"
                        title="Remove Loop"
                        onClick={(e) => {
                          e.stopPropagation();
                          deleteStep();
                        }}
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  </div>
                  <div
                    className="ve-param-row"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {loopInputs.map((spec) => (
                      <div key={spec.name} className="ve-param-pill">
                        <span className="ve-param-key">{spec.name}:</span>
                        {renderParamInput(
                          spec,
                          step.params?.[spec.name] ?? spec.default,
                          (v) => updateStepParam(spec.name, v)
                        )}
                      </div>
                    ))}
                  </div>
                  <div className="ve-loop-body">
                    {renderStepList(
                      effectIndex,
                      eff,
                      lane,
                      bodySteps,
                      [...branchPath, idx, "body"],
                      depth + 1
                    )}
                  </div>
                </div>
              </React.Fragment>
            );
          }

          // 5. Standard Scratch Block (Condition Pill, Cost, Target, Action, Custom Pack Block)
          const shortId = step.block_id.replace(/^builtin:/, "");
          const filterParamKey =
            step.params && typeof step.params.filter_pipeline === "object"
              ? "filter_pipeline"
              : step.params && typeof step.params.filter === "object"
              ? "filter"
              : null;
          const canAddFilterPipeline =
            !filterParamKey &&
            (FILTERABLE_STEP_IDS.has(shortId) || isPackBlock);
          const filterObj = filterParamKey
            ? (step.params[filterParamKey] as FilterPipelineSpec)
            : null;

          return (
            <React.Fragment key={`${idx}-${step.block_id}`}>
              {renderConjunctionDivider()}
              <div
                className={`ve-scratch-block ve-lane-${lane} ${
                  isPackBlock ? "is-pack-block" : ""
                }`}
              >
                <div className="ve-block-head">
                  <div className="ve-block-title-row">
                    <span className={`ve-scratch-dot ve-dot-${lane}`} />
                    <span className="ve-block-name">{displayName}</span>
                    {debugMode && isPackBlock && blk?.source_pack && (
                      <span
                        className="badge badge-cyan"
                        title="Derived Pack Mechanic"
                      >
                        <Sparkles size={10} />
                        <span>{blk.source_pack}</span>
                      </span>
                    )}
                    {debugMode &&
                      typeof blk?.helper_module === "string" &&
                      blk.helper_module && (
                        <span
                          className="badge"
                          title="Auto-bundled helper script"
                        >
                          {blk.helper_module}
                        </span>
                      )}
                    {debugMode && step.node_id && (
                      <span className="ve-node-id-tag mono">
                        #{step.node_id}
                      </span>
                    )}
                  </div>

                  <div className="ve-block-actions">
                    {canAddFilterPipeline && (
                      <button
                        type="button"
                        className="ve-add-filter-btn"
                        title={
                          debugMode
                            ? "Attach a Blender-style composable card filter pipeline"
                            : "Attach a card filter"
                        }
                        onClick={(e) => {
                          e.stopPropagation();
                          updateStepParam("filter_pipeline", {
                            combinator: "and",
                          });
                        }}
                      >
                        <Filter size={10} />
                        <span>+ Filter</span>
                      </button>
                    )}
                    <button
                      type="button"
                      className="ve-icon-btn"
                      title="Move Up"
                      disabled={idx === 0}
                      onClick={(e) => {
                        e.stopPropagation();
                        moveStep(-1);
                      }}
                    >
                      <ArrowUp size={12} />
                    </button>
                    <button
                      type="button"
                      className="ve-icon-btn"
                      title="Move Down"
                      disabled={idx === steps.length - 1}
                      onClick={(e) => {
                        e.stopPropagation();
                        moveStep(1);
                      }}
                    >
                      <ArrowDown size={12} />
                    </button>
                    <button
                      type="button"
                      className="ve-icon-btn ve-icon-danger"
                      title="Remove Block"
                      onClick={(e) => {
                        e.stopPropagation();
                        deleteStep();
                      }}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                </div>

                {inputSpecs.length > 0 && (
                  <div
                    className="ve-param-row"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {inputSpecs
                      .filter(
                        (spec) =>
                          spec.name !== "filter_pipeline" &&
                          !(spec.name === "filter" && filterParamKey === "filter")
                      )
                      .map((spec) => {
                        const edge = stepEdges.find(
                          (ed) => ed.to_port === spec.name
                        );
                        return (
                          <div key={spec.name} className="ve-param-pill">
                            <span className="ve-param-key">{spec.name}:</span>
                            {renderParamInput(
                              spec,
                              step.params?.[spec.name] ?? spec.default,
                              (v) => updateStepParam(spec.name, v),
                              edge
                                ? debugMode
                                  ? `${edge.from_node}.${edge.from_port}`
                                  : "Linked Value"
                                : undefined
                            )}
                            {edge ? (
                              <button
                                type="button"
                                className="ve-icon-btn"
                                title="Disconnect wire"
                                onClick={() => {
                                  updateEffect(effectIndex, (prev) => ({
                                    ...prev,
                                    data_edges: (prev.data_edges || []).filter(
                                      (d) =>
                                        !(
                                          d.to_node === edge.to_node &&
                                          d.to_port === edge.to_port
                                        )
                                    ),
                                  }));
                                }}
                              >
                                <Unlink size={10} />
                              </button>
                            ) : (
                              wiringFrom &&
                              wiringFrom.effectIndex === effectIndex && (
                                <button
                                  type="button"
                                  className="ve-wire-target-btn"
                                  title={
                                    debugMode
                                      ? `Wire ${wiringFrom.nodeId} → ${spec.name}`
                                      : `Connect value to ${spec.name}`
                                  }
                                  onClick={() => attachWireToStepPort(spec.name)}
                                >
                                  <Link2 size={10} />
                                  <span>Plug</span>
                                </button>
                              )
                            )}
                          </div>
                        );
                      })}
                  </div>
                )}

                {filterParamKey && filterObj && (
                  <FilterPipelineBuilder
                    value={filterObj}
                    onChange={(nextFp) => updateStepParam(filterParamKey, nextFp)}
                    compact
                  />
                )}
              </div>
            </React.Fragment>
          );
        })}
      </div>
    );
  };

  const renderDataFlowCanvas = (
    eff: VisualEffectGraph,
    effectIndex: number
  ) => {
    const vnodes = eff.value_nodes || [];
    const edges = eff.data_edges || [];
    const isExpanded =
      openDataGraphEffects[eff.effect_id] ??
      (vnodes.length > 0 || edges.length > 0);

    const addValueNode = (kind: string) => {
      const nid = makeUniqueNodeId(eff, kind.replace(/^expr_/, ""));
      const blk = findBlock(blocks, `builtin:${kind}`);
      const nextNode: VisualValueNode = {
        node_id: nid,
        kind,
        block_id: `builtin:${kind}`,
        params:
          kind === "filter_pipeline"
            ? { combinator: "and" }
            : { ...(blk?.defaults || {}) },
      };
      updateEffect(effectIndex, (prev) => ({
        ...prev,
        value_nodes: [...(prev.value_nodes || []), nextNode],
      }));
      setOpenDataGraphEffects((prev) => ({ ...prev, [eff.effect_id]: true }));
    };

    const removeValueNode = (nodeId: string) => {
      updateEffect(effectIndex, (prev) => ({
        ...prev,
        value_nodes: (prev.value_nodes || []).filter(
          (v) => v.node_id !== nodeId
        ),
        data_edges: (prev.data_edges || []).filter(
          (ed) => ed.from_node !== nodeId && ed.to_node !== nodeId
        ),
      }));
    };

    const connectNodes = (toNode: string, toPort: string) => {
      if (!wiringFrom || wiringFrom.effectIndex !== effectIndex) return;
      if (wiringFrom.nodeId === toNode) {
        setWiringFrom(null);
        return;
      }
      updateEffect(effectIndex, (prev) => {
        const filtered = (prev.data_edges || []).filter(
          (ed) => !(ed.to_node === toNode && ed.to_port === toPort)
        );
        return {
          ...prev,
          data_edges: [
            ...filtered,
            {
              from_node: wiringFrom.nodeId,
              from_port: wiringFrom.port,
              to_node: toNode,
              to_port: toPort,
            },
          ],
        };
      });
      setWiringFrom(null);
    };

    const maxBottom = vnodes.reduce((acc, vn, i) => {
      const p = getNodePos(vn.node_id, i);
      const isFp =
        vn.kind === "filter_pipeline" ||
        vn.block_id === "builtin:filter_pipeline";
      return Math.max(acc, p.y + (isFp ? 240 : 160));
    }, 220);

    return (
      <div className="ve-dataflow-section">
        <div className="ve-dataflow-header">
          <button
            type="button"
            className="ve-dataflow-toggle"
            onClick={() =>
              setOpenDataGraphEffects((prev) => ({
                ...prev,
                [eff.effect_id]: !isExpanded,
              }))
            }
          >
            <Sliders size={13} color="var(--accent-cyan)" />
            <span>
              {debugMode
                ? `Blender Value & Filter Nodes (${vnodes.length} nodes, ${edges.length} wires)`
                : `Value & Filter Nodes (${vnodes.length})`}
            </span>
          </button>

          <div className="ve-dataflow-actions">
            {wiringFrom && wiringFrom.effectIndex === effectIndex && (
              <span className="badge badge-amber">
                {debugMode
                  ? `Wiring ${wiringFrom.nodeId}.${wiringFrom.port} → click an input socket`
                  : "Click an input socket to connect"}{" "}
                (or{" "}
                <button
                  type="button"
                  className="ve-inline-cancel"
                  onClick={() => setWiringFrom(null)}
                >
                  cancel
                </button>
                )
              </span>
            )}
            <select
              className="ve-pill-select"
              value=""
              onChange={(e) => {
                if (e.target.value) addValueNode(e.target.value);
              }}
            >
              <option value="">+ Add Value / Filter Node...</option>
              {valueExprBlocks.map((vb) => {
                const short = vb.short_id || vb.block_id;
                return (
                  <option key={short} value={short}>
                    {blockDisplayName(vb)}
                  </option>
                );
              })}
            </select>
          </div>
        </div>

        {isExpanded && (
          <div
            className="ve-node-board"
            style={{ minHeight: Math.max(220, maxBottom) }}
          >
            {/* SVG Cubic Bezier Wires */}
            <svg className="ve-wire-svg">
              <defs>
                <linearGradient
                  id={`wire-grad-${effectIndex}`}
                  x1="0%"
                  y1="0%"
                  x2="100%"
                  y2="0%"
                >
                  <stop offset="0%" stopColor="#22d3ee" />
                  <stop offset="100%" stopColor="#f59e0b" />
                </linearGradient>
              </defs>
              {edges.map((ed, edgeIdx) => {
                const fromIdx = vnodes.findIndex(
                  (v) => v.node_id === ed.from_node
                );
                const toIdx = vnodes.findIndex((v) => v.node_id === ed.to_node);
                if (fromIdx === -1 || toIdx === -1) return null;
                const p1 = getNodePos(ed.from_node, fromIdx);
                const p2 = getNodePos(ed.to_node, toIdx);
                const fromIsFp =
                  vnodes[fromIdx]?.kind === "filter_pipeline" ||
                  vnodes[fromIdx]?.block_id === "builtin:filter_pipeline";
                const x1 = p1.x + (fromIsFp ? 308 : 216);
                const y1 = p1.y + 42;
                const x2 = p2.x + 4;
                const y2 = p2.y + 52;
                const cx = Math.max(45, Math.abs(x2 - x1) * 0.5);
                const pathD = `M ${x1} ${y1} C ${x1 + cx} ${y1}, ${x2 - cx} ${y2}, ${x2} ${y2}`;
                return (
                  <g
                    key={`${edgeIdx}-${ed.from_node}-${ed.to_node}-${ed.to_port}`}
                  >
                    <path
                      d={pathD}
                      fill="none"
                      stroke={`url(#wire-grad-${effectIndex})`}
                      strokeWidth="2.5"
                      strokeLinecap="round"
                    />
                    <circle cx={x1} cy={y1} r="4" fill="#22d3ee" />
                    <circle cx={x2} cy={y2} r="4" fill="#f59e0b" />
                  </g>
                );
              })}
            </svg>

            {vnodes.length === 0 ? (
              <div className="ve-node-board-empty">
                Add Value &amp; Filter Nodes (e.g.{" "}
                <strong>Composable Card Filter Pipeline</strong>,{" "}
                <strong>ATK of Card</strong>, <strong>Count Matching</strong>)
                and drag them or plug their output sockets into Scratch block
                parameters or Branch conditions.
              </div>
            ) : (
              vnodes.map((vn, idx) => {
                const pos = getNodePos(vn.node_id, idx);
                const isFilterPipelineNode =
                  vn.kind === "filter_pipeline" ||
                  vn.block_id === "builtin:filter_pipeline";
                const spec = VALUE_NODE_SPECS[vn.kind] || {
                  label: vn.kind,
                  inputs: Object.keys(vn.params || {}),
                  output: "value",
                  color: "#22d3ee",
                };
                const blk = findBlock(blocks, vn.block_id || vn.kind);
                const blkInputs = normalizeInputs(blk?.inputs);
                const inputNames = isFilterPipelineNode
                  ? []
                  : blkInputs.length > 0
                  ? blkInputs.map((i) => i.name)
                  : spec.inputs;

                return (
                  <div
                    key={vn.node_id}
                    className={`ve-blender-node ${
                      isFilterPipelineNode ? "ve-blender-node-wide" : ""
                    }`}
                    style={{
                      left: pos.x,
                      top: pos.y,
                      borderTopColor: spec.color,
                    }}
                    onMouseDown={(e) => startDragNode(e, vn.node_id, idx)}
                  >
                    <div className="ve-blender-node-hdr">
                      <span className="ve-blender-node-title">{spec.label}</span>
                      <div className="ve-block-actions">
                        {debugMode && (
                          <span className="mono ve-node-id-tag">
                            {vn.node_id}
                          </span>
                        )}
                        <button
                          type="button"
                          className="ve-icon-btn ve-icon-danger"
                          onClick={() => removeValueNode(vn.node_id)}
                        >
                          <Trash2 size={11} />
                        </button>
                      </div>
                    </div>

                    <div className="ve-blender-node-body">
                      {/* Output Socket */}
                      <div className="ve-socket-out-row">
                        <span className="ve-socket-port-name">
                          {debugMode ? `out: ${spec.output}` : "Output"}
                        </span>
                        <button
                          type="button"
                          className={`ve-socket-dot ve-socket-out ${
                            wiringFrom?.nodeId === vn.node_id ? "is-active" : ""
                          }`}
                          title={
                            debugMode
                              ? `Start wire from ${vn.node_id}.${spec.output}`
                              : "Connect output to another block"
                          }
                          onClick={() =>
                            setWiringFrom(
                              wiringFrom?.nodeId === vn.node_id
                                ? null
                                : {
                                    effectIndex,
                                    nodeId: vn.node_id,
                                    port: spec.output,
                                  }
                            )
                          }
                        />
                      </div>

                      {/* Composable Filter Pipeline Builder inside ValueNode */}
                      {isFilterPipelineNode ? (
                        <FilterPipelineBuilder
                          value={(vn.params || {}) as FilterPipelineSpec}
                          onChange={(nextFp) => {
                            updateEffect(effectIndex, (prev) => ({
                              ...prev,
                              value_nodes: (prev.value_nodes || []).map((node) =>
                                node.node_id === vn.node_id
                                  ? {
                                      ...node,
                                      params: nextFp as Record<string, unknown>,
                                    }
                                  : node
                              ),
                            }));
                          }}
                          defaultOpen
                        />
                      ) : (
                        <>
                          {/* Inputs / Inline Defaults */}
                          {inputNames.map((iname) => {
                            const incoming = edges.find(
                              (ed) =>
                                ed.to_node === vn.node_id &&
                                ed.to_port === iname
                            );
                            const inSpec = blkInputs.find(
                              (b) => b.name === iname
                            ) || {
                              name: iname,
                              type: "any",
                            };
                            return (
                              <div key={iname} className="ve-socket-in-row">
                                <button
                                  type="button"
                                  className={`ve-socket-dot ve-socket-in ${
                                    incoming ? "is-connected" : ""
                                  }`}
                                  title={
                                    incoming
                                      ? debugMode
                                        ? `Connected: ${incoming.from_node}.${incoming.from_port} (click to disconnect)`
                                        : "Connected (click to disconnect)"
                                      : wiringFrom
                                      ? debugMode
                                        ? `Plug ${wiringFrom.nodeId} here`
                                        : "Connect here"
                                      : `Input socket: ${iname}`
                                  }
                                  onClick={() => {
                                    if (wiringFrom) {
                                      connectNodes(vn.node_id, iname);
                                    } else if (incoming) {
                                      updateEffect(effectIndex, (prev) => ({
                                        ...prev,
                                        data_edges: (
                                          prev.data_edges || []
                                        ).filter(
                                          (d) =>
                                            !(
                                              d.to_node === vn.node_id &&
                                              d.to_port === iname
                                            )
                                        ),
                                      }));
                                    }
                                  }}
                                />
                                <span className="ve-socket-port-name">
                                  {iname}:
                                </span>
                                {incoming ? (
                                  <span className="ve-param-wired">
                                    {debugMode
                                      ? `${incoming.from_node}.${incoming.from_port}`
                                      : "Connected"}
                                  </span>
                                ) : (
                                  renderParamInput(
                                    inSpec,
                                    vn.params?.[iname] ?? inSpec.default ?? "",
                                    (val) => {
                                      updateEffect(effectIndex, (prev) => ({
                                        ...prev,
                                        value_nodes: (
                                          prev.value_nodes || []
                                        ).map((node) =>
                                          node.node_id === vn.node_id
                                            ? {
                                                ...node,
                                                params: {
                                                  ...(node.params || {}),
                                                  [iname]: val,
                                                },
                                              }
                                            : node
                                        ),
                                      }));
                                    }
                                  )
                                )}
                              </div>
                            );
                          })}

                          {/* Special param for constant/setcode_ref */}
                          {inputNames.length === 0 &&
                            Object.entries(vn.params || {}).map(([k, v]) => (
                              <div key={k} className="ve-socket-in-row">
                                <span className="ve-socket-port-name">
                                  {k}:
                                </span>
                                <input
                                  type="text"
                                  className="ve-pill-input mono"
                                  value={String(v ?? "")}
                                  onChange={(e) => {
                                    const raw = e.target.value;
                                    updateEffect(effectIndex, (prev) => ({
                                      ...prev,
                                      value_nodes: (prev.value_nodes || []).map(
                                        (node) =>
                                          node.node_id === vn.node_id
                                            ? {
                                                ...node,
                                                params: {
                                                  ...(node.params || {}),
                                                  [k]: raw,
                                                },
                                              }
                                            : node
                                      ),
                                    }));
                                  }}
                                />
                              </div>
                            ))}
                        </>
                      )}
                    </div>
                  </div>
                );
              })
            )}

            {/* Summary of edges to Scratch steps (Debug Mode only) */}
            {debugMode &&
              edges.some(
                (ed) => !vnodes.some((v) => v.node_id === ed.to_node)
              ) && (
                <div className="ve-step-wires-bar">
                  <span className="ve-socket-label">STEP PARAMETER WIRES:</span>
                  {edges
                    .filter((ed) => !vnodes.some((v) => v.node_id === ed.to_node))
                    .map((ed, i) => (
                      <span key={i} className="badge badge-cyan">
                        {ed.from_node}.{ed.from_port} → #{ed.to_node}.{ed.to_port}
                      </span>
                    ))}
                </div>
              )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="ve-canvas">
      <div className="ve-canvas-toolbar">
        <div className="ve-canvas-title-group">
          <Zap size={15} color="var(--accent-amber)" />
          <span className="ve-canvas-title">
            {debugMode
              ? "Hybrid Effect Pipeline Canvas"
              : "Visual Effect Canvas"}
          </span>
          <span className="badge">
            {program.effects.length} effect
            {program.effects.length === 1 ? "" : "s"}
          </span>
          {debugMode &&
            program.helpers.map((h) => (
              <span key={h} className="badge badge-cyan">
                Helper: {h}
              </span>
            ))}
        </div>
        <button
          type="button"
          className="btn btn-sm btn-cyan"
          onClick={() => onAddEffect("ignition")}
        >
          <Plus size={13} />
          <span>Add Effect Pipeline</span>
        </button>
      </div>

      {program.effects.length === 0 ? (
        <div className="empty-state" style={{ marginTop: 12 }}>
          <Zap size={28} color="var(--accent-amber)" />
          <h3>No Effect Pipelines Yet</h3>
          <p>
            {debugMode ? (
              <>
                Click <strong>+ Add Effect Pipeline</strong>, parse PSCT text,
                or choose any Trigger or ROES Custom Mechanic block from the left
                Block Palette to begin.
              </>
            ) : (
              <>
                Click <strong>+ Add Effect Pipeline</strong>, enter card effect
                text, or choose a Trigger or Custom Mechanic block from the left
                Block Palette to begin.
              </>
            )}
          </p>
        </div>
      ) : (
        <div className="ve-effects-list">
          {program.effects.map((eff, effectIndex) => {
            const isEffectActive = activeTarget.effectIndex === effectIndex;
            const isCustom = eff.category === "custom";

            return (
              <section
                key={`${eff.effect_id}-${effectIndex}`}
                className={`ve-effect-card ${isEffectActive ? "is-active" : ""}`}
                onClick={() => {
                  if (!isEffectActive) {
                    onSelectTarget({ effectIndex, lane: "operations" });
                  }
                }}
              >
                {/* Effect Header */}
                <div className="ve-effect-header">
                  <div className="ve-effect-id-row">
                    {debugMode ? (
                      <span className="ve-effect-badge mono">
                        {eff.effect_id}
                      </span>
                    ) : (
                      <span className="ve-effect-badge">
                        Effect {effectIndex + 1}
                      </span>
                    )}
                    <select
                      className="ve-pill-select"
                      value={eff.category}
                      onChange={(e) =>
                        updateEffect(effectIndex, (prev) => ({
                          ...prev,
                          category: e.target.value as EffectCategory,
                        }))
                      }
                    >
                      {EFFECT_CATEGORY_LABELS.map((c) => (
                        <option key={c.value} value={c.value}>
                          {!debugMode && c.value === "quick"
                            ? "Quick Effect"
                            : c.label}
                        </option>
                      ))}
                    </select>

                    {!isCustom && (
                      <>
                        <select
                          className="ve-pill-select"
                          value={eff.range || ""}
                          title={
                            debugMode
                              ? "Activation Range (SetRange)"
                              : "Active Zone"
                          }
                          onChange={(e) =>
                            updateEffect(effectIndex, (prev) => ({
                              ...prev,
                              range: e.target.value,
                            }))
                          }
                        >
                          <option value="">Default Zone</option>
                          {LOCATION_PRESETS.filter((l) => l !== "0").map((l) => (
                            <option key={l} value={l}>
                              {formatLocationLabel(l, debugMode)}
                            </option>
                          ))}
                        </select>

                        <select
                          className="ve-pill-select"
                          value={eff.opt}
                          title="Once per turn mode"
                          onChange={(e) =>
                            updateEffect(effectIndex, (prev) => ({
                              ...prev,
                              opt: e.target.value as OptMode,
                            }))
                          }
                        >
                          <option value="none">Unlimited</option>
                          <option value="soft">
                            {debugMode
                              ? "Soft OPT (1/turn)"
                              : "Once per turn (this copy)"}
                          </option>
                          <option value="hard">
                            {debugMode
                              ? "Hard OPT (HOPT)"
                              : "Once per turn (by card name)"}
                          </option>
                        </select>

                        {(eff.category === "quick" ||
                          eff.category === "trigger_o" ||
                          eff.category === "trigger_f" ||
                          eff.category === "activate_spell" ||
                          eff.category === "activate_trap") && (
                          <select
                            className="ve-pill-select"
                            value={eff.event_code || "EVENT_FREE_CHAIN"}
                            onChange={(e) =>
                              updateEffect(effectIndex, (prev) => ({
                                ...prev,
                                event_code: e.target.value,
                              }))
                            }
                          >
                            {EVENT_PRESETS.map((ev) => (
                              <option key={ev} value={ev}>
                                {formatEventLabel(ev, debugMode)}
                              </option>
                            ))}
                          </select>
                        )}
                      </>
                    )}
                  </div>

                  <div className="ve-block-actions">
                    {debugMode && !isCustom && (
                      <label
                        className="ve-desc-pill"
                        title="aux.Stringid(id, idx)"
                      >
                        <span>str#</span>
                        <input
                          type="number"
                          min={0}
                          max={15}
                          className="ve-strid-num"
                          value={eff.description_index ?? 0}
                          onChange={(e) =>
                            updateEffect(effectIndex, (prev) => ({
                              ...prev,
                              description_index: Math.max(
                                0,
                                Math.min(15, Number(e.target.value) || 0)
                              ),
                            }))
                          }
                        />
                      </label>
                    )}
                    <button
                      type="button"
                      className="ve-icon-btn ve-icon-danger"
                      title="Delete Effect Pipeline"
                      onClick={(e) => {
                        e.stopPropagation();
                        removeEffect(effectIndex);
                      }}
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>
                </div>

                {/* Raw Fallback Effect Editor if raw_lua is set without structured lanes */}
                {eff.raw_lua &&
                eff.conditions.length === 0 &&
                eff.costs.length === 0 &&
                eff.targets.length === 0 &&
                eff.operations.length === 0 ? (
                  <div className="ve-raw-effect-box">
                    <div className="ve-lane-label">
                      <span>Raw Effect Lua (Preserved Verbatim)</span>
                    </div>
                    <textarea
                      className="ve-inline-lua-box mono"
                      rows={Math.max(4, eff.raw_lua.split("\n").length)}
                      value={eff.raw_lua}
                      onChange={(e) =>
                        updateEffect(effectIndex, (prev) => ({
                          ...prev,
                          raw_lua: e.target.value,
                        }))
                      }
                    />
                  </div>
                ) : (
                  /* Scratch PSCT Lanes */
                  <div className="ve-lanes-stack">
                    {(isCustom
                      ? (["operations"] as VisualLaneKind[])
                      : ([
                          "conditions",
                          "costs",
                          "targets",
                          "operations",
                        ] as VisualLaneKind[])
                    ).map((lane) => {
                      const laneTitles: Record<VisualLaneKind, string> = debugMode
                        ? {
                            conditions: "Conditions (If / When)",
                            costs: "Costs (Pay / Discard / Release)",
                            targets: "Targets (SelectTarget / Info)",
                            operations: isCustom
                              ? "Card Mechanics & Initial Setup"
                              : "Operations & Branch Flow",
                          }
                        : {
                            conditions: "Conditions",
                            costs: "Costs",
                            targets: "Targets",
                            operations: isCustom
                              ? "Card Mechanics"
                              : "Effects & Actions",
                          };
                      const laneList = getStepListAt(eff, lane);
                      const isLaneTarget =
                        activeTarget.effectIndex === effectIndex &&
                        activeTarget.lane === lane &&
                        (!activeTarget.branchPath ||
                          activeTarget.branchPath.length === 0);

                      return (
                        <div
                          key={lane}
                          className={`ve-lane ve-lane-wrap-${lane} ${
                            isLaneTarget ? "is-lane-active" : ""
                          }`}
                        >
                          <div
                            className="ve-lane-header"
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectTarget({ effectIndex, lane });
                            }}
                          >
                            <span className="ve-lane-label">
                              {laneTitles[lane]}
                            </span>
                            <span className="ve-lane-count">
                              {laneList.length} block
                              {laneList.length === 1 ? "" : "s"}
                              {isLaneTarget ? " · Insert Target" : ""}
                            </span>
                          </div>
                          {renderStepList(effectIndex, eff, lane, laneList, [])}
                        </div>
                      );
                    })}
                  </div>
                )}

                {/* Blender Data-Flow Sub-Canvas */}
                {renderDataFlowCanvas(eff, effectIndex)}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
