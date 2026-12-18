import { useEffect, useMemo, useState } from "react";
import {
  BookOpen,
  Cpu,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Tag,
  Trash2,
} from "lucide-react";
import { studioApi, type MechanicsDescriptor } from "../../api/client";
import { FieldLabel } from "../../components/FieldLabel";
import { useDebugMode } from "../../context/DebugModeContext";

const CATEGORY_LABELS: Record<string, string> = {
  monster_subtype: "Monster Subtype",
  spell_sub_property: "Spell Sub-Property",
  trap_sub_property: "Trap Sub-Property",
  extra_deck_mechanic: "Extra Deck Mechanic",
};

export interface BlockRange {
  block_index?: number;
  start: number;
  end: number;
  size?: number;
  values?: number[];
}

export interface MechanicsEditorProps {
  packKey: string;
  mechanics: MechanicsDescriptor;
  allMechanicsByPack: Record<string, MechanicsDescriptor>;
  setcodeBlock?: BlockRange;
  counterBlock?: BlockRange;
  onMechanicsSaved: (next: MechanicsDescriptor) => void;
  onToast: (kind: "success" | "error" | "info", msg: string) => void;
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

function toHex4(n: number): string {
  return `0x${Math.max(0, n).toString(16).padStart(4, "0")}`;
}

function raceBitToValues(bit: number): {
  bit: number;
  system_id: number;
  hex: string;
  value: number;
} {
  const safeBit = Math.max(30, Math.min(52, Math.trunc(bit)));
  const big = 1n << BigInt(safeBit);
  return {
    bit: safeBit,
    system_id: 2500 + (safeBit - 30),
    hex: `0x${big.toString(16)}`,
    value: Number(big),
  };
}

function normalizeMechanics(
  mech: MechanicsDescriptor | undefined,
  packKey: string
): MechanicsDescriptor {
  const [cid, pid] = packKey.split("/");
  return {
    schema_version: 1,
    creator_id: mech?.creator_id || cid || "",
    pack_id: mech?.pack_id || pid || "",
    custom_types: Array.isArray(mech?.custom_types)
      ? mech.custom_types.map((item) => ({ ...item }))
      : [],
    custom_races: Array.isArray(mech?.custom_races)
      ? mech.custom_races.map((item) => ({ ...item }))
      : [],
    custom_counters: Array.isArray(mech?.custom_counters)
      ? mech.custom_counters.map((item) => ({ ...item }))
      : [],
    custom_setcodes: Array.isArray(mech?.custom_setcodes)
      ? mech.custom_setcodes.map((item) => ({ ...item }))
      : [],
    keywords: Array.isArray(mech?.keywords)
      ? mech.keywords.map((item) => ({ ...item }))
      : [],
  };
}

export function MechanicsEditor({
  packKey,
  mechanics,
  allMechanicsByPack,
  setcodeBlock,
  counterBlock,
  onMechanicsSaved,
  onToast,
}: MechanicsEditorProps) {
  const { debugMode } = useDebugMode();
  const [draft, setDraft] = useState<MechanicsDescriptor>(() =>
    normalizeMechanics(mechanics, packKey)
  );
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  // Add-item forms
  const [newTypeName, setNewTypeName] = useState("");
  const [newTypeCategory, setNewTypeCategory] = useState("monster_subtype");
  const [newTypeSetcode, setNewTypeSetcode] = useState("");
  const [newTypeLabel, setNewTypeLabel] = useState("");
  const [newTypeHelper, setNewTypeHelper] = useState("");
  const [newTypeRegister, setNewTypeRegister] = useState("");
  const [newTypeSummary, setNewTypeSummary] = useState("");

  const [newRaceName, setNewRaceName] = useState("");
  const [newRaceBit, setNewRaceBit] = useState<string>("");
  const [newRaceSummary, setNewRaceSummary] = useState("");

  const [newCounterName, setNewCounterName] = useState("");
  const [newCounterHex, setNewCounterHex] = useState("");
  const [newCounterSummary, setNewCounterSummary] = useState("");

  const [newSetcodeName, setNewSetcodeName] = useState("");
  const [newSetcodeHex, setNewSetcodeHex] = useState("");
  const [newSetcodeSummary, setNewSetcodeSummary] = useState("");

  const [newKeywordName, setNewKeywordName] = useState("");
  const [newKeywordHelper, setNewKeywordHelper] = useState("");
  const [newKeywordCall, setNewKeywordCall] = useState("");
  const [newKeywordSummary, setNewKeywordSummary] = useState("");

  useEffect(() => {
    setDraft(normalizeMechanics(mechanics, packKey));
    setDirty(false);
  }, [mechanics, packKey]);

  // Compute next free race bit (>= 30), setcode, and counter
  const suggestedRaceBit = useMemo(() => {
    const usedBits = new Set<number>();
    const collect = (list: Array<Record<string, unknown>>) => {
      for (const item of list) {
        const b = parseIntOrHex(item.bit ?? item.race_bit);
        if (b !== null && b >= 30) usedBits.add(b);
      }
    };
    collect(draft.custom_races);
    for (const other of Object.values(allMechanicsByPack)) {
      if (Array.isArray(other?.custom_races)) {
        collect(other.custom_races);
      }
    }
    for (let bit = 30; bit <= 52; bit += 1) {
      if (!usedBits.has(bit)) return bit;
    }
    return 30;
  }, [draft.custom_races, allMechanicsByPack]);

  const suggestedSetcode = useMemo(() => {
    const used = new Set<number>();
    for (const item of draft.custom_setcodes) {
      const v = parseIntOrHex(item.setcode ?? item.value ?? item.id);
      if (v !== null) used.add(v);
    }
    for (const item of draft.custom_types) {
      const v = parseIntOrHex(item.setcode ?? item.setcode_int);
      if (v !== null) used.add(v);
    }
    const start = setcodeBlock?.start ?? 0x8000;
    const end = setcodeBlock?.end ?? 0x8fff;
    for (let v = start; v <= end; v += 1) {
      if (!used.has(v)) return toHex4(v);
    }
    return toHex4(start);
  }, [draft.custom_setcodes, draft.custom_types, setcodeBlock]);

  const suggestedCounter = useMemo(() => {
    const used = new Set<number>();
    for (const item of draft.custom_counters) {
      const v = parseIntOrHex(item.counter ?? item.hex ?? item.value ?? item.id);
      if (v !== null) used.add(v);
    }
    const start = counterBlock?.start ?? 0x1e10;
    const end = counterBlock?.end ?? 0x1eff;
    for (let v = start; v <= end; v += 1) {
      if (!used.has(v)) return toHex4(v);
    }
    return toHex4(start);
  }, [draft.custom_counters, counterBlock]);

  const effectiveRaceBit = useMemo(() => {
    const parsed = parseIntOrHex(newRaceBit);
    return parsed !== null && parsed >= 30 && parsed <= 52
      ? parsed
      : suggestedRaceBit;
  }, [newRaceBit, suggestedRaceBit]);

  const racePreview = useMemo(
    () => raceBitToValues(effectiveRaceBit),
    [effectiveRaceBit]
  );

  const stringsConfPreview = useMemo(() => {
    const lines: string[] = [];
    for (const r of draft.custom_races) {
      const b = parseIntOrHex(r.bit ?? r.race_bit);
      const sysId =
        parseIntOrHex(r.system_id) ??
        (b !== null && b >= 30 ? 2500 + (b - 30) : null);
      const name = String(r.name || "").trim();
      if (sysId !== null && name) {
        lines.push(`!system ${sysId} ${name}`);
      }
    }
    for (const sc of draft.custom_setcodes) {
      const val = parseIntOrHex(sc.setcode ?? sc.value ?? sc.id);
      const name = String(sc.name || "").trim();
      if (val !== null && val > 0 && name) {
        lines.push(`!setname ${toHex4(val)} ${name}`);
      }
    }
    for (const ctr of draft.custom_counters) {
      const val = parseIntOrHex(ctr.counter ?? ctr.hex ?? ctr.value ?? ctr.id);
      const name = String(ctr.name || "").trim();
      if (val !== null && val >= 0 && name) {
        lines.push(`!counter ${toHex4(val)} ${name}`);
      }
    }
    return lines;
  }, [draft]);

  const handleSave = async (nextDraft?: MechanicsDescriptor) => {
    const payload = nextDraft ?? draft;
    setSaving(true);
    try {
      const res = await studioApi.saveMechanics(packKey, payload);
      setDraft(normalizeMechanics(res.mechanics, packKey));
      setDirty(false);
      onMechanicsSaved(res.mechanics);
      onToast(
        "success",
        "Saved mechanics & pack definitions! Card editor dropdowns & pills updated."
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error
          ? err.message
          : "Failed to save mechanics & pack definitions"
      );
    } finally {
      setSaving(false);
    }
  };

  const addCustomType = () => {
    const name = newTypeName.trim();
    if (!name) {
      onToast("error", "Enter a custom type name (e.g. Undying).");
      return;
    }
    const scHex = newTypeSetcode.trim() || suggestedSetcode;
    const scVal = parseIntOrHex(scHex);
    const entry: Record<string, unknown> = {
      name,
      category: newTypeCategory,
      setcode: scVal !== null ? toHex4(scVal) : scHex,
      setcode_int: scVal ?? 0,
      label: newTypeLabel.trim() || `[${name}]`,
      summary: newTypeSummary.trim(),
    };
    if (newTypeHelper.trim()) entry.helper_module = newTypeHelper.trim();
    if (newTypeRegister.trim()) entry.register_call = newTypeRegister.trim();

    const next: MechanicsDescriptor = {
      ...draft,
      custom_types: [...draft.custom_types, entry],
    };
    // Also ensure corresponding setcode exists if valid and not already listed
    if (scVal !== null && scVal > 0) {
      const hasSc = next.custom_setcodes.some(
        (s) => parseIntOrHex(s.setcode ?? s.value) === scVal
      );
      if (!hasSc) {
        next.custom_setcodes = [
          ...next.custom_setcodes,
          {
            name,
            setcode: toHex4(scVal),
            value: scVal,
            summary: `Custom type setcode for ${name} (${toHex4(scVal)}).`,
          },
        ];
      }
    }
    setDraft(next);
    setDirty(true);
    setNewTypeName("");
    setNewTypeSetcode("");
    setNewTypeLabel("");
    setNewTypeHelper("");
    setNewTypeRegister("");
    setNewTypeSummary("");
  };

  const addCustomRace = () => {
    const name = newRaceName.trim();
    if (!name) {
      onToast("error", "Enter a custom Monster Type name (e.g. Celestial).");
      return;
    }
    const info = raceBitToValues(effectiveRaceBit);
    const entry: Record<string, unknown> = {
      name,
      bit: info.bit,
      system_id: info.system_id,
      hex: info.hex,
      value: info.value,
      summary:
        newRaceSummary.trim() ||
        (debugMode
          ? `Custom Monster Type (bit ${info.bit}, !system ${info.system_id} ${name}).`
          : `Custom Monster Type: ${name}.`),
    };
    setDraft((prev) => ({
      ...prev,
      custom_races: [...prev.custom_races, entry],
    }));
    setDirty(true);
    setNewRaceName("");
    setNewRaceBit("");
    setNewRaceSummary("");
  };

  const addCustomCounter = () => {
    const name = newCounterName.trim();
    if (!name) {
      onToast("error", "Enter a counter name (e.g. Plague Counter).");
      return;
    }
    const rawHex = newCounterHex.trim() || suggestedCounter;
    const val = parseIntOrHex(rawHex);
    if (val === null || val < 0) {
      onToast("error", "Counter ID must be a valid hex or integer (e.g. 0x1e10).");
      return;
    }
    const hexStr = toHex4(val);
    const entry: Record<string, unknown> = {
      name,
      counter: hexStr,
      hex: hexStr,
      value: val,
      summary: newCounterSummary.trim() || `Global counter (${hexStr} / ${val}).`,
    };
    setDraft((prev) => ({
      ...prev,
      custom_counters: [...prev.custom_counters, entry],
    }));
    setDirty(true);
    setNewCounterName("");
    setNewCounterHex("");
    setNewCounterSummary("");
  };

  const addCustomSetcode = () => {
    const name = newSetcodeName.trim();
    if (!name) {
      onToast("error", "Enter a setcode / archetype name.");
      return;
    }
    const rawHex = newSetcodeHex.trim() || suggestedSetcode;
    const val = parseIntOrHex(rawHex);
    if (val === null || val <= 0 || val > 0xffff) {
      onToast("error", "Setcode must be between 0x0001 and 0xffff.");
      return;
    }
    const hexStr = toHex4(val);
    const entry: Record<string, unknown> = {
      name,
      setcode: hexStr,
      value: val,
      summary: newSetcodeSummary.trim() || `Custom archetype setcode (${hexStr}).`,
    };
    setDraft((prev) => ({
      ...prev,
      custom_setcodes: [...prev.custom_setcodes, entry],
    }));
    setDirty(true);
    setNewSetcodeName("");
    setNewSetcodeHex("");
    setNewSetcodeSummary("");
  };

  const addKeyword = () => {
    const name = newKeywordName.trim();
    if (!name) {
      onToast("error", "Enter a keyword name (e.g. Seal).");
      return;
    }
    const entry: Record<string, unknown> = {
      name,
      helper_module: newKeywordHelper.trim(),
      helper_call: newKeywordCall.trim(),
      summary: newKeywordSummary.trim(),
    };
    setDraft((prev) => ({
      ...prev,
      keywords: [...prev.keywords, entry],
    }));
    setDirty(true);
    setNewKeywordName("");
    setNewKeywordHelper("");
    setNewKeywordCall("");
    setNewKeywordSummary("");
  };

  const removeItem = (
    field:
      | "custom_types"
      | "custom_races"
      | "custom_counters"
      | "custom_setcodes"
      | "keywords",
    idx: number
  ) => {
    setDraft((prev) => ({
      ...prev,
      [field]: prev[field].filter((_, i) => i !== idx),
    }));
    setDirty(true);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      {/* Top Action Bar */}
      <div className="toolbar-strip" style={{ marginBottom: 0 }}>
        <div className="toolbar-group">
          <Cpu size={17} color="var(--accent-cyan)" />
          <div>
            <div style={{ fontWeight: 600, fontSize: 14 }}>
              Mechanics &amp; Pack Definitions
            </div>
            <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              Define off-card Custom Mechanics (keywords, abilities, and
              sub-properties shown in Card Info&apos;s Mechanics tab) separately
              from standard EDOPro Pack Definitions (Monster Types, Setcodes, and
              Counters).
            </div>
          </div>
        </div>
        <div className="toolbar-group">
          {dirty ? (
            <span className="badge badge-amber">Unsaved Changes</span>
          ) : (
            <span className="badge badge-emerald">Synced with Card Editor</span>
          )}
          <button
            type="button"
            className="btn btn-primary"
            disabled={saving}
            onClick={() => handleSave()}
          >
            {saving ? (
              <RefreshCw size={14} className="spin" />
            ) : (
              <Save size={14} />
            )}
            <span>{saving ? "Saving..." : "Save Mechanics & Definitions"}</span>
          </button>
        </div>
      </div>

      <div className="callout callout-cyan">
        <BookOpen size={16} style={{ flexShrink: 0 }} />
        <div style={{ fontSize: 12.5 }}>
          <strong>Custom Mechanics (Off-Card Rules Only):</strong> Entries under{" "}
          <em>Custom Card Abilities &amp; Sub-Properties</em> and{" "}
          <em>Custom Keywords</em> appear in a card&apos;s in-game{" "}
          <strong>Mechanics</strong> tab when referenced on that card and given an
          off-card rule explanation.{" "}
          <strong>Monster Types, Archetype Setcodes, and Counters</strong> live
          below in <em>Pack Definitions</em> and are never shown as Custom
          Mechanics.
        </div>
      </div>

      {/* 1. Custom Abilities & Sub-Properties */}
      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">
            <Sparkles size={16} color="var(--accent-amber)" />
            <span>Custom Card Abilities &amp; Sub-Properties (Custom Mechanics)</span>
            <span className="badge">{draft.custom_types.length}</span>
          </h3>
        </div>

        {draft.custom_types.length > 0 ? (
          <div className="list-stack" style={{ marginBottom: 14 }}>
            {draft.custom_types.map((item, idx) => (
              <div key={`${String(item.name)}-${idx}`} className="list-row">
                <div style={{ flex: "1 1 320px" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    <strong>{String(item.name || "Unnamed")}</strong>
                    {debugMode && item.setcode ? (
                      <span className="badge badge-cyan mono">
                        {String(item.setcode)}
                      </span>
                    ) : null}
                    {item.category ? (
                      <span className="badge">
                        {debugMode
                          ? String(item.category)
                          : CATEGORY_LABELS[String(item.category)] ||
                            String(item.category)}
                      </span>
                    ) : null}
                    {item.label ? (
                      <span className="mono" style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                        {String(item.label)}
                      </span>
                    ) : null}
                  </div>
                  {item.summary ? (
                    <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 4 }}>
                      {String(item.summary)}
                    </div>
                  ) : null}
                </div>
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={() => removeItem("custom_types", idx)}
                  aria-label={`Remove ${String(item.name)}`}
                >
                  <Trash2 size={13} />
                </button>
              </div>
            ))}
          </div>
        ) : (
          <p style={{ fontSize: 12.5, color: "var(--text-muted)", marginTop: 0 }}>
            No custom types yet (e.g. Undying, Transcendent, Mantle).
          </p>
        )}

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
            gap: 10,
            padding: 12,
            borderRadius: "var(--radius-md)",
            background: "var(--bg-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <div className="field-group">
            <FieldLabel
              label="Type Name"
              optional={false}
              tooltip="Name of the custom card ability, subtype, or mechanic (e.g. Undying)."
            />
            <input
              type="text"
              className="input"
              value={newTypeName}
              onChange={(e) => setNewTypeName(e.target.value)}
              placeholder="e.g. Undying"
            />
          </div>
          <div className="field-group">
            <FieldLabel
              label="Category"
              optional={false}
              tooltip="Which kind of card property this defines (Monster Subtype, Spell/Trap Sub-Property, or Extra Deck Mechanic)."
            />
            <select
              className="select"
              value={newTypeCategory}
              onChange={(e) => setNewTypeCategory(e.target.value)}
            >
              <option value="monster_subtype">Monster Subtype</option>
              <option value="spell_sub_property">Spell Sub-Property</option>
              <option value="trap_sub_property">Trap Sub-Property</option>
              <option value="extra_deck_mechanic">Extra Deck Mechanic</option>
            </select>
          </div>
          {debugMode ? (
            <div className="field-group">
              <FieldLabel
                label={`Setcode (Suggested: ${suggestedSetcode})`}
                optional={true}
                tooltip="Hexadecimal setcode value used to detect this custom type in scripts. Leave blank to auto-assign."
              />
              <input
                type="text"
                className="input mono"
                value={newTypeSetcode}
                onChange={(e) => setNewTypeSetcode(e.target.value)}
                placeholder={suggestedSetcode}
              />
            </div>
          ) : null}
          <div className="field-group">
            <FieldLabel
              label="Card Box Label"
              optional={true}
              tooltip="Bracketed label displayed on card frames (defaults to [Type Name] if left blank)."
            />
            <input
              type="text"
              className="input"
              value={newTypeLabel}
              onChange={(e) => setNewTypeLabel(e.target.value)}
              placeholder="[Psychic / Undying / Effect]"
            />
          </div>
          <div className="field-group">
            <FieldLabel
              label="Helper Lua Module"
              optional={true}
              tooltip="Optional shared Lua library filename (e.g. pack_lib.lua) if this custom type uses shared script helpers. Leave blank for standard or rules-only types."
            />
            <input
              type="text"
              className="input mono"
              value={newTypeHelper}
              onChange={(e) => setNewTypeHelper(e.target.value)}
              placeholder="optional_lib.lua"
            />
          </div>
          <div className="field-group">
            <FieldLabel
              label="Register Call"
              optional={true}
              tooltip="Optional Lua setup function called by cards using this type (e.g. PACK.RegisterUndying(c)). Leave blank if no shared helper library is used."
            />
            <input
              type="text"
              className="input mono"
              value={newTypeRegister}
              onChange={(e) => setNewTypeRegister(e.target.value)}
              placeholder="PACK.RegisterUndying(c)"
            />
          </div>
          <div className="field-group" style={{ gridColumn: "1 / -1" }}>
            <FieldLabel
              label="Rules Summary"
              optional={true}
              tooltip="Plain-English explanation shown in the card's in-game Mechanics tab."
            />
            <div className="inline-form">
              <input
                type="text"
                className="input input-grow"
                value={newTypeSummary}
                onChange={(e) => setNewTypeSummary(e.target.value)}
                placeholder="Describe how this custom card type works..."
              />
              <button
                type="button"
                className="btn btn-cyan"
                onClick={addCustomType}
              >
                <Plus size={14} />
                <span>Add Custom Type</span>
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* 2. Custom Keywords (Off-Card Rules) & Generated strings.conf Preview */}
      <div className={debugMode ? "grid-2" : undefined}>
        <section className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              <BookOpen size={16} color="var(--accent-cyan)" />
              <span>Custom Keywords (Off-Card Rules)</span>
              <span className="badge">{draft.keywords.length}</span>
            </h3>
          </div>

          {draft.keywords.length > 0 ? (
            <div className="list-stack" style={{ marginBottom: 12 }}>
              {draft.keywords.map((item, idx) => (
                <div key={`${String(item.name)}-${idx}`} className="list-row">
                  <div style={{ flex: "1 1 200px" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <strong>{String(item.name || "")}</strong>
                      {item.helper_call ? (
                        <span className="badge mono">{String(item.helper_call)}</span>
                      ) : null}
                    </div>
                    {item.summary ? (
                      <div style={{ fontSize: 11.5, color: "var(--text-secondary)", marginTop: 3 }}>
                        {String(item.summary)}
                      </div>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => removeItem("keywords", idx)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          ) : null}

          <div
            style={{
              display: "flex",
              flexDirection: "column",
              gap: 9,
              padding: 12,
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>
              <div className="field-group">
                <FieldLabel
                  label="Keyword"
                  optional={false}
                  tooltip="Short keyword name used in your card effect text (e.g. Seal)."
                />
                <input
                  type="text"
                  className="input"
                  value={newKeywordName}
                  onChange={(e) => setNewKeywordName(e.target.value)}
                  placeholder="Keyword (e.g. Seal)"
                />
              </div>
              <div className="field-group">
                <FieldLabel
                  label="Helper .lua"
                  optional={true}
                  tooltip="Optional shared Lua helper file implementing this keyword's effect logic. Leave blank for reminder/rules-only keywords."
                />
                <input
                  type="text"
                  className="input mono"
                  value={newKeywordHelper}
                  onChange={(e) => setNewKeywordHelper(e.target.value)}
                  placeholder="Helper .lua"
                />
              </div>
              <div className="field-group">
                <FieldLabel
                  label="Helper fn"
                  optional={true}
                  tooltip="Optional Lua function name called by card scripts for this keyword. Leave blank if no shared helper function is used."
                />
                <input
                  type="text"
                  className="input mono"
                  value={newKeywordCall}
                  onChange={(e) => setNewKeywordCall(e.target.value)}
                  placeholder="Helper fn"
                />
              </div>
            </div>
            <div className="field-group">
              <FieldLabel
                label="Off-Card Rules Text"
                optional={true}
                tooltip="Rule explanation shown in the card's in-game Mechanics tab when a card references this keyword."
              />
              <div className="inline-form">
                <input
                  type="text"
                  className="input input-grow"
                  value={newKeywordSummary}
                  onChange={(e) => setNewKeywordSummary(e.target.value)}
                  placeholder="Off-card rules text for this keyword..."
                />
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  onClick={addKeyword}
                >
                  <Plus size={13} />
                  <span>Add Keyword</span>
                </button>
              </div>
            </div>
          </div>
        </section>

        {debugMode ? (
          <section className="panel" style={{ marginTop: 0 }}>
            <div className="panel-header">
              <h3 className="panel-title">
                <Cpu size={16} color="var(--accent-emerald)" />
                <span>Generated strings.conf Preview</span>
              </h3>
            </div>
            <p style={{ marginTop: 0, fontSize: 12, color: "var(--text-secondary)" }}>
              Automatically compiled into your pack&apos;s <span className="mono">strings.conf</span> on
              Build, Local Refresh, and GitHub Release.
            </p>
            <pre
              className="mono"
              style={{
                margin: 0,
                padding: 12,
                borderRadius: "var(--radius-sm)",
                background: "var(--bg-input)",
                border: "1px solid var(--border-subtle)",
                fontSize: 12,
                color: "var(--accent-cyan)",
                minHeight: 110,
                overflowX: "auto",
              }}
            >
              {stringsConfPreview.length > 0
                ? `# EDOPro Custom Studio generated strings\n${stringsConfPreview.join("\n")}`
                : "# No custom Monster Types, setcodes, or counters defined yet."}
            </pre>
          </section>
        ) : null}
      </div>

      <div style={{ marginTop: 4 }}>
        <h2 style={{ margin: "0 0 4px", fontSize: 15, fontWeight: 600 }}>
          {debugMode
            ? "Pack Definitions (strings.conf & Card Editor Identifiers)"
            : "Pack Definitions (Card Editor Identifiers)"}
        </h2>
        <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
          Standard Yu-Gi-Oh!/EDOPro identifiers used by cards and filters — these do
          not define off-card rules and are not listed in the in-game Custom
          Mechanics section.
        </p>
      </div>

      {/* 3. Custom Monster Types (bit >= 30) */}
      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">
            <Cpu size={16} color="var(--accent-cyan)" />
            <span>
              {debugMode
                ? "Custom Monster Types (Bit ≥ 30)"
                : "Custom Monster Types"}
            </span>
            <span className="badge">{draft.custom_races.length}</span>
          </h3>
          {debugMode ? (
            <span className="badge badge-cyan mono">
              Next Auto Bit: {suggestedRaceBit} · !system {2500 + (suggestedRaceBit - 30)}
            </span>
          ) : null}
        </div>

        {draft.custom_races.length > 0 ? (
          <div className="list-stack" style={{ marginBottom: 14 }}>
            {draft.custom_races.map((item, idx) => {
              const bit = parseIntOrHex(item.bit ?? item.race_bit) ?? 30;
              const sysId =
                parseIntOrHex(item.system_id) ?? 2500 + (bit - 30);
              return (
                <div key={`${String(item.name)}-${idx}`} className="list-row">
                  <div style={{ flex: "1 1 320px" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <strong>{String(item.name || "Custom Monster Type")}</strong>
                      {debugMode ? (
                        <>
                          <span className="badge badge-cyan mono">Bit {bit}</span>
                          <span className="badge badge-emerald mono">
                            !system {sysId}
                          </span>
                          {item.hex ? (
                            <span className="badge mono">{String(item.hex)}</span>
                          ) : null}
                        </>
                      ) : null}
                    </div>
                    {item.summary ? (
                      <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 4 }}>
                        {String(item.summary)}
                      </div>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => removeItem("custom_races", idx)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              );
            })}
          </div>
        ) : null}

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: 10,
            padding: 12,
            borderRadius: "var(--radius-md)",
            background: "var(--bg-elevated)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          <div className="field-group">
            <FieldLabel
              label="Monster Type Name"
              optional={false}
              tooltip="Custom Monster Type name selectable in the Card Editor (e.g. Celestial)."
            />
            <input
              type="text"
              className="input"
              value={newRaceName}
              onChange={(e) => setNewRaceName(e.target.value)}
              placeholder="e.g. Celestial"
            />
          </div>
          {debugMode ? (
            <>
              <div className="field-group">
                <FieldLabel
                  label={`Monster Type Bit (30–52, auto ${suggestedRaceBit})`}
                  optional={true}
                  tooltip="Bit position (30–52) in the 64-bit race bitmask. Leave blank to auto-allocate."
                />
                <input
                  type="number"
                  min={30}
                  max={52}
                  className="input mono"
                  value={newRaceBit}
                  onChange={(e) => setNewRaceBit(e.target.value)}
                  placeholder={String(suggestedRaceBit)}
                />
              </div>
              <div className="field-group">
                <FieldLabel
                  label="Allocated !system ID & Hex"
                  optional={false}
                  tooltip="Automatically calculated strings.conf !system ID and bitmask hex value."
                />
                <div className="code-box" style={{ padding: "7px 10px" }}>
                  <span>
                    !system {racePreview.system_id} · {racePreview.hex}
                  </span>
                </div>
              </div>
            </>
          ) : null}
          <div className="field-group" style={{ gridColumn: "1 / -1" }}>
            <FieldLabel
              label="Note"
              optional={true}
              tooltip="Optional note describing this custom Monster Type."
            />
            <div className="inline-form">
              <input
                type="text"
                className="input input-grow"
                value={newRaceSummary}
                onChange={(e) => setNewRaceSummary(e.target.value)}
                placeholder={
                  debugMode
                    ? `Custom Monster Type (bit ${racePreview.bit}, !system ${racePreview.system_id})`
                    : "Optional note for this custom Monster Type..."
                }
              />
              <button
                type="button"
                className="btn btn-cyan"
                onClick={addCustomRace}
              >
                <Plus size={14} />
                <span>Add Monster Type</span>
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* 4. Archetypes / Setcodes & Custom Counters side-by-side */}
      <div className="grid-2">
        {/* Custom Setcodes */}
        <section className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              <Tag size={16} color="var(--accent-amber)" />
              <span>Archetypes &amp; Setcodes</span>
              <span className="badge">{draft.custom_setcodes.length}</span>
            </h3>
            {debugMode && setcodeBlock ? (
              <span className="badge mono">
                Block {toHex4(setcodeBlock.start)}..{toHex4(setcodeBlock.end)}
              </span>
            ) : null}
          </div>

          {draft.custom_setcodes.length > 0 ? (
            <div className="list-stack" style={{ marginBottom: 12 }}>
              {draft.custom_setcodes.map((item, idx) => (
                <div key={`${String(item.name)}-${idx}`} className="list-row">
                  <div>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <strong>{String(item.name || "")}</strong>
                      {debugMode ? (
                        <span className="badge badge-amber mono">
                          {String(item.setcode || toHex4(Number(item.value || 0)))}
                        </span>
                      ) : null}
                    </div>
                    {item.summary ? (
                      <div style={{ fontSize: 11.5, color: "var(--text-secondary)", marginTop: 3 }}>
                        {String(item.summary)}
                      </div>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => removeItem("custom_setcodes", idx)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          ) : null}

          <div
            style={{
              display: "flex",
              flexDirection: "column",
              gap: 9,
              padding: 12,
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <div
              style={{
                display: "grid",
                gridTemplateColumns: debugMode ? "1fr 120px" : "1fr",
                gap: 8,
              }}
            >
              <div className="field-group">
                <FieldLabel
                  label="Archetype / Setcode Name"
                  optional={false}
                  tooltip="Archetype name cards can belong to and reference in effects (e.g. Apocalyptic)."
                />
                <input
                  type="text"
                  className="input"
                  value={newSetcodeName}
                  onChange={(e) => setNewSetcodeName(e.target.value)}
                  placeholder="e.g. Apocalyptic"
                />
              </div>
              {debugMode ? (
                <div className="field-group">
                  <FieldLabel
                    label={`Hex (${suggestedSetcode})`}
                    optional={true}
                    tooltip="Optional hexadecimal setcode ID within your reserved block. Leave blank to auto-assign."
                  />
                  <input
                    type="text"
                    className="input mono"
                    value={newSetcodeHex}
                    onChange={(e) => setNewSetcodeHex(e.target.value)}
                    placeholder={suggestedSetcode}
                  />
                </div>
              ) : null}
            </div>
            <div className="field-group">
              <FieldLabel
                label="Archetype Note"
                optional={true}
                tooltip="Optional note describing this archetype."
              />
              <div className="inline-form">
                <input
                  type="text"
                  className="input input-grow"
                  value={newSetcodeSummary}
                  onChange={(e) => setNewSetcodeSummary(e.target.value)}
                  placeholder="Optional archetype note..."
                />
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  onClick={addCustomSetcode}
                >
                  <Plus size={13} />
                  <span>Add Setcode</span>
                </button>
              </div>
            </div>
          </div>
        </section>

        {/* Custom Counters */}
        <section className="panel" style={{ marginTop: 0 }}>
          <div className="panel-header">
            <h3 className="panel-title">
              <Sparkles size={16} color="var(--accent-emerald)" />
              <span>Custom Counters</span>
              <span className="badge">{draft.custom_counters.length}</span>
            </h3>
            {debugMode && counterBlock ? (
              <span className="badge mono">
                Block {toHex4(counterBlock.start)}..{toHex4(counterBlock.end)}
              </span>
            ) : null}
          </div>

          {draft.custom_counters.length > 0 ? (
            <div className="list-stack" style={{ marginBottom: 12 }}>
              {draft.custom_counters.map((item, idx) => (
                <div key={`${String(item.name)}-${idx}`} className="list-row">
                  <div>
                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <strong>{String(item.name || "")}</strong>
                      {debugMode ? (
                        <span className="badge badge-emerald mono">
                          {String(item.counter || item.hex || toHex4(Number(item.value || 0)))}
                        </span>
                      ) : null}
                    </div>
                    {item.summary ? (
                      <div style={{ fontSize: 11.5, color: "var(--text-secondary)", marginTop: 3 }}>
                        {String(item.summary)}
                      </div>
                    ) : null}
                  </div>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    onClick={() => removeItem("custom_counters", idx)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          ) : null}

          <div
            style={{
              display: "flex",
              flexDirection: "column",
              gap: 9,
              padding: 12,
              borderRadius: "var(--radius-md)",
              background: "var(--bg-elevated)",
              border: "1px solid var(--border-subtle)",
            }}
          >
            <div
              style={{
                display: "grid",
                gridTemplateColumns: debugMode ? "1fr 120px" : "1fr",
                gap: 8,
              }}
            >
              <div className="field-group">
                <FieldLabel
                  label="Counter Name"
                  optional={false}
                  tooltip="Display name for a custom card counter (e.g. Plague Counter)."
                />
                <input
                  type="text"
                  className="input"
                  value={newCounterName}
                  onChange={(e) => setNewCounterName(e.target.value)}
                  placeholder="e.g. Plague Counter"
                />
              </div>
              {debugMode ? (
                <div className="field-group">
                  <FieldLabel
                    label={`Hex (${suggestedCounter})`}
                    optional={true}
                    tooltip="Optional hexadecimal counter ID within your reserved block. Leave blank to auto-assign."
                  />
                  <input
                    type="text"
                    className="input mono"
                    value={newCounterHex}
                    onChange={(e) => setNewCounterHex(e.target.value)}
                    placeholder={suggestedCounter}
                  />
                </div>
              ) : null}
            </div>
            <div className="field-group">
              <FieldLabel
                label="Counter Note"
                optional={true}
                tooltip="Optional note describing this custom counter."
              />
              <div className="inline-form">
                <input
                  type="text"
                  className="input input-grow"
                  value={newCounterSummary}
                  onChange={(e) => setNewCounterSummary(e.target.value)}
                  placeholder="Optional counter note..."
                />
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  onClick={addCustomCounter}
                >
                  <Plus size={13} />
                  <span>Add Counter</span>
                </button>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
