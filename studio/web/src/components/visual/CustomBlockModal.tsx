import { useEffect, useState } from "react";
import { Plus, Sparkles, Trash2, X } from "lucide-react";
import {
  ApiError,
  studioApi,
  type BlockDescriptor,
  type WorkspacePackSummary,
} from "../../api/client";

interface CustomBlockModalProps {
  open: boolean;
  workspacePacks: WorkspacePackSummary[];
  defaultPackKey: string;
  onClose: () => void;
  onCreated: (block: BlockDescriptor, packKey: string) => void;
  onToast?: (kind: "success" | "error" | "info", msg: string) => void;
}

interface DraftInputRow {
  name: string;
  type: string;
  defaultValue: string;
}

const BLOCK_CATEGORIES = [
  { value: "custom_mechanic", label: "Custom Mechanic (ROES-style)" },
  { value: "action", label: "Action" },
  { value: "condition", label: "Condition" },
  { value: "cost", label: "Cost" },
  { value: "target", label: "Target" },
  { value: "modifier", label: "Modifier" },
  { value: "expression", label: "Value Expression" },
  { value: "branch", label: "Branch / Control" },
  { value: "trigger", label: "Trigger" },
];

const BLOCK_SHAPES = [
  { value: "linear_block", label: "Linear Stack Block" },
  { value: "condition_pill", label: "Condition Pill" },
  { value: "value_expr", label: "Value Expression Node" },
  { value: "branch_node", label: "Branch / Multi-Stack Node" },
];

const INPUT_TYPES = [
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
    return trimmed === "true" || trimmed === "1";
  }
  if (type === "int") {
    const n = Number(trimmed);
    return Number.isFinite(n) ? Math.trunc(n) : 0;
  }
  return raw;
}

export function CustomBlockModal({
  open,
  workspacePacks,
  defaultPackKey,
  onClose,
  onCreated,
  onToast,
}: CustomBlockModalProps): JSX.Element | null {
  const [targetPack, setTargetPack] = useState(defaultPackKey);
  const [name, setName] = useState("");
  const [blockId, setBlockId] = useState("");
  const [manualId, setManualId] = useState(false);
  const [category, setCategory] = useState("custom_mechanic");
  const [shape, setShape] = useState("linear_block");
  const [description, setDescription] = useState("");
  const [inputs, setInputs] = useState<DraftInputRow[]>([
    { name: "target", type: "card_ref", defaultValue: "c" },
    { name: "amount", type: "int", defaultValue: "500" },
  ]);
  const [branchesText, setBranchesText] = useState("");
  const [helperModule, setHelperModule] = useState("");
  const [helperLua, setHelperLua] = useState("");
  const [luaTemplate, setLuaTemplate] = useState(
    "MyPack.ApplyBuff({target},{amount})"
  );
  const [reversePatternsText, setReversePatternsText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (defaultPackKey) setTargetPack(defaultPackKey);
  }, [defaultPackKey]);

  useEffect(() => {
    if (!manualId && name.trim()) {
      setBlockId(slugifyBlockId(name));
    }
  }, [name, manualId]);

  if (!open) return null;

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
        "Block ID must start with a letter/digit and contain only a-z, 0-9, _ or -."
      );
      return;
    }

    if (!name.trim()) {
      setErrorMsg("Block display name is required.");
      return;
    }
    if (!luaTemplate.trim()) {
      setErrorMsg("Lua template cannot be empty.");
      return;
    }

    const formattedInputs = inputs
      .filter((row) => row.name.trim())
      .map((row) => ({
        name: row.name.trim(),
        type: row.type,
        default: parseDefaultValue(row.defaultValue, row.type),
      }));

    const formattedBranches = branchesText
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean)
      .map((bname) => ({ name: bname }));

    const reversePatterns = reversePatternsText
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);

    const payload: Record<string, unknown> = {
      schema_version: 1,
      block_id: finalId,
      name: name.trim(),
      category,
      shape,
      description: description.trim(),
      inputs: formattedInputs,
      branches: formattedBranches,
      lua_template: luaTemplate,
    };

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
        `Published block "${name.trim()}" into ${targetPack}`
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
            <h2 className="modal-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Sparkles size={18} color="var(--accent-cyan)" />
              <span>Custom Publishable Block Studio</span>
            </h2>
            <p className="page-subtitle" style={{ marginTop: 4 }}>
              Author a reusable mechanic block with typed parameters, optional
              Lua helper module, and round-trip reverse patterns. Saved directly
              into your pack&apos;s <span className="mono">blocks/*.block.json</span>.
            </p>
          </div>
          <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>
            <X size={15} />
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
              <label className="field-label">Target Workspace Pack</label>
              <select
                className="select"
                value={targetPack}
                onChange={(e) => setTargetPack(e.target.value)}
              >
                {workspacePacks.length === 0 ? (
                  <option value="">No workspace pack found</option>
                ) : (
                  workspacePacks.map((wp) => (
                    <option key={wp.pack_key} value={wp.pack_key}>
                      {wp.display_name} ({wp.pack_key})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div className="field-group">
              <label className="field-label">Block Display Name</label>
              <input
                type="text"
                className="input"
                placeholder="e.g. Soul Resonance Buff"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
              />
            </div>

            <div className="field-group">
              <label className="field-label">Block ID (slug)</label>
              <input
                type="text"
                className="input mono"
                placeholder="soul_resonance_buff"
                value={blockId}
                onChange={(e) => {
                  setManualId(true);
                  setBlockId(e.target.value);
                }}
                required
              />
            </div>

            <div className="grid-2">
              <div className="field-group">
                <label className="field-label">Category</label>
                <select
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
                  {BLOCK_CATEGORIES.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field-group">
                <label className="field-label">Node Shape</label>
                <select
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
            </div>
          </div>

          <div className="field-group" style={{ marginTop: 12 }}>
            <label className="field-label">Description</label>
            <input
              type="text"
              className="input"
              placeholder="Briefly explain what this mechanic block does for other creators..."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>

          {/* Typed Inputs Builder */}
          <div className="ve-modal-section">
            <div className="ve-modal-section-hdr">
              <span className="field-label">Typed Parameter Inputs</span>
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() =>
                  setInputs((prev) => [
                    ...prev,
                    { name: `param${prev.length + 1}`, type: "int", defaultValue: "1" },
                  ])
                }
              >
                <Plus size={12} />
                <span>Add Input</span>
              </button>
            </div>
            <div className="ve-inputs-list">
              {inputs.map((row, idx) => (
                <div key={idx} className="ve-input-builder-row">
                  <input
                    type="text"
                    className="input mono"
                    placeholder="param_name"
                    value={row.name}
                    onChange={(e) =>
                      setInputs((prev) =>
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
                      setInputs((prev) =>
                        prev.map((r, j) =>
                          j === idx ? { ...r, type: e.target.value } : r
                        )
                      )
                    }
                  >
                    {INPUT_TYPES.map((t) => (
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
                      setInputs((prev) =>
                        prev.map((r, j) =>
                          j === idx ? { ...r, defaultValue: e.target.value } : r
                        )
                      )
                    }
                  />
                  <button
                    type="button"
                    className="btn btn-sm btn-danger"
                    onClick={() =>
                      setInputs((prev) => prev.filter((_, j) => j !== idx))
                    }
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>
          </div>

          {shape === "branch_node" && (
            <div className="field-group" style={{ marginTop: 12 }}>
              <label className="field-label">
                Branch Slots (comma-separated, e.g. then_steps, else_steps)
              </label>
              <input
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
              <label className="field-label">
                Lua Template (use <span className="mono">{`{input_name}`}</span> placeholders)
              </label>
              <div className="ve-placeholder-chips">
                {inputs
                  .filter((r) => r.name.trim())
                  .map((r) => (
                    <button
                      key={r.name}
                      type="button"
                      className="ve-chip-btn mono"
                      onClick={() =>
                        setLuaTemplate((prev) => `${prev}{${r.name.trim()}}`)
                      }
                    >
                      +{`{${r.name.trim()}}`}
                    </button>
                  ))}
              </div>
            </div>
            <textarea
              className="textarea mono"
              rows={3}
              value={luaTemplate}
              onChange={(e) => setLuaTemplate(e.target.value)}
              required
            />
          </div>

          {/* Optional Helper Module + Lua */}
          <div className="grid-2" style={{ marginTop: 12 }}>
            <div className="field-group">
              <label className="field-label">
                Helper Module (optional, e.g. mypack_lib.lua)
              </label>
              <input
                type="text"
                className="input mono"
                placeholder="roes_mantle.lua"
                value={helperModule}
                onChange={(e) => setHelperModule(e.target.value)}
              />
            </div>

            <div className="field-group">
              <label className="field-label">
                Reverse Patterns (optional, 1 Python regex per line)
              </label>
              <input
                type="text"
                className="input mono"
                placeholder="MyPack\.ApplyBuff\(\s*(?P<target>[^,]+),\s*(?P<amount>\d+)\s*\)"
                value={reversePatternsText}
                onChange={(e) => setReversePatternsText(e.target.value)}
              />
            </div>
          </div>

          {helperModule.trim() && (
            <div className="field-group" style={{ marginTop: 12 }}>
              <label className="field-label">
                Helper Lua Script Content (auto-saved to{" "}
                <span className="mono">scripts/{helperModule.trim()}</span>)
              </label>
              <textarea
                className="textarea mono"
                rows={4}
                placeholder={`MyPack = MyPack or {}\nfunction MyPack.ApplyBuff(c, amount)\n\t-- ...\nend`}
                value={helperLua}
                onChange={(e) => setHelperLua(e.target.value)}
              />
            </div>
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
                {submitting ? "Publishing Block..." : "Publish Custom Block"}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
