import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Blocks,
  ChevronDown,
  ChevronRight,
  Code2,
  Filter,
  GitBranch,
  Layers,
  Package,
  Plus,
  Search,
  Shield,
  Sparkles,
  Zap,
} from "lucide-react";
import type { BlockDescriptor } from "../../api/client";
import { useDebugMode } from "../../context/DebugModeContext";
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

type BuiltinGroupId =
  | "procedures"
  | "triggers"
  | "opt_restrictions"
  | "conditions"
  | "costs"
  | "targets_filters"
  | "actions"
  | "modifiers"
  | "branching"
  | "custom_lua";

type PaletteFilter = "all" | "packs" | BuiltinGroupId;

const FILTER_TABS: Array<{ id: PaletteFilter; label: string }> = [
  { id: "all", label: "All" },
  { id: "packs", label: "Pack Blocks" },
  { id: "procedures", label: "Procedures" },
  { id: "triggers", label: "Triggers" },
  { id: "opt_restrictions", label: "OPT / Locks" },
  { id: "conditions", label: "Conditions" },
  { id: "costs", label: "Costs" },
  { id: "targets_filters", label: "Targets & Filters" },
  { id: "actions", label: "Actions" },
  { id: "modifiers", label: "Modifiers" },
  { id: "branching", label: "Branching" },
  { id: "custom_lua", label: "Custom Lua" },
];

const BUILTIN_GROUPS: Array<{
  id: BuiltinGroupId;
  label: string;
  accent: string;
}> = [
  {
    id: "procedures",
    label: "Procedures & Extra Deck",
    accent: "#38bdf8",
  },
  {
    id: "triggers",
    label: "Triggers & Frameworks",
    accent: "#f59e0b",
  },
  {
    id: "opt_restrictions",
    label: "OPT & Restrictions",
    accent: "#fb7185",
  },
  {
    id: "conditions",
    label: "Conditions",
    accent: "#eab308",
  },
  {
    id: "costs",
    label: "Costs",
    accent: "#f97316",
  },
  {
    id: "targets_filters",
    label: "Targeting & Filter Nodes",
    accent: "#22d3ee",
  },
  {
    id: "actions",
    label: "Actions & Negation",
    accent: "#10b981",
  },
  {
    id: "modifiers",
    label: "Modifiers & Floodgates",
    accent: "#818cf8",
  },
  {
    id: "branching",
    label: "Branching & Conjunctions",
    accent: "#a855f7",
  },
  {
    id: "custom_lua",
    label: "Custom Lua",
    accent: "#f59e0b",
  },
];

function getBuiltinGroupId(blk: BlockDescriptor): BuiltinGroupId {
  const sid = blk.short_id || blk.block_id.replace(/^builtin:/, "");
  const semCat = String(
    (blk as { semantic_category?: unknown }).semantic_category || blk.category
  );

  if (sid.startsWith("proc_")) return "procedures";
  if (
    sid === "opt_hard" ||
    sid === "opt_soft" ||
    sid === "opd_once_per_duel" ||
    sid.startsWith("restrict_") ||
    sid === "chain_limit_neither_respond"
  ) {
    return "opt_restrictions";
  }
  if (
    sid === "raw_lua" ||
    sid === "cond_custom_lua" ||
    sid === "psct_fallback" ||
    semCat === "fallback"
  ) {
    return "custom_lua";
  }
  if (blk.category === "trigger") return "triggers";
  if (blk.category === "condition") return "conditions";
  if (blk.category === "cost") return "costs";
  if (blk.category === "target" || blk.category === "expression") {
    return "targets_filters";
  }
  if (blk.category === "branch") return "branching";
  if (blk.category === "modifier") return "modifiers";
  if (blk.category === "action") return "actions";
  return "custom_lua";
}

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
  const { debugMode } = useDebugMode();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<PaletteFilter>("all");
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>(
    {}
  );

  const toggleGroup = (groupKey: string) => {
    setCollapsedGroups((prev) => ({ ...prev, [groupKey]: !prev[groupKey] }));
  };

  const filteredBlocks = useMemo(() => {
    const q = query.trim().toLowerCase();
    return blocks.filter((b) => {
      const sid = b.short_id || b.block_id.replace(/^builtin:/, "");
      const semCat = String(
        (b as { semantic_category?: unknown }).semantic_category || b.category
      );
      if (!debugMode && (sid === "psct_fallback" || semCat === "fallback")) {
        return false;
      }

      const isPack = Boolean(b.source_pack && b.source_pack !== "builtin");
      if (filter === "packs" && !isPack) return false;
      if (filter !== "all" && filter !== "packs") {
        if (isPack) return false;
        if (getBuiltinGroupId(b) !== filter) return false;
      }

      if (!q) return true;
      const name = blockDisplayName(b).toLowerCase();
      const desc = String(b.description || "").toLowerCase();
      const pack = String(b.source_pack || "").toLowerCase();
      const bid = blockCanonicalId(b).toLowerCase();
      const cat = String(b.category || "").toLowerCase();
      const helper = String(
        (b as { helper_module?: unknown }).helper_module || ""
      ).toLowerCase();
      return (
        name.includes(q) ||
        desc.includes(q) ||
        pack.includes(q) ||
        bid.includes(q) ||
        cat.includes(q) ||
        helper.includes(q)
      );
    });
  }, [blocks, debugMode, filter, query]);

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

  const builtinGrouped = useMemo(() => {
    const byGroup = new Map<BuiltinGroupId, BlockDescriptor[]>();
    for (const g of BUILTIN_GROUPS) byGroup.set(g.id, []);
    for (const blk of filteredBlocks) {
      if (blk.source_pack && blk.source_pack !== "builtin") continue;
      const gid = getBuiltinGroupId(blk);
      const list = byGroup.get(gid) || [];
      list.push(blk);
      byGroup.set(gid, list);
    }
    return BUILTIN_GROUPS.map((grp) => ({
      ...grp,
      items: byGroup.get(grp.id) || [],
    })).filter((g) => g.items.length > 0);
  }, [filteredBlocks]);

  const renderBlockCard = (blk: BlockDescriptor) => {
    const name = blockDisplayName(blk);
    const sid = blk.short_id || blk.block_id.replace(/^builtin:/, "");
    const isPack = Boolean(blk.source_pack && blk.source_pack !== "builtin");
    const rawHelper = (blk as { helper_module?: unknown }).helper_module;
    const helper = typeof rawHelper === "string" && rawHelper ? rawHelper : "";
    const derived = isPack ? formatDerivedCredit(blk) : null;
    const semCat = String(
      (blk as { semantic_category?: unknown }).semantic_category || blk.category
    );

    let icon = <Blocks size={13} color="var(--accent-emerald)" />;
    if (sid === "psct_fallback" || semCat === "fallback") {
      icon = <AlertTriangle size={13} color="var(--accent-amber)" />;
    } else if (sid === "raw_lua" || sid === "cond_custom_lua") {
      icon = <Code2 size={13} color="var(--accent-amber)" />;
    } else if (sid.startsWith("filter_")) {
      icon = <Filter size={13} color="var(--accent-cyan)" />;
    } else if (blk.category === "trigger") {
      icon = <Zap size={13} color="var(--accent-amber)" />;
    } else if (blk.category === "branch") {
      icon = <GitBranch size={13} color="#a855f7" />;
    } else if (blk.category === "expression") {
      icon = <Layers size={13} color="var(--accent-cyan)" />;
    } else if (blk.category === "modifier") {
      icon = <Shield size={13} color="#818cf8" />;
    } else if (isPack) {
      icon = <Sparkles size={13} color="var(--accent-cyan)" />;
    }

    return (
      <button
        key={blockCanonicalId(blk)}
        type="button"
        className={`ve-palette-item ${isPack ? "is-pack" : ""} ${
          sid === "psct_fallback" ? "is-fallback-item" : ""
        }`}
        onClick={() => onInsertBlock(blk)}
        title={blk.description || `Insert ${name}`}
      >
        <div className="ve-palette-item-top">
          <span className="ve-palette-item-title">
            {icon}
            <span>{name}</span>
          </span>
          {debugMode && <span className="ve-palette-cat">{semCat}</span>}
        </div>
        {blk.description && (
          <div className="ve-palette-item-desc">{blk.description}</div>
        )}
        {debugMode && (derived || helper) && (
          <div className="ve-palette-item-badges">
            {derived && (
              <span className="badge badge-cyan" title="Derived Pack Block">
                {derived}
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

  const forceExpand = query.trim().length > 0 || filter !== "all";

  return (
    <aside className="ve-palette">
      <div className="ve-palette-head">
        <div className="ve-palette-title-row">
          <span className="ve-palette-title">Block Palette</span>
          <span className="badge">{filteredBlocks.length}</span>
        </div>
        {debugMode && (
          <div className="ve-palette-target-hint">
            Insert target: <span className="mono">{targetSummary}</span>
          </div>
        )}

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
            placeholder={
              debugMode
                ? "Search 150+ blocks, ROES, filters..."
                : "Search blocks, triggers, filters..."
            }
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

        {/* Subscribed & Workspace Custom Pack Blocks grouped by pack */}
        {packGroups.map(([packName, items]) => {
          const gKey = `pack:${packName}`;
          const isCollapsed = !forceExpand && Boolean(collapsedGroups[gKey]);
          return (
            <div key={packName} className="ve-palette-group">
              <button
                type="button"
                className="ve-palette-group-hdr ve-group-pack ve-group-toggle"
                onClick={() => toggleGroup(gKey)}
              >
                <span className="ve-group-hdr-left">
                  {isCollapsed ? (
                    <ChevronRight size={12} />
                  ) : (
                    <ChevronDown size={12} />
                  )}
                  <Package size={12} color="var(--accent-cyan)" />
                  <span>Pack: {packName}</span>
                </span>
                <span className="badge badge-cyan">{items.length}</span>
              </button>
              {!isCollapsed && (
                <div className="ve-palette-group-list">
                  {items.map((blk) => renderBlockCard(blk))}
                </div>
              )}
            </div>
          );
        })}

        {/* 10 Categorized Built-In Groups covering all 150 blocks */}
        {builtinGrouped.map((grp) => {
          const gKey = `builtin:${grp.id}`;
          const isCollapsed = !forceExpand && Boolean(collapsedGroups[gKey]);
          return (
            <div key={grp.id} className="ve-palette-group">
              <button
                type="button"
                className="ve-palette-group-hdr ve-group-toggle"
                onClick={() => toggleGroup(gKey)}
              >
                <span className="ve-group-hdr-left">
                  {isCollapsed ? (
                    <ChevronRight size={12} />
                  ) : (
                    <ChevronDown size={12} />
                  )}
                  <span
                    className="ve-group-dot"
                    style={{ background: grp.accent }}
                  />
                  <span>{grp.label}</span>
                </span>
                <span className="ve-group-count">{grp.items.length}</span>
              </button>
              {!isCollapsed && (
                <div className="ve-palette-group-list">
                  {grp.items.map((blk) => renderBlockCard(blk))}
                </div>
              )}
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
