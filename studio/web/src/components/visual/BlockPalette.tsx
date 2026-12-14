import { useMemo, useState } from "react";
import {
  Blocks,
  Code2,
  GitBranch,
  Layers,
  Package,
  Plus,
  Search,
  Sparkles,
  Zap,
} from "lucide-react";
import type { BlockDescriptor } from "../../api/client";
import {
  blockCanonicalId,
  blockDisplayName,
  type ActiveInsertionTarget,
} from "./HybridCanvas";

interface BlockPaletteProps {
  blocks: BlockDescriptor[];
  activeTarget: ActiveInsertionTarget;
  onInsertBlock: (blk: BlockDescriptor) => void;
  onAddEffectPipeline: () => void;
  onOpenCustomBlockModal: () => void;
  loading?: boolean;
}

type PaletteFilter =
  | "all"
  | "trigger"
  | "condition"
  | "cost"
  | "target"
  | "action"
  | "branch_expr"
  | "packs";

const FILTER_TABS: Array<{ id: PaletteFilter; label: string }> = [
  { id: "all", label: "All" },
  { id: "packs", label: "Pack Blocks" },
  { id: "trigger", label: "Triggers" },
  { id: "condition", label: "Conditions" },
  { id: "cost", label: "Costs" },
  { id: "target", label: "Targets" },
  { id: "action", label: "Actions" },
  { id: "branch_expr", label: "Branch / Wires" },
];

const BUILTIN_GROUPS: Array<{
  id: string;
  label: string;
  categories: string[];
  accent: string;
}> = [
  {
    id: "trigger",
    label: "PSCT Triggers & Frameworks",
    categories: ["trigger"],
    accent: "#f59e0b",
  },
  {
    id: "condition",
    label: "Conditions",
    categories: ["condition"],
    accent: "#eab308",
  },
  {
    id: "cost",
    label: "Costs",
    categories: ["cost"],
    accent: "#f97316",
  },
  {
    id: "target",
    label: "Targets",
    categories: ["target"],
    accent: "#22d3ee",
  },
  {
    id: "action",
    label: "Actions & Modifiers",
    categories: ["action", "modifier"],
    accent: "#10b981",
  },
  {
    id: "branch",
    label: "Branching, Value Wires & Escape Hatch",
    categories: ["branch", "expression", "custom_mechanic"],
    accent: "#a855f7",
  },
];

function formatDerivedCredit(blk: BlockDescriptor): string | null {
  const raw = (blk as { derived_from?: unknown }).derived_from;
  if (typeof raw === "string" && raw.trim()) return raw.trim();
  if (raw && typeof raw === "object") {
    const obj = raw as Record<string, unknown>;
    const pid = typeof obj.pack_id === "string" ? obj.pack_id : "";
    const bid = typeof obj.block_id === "string" ? obj.block_id : "";
    if (pid && bid) return `${pid} → ${bid}`;
    if (pid) return pid;
  }
  if (blk.source_pack && blk.source_pack !== "builtin") {
    return `${blk.source_pack} → ${blk.short_id || blk.block_id}`;
  }
  return null;
}

export function BlockPalette({
  blocks,
  activeTarget,
  onInsertBlock,
  onAddEffectPipeline,
  onOpenCustomBlockModal,
  loading = false,
}: BlockPaletteProps): JSX.Element {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<PaletteFilter>("all");

  const filteredBlocks = useMemo(() => {
    const q = query.trim().toLowerCase();
    return blocks.filter((b) => {
      const isPack = Boolean(b.source_pack && b.source_pack !== "builtin");
      if (filter === "packs" && !isPack) return false;
      if (
        filter === "trigger" ||
        filter === "condition" ||
        filter === "cost" ||
        filter === "target"
      ) {
        if (b.category !== filter) return false;
      }
      if (filter === "action") {
        if (b.category !== "action" && b.category !== "modifier") return false;
      }
      if (filter === "branch_expr") {
        if (
          b.category !== "branch" &&
          b.category !== "expression" &&
          b.category !== "custom_mechanic"
        ) {
          return false;
        }
      }

      if (!q) return true;
      const name = blockDisplayName(b).toLowerCase();
      const desc = String(b.description || "").toLowerCase();
      const pack = String(b.source_pack || "").toLowerCase();
      const bid = blockCanonicalId(b).toLowerCase();
      const helper = String(
        (b as { helper_module?: unknown }).helper_module || ""
      ).toLowerCase();
      return (
        name.includes(q) ||
        desc.includes(q) ||
        pack.includes(q) ||
        bid.includes(q) ||
        helper.includes(q)
      );
    });
  }, [blocks, filter, query]);

  const packGroups = useMemo(() => {
    const map = new Map<string, BlockDescriptor[]>();
    for (const blk of filteredBlocks) {
      if (!blk.source_pack || blk.source_pack === "builtin") continue;
      const list = map.get(blk.source_pack) || [];
      list.push(blk);
      map.set(blk.source_pack, list);
    }
    return Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
  }, [filteredBlocks]);

  const builtinBlocks = useMemo(
    () =>
      filteredBlocks.filter(
        (b) => !b.source_pack || b.source_pack === "builtin"
      ),
    [filteredBlocks]
  );

  const renderBlockCard = (blk: BlockDescriptor) => {
    const name = blockDisplayName(blk);
    const isPack = Boolean(blk.source_pack && blk.source_pack !== "builtin");
    const rawHelper = (blk as { helper_module?: unknown }).helper_module;
    const helper = typeof rawHelper === "string" && rawHelper ? rawHelper : "";
    const derived = isPack ? formatDerivedCredit(blk) : null;

    let icon = <Blocks size={13} color="var(--accent-emerald)" />;
    if (blk.category === "trigger") icon = <Zap size={13} color="var(--accent-amber)" />;
    else if (blk.category === "branch") icon = <GitBranch size={13} color="var(--accent-cyan)" />;
    else if (blk.category === "expression") icon = <Layers size={13} color="#a855f7" />;
    else if (blk.short_id === "raw_lua" || blk.short_id === "cond_custom_lua")
      icon = <Code2 size={13} color="var(--accent-amber)" />;
    else if (isPack) icon = <Sparkles size={13} color="var(--accent-cyan)" />;

    return (
      <button
        key={blockCanonicalId(blk)}
        type="button"
        className={`ve-palette-item ${isPack ? "is-pack" : ""}`}
        onClick={() => onInsertBlock(blk)}
        title={blk.description || `Insert ${name}`}
      >
        <div className="ve-palette-item-top">
          <span className="ve-palette-item-title">
            {icon}
            <span>{name}</span>
          </span>
          <span className="ve-palette-cat">{blk.category}</span>
        </div>
        {blk.description && (
          <div className="ve-palette-item-desc">{blk.description}</div>
        )}
        {(derived || helper) && (
          <div className="ve-palette-item-badges">
            {derived && (
              <span className="badge badge-cyan" title="Derived Pack Block">
                Derived: {derived}
              </span>
            )}
            {helper && <span className="badge">{helper}</span>}
          </div>
        )}
      </button>
    );
  };

  const targetSummary = activeTarget.branchPath?.length
    ? `Effect ${activeTarget.effectIndex + 1} → ${activeTarget.lane} → branch`
    : `Effect ${activeTarget.effectIndex + 1} → ${activeTarget.lane}`;

  return (
    <aside className="ve-palette">
      <div className="ve-palette-head">
        <div className="ve-palette-title-row">
          <span className="ve-palette-title">Block Palette</span>
          <span className="badge">{filteredBlocks.length}</span>
        </div>
        <div className="ve-palette-target-hint">
          Insert target: <span className="mono">{targetSummary}</span>
        </div>

        <div className="ve-palette-quick-actions">
          <button
            type="button"
            className="btn btn-sm btn-cyan"
            onClick={onAddEffectPipeline}
          >
            <Plus size={12} />
            <span>Add Effect Pipeline</span>
          </button>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={onOpenCustomBlockModal}
          >
            <Sparkles size={12} />
            <span>New Block</span>
          </button>
        </div>

        <div className="ve-search-wrap">
          <Search size={13} className="ve-search-icon" />
          <input
            type="text"
            className="input ve-search-input"
            placeholder="Search blocks, ROES, helpers..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        <div className="ve-filter-pills">
          {FILTER_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              className={`ve-filter-pill ${filter === tab.id ? "is-active" : ""}`}
              onClick={() => setFilter(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      <div className="ve-palette-scroll">
        {loading && blocks.length === 0 ? (
          <div className="ve-palette-empty">Loading block registry...</div>
        ) : null}

        {/* Published Custom Pack Blocks grouped by pack */}
        {packGroups.map(([packName, items]) => (
          <div key={packName} className="ve-palette-group">
            <div className="ve-palette-group-hdr ve-group-pack">
              <span className="ve-group-hdr-left">
                <Package size={12} color="var(--accent-cyan)" />
                <span>Pack: {packName}</span>
              </span>
              <span className="badge badge-cyan">{items.length}</span>
            </div>
            <div className="ve-palette-group-list">
              {items.map((blk) => renderBlockCard(blk))}
            </div>
          </div>
        ))}

        {/* Built-in Scratch + Blender Groups */}
        {BUILTIN_GROUPS.map((grp) => {
          const items = builtinBlocks.filter((b) =>
            grp.categories.includes(b.category)
          );
          if (items.length === 0) return null;
          return (
            <div key={grp.id} className="ve-palette-group">
              <div className="ve-palette-group-hdr">
                <span className="ve-group-hdr-left">
                  <span
                    className="ve-group-dot"
                    style={{ background: grp.accent }}
                  />
                  <span>{grp.label}</span>
                </span>
                <span className="ve-group-count">{items.length}</span>
              </div>
              <div className="ve-palette-group-list">
                {items.map((blk) => renderBlockCard(blk))}
              </div>
            </div>
          );
        })}

        {!loading && filteredBlocks.length === 0 && (
          <div className="ve-palette-empty">
            No blocks match "{query}". Try clearing filters or create a custom
            mechanic block!
          </div>
        )}
      </div>
    </aside>
  );
}
