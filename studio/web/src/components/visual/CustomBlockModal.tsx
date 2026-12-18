import { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Blocks,
  Code2,
  Plus,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  ApiError,
  studioApi,
  type BlockDescriptor,
  type WorkspacePackSummary,
} from "../../api/client";
import { useDebugMode } from "../../context/DebugModeContext";
import { FieldLabel } from "../FieldLabel";
import {
  blockCanonicalId,
  blockDisplayName,
  normalizeInputs,
  type BlockInputSpec,
  type VisualStep,
} from "./HybridCanvas";

interface CustomBlockModalProps {
  open: boolean;
  workspacePacks: WorkspacePackSummary[];
  defaultPackKey: string;
  blocks?: BlockDescriptor[];
  activeEffectSteps?: VisualStep[];
  onClose: () => void;
  onCreated: (block: BlockDescriptor, packKey: string) => void;
  onToast?: (kind: "success" | "error" | "info", msg: string) => void;
}

type StudioTabMode = "visual" | "scripted";

interface DraftInputRow {
  name: string;
  type: string;
  defaultValue: string;
}

interface MacroStepDraft {
  id: string;
  block_id: string;
  params: Record<string, unknown>;
}

const MACRO_PARAM_TYPES: Array<{
  value: string;
  label: string;
  tooltip: string;
}> = [
  {
    value: "card_ref",
    label: "Card",
    tooltip: "Card reference (for example, this card or a selected target).",
  },
  {
    value: "int",
    label: "Number",
    tooltip: "Whole number such as Life Points, ATK, or card count.",
  },
  {
    value: "bool",
    label: "Yes/No",
    tooltip: "Boolean yes/no option (true or false).",
  },
  {
    value: "location",
    label: "Zone",
    tooltip: "Card location such as Hand, Field, Graveyard, or Deck.",
  },
  {
    value: "player",
    label: "Player",
    tooltip: "Player affected by the step (You, Opponent, or Both).",
  },
  {
    value: "setcode",
    label: "Archetype",
    tooltip: "Archetype code or name used for card filtering.",
  },
  {
    value: "any",
    label: "Text",
    tooltip: "General text or custom expression value.",
  },
];

const BLOCK_SHAPES = [
  { value: "linear_block", label: "Linear Stack Block" },
  { value: "condition_pill", label: "Condition Pill" },
  { value: "value_expr", label: "Value Expression Node" },
  { value: "branch_node", label: "Branch / Multi-Stack Node" },
];

const SCRIPTED_INPUT_TYPES = [
  "card_ref",
  "int",
  "bool",
  "location",
  "player",
  "setcode",
  "card_code",
  "hex",
  "lua_expr",
  "any",
];

const EXCLUDED_MACRO_SHORT_IDS = new Set([
  "raw_lua",
  "cond_custom_lua",
  "psct_fallback",
  "branch_if",
  "player_choice",
  "for_each_matching",
  "loop_for_each_card",
  "loop_numeric",
  "psct_conjunction",
]);

function slugifyBlockId(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/^[_-]+|[_-]+$/g, "")
    .slice(0, 48);
}

function parseDefaultValue(raw: string, type: string): unknown {
  const trimmed = raw.trim();
  if (type === "bool") {
    return trimmed === "true" || trimmed === "1" || trimmed.toLowerCase() === "yes";
  }
  if (type === "int") {
    const n = Number(trimmed);
    return Number.isFinite(n) && trimmed !== "" ? Math.trunc(n) : 0;
  }
  return raw;
}

function formatTemplateValue(val: unknown): string {
  if (val === true) return "true";
  if (val === false) return "false";
  if (val === null || val === undefined) return "nil";
  return String(val);
}

function substituteTemplateSinglePass(
  template: string,
  values: Record<string, string>
): string {
  return template.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key: string) => {
    if (key in values) return values[key];
    return match;
  });
}

function escapeRegexLiteral(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function buildPsctPatternFromTemplate(psctTemplate: string): string | null {
  const trimmed = psctTemplate.trim();
  if (!trimmed) return null;
  const seenGroups = new Set<string>();
  const parts: string[] = [];
  let lastIndex = 0;
  const re = /\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(trimmed)) !== null) {
    if (match.index > lastIndex) {
      parts.push(escapeRegexLiteral(trimmed.slice(lastIndex, match.index)));
    }
    const groupName = match[1];
    if (!seenGroups.has(groupName)) {
      seenGroups.add(groupName);
      parts.push(`(?P<${groupName}>.+?)`);
    } else {
      parts.push("(.+?)");
    }
    lastIndex = match.index + match[0].length;
  }
  if (lastIndex < trimmed.length) {
    parts.push(escapeRegexLiteral(trimmed.slice(lastIndex)));
  }
  const pattern = parts.join("").trim();
  return pattern || null;
}

function isComposableMacroBlock(blk: BlockDescriptor): boolean {
  const sid = blk.short_id || blk.block_id.replace(/^builtin:/, "");
  const semCat = String(
    (blk as { semantic_category?: unknown }).semantic_category || blk.category
  );
  if (EXCLUDED_MACRO_SHORT_IDS.has(sid)) return false;
  if (
    semCat === "fallback" ||
    blk.category === "fallback" ||
    blk.category === "psct_fallback" ||
    blk.category === "trigger" ||
    blk.category === "branch" ||
    blk.category === "expression" ||
    blk.category === "conjunction"
  ) {
    return false;
  }
  const shape = String((blk as { shape?: unknown }).shape || "linear_block");
  if (shape === "branch_node" || shape === "value_expr" || shape === "psct_fallback") {
    return false;
  }
  return true;
}

function findBlockByAnyId(
  blocks: BlockDescriptor[],
  blockId: string
): BlockDescriptor | undefined {
  const short = blockId.includes(":") ? blockId.split(":", 2)[1] : blockId;
  return blocks.find(
    (b) =>
      blockCanonicalId(b) === blockId ||
      b.block_id === blockId ||
      b.short_id === short ||
      b.block_id === short
  );
}

function buildStepDefaults(blk: BlockDescriptor): Record<string, unknown> {
  const defaults: Record<string, unknown> = { ...(blk.defaults || {}) };
  for (const inp of normalizeInputs(blk.inputs)) {
    if (!(inp.name in defaults) && inp.default !== undefined) {
      defaults[inp.name] = inp.default;
    }
  }
  return defaults;
}

export function CustomBlockModal({
  open,
  workspacePacks,
  defaultPackKey,
  blocks = [],
  activeEffectSteps = [],
  onClose,
  onCreated,
  onToast,
}: CustomBlockModalProps): JSX.Element | null {
  const { debugMode } = useDebugMode();
  const [mode, setMode] = useState<StudioTabMode>("visual");

  const [targetPack, setTargetPack] = useState(defaultPackKey);
  const [name, setName] = useState("");
  const [blockId, setBlockId] = useState("");
  const [manualId, setManualId] = useState(false);
  const [category, setCategory] = useState("custom_mechanic");
  const [shape, setShape] = useState("linear_block");
  const [description, setDescription] = useState("");

  // Tab 1 (Visual Macro Block) state
  const [macroInputs, setMacroInputs] = useState<DraftInputRow[]>([
    { name: "amount", type: "int", defaultValue: "500" },
  ]);
  const [macroSteps, setMacroSteps] = useState<MacroStepDraft[]>([]);
  const [selectedPresetBlockId, setSelectedPresetBlockId] = useState<string>("");
  const [focusedStepArg, setFocusedStepArg] = useState<{
    stepId: string;
    argName: string;
  } | null>(null);

  // Tab 2 (Scripted Mechanic) state
  const [scriptedInputs, setScriptedInputs] = useState<DraftInputRow[]>([
    { name: "target", type: "card_ref", defaultValue: "c" },
    { name: "amount", type: "int", defaultValue: "500" },
  ]);
  const [branchesText, setBranchesText] = useState("");
  const [helperModule, setHelperModule] = useState("");
  const [helperLua, setHelperLua] = useState("");
  const [luaTemplate, setLuaTemplate] = useState(
    "MyPack.ApplyBuff({target},{amount})"
  );
  const [psctTemplate, setPsctTemplate] = useState("");
  const [reversePatternsText, setReversePatternsText] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const composableBlocks = useMemo(
    () => blocks.filter(isComposableMacroBlock),
    [blocks]
  );

  const importableEffectSteps = useMemo(
    () =>
      activeEffectSteps.filter((st) => {
        const sid = st.block_id.replace(/^builtin:/, "");
        return !EXCLUDED_MACRO_SHORT_IDS.has(sid);
      }),
    [activeEffectSteps]
  );

  const blockCategories = useMemo(
    () => [
      {
        value: "custom_mechanic",
        label: debugMode ? "Custom Mechanic (ROES-style)" : "Custom Mechanic",
      },
      { value: "action", label: "Action" },
      { value: "condition", label: "Condition" },
      { value: "cost", label: "Cost" },
      { value: "target", label: "Target" },
      { value: "modifier", label: "Modifier" },
      { value: "expression", label: "Value Expression" },
      { value: "branch", label: "Branch / Control" },
      { value: "trigger", label: "Trigger" },
    ],
    [debugMode]
  );

  useEffect(() => {
    if (defaultPackKey) setTargetPack(defaultPackKey);
  }, [defaultPackKey]);

  useEffect(() => {
    if (!manualId && name.trim()) {
      setBlockId(slugifyBlockId(name));
    }
  }, [name, manualId]);

  useEffect(() => {
    if (composableBlocks.length > 0 && !selectedPresetBlockId) {
      setSelectedPresetBlockId(blockCanonicalId(composableBlocks[0]));
    }
  }, [composableBlocks, selectedPresetBlockId]);

  if (!open) return null;

  const handleAddMacroStep = (presetIdOverride?: string) => {
    const targetId = presetIdOverride || selectedPresetBlockId;
    if (!targetId) return;
    const blk = findBlockByAnyId(composableBlocks, targetId);
    if (!blk) return;
    const nextId = `step_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
    setMacroSteps((prev) => [
      ...prev,
      {
        id: nextId,
        block_id: blockCanonicalId(blk),
        params: buildStepDefaults(blk),
      },
    ]);
  };

  const handleImportCurrentSteps = () => {
    if (importableEffectSteps.length === 0) return;
    const imported: MacroStepDraft[] = importableEffectSteps.map((st, idx) => {
      const blk = findBlockByAnyId(blocks, st.block_id);
      const defaults = blk ? buildStepDefaults(blk) : {};
      return {
        id: `imp_${idx}_${Date.now()}`,
        block_id: blk ? blockCanonicalId(blk) : st.block_id,
        params: { ...defaults, ...(st.params || {}) },
      };
    });
    setMacroSteps(imported);
    onToast?.(
      "info",
      `Imported ${imported.length} step${imported.length === 1 ? "" : "s"} from the current effect.`
    );
  };

  const moveMacroStep = (idx: number, dir: -1 | 1) => {
    const targetIdx = idx + dir;
    if (targetIdx < 0 || targetIdx >= macroSteps.length) return;
    setMacroSteps((prev) => {
      const copy = [...prev];
      const tmp = copy[idx];
      copy[idx] = copy[targetIdx];
      copy[targetIdx] = tmp;
      return copy;
    });
  };

  const compileMacroSteps = (): {
    luaTemplate: string;
    psctTemplate: string;
    psctPatterns: string[];
  } => {
    const luaParts: string[] = [];
    const psctParts: string[] = [];

    for (const step of macroSteps) {
      const blk = findBlockByAnyId(blocks, step.block_id);
      const defaults = blk ? buildStepDefaults(blk) : {};
      const merged: Record<string, unknown> = { ...defaults, ...(step.params || {}) };
      const strMap: Record<string, string> = {};
      for (const [k, v] of Object.entries(merged)) {
        strMap[k] = formatTemplateValue(v);
      }

      const rawLuaTpl = String(
        (blk as { lua_template?: unknown } | undefined)?.lua_template || ""
      ).trim();
      const compiledLua = rawLuaTpl
        ? substituteTemplateSinglePass(rawLuaTpl, strMap)
            .split(/\r?\n/)
            .map((line) => line.trim().replace(/;+$/, ""))
            .filter(Boolean)
            .join("; ")
        : `-- ${step.block_id}`;
      if (compiledLua) luaParts.push(compiledLua);

      const rawPsctTpl = String(
        (blk as { psct_template?: unknown } | undefined)?.psct_template || ""
      ).trim();
      const psctSource = rawPsctTpl || (blk ? blockDisplayName(blk) : step.block_id);
      const compiledPsct = substituteTemplateSinglePass(psctSource, strMap)
        .trim()
        .replace(/[;,.]+$/, "");
      if (compiledPsct) psctParts.push(compiledPsct);
    }

    const combinedLua = luaParts.join("; ");
    const combinedPsct = psctParts.join("; ");
    const pat = combinedPsct ? buildPsctPatternFromTemplate(combinedPsct) : null;
    return {
      luaTemplate: combinedLua,
      psctTemplate: combinedPsct,
      psctPatterns: pat ? [pat] : [],
    };
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);

    if (!targetPack) {
      setErrorMsg(
        "Create or select a Workspace Pack first so the block can be packaged into it."
      );
      return;
    }

    const finalId = slugifyBlockId(blockId || name);
    if (!finalId || !/^[a-z0-9][a-z0-9_-]{0,47}$/.test(finalId)) {
      setErrorMsg(
        debugMode
          ? "Block ID must start with a letter/digit and contain only a-z, 0-9, _ or -."
          : "Block Name must include at least one letter or number."
      );
      return;
    }

    if (!name.trim()) {
      setErrorMsg("Block Name is required.");
      return;
    }

    if (mode === "visual") {
      if (macroSteps.length === 0) {
        setErrorMsg(
          "Add at least one visual step (or import steps from the current effect)."
        );
        return;
      }

      const compiled = compileMacroSteps();
      if (!compiled.luaTemplate.trim()) {
        setErrorMsg("Selected steps could not produce a valid block template.");
        return;
      }

      const formattedInputs = macroInputs
        .filter((row) => row.name.trim())
        .map((row) => ({
          name: row.name.trim(),
          type: row.type,
          default: parseDefaultValue(row.defaultValue, row.type),
        }));

      const payload: Record<string, unknown> = {
        schema_version: 1,
        block_id: finalId,
        name: name.trim(),
        category,
        shape: "linear_block",
        description: description.trim(),
        inputs: formattedInputs,
        branches: [],
        lua_template: compiled.luaTemplate,
      };
      if (compiled.psctTemplate) {
        payload.psct_template = compiled.psctTemplate;
      }
      if (compiled.psctPatterns.length > 0) {
        payload.psct_patterns = compiled.psctPatterns;
      }

      setSubmitting(true);
      try {
        const res = await studioApi.createBlock(targetPack, payload);
        const created = res.block as BlockDescriptor | undefined;
        onToast?.("success", `Saved reusable block "${name.trim()}"`);
        if (created) {
          onCreated(created, targetPack);
        }
        onClose();
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
            ? err.message
            : "Failed to create custom block";
        setErrorMsg(msg);
        onToast?.("error", msg);
      } finally {
        setSubmitting(false);
      }
      return;
    }

    // Tab 2: Scripted Mechanic (Advanced Lua)
    if (!luaTemplate.trim()) {
      setErrorMsg("Lua template cannot be empty.");
      return;
    }

    const formattedInputs = scriptedInputs
      .filter((row) => row.name.trim())
      .map((row) => ({
        name: row.name.trim(),
        type: row.type,
        default: parseDefaultValue(row.defaultValue, row.type),
      }));

    const formattedBranches = debugMode
      ? branchesText
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean)
          .map((bname) => ({ name: bname }))
      : [];

    const reversePatterns = debugMode
      ? reversePatternsText
          .split("\n")
          .map((s) => s.trim())
          .filter(Boolean)
      : [];

    const effectiveShape = debugMode
      ? shape
      : category === "condition"
      ? "condition_pill"
      : category === "expression"
      ? "value_expr"
      : category === "branch"
      ? "branch_node"
      : "linear_block";

    const payload: Record<string, unknown> = {
      schema_version: 1,
      block_id: finalId,
      name: name.trim(),
      category,
      shape: effectiveShape,
      description: description.trim(),
      inputs: formattedInputs,
      branches: formattedBranches,
      lua_template: luaTemplate,
    };

    if (psctTemplate.trim()) {
      payload.psct_template = psctTemplate.trim();
    }
    if (helperModule.trim()) {
      payload.helper_module = helperModule.trim();
      if (helperLua.trim()) {
        payload.helper_lua = helperLua;
      }
    }
    if (reversePatterns.length > 0) {
      payload.reverse_patterns = reversePatterns;
    }

    setSubmitting(true);
    try {
      const res = await studioApi.createBlock(targetPack, payload);
      const created = res.block as BlockDescriptor | undefined;
      onToast?.(
        "success",
        debugMode
          ? `Published block "${name.trim()}" into ${targetPack}`
          : `Saved custom block "${name.trim()}"`
      );
      if (created) {
        onCreated(created, targetPack);
      }
      onClose();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
          ? err.message
          : "Failed to publish custom block";
      setErrorMsg(msg);
      onToast?.("error", msg);
    } finally {
      setSubmitting(false);
    }
  };

  const activeMacroParamNames = macroInputs
    .map((r) => r.name.trim())
    .filter(Boolean);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal modal-lg"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="Create Custom Publishable Block"
      >
        <div className="modal-header">
          <div>
            <h2
              className="modal-title"
              style={{ display: "flex", alignItems: "center", gap: 8 }}
            >
              <Sparkles size={18} color="var(--accent-cyan)" />
              <span>
                {debugMode
                  ? "Custom Publishable Block Studio"
                  : "Custom Block Studio"}
              </span>
            </h2>
            <p className="page-subtitle" style={{ marginTop: 4 }}>
              {debugMode ? (
                <>
                  Compose a visual macro block or author a scripted mechanic
                  with typed parameters, optional Lua helper module, and
                  round-trip reverse patterns. Saved directly into your
                  pack&apos;s <span className="mono">blocks/*.block.json</span>.
                </>
              ) : (
                "Create a reusable visual block from existing steps, or switch to Scripted Mechanic to write custom Lua."
              )}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={onClose}
            aria-label="Close Custom Block Studio"
          >
            <X size={15} />
          </button>
        </div>

        {/* 2-Tab Mode Switcher */}
        <div
          className="ve-view-switcher"
          role="tablist"
          aria-label="Custom Block Authoring Mode"
          style={{ marginBottom: 12, width: "fit-content" }}
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === "visual"}
            className={`ve-view-btn ${mode === "visual" ? "is-active" : ""}`}
            onClick={() => {
              setErrorMsg(null);
              setMode("visual");
            }}
          >
            <Blocks size={13} />
            <span>Visual Macro Block (No Lua Required)</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "scripted"}
            className={`ve-view-btn ${mode === "scripted" ? "is-active" : ""}`}
            onClick={() => {
              setErrorMsg(null);
              setMode("scripted");
            }}
          >
            <Code2 size={13} />
            <span>Scripted Mechanic (Advanced Lua)</span>
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="ve-modal-form">
          {errorMsg && (
            <div className="callout callout-rose" style={{ marginBottom: 12 }}>
              {errorMsg}
            </div>
          )}

          <div className="grid-2">
            <div className="field-group">
              <FieldLabel
                htmlFor="cbm-pack"
                label="Target Workspace Pack"
                tooltip="Choose which editable pack in your workspace will store this reusable block."
              />
              <select
                id="cbm-pack"
                className="select"
                value={targetPack}
                onChange={(e) => setTargetPack(e.target.value)}
              >
                {workspacePacks.length === 0 ? (
                  <option value="">No workspace pack found</option>
                ) : (
                  workspacePacks.map((wp) => (
                    <option key={wp.pack_key} value={wp.pack_key}>
                      {debugMode
                        ? `${wp.display_name} (${wp.pack_key})`
                        : wp.display_name}
                    </option>
                  ))
                )}
              </select>
            </div>

            <div className="field-group">
              <FieldLabel
                htmlFor="cbm-name"
                label="Block Name"
                tooltip="Friendly display name shown in the Block Palette and on the canvas."
              />
              <input
                id="cbm-name"
                type="text"
                className="input"
                placeholder="e.g. Soul Resonance Buff"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>

            {debugMode && (
              <div className="field-group">
                <FieldLabel
                  htmlFor="cbm-id"
                  label="Block ID"
                  optional
                  tooltip="Machine slug for this block. Automatically generated from Block Name unless edited."
                />
                <input
                  id="cbm-id"
                  type="text"
                  className="input mono"
                  placeholder="soul_resonance_buff"
                  value={blockId}
                  onChange={(e) => {
                    setManualId(true);
                    setBlockId(e.target.value);
                  }}
                />
              </div>
            )}

            <div
              className={
                mode === "scripted" && debugMode ? "grid-2" : "field-group"
              }
            >
              <div className="field-group">
                <FieldLabel
                  htmlFor="cbm-category"
                  label="Category"
                  tooltip="Determines which palette section and effect lane this block belongs to."
                />
                <select
                  id="cbm-category"
                  className="select"
                  value={category}
                  onChange={(e) => {
                    const cat = e.target.value;
                    setCategory(cat);
                    if (cat === "condition") setShape("condition_pill");
                    else if (cat === "expression") setShape("value_expr");
                    else if (cat === "branch") setShape("branch_node");
                    else setShape("linear_block");
                  }}
                >
                  {blockCategories.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </div>

              {mode === "scripted" && debugMode && (
                <div className="field-group">
                  <FieldLabel
                    htmlFor="cbm-shape"
                    label="Node Shape"
                    tooltip="Visual geometry used on the Hybrid Canvas."
                  />
                  <select
                    id="cbm-shape"
                    className="select"
                    value={shape}
                    onChange={(e) => setShape(e.target.value)}
                  >
                    {BLOCK_SHAPES.map((s) => (
                      <option key={s.value} value={s.value}>
                        {s.label}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          </div>

          <div className="field-group" style={{ marginTop: 12 }}>
            <FieldLabel
              htmlFor="cbm-description"
              label="Description"
              optional
              tooltip="Short summary explaining what this block does for other creators."
            />
            <input
              id="cbm-description"
              type="text"
              className="input"
              placeholder="Briefly explain what this block does..."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          {mode === "visual" ? (
            <>
              {/* Macro Parameters */}
              <div className="ve-modal-section">
                <div className="ve-modal-section-hdr">
                  <FieldLabel
                    label="Macro Parameters"
                    optional
                    tooltip="Define inputs users can customize whenever they drop this block on a card. Reference any parameter in step arguments below as {param_name}."
                  />
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() =>
                      setMacroInputs((prev) => [
                        ...prev,
                        {
                          name: `param${prev.length + 1}`,
                          type: "int",
                          defaultValue: "1",
                        },
                      ])
                    }
                  >
                    <Plus size={12} />
                    <span>Add Parameter</span>
                  </button>
                </div>
                <div className="ve-inputs-list">
                  {macroInputs.length === 0 ? (
                    <div
                      style={{
                        fontSize: 12,
                        color: "var(--text-muted)",
                        padding: "4px 2px",
                      }}
                    >
                      No parameters defined yet. Click &ldquo;Add Parameter&rdquo; to
                      expose configurable inputs on this block.
                    </div>
                  ) : (
                    macroInputs.map((row, idx) => {
                      const typeMeta = MACRO_PARAM_TYPES.find(
                        (t) => t.value === row.type
                      );
                      return (
                        <div key={idx} className="ve-input-builder-row">
                          <input
                            type="text"
                            className="input"
                            aria-label={`Parameter ${idx + 1} name`}
                            title="Parameter name (use {name} in step arguments below)"
                            placeholder="parameter name"
                            value={row.name}
                            onChange={(e) =>
                              setMacroInputs((prev) =>
                                prev.map((r, j) =>
                                  j === idx ? { ...r, name: e.target.value } : r
                                )
                              )
                            }
                          />
                          <select
                            className="select"
                            aria-label={`Parameter ${idx + 1} type`}
                            title={
                              typeMeta?.tooltip ||
                              "Choose what kind of value this parameter accepts"
                            }
                            value={row.type}
                            onChange={(e) =>
                              setMacroInputs((prev) =>
                                prev.map((r, j) =>
                                  j === idx ? { ...r, type: e.target.value } : r
                                )
                              )
                            }
                          >
                            {MACRO_PARAM_TYPES.map((t) => (
                              <option key={t.value} value={t.value} title={t.tooltip}>
                                {t.label}
                              </option>
                            ))}
                          </select>
                          <input
                            type="text"
                            className="input"
                            aria-label={`Parameter ${idx + 1} default value`}
                            title="Optional default value when this block is inserted"
                            placeholder="Default (optional)"
                            value={row.defaultValue}
                            onChange={(e) =>
                              setMacroInputs((prev) =>
                                prev.map((r, j) =>
                                  j === idx
                                    ? { ...r, defaultValue: e.target.value }
                                    : r
                                )
                              )
                            }
                          />
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            title="Remove parameter"
                            onClick={() =>
                              setMacroInputs((prev) =>
                                prev.filter((_, j) => j !== idx)
                              )
                            }
                          >
                            <Trash2 size={12} />
                          </button>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>

              {/* Composed Visual Steps */}
              <div className="ve-modal-section">
                <div className="ve-modal-section-hdr">
                  <FieldLabel
                    label="Composed Visual Steps"
                    tooltip="Pick standard visual blocks in order. They will be bundled into a single reusable block automatically."
                  />
                  {importableEffectSteps.length > 0 && (
                    <button
                      type="button"
                      className="btn btn-sm btn-cyan"
                      onClick={handleImportCurrentSteps}
                      title="Copy the steps from the currently selected effect into this macro block"
                    >
                      <Upload size={12} />
                      <span>Import Current Effect Steps</span>
                    </button>
                  )}
                </div>

                <div
                  style={{
                    display: "flex",
                    gap: 8,
                    alignItems: "center",
                    marginBottom: 8,
                  }}
                >
                  <select
                    className="select"
                    aria-label="Choose preset step to add"
                    value={selectedPresetBlockId}
                    onChange={(e) => setSelectedPresetBlockId(e.target.value)}
                    style={{ flex: 1 }}
                  >
                    {composableBlocks.length === 0 ? (
                      <option value="">No preset blocks available</option>
                    ) : (
                      composableBlocks.map((b) => (
                        <option
                          key={blockCanonicalId(b)}
                          value={blockCanonicalId(b)}
                        >
                          {blockDisplayName(b)}
                        </option>
                      ))
                    )}
                  </select>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={!selectedPresetBlockId}
                    onClick={() => handleAddMacroStep()}
                  >
                    <Plus size={12} />
                    <span>Add Step</span>
                  </button>
                </div>

                {macroSteps.length === 0 ? (
                  <div
                    style={{
                      padding: "12px 10px",
                      border: "1px dashed var(--border-subtle)",
                      borderRadius: 6,
                      textAlign: "center",
                      fontSize: 12,
                      color: "var(--text-muted)",
                    }}
                  >
                    No steps added yet. Choose a preset block above and click
                    &ldquo;Add Step&rdquo;, or import steps from your current
                    effect.
                  </div>
                ) : (
                  <div
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      gap: 8,
                    }}
                  >
                    {macroSteps.map((st, idx) => {
                      const blk = findBlockByAnyId(blocks, st.block_id);
                      const stepTitle = blk
                        ? blockDisplayName(blk)
                        : st.block_id.replace(/^builtin:/, "");
                      const stepInputs: BlockInputSpec[] = normalizeInputs(
                        blk?.inputs
                      );
                      return (
                        <div
                          key={st.id}
                          className="ve-scratch-block ve-lane-operations"
                        >
                          <div className="ve-block-head">
                            <div className="ve-block-title-row">
                              <span className="badge">{idx + 1}</span>
                              <span className="ve-block-name">{stepTitle}</span>
                            </div>
                            <div className="ve-block-actions">
                              <button
                                type="button"
                                className="ve-icon-btn"
                                title="Move step up"
                                disabled={idx === 0}
                                onClick={() => moveMacroStep(idx, -1)}
                              >
                                <ArrowUp size={12} />
                              </button>
                              <button
                                type="button"
                                className="ve-icon-btn"
                                title="Move step down"
                                disabled={idx === macroSteps.length - 1}
                                onClick={() => moveMacroStep(idx, 1)}
                              >
                                <ArrowDown size={12} />
                              </button>
                              <button
                                type="button"
                                className="ve-icon-btn ve-icon-danger"
                                title="Remove step"
                                onClick={() =>
                                  setMacroSteps((prev) =>
                                    prev.filter((_, j) => j !== idx)
                                  )
                                }
                              >
                                <Trash2 size={12} />
                              </button>
                            </div>
                          </div>

                          {stepInputs.length > 0 && (
                            <div className="ve-param-row">
                              {stepInputs.map((spec) => {
                                const curVal =
                                  st.params?.[spec.name] ?? spec.default ?? "";
                                return (
                                  <div
                                    key={spec.name}
                                    className="ve-param-pill"
                                  >
                                    <span className="ve-param-key">
                                      {spec.name}:
                                    </span>
                                    <input
                                      type="text"
                                      className="ve-pill-input"
                                      value={String(curVal)}
                                      placeholder={
                                        activeMacroParamNames.length > 0
                                          ? `{${activeMacroParamNames[0]}}`
                                          : String(spec.default ?? "")
                                      }
                                      title={`Set ${spec.name} or insert a {parameter} placeholder`}
                                      onFocus={() =>
                                        setFocusedStepArg({
                                          stepId: st.id,
                                          argName: spec.name,
                                        })
                                      }
                                      onChange={(e) => {
                                        const val = e.target.value;
                                        setMacroSteps((prev) =>
                                          prev.map((row) =>
                                            row.id === st.id
                                              ? {
                                                  ...row,
                                                  params: {
                                                    ...(row.params || {}),
                                                    [spec.name]: val,
                                                  },
                                                }
                                              : row
                                          )
                                        );
                                      }}
                                    />
                                  </div>
                                );
                              })}
                            </div>
                          )}

                          {activeMacroParamNames.length > 0 &&
                            stepInputs.length > 0 && (
                              <div className="ve-placeholder-chips">
                                {activeMacroParamNames.map((pname) => (
                                  <button
                                    key={pname}
                                    type="button"
                                    className="ve-chip-btn"
                                    title={`Bind {${pname}} to the focused argument (or first argument) of this step`}
                                    onClick={() => {
                                      const targetArg =
                                        focusedStepArg &&
                                        focusedStepArg.stepId === st.id
                                          ? focusedStepArg.argName
                                          : stepInputs[0].name;
                                      setMacroSteps((prev) =>
                                        prev.map((row) =>
                                          row.id === st.id
                                            ? {
                                                ...row,
                                                params: {
                                                  ...(row.params || {}),
                                                  [targetArg]: `{${pname}}`,
                                                },
                                              }
                                            : row
                                        )
                                      );
                                    }}
                                  >
                                    Use {`{${pname}}`}
                                  </button>
                                ))}
                              </div>
                            )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          ) : (
            <>
              {/* Tab 2: Scripted Mechanic (Advanced Lua) */}
              <div className="ve-modal-section">
                <div className="ve-modal-section-hdr">
                  <FieldLabel
                    label="Typed Parameter Inputs"
                    optional
                    tooltip="Parameters users fill in when configuring this block. Use {param_name} placeholders inside Lua Template and PSCT Phrase Template."
                  />
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() =>
                      setScriptedInputs((prev) => [
                        ...prev,
                        {
                          name: `param${prev.length + 1}`,
                          type: "int",
                          defaultValue: "1",
                        },
                      ])
                    }
                  >
                    <Plus size={12} />
                    <span>Add Input</span>
                  </button>
                </div>
                <div className="ve-inputs-list">
                  {scriptedInputs.map((row, idx) => (
                    <div key={idx} className="ve-input-builder-row">
                      <input
                        type="text"
                        className="input mono"
                        placeholder="param_name"
                        value={row.name}
                        onChange={(e) =>
                          setScriptedInputs((prev) =>
                            prev.map((r, j) =>
                              j === idx ? { ...r, name: e.target.value } : r
                            )
                          )
                        }
                      />
                      <select
                        className="select"
                        value={row.type}
                        onChange={(e) =>
                          setScriptedInputs((prev) =>
                            prev.map((r, j) =>
                              j === idx ? { ...r, type: e.target.value } : r
                            )
                          )
                        }
                      >
                        {SCRIPTED_INPUT_TYPES.map((t) => (
                          <option key={t} value={t}>
                            {t}
                          </option>
                        ))}
                      </select>
                      <input
                        type="text"
                        className="input mono"
                        placeholder="default value"
                        value={row.defaultValue}
                        onChange={(e) =>
                          setScriptedInputs((prev) =>
                            prev.map((r, j) =>
                              j === idx
                                ? { ...r, defaultValue: e.target.value }
                                : r
                            )
                          )
                        }
                      />
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        onClick={() =>
                          setScriptedInputs((prev) =>
                            prev.filter((_, j) => j !== idx)
                          )
                        }
                      >
                        <Trash2 size={12} />
                      </button>
                    </div>
                  ))}
                </div>
              </div>

              {debugMode && shape === "branch_node" && (
                <div className="field-group" style={{ marginTop: 12 }}>
                  <FieldLabel
                    htmlFor="cbm-branches"
                    label="Branch Slots"
                    optional
                    tooltip="Comma-separated nested branch slot names (for example: then_steps, else_steps)."
                  />
                  <input
                    id="cbm-branches"
                    type="text"
                    className="input mono"
                    placeholder="then_steps, else_steps"
                    value={branchesText}
                    onChange={(e) => setBranchesText(e.target.value)}
                  />
                </div>
              )}

              {/* Lua Template */}
              <div className="field-group" style={{ marginTop: 12 }}>
                <div className="ve-modal-section-hdr">
                  <FieldLabel
                    htmlFor="cbm-lua-template"
                    label="Lua Template"
                    tooltip="Lua code emitted when this block compiles. Click a parameter chip on the right to insert {input_name} placeholders."
                  />
                  <div className="ve-placeholder-chips">
                    {scriptedInputs
                      .filter((r) => r.name.trim())
                      .map((r) => (
                        <button
                          key={r.name}
                          type="button"
                          className="ve-chip-btn mono"
                          onClick={() =>
                            setLuaTemplate(
                              (prev) => `${prev}{${r.name.trim()}}`
                            )
                          }
                        >
                          +{`{${r.name.trim()}}`}
                        </button>
                      ))}
                  </div>
                </div>
                <textarea
                  id="cbm-lua-template"
                  className="textarea mono"
                  rows={3}
                  value={luaTemplate}
                  onChange={(e) => setLuaTemplate(e.target.value)}
                  required
                />
              </div>

              {/* Optional PSCT Phrase Template */}
              <div className="field-group" style={{ marginTop: 12 }}>
                <FieldLabel
                  htmlFor="cbm-psct-template"
                  label="PSCT Phrase Template"
                  optional
                  tooltip="Optional card effect text generated for this block. Supports {param} placeholders."
                />
                <input
                  id="cbm-psct-template"
                  type="text"
                  className="input"
                  placeholder="e.g. target {target} gains {amount} ATK"
                  value={psctTemplate}
                  onChange={(e) => setPsctTemplate(e.target.value)}
                />
              </div>

              {/* Optional Helper Module + Reverse Patterns (gated in Debug Mode) */}
              <div
                className={debugMode ? "grid-2" : "field-group"}
                style={{ marginTop: 12 }}
              >
                <div className="field-group">
                  <FieldLabel
                    htmlFor="cbm-helper-module"
                    label="Helper Lua Module"
                    optional
                    tooltip="Optional Lua library filename bundled into your pack alongside cards that use this block."
                  />
                  <input
                    id="cbm-helper-module"
                    type="text"
                    className="input mono"
                    placeholder={
                      debugMode ? "roes_mantle.lua" : "mypack_lib.lua"
                    }
                    value={helperModule}
                    onChange={(e) => setHelperModule(e.target.value)}
                  />
                </div>

                {debugMode && (
                  <div className="field-group">
                    <FieldLabel
                      htmlFor="cbm-reverse-patterns"
                      label="Reverse Patterns (Python regex)"
                      optional
                      tooltip="1 Python regex per line with named capture groups matching parameter names for Lua-to-block parsing."
                    />
                    <input
                      id="cbm-reverse-patterns"
                      type="text"
                      className="input mono"
                      placeholder="MyPack\.ApplyBuff\(\s*(?P<target>[^,]+),\s*(?P<amount>\d+)\s*\)"
                      value={reversePatternsText}
                      onChange={(e) => setReversePatternsText(e.target.value)}
                    />
                  </div>
                )}
              </div>

              {helperModule.trim() && (
                <div className="field-group" style={{ marginTop: 12 }}>
                  <FieldLabel
                    htmlFor="cbm-helper-lua"
                    label={
                      debugMode
                        ? `Helper Lua Script Content (scripts/${helperModule.trim()})`
                        : "Helper Lua Script Content"
                    }
                    optional
                    tooltip="Lua helper functions written to your pack and loaded automatically when cards use this block."
                  />
                  <textarea
                    id="cbm-helper-lua"
                    className="textarea mono"
                    rows={4}
                    placeholder={`MyPack = MyPack or {}\nfunction MyPack.ApplyBuff(c, amount)\n\t-- ...\nend`}
                    value={helperLua}
                    onChange={(e) => setHelperLua(e.target.value)}
                  />
                </div>
              )}
            </>
          )}

          <div className="modal-footer">
            <button
              type="button"
              className="btn btn-ghost"
              onClick={onClose}
              disabled={submitting}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={submitting || !targetPack}
            >
              <Sparkles size={14} />
              <span>
                {submitting
                  ? "Saving Block..."
                  : mode === "visual"
                  ? "Create Visual Block"
                  : debugMode
                  ? "Publish Custom Block"
                  : "Save Custom Block"}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
