import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  CopyPlus,
  Database,
  Layers,
  Library,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import {
  ApiError,
  studioApi,
  type OfficialCardCoverage,
  type OfficialCardInspection,
  type OfficialCardSummary,
  type OfficialCloneResponse,
  type WorkspacePackSummary,
} from "../../api/client";
import { createArtErrorHandler, useArtUrl } from "../../api/useArtUrl";
import { useDebugMode } from "../../context/DebugModeContext";
import { FieldLabel } from "../FieldLabel";

export interface OfficialCardExplorerModalProps {
  open: boolean;
  workspacePacks: WorkspacePackSummary[];
  activeWorkspaceKey?: string;
  onClose: () => void;
  onInspect: (inspection: OfficialCardInspection) => void;
  onCloned: (cloneResult: OfficialCloneResponse) => void | Promise<void>;
  onToast?: (kind: "success" | "error" | "info", msg: string) => void;
}

const CARD_TYPE_FILTERS: Array<{ value: string; label: string }> = [
  { value: "all", label: "All" },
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

function formatFrameLabel(typeVal: number): string {
  if ((typeVal & 0x2) !== 0) {
    if ((typeVal & 0x10000) !== 0) return "Quick-Play Spell";
    if ((typeVal & 0x40000) !== 0) return "Equip Spell";
    if ((typeVal & 0x80000) !== 0) return "Field Spell";
    if ((typeVal & 0x20000) !== 0) return "Continuous Spell";
    if ((typeVal & 0x80) !== 0) return "Ritual Spell";
    return "Normal Spell";
  }
  if ((typeVal & 0x4) !== 0) {
    if ((typeVal & 0x100000) !== 0) return "Counter Trap";
    if ((typeVal & 0x20000) !== 0) return "Continuous Trap";
    return "Normal Trap";
  }
  const parts: string[] = [];
  if ((typeVal & 0x40) !== 0) parts.push("Fusion");
  if ((typeVal & 0x80) !== 0) parts.push("Ritual");
  if ((typeVal & 0x2000) !== 0) parts.push("Synchro");
  if ((typeVal & 0x800000) !== 0) parts.push("Xyz");
  if ((typeVal & 0x4000000) !== 0) parts.push("Link");
  if ((typeVal & 0x1000000) !== 0) parts.push("Pendulum");
  if ((typeVal & 0x1000) !== 0) parts.push("Tuner");
  if ((typeVal & 0x20) !== 0) parts.push("Effect");
  else if ((typeVal & 0x10) !== 0) parts.push("Normal");
  return parts.length > 0 ? `${parts.join(" ")} Monster` : "Monster";
}

function formatAtkDef(val: number): string {
  return val < 0 ? "?" : String(val);
}

function formatCardQuickStats(card: OfficialCardSummary): string {
  const frame = formatFrameLabel(card.type);
  const isMonster = (card.type & 0x1) !== 0;
  if (!isMonster) return frame;

  const isLink = (card.type & 0x4000000) !== 0;
  const isXyz = (card.type & 0x800000) !== 0;
  const attr = ATTRIBUTE_LABELS[card.attribute] || "";
  const race = RACE_LABELS[card.race] || "";
  const lvLabel = isLink
    ? `Link-${card.level}`
    : isXyz
    ? `Rank ${card.level}`
    : `Lv ${card.level}`;
  const stats = isLink
    ? `${formatAtkDef(card.atk)} ATK`
    : `${formatAtkDef(card.atk)}/${formatAtkDef(card.def)}`;
  const pieces = [frame, attr, race, lvLabel, stats].filter(Boolean);
  return pieces.join(" · ");
}

function getCoverageSummary(
  coverage: OfficialCardCoverage,
  hasScript: boolean
): {
  tone: "emerald" | "amber" | "cyan" | "muted";
  label: string;
  detail: string;
} {
  if (coverage.is_fully_visual) {
    return {
      tone: "emerald",
      label: "100% Visual Blocks",
      detail: `${coverage.preset_steps}/${coverage.total_steps} preset steps`,
    };
  }
  if (!hasScript && coverage.total_steps === 0) {
    return {
      tone: "muted",
      label: "Normal / No Script",
      detail: "No Lua script required",
    };
  }
  const issues: string[] = [];
  if (coverage.raw_lua_count > 0) {
    issues.push(`${coverage.raw_lua_count} raw Lua`);
  }
  if (coverage.custom_cond_count > 0) {
    issues.push(`${coverage.custom_cond_count} custom cond`);
  }
  if (coverage.psct_fallback_count > 0) {
    issues.push(`${coverage.psct_fallback_count} fallback`);
  }
  return {
    tone: coverage.visual_coverage_pct >= 75 ? "cyan" : "amber",
    label: `${coverage.visual_coverage_pct}% Visual Blocks`,
    detail:
      issues.length > 0
        ? issues.join(" · ")
        : `${coverage.preset_steps}/${coverage.total_steps} steps`,
  };
}

function OfficialCardArtThumb({
  passcode,
  name,
  width = 58,
  height = 84,
}: {
  passcode: number;
  name: string;
  width?: number;
  height?: number;
}) {
  const src = useArtUrl(null, passcode, { fallback: true });
  const handleError = createArtErrorHandler({ officialCode: passcode });
  return (
    <img
      src={src}
      alt={name}
      onError={handleError}
      style={{
        width,
        height,
        objectFit: "cover",
        borderRadius: 4,
        border: "1px solid var(--border-strong)",
        background: "var(--bg-input)",
        flexShrink: 0,
      }}
    />
  );
}

export function OfficialCardExplorerModal({
  open,
  workspacePacks,
  activeWorkspaceKey,
  onClose,
  onInspect,
  onCloned,
  onToast,
}: OfficialCardExplorerModalProps): JSX.Element | null {
  const { debugMode } = useDebugMode();
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [cardType, setCardType] = useState("all");
  const [staplesOnly, setStaplesOnly] = useState(false);

  const [available, setAvailable] = useState<boolean>(true);
  const [cdbPath, setCdbPath] = useState<string | null>(null);
  const [total, setTotal] = useState<number>(0);
  const [items, setItems] = useState<OfficialCardSummary[]>([]);
  const [staples, setStaples] = useState<OfficialCardSummary[]>([]);
  const [searching, setSearching] = useState<boolean>(false);
  const [loadingMore, setLoadingMore] = useState<boolean>(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  const [selectedPasscode, setSelectedPasscode] = useState<number | null>(null);
  const [inspection, setInspection] = useState<OfficialCardInspection | null>(
    null
  );
  const [inspecting, setInspecting] = useState<boolean>(false);
  const [inspectError, setInspectError] = useState<string | null>(null);

  const defaultPackKey = useMemo(() => {
    if (
      activeWorkspaceKey &&
      workspacePacks.some((wp) => wp.pack_key === activeWorkspaceKey)
    ) {
      return activeWorkspaceKey;
    }
    return workspacePacks[0]?.pack_key || "";
  }, [activeWorkspaceKey, workspacePacks]);

  const [targetWorkspaceKey, setTargetWorkspaceKey] =
    useState<string>(defaultPackKey);
  const [customName, setCustomName] = useState<string>("");
  const [cloning, setCloning] = useState<boolean>(false);

  const searchEpochRef = useRef<number>(0);
  const inspectEpochRef = useRef<number>(0);
  const selectedPasscodeRef = useRef<number | null>(null);
  selectedPasscodeRef.current = selectedPasscode;

  useEffect(() => {
    if (defaultPackKey) {
      setTargetWorkspaceKey((prev) =>
        prev && workspacePacks.some((wp) => wp.pack_key === prev)
          ? prev
          : defaultPackKey
      );
    } else {
      setTargetWorkspaceKey("");
    }
  }, [defaultPackKey, workspacePacks]);

  // Debounce search query by ~250ms
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(query);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  const loadInspection = useCallback(async (passcode: number) => {
    setSelectedPasscode(passcode);
    setInspecting(true);
    setInspectError(null);
    const epoch = ++inspectEpochRef.current;
    try {
      const res = await studioApi.inspectOfficialCard(passcode);
      if (epoch !== inspectEpochRef.current) return;
      setInspection(res);
      setCustomName("");
    } catch (err) {
      if (epoch !== inspectEpochRef.current) return;
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
          ? err.message
          : "Failed to inspect official card";
      setInspectError(msg);
      setInspection(null);
    } finally {
      if (epoch === inspectEpochRef.current) {
        setInspecting(false);
      }
    }
  }, []);

  const fetchCards = useCallback(
    async (opts: { offset: number; append: boolean }) => {
      const epoch = ++searchEpochRef.current;
      if (opts.append) {
        setLoadingMore(true);
      } else {
        setSearching(true);
      }
      setSearchError(null);
      try {
        const res = await studioApi.searchOfficialCards({
          query: debouncedQuery,
          card_type: cardType,
          limit: 40,
          offset: opts.offset,
          staples_only: staplesOnly,
        });
        if (epoch !== searchEpochRef.current) return;

        setAvailable(Boolean(res.available));
        setCdbPath(res.cdb_path || null);
        setTotal(res.total || 0);
        if (Array.isArray(res.staples) && res.staples.length > 0) {
          setStaples(res.staples);
        }

        const nextItems = res.items || [];
        setItems((prev) => (opts.append ? [...prev, ...nextItems] : nextItems));

        if (!opts.append && res.available) {
          const currentSelected = selectedPasscodeRef.current;
          const hasCurrent =
            currentSelected !== null &&
            (nextItems.some((c) => c.passcode === currentSelected) ||
              (res.staples || []).some((c) => c.passcode === currentSelected));
          if (!hasCurrent) {
            const firstPick = nextItems[0] || res.staples?.[0];
            if (firstPick) {
              void loadInspection(firstPick.passcode);
            }
          }
        }
      } catch (err) {
        if (epoch !== searchEpochRef.current) return;
        const msg =
          err instanceof ApiError
            ? err.message
            : err instanceof Error
            ? err.message
            : "Failed to search official cards";
        setSearchError(msg);
      } finally {
        if (epoch === searchEpochRef.current) {
          setSearching(false);
          setLoadingMore(false);
        }
      }
    },
    [cardType, debouncedQuery, loadInspection, staplesOnly]
  );

  useEffect(() => {
    if (!open) return;
    void fetchCards({ offset: 0, append: false });
  }, [open, fetchCards]);

  // Close on Escape
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const handleClone = async () => {
    if (!inspection) return;
    if (!targetWorkspaceKey) {
      onToast?.(
        "error",
        "Create or select a Workspace Pack first to clone into."
      );
      return;
    }
    setCloning(true);
    try {
      const res = await studioApi.cloneOfficialCard({
        passcode: inspection.card.passcode,
        workspace_key: targetWorkspaceKey,
        new_name: customName.trim() || undefined,
      });
      await onCloned(res);
      onClose();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error
          ? err.message
          : "Failed to clone official card";
      onToast?.("error", msg);
    } finally {
      setCloning(false);
    }
  };

  const effectCount = Array.isArray(
    (inspection?.program as { effects?: unknown[] } | undefined)?.effects
  )
    ? ((inspection?.program as { effects?: unknown[] }).effects?.length ?? 0)
    : 0;

  const coverageSummary = inspection
    ? getCoverageSummary(inspection.coverage, inspection.has_script)
    : null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <style>{OFFICIAL_EXPLORER_CSS}</style>
      <div
        className="modal oce-modal"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label="Official Card Explorer (Learn by Example)"
      >
        {/* Header */}
        <div className="modal-header oce-modal-header">
          <div>
            <h2 className="modal-title oce-title-row">
              <Library size={18} color="var(--accent-cyan)" />
              <span>Official Card Explorer (Learn by Example)</span>
            </h2>
            <p className="page-subtitle" style={{ marginTop: 4 }}>
              Inspect real Yu-Gi-Oh! cards as visual block graphs and 3-way PSCT
              / Lua, or clone any card into your pack.
            </p>
          </div>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={onClose}
            aria-label="Close Official Card Explorer"
          >
            <X size={15} />
          </button>
        </div>

        {/* Search + Filter Bar */}
        <div className="oce-controls-bar">
          <div className="oce-search-row">
            <div className="oce-search-wrap">
              <Search size={14} className="oce-search-icon" />
              <input
                type="text"
                className="input oce-search-input"
                placeholder={
                  debugMode
                    ? "Search official card name, effect text, or passcode (e.g. Polymerization, 14558127)..."
                    : "Search official card name or effect text (e.g. Polymerization)..."
                }
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                autoFocus
              />
              {query && (
                <button
                  type="button"
                  className="oce-clear-btn"
                  onClick={() => setQuery("")}
                  title="Clear search"
                >
                  <X size={12} />
                </button>
              )}
            </div>

            <button
              type="button"
              className={`btn btn-sm ${
                staplesOnly ? "btn-primary" : "btn-ghost"
              }`}
              onClick={() => setStaplesOnly((prev) => !prev)}
              title="Filter list to curated iconic staples"
            >
              <Sparkles size={13} />
              <span>Staples Only</span>
            </button>
          </div>

          {/* Card-Type Filter Chips */}
          <div className="oce-filter-chips" role="group" aria-label="Card Type">
            {CARD_TYPE_FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                className={`oce-chip ${cardType === f.value ? "is-active" : ""}`}
                onClick={() => setCardType(f.value)}
              >
                {f.label}
              </button>
            ))}
          </div>

          {/* Iconic Staples Quick-Pick Strip */}
          {staples.length > 0 && (
            <div className="oce-staples-strip">
              <span className="oce-staples-label">
                <Sparkles size={11} color="var(--accent-amber)" />
                <span>Iconic Staples:</span>
              </span>
              <div className="oce-staples-scroll">
                {staples.map((st) => {
                  const active = selectedPasscode === st.passcode;
                  return (
                    <button
                      key={st.passcode}
                      type="button"
                      className={`oce-staple-chip ${active ? "is-active" : ""}`}
                      onClick={() => void loadInspection(st.passcode)}
                      title={debugMode ? `${st.name} (${st.passcode})` : st.name}
                    >
                      <span>{st.staple_title || st.name}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Main Split Body */}
        {!available ? (
          <div className="empty-state oce-unavailable">
            <Database size={32} color="var(--accent-amber)" />
            <h3>
              {debugMode
                ? "Official Card Database (cards.cdb) Unavailable"
                : "Official Card Database Unavailable"}
            </h3>
            {debugMode ? (
              <p>
                Could not locate an official EDOPro{" "}
                <span className="mono">cards.cdb</span> database in{" "}
                <span className="mono">vendor/BabelCDB/cards.cdb</span>,{" "}
                <span className="mono">expansions/cards.cdb</span>, or{" "}
                <span className="mono">EDOPRO_OFFICIAL_CDB</span>. Place an
                official database at one of those locations and reopen the
                explorer.
              </p>
            ) : (
              <p>
                The official card catalog is not available in this environment
                yet. Add an official card database and reopen the explorer.
              </p>
            )}
          </div>
        ) : (
          <div className="oce-split-body">
            {/* Left List */}
            <div className="oce-list-pane">
              <div className="oce-list-header">
                <span className="oce-list-count">
                  {searching
                    ? "Searching official cards..."
                    : `${total.toLocaleString()} card(s) matched`}
                </span>
                {debugMode && cdbPath && (
                  <span className="oce-cdb-pill mono" title={cdbPath}>
                    cards.cdb
                  </span>
                )}
              </div>

              {searchError && (
                <div className="callout callout-rose" style={{ margin: 8 }}>
                  <AlertTriangle size={14} />
                  <span>{searchError}</span>
                </div>
              )}

              <div className="oce-list-scroll">
                {!searching && items.length === 0 ? (
                  <div className="oce-list-empty">
                    <p>No official cards matched your filters.</p>
                    {(query || cardType !== "all" || staplesOnly) && (
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        onClick={() => {
                          setQuery("");
                          setCardType("all");
                          setStaplesOnly(false);
                        }}
                      >
                        Reset Filters
                      </button>
                    )}
                  </div>
                ) : (
                  items.map((item) => {
                    const isSelected = selectedPasscode === item.passcode;
                    return (
                      <button
                        key={item.passcode}
                        type="button"
                        className={`oce-card-row ${
                          isSelected ? "is-selected" : ""
                        }`}
                        onClick={() => void loadInspection(item.passcode)}
                      >
                        <div className="oce-card-row-top">
                          <span className="oce-card-row-name">{item.name}</span>
                          {debugMode && (
                            <span className="oce-card-row-code mono">
                              {item.passcode}
                            </span>
                          )}
                        </div>
                        <div className="oce-card-row-meta">
                          <span className="oce-card-row-stats">
                            {formatCardQuickStats(item)}
                          </span>
                          <div className="oce-card-row-pills">
                            {item.is_staple && (
                              <span className="badge badge-amber oce-mini-badge">
                                Staple
                              </span>
                            )}
                            {debugMode && (
                              <span
                                className={`badge oce-mini-badge ${
                                  item.has_script ? "badge-cyan" : ""
                                }`}
                              >
                                {item.has_script ? "Script" : "Normal"}
                              </span>
                            )}
                          </div>
                        </div>
                      </button>
                    );
                  })
                )}

                {items.length < total && (
                  <div className="oce-load-more">
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      disabled={loadingMore}
                      onClick={() =>
                        void fetchCards({ offset: items.length, append: true })
                      }
                    >
                      {loadingMore ? (
                        <>
                          <RefreshCw size={12} className="spin" />
                          <span>Loading...</span>
                        </>
                      ) : (
                        <span>
                          Load More ({items.length} / {total.toLocaleString()})
                        </span>
                      )}
                    </button>
                  </div>
                )}
              </div>
            </div>

            {/* Right Preview Pane */}
            <div className="oce-preview-pane">
              {inspecting ? (
                <div className="oce-preview-state">
                  <RefreshCw size={22} className="spin" color="var(--accent-cyan)" />
                  <span>
                    {debugMode
                      ? "Parsing Lua script & computing visual coverage..."
                      : "Loading official card example..."}
                  </span>
                </div>
              ) : inspectError ? (
                <div className="callout callout-rose">
                  <AlertTriangle size={15} />
                  <span>{inspectError}</span>
                </div>
              ) : !inspection ? (
                <div className="oce-preview-state">
                  <BookOpen size={26} color="var(--text-muted)" />
                  <span>
                    Select an official card or staple chip to inspect its visual
                    block graph and coverage.
                  </span>
                </div>
              ) : (
                <div className="oce-preview-content">
                  {/* Card Title & Coverage Header */}
                  <div className="oce-preview-head">
                    <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                      <OfficialCardArtThumb
                        passcode={inspection.card.passcode}
                        name={inspection.card.name}
                      />
                      <div>
                        <div className="oce-preview-title-row">
                        <h3 className="oce-preview-name">
                          {inspection.card.name}
                        </h3>
                        {debugMode && (
                          <span className="badge mono">
                            id: {inspection.card.passcode}
                          </span>
                        )}
                        {inspection.card.is_staple && (
                          <span className="badge badge-amber">Staple</span>
                        )}
                      </div>
                      <div className="oce-preview-stats">
                        {formatCardQuickStats(inspection.card)}
                        {(inspection.card.type & 0x1000000) !== 0 &&
                          inspection.card.lscale !== null &&
                          inspection.card.lscale !== undefined && (
                            <span>
                              {" "}
                              · Scale {inspection.card.lscale}/
                              {inspection.card.rscale ?? inspection.card.lscale}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>

                    {debugMode && coverageSummary && (
                      <div className="oce-coverage-block">
                        <span
                          className={`badge ${
                            coverageSummary.tone === "emerald"
                              ? "badge-emerald"
                              : coverageSummary.tone === "cyan"
                              ? "badge-cyan"
                              : coverageSummary.tone === "amber"
                              ? "badge-amber"
                              : ""
                          }`}
                        >
                          {coverageSummary.tone === "emerald" ? (
                            <CheckCircle2 size={12} />
                          ) : coverageSummary.tone === "amber" ? (
                            <AlertTriangle size={12} />
                          ) : (
                            <Layers size={12} />
                          )}
                          <span>{coverageSummary.label}</span>
                        </span>
                        <span className="oce-coverage-sub">
                          {coverageSummary.detail}
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Metrics Row (Debug Mode only) */}
                  {debugMode && (
                    <div className="oce-metrics-row">
                      <div className="oce-metric-pill">
                        <span className="oce-metric-lbl">Effects</span>
                        <span className="oce-metric-val mono">{effectCount}</span>
                      </div>
                      <div className="oce-metric-pill">
                        <span className="oce-metric-lbl">Preset Steps</span>
                        <span className="oce-metric-val mono">
                          {inspection.coverage.preset_steps} /{" "}
                          {inspection.coverage.total_steps}
                        </span>
                      </div>
                      <div className="oce-metric-pill">
                        <span className="oce-metric-lbl">Raw Lua</span>
                        <span className="oce-metric-val mono">
                          {inspection.coverage.raw_lua_count}
                        </span>
                      </div>
                      <div className="oce-metric-pill">
                        <span className="oce-metric-lbl">Script</span>
                        <span className="oce-metric-val">
                          {inspection.has_script ? "Available" : "None"}
                        </span>
                      </div>
                    </div>
                  )}

                  {/* Official PSCT Card Text */}
                  <div className="oce-psct-box">
                    <div className="oce-section-label">Official Card Text</div>
                    <div className="oce-psct-text">
                      {inspection.card.desc ||
                        inspection.card.effect_text ||
                        "(No card text)"}
                    </div>
                  </div>

                  {/* Primary Action: Inspect in 3-Way Studio */}
                  <div className="oce-inspect-cta">
                    <button
                      type="button"
                      className="btn btn-cyan"
                      onClick={() => {
                        onInspect(inspection);
                        onClose();
                      }}
                    >
                      <BookOpen size={14} />
                      <span>Inspect in 3-Way Studio</span>
                    </button>
                    <span className="oce-inspect-hint">
                      Opens PSCT, Visual Block Graph, and Lua in read-only
                      example mode.
                    </span>
                  </div>

                  {/* Clone into My Pack */}
                  <div className="oce-clone-box">
                    <div className="oce-clone-title">
                      <CopyPlus size={14} color="var(--accent-amber)" />
                      <span>Clone into My Pack</span>
                    </div>
                    {workspacePacks.length === 0 ? (
                      <div className="callout callout-amber">
                        No editable Workspace Pack found. Create a workspace
                        pack in Creator &amp; Publish first to clone cards.
                      </div>
                    ) : (
                      <div className="oce-clone-form">
                        <div className="field-group">
                          <FieldLabel
                            htmlFor="oce-target-pack"
                            label="Target Workspace Pack"
                            tooltip="Choose which editable pack in your workspace will receive the cloned card."
                          />
                          <select
                            id="oce-target-pack"
                            className="select"
                            value={targetWorkspaceKey}
                            onChange={(e) =>
                              setTargetWorkspaceKey(e.target.value)
                            }
                          >
                            {workspacePacks.map((wp) => (
                              <option key={wp.pack_key} value={wp.pack_key}>
                                {debugMode
                                  ? `${wp.display_name} (${wp.pack_key})`
                                  : wp.display_name}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div className="field-group">
                          <FieldLabel
                            htmlFor="oce-custom-name"
                            label="Custom Card Name"
                            optional
                            tooltip="Give your cloned card a custom name, or leave blank to use the original card's name."
                          />
                          <input
                            id="oce-custom-name"
                            type="text"
                            className="input"
                            placeholder={`${inspection.card.name} (Clone)`}
                            value={customName}
                            onChange={(e) => setCustomName(e.target.value)}
                          />
                        </div>

                        <div className="oce-clone-actions">
                          <button
                            type="button"
                            className="btn btn-primary"
                            disabled={cloning || !targetWorkspaceKey}
                            onClick={() => void handleClone()}
                          >
                            {cloning ? (
                              <>
                                <RefreshCw size={14} className="spin" />
                                <span>Cloning...</span>
                              </>
                            ) : (
                              <>
                                <CopyPlus size={14} />
                                <span>Clone &amp; Edit</span>
                              </>
                            )}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

const OFFICIAL_EXPLORER_CSS = `
.oce-modal {
  max-width: 1080px;
  width: 100%;
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 18px 20px;
}

.oce-modal-header {
  margin-bottom: 12px;
  flex-shrink: 0;
}

.oce-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.oce-controls-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
  flex-shrink: 0;
}

.oce-search-row {
  display: flex;
  gap: 8px;
  align-items: center;
}

.oce-search-wrap {
  position: relative;
  flex: 1;
  display: flex;
  align-items: center;
}

.oce-search-icon {
  position: absolute;
  left: 10px;
  color: var(--text-muted);
  pointer-events: none;
}

.oce-search-input {
  padding-left: 32px;
  padding-right: 30px;
  font-size: 13px;
}

.oce-clear-btn {
  position: absolute;
  right: 8px;
  background: transparent;
  border: none;
  color: var(--text-muted);
  cursor: pointer;
  padding: 3px;
  display: grid;
  place-items: center;
}

.oce-clear-btn:hover {
  color: var(--text-primary);
}

.oce-filter-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.oce-chip {
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-input);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background 120ms ease, border-color 120ms ease, color 120ms ease;
}

.oce-chip:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.oce-chip.is-active {
  background: var(--accent-cyan-dim);
  border-color: var(--accent-cyan-border);
  color: var(--accent-cyan);
  font-weight: 600;
}

.oce-staples-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: rgba(245, 158, 11, 0.06);
  border: 1px solid var(--accent-amber-border);
}

.oce-staples-label {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  font-weight: 700;
  color: var(--accent-amber);
  white-space: nowrap;
  flex-shrink: 0;
}

.oce-staples-scroll {
  display: flex;
  align-items: center;
  gap: 5px;
  overflow-x: auto;
  padding-bottom: 2px;
}

.oce-staple-chip {
  padding: 2px 9px;
  border-radius: 999px;
  border: 1px solid rgba(245, 158, 11, 0.32);
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background 120ms ease, border-color 120ms ease;
}

.oce-staple-chip:hover {
  background: var(--bg-hover);
  border-color: var(--accent-amber);
}

.oce-staple-chip.is-active {
  background: var(--accent-amber);
  border-color: #d97706;
  color: #0b0f17;
  font-weight: 700;
}

.oce-split-body {
  display: grid;
  grid-template-columns: minmax(290px, 0.92fr) minmax(360px, 1.18fr);
  gap: 14px;
  min-height: 0;
  flex: 1;
  overflow: hidden;
}

.oce-list-pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-input);
  overflow: hidden;
}

.oce-list-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 11px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
  font-size: 11.5px;
}

.oce-list-count {
  color: var(--text-secondary);
  font-weight: 600;
}

.oce-cdb-pill {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--border-subtle);
  color: var(--text-muted);
}

.oce-list-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.oce-list-empty {
  padding: 28px 14px;
  text-align: center;
  color: var(--text-secondary);
  font-size: 12.5px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.oce-card-row {
  width: 100%;
  text-align: left;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: background 120ms ease, border-color 120ms ease;
}

.oce-card-row:hover {
  background: var(--bg-hover);
  border-color: var(--border-strong);
}

.oce-card-row.is-selected {
  background: rgba(34, 211, 238, 0.08);
  border-color: var(--accent-cyan-border);
  box-shadow: inset 3px 0 0 var(--accent-cyan);
}

.oce-card-row-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.oce-card-row-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.oce-card-row-code {
  font-size: 11px;
  color: var(--text-muted);
  flex-shrink: 0;
}

.oce-card-row-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.oce-card-row-stats {
  font-size: 11px;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.oce-card-row-pills {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.oce-mini-badge {
  padding: 1px 6px;
  font-size: 10px;
}

.oce-load-more {
  display: flex;
  justify-content: center;
  padding: 8px 4px;
}

.oce-preview-pane {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  background: var(--bg-elevated);
  padding: 14px;
  overflow-y: auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.oce-preview-state {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 10px;
  color: var(--text-secondary);
  font-size: 13px;
  padding: 32px 16px;
}

.oce-preview-content {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.oce-preview-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border-subtle);
}

.oce-preview-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
}

.oce-preview-name {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: var(--text-primary);
}

.oce-preview-stats {
  margin-top: 4px;
  font-size: 12px;
  color: var(--text-secondary);
}

.oce-coverage-block {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
  flex-shrink: 0;
}

.oce-coverage-sub {
  font-size: 11px;
  color: var(--text-muted);
}

.oce-metrics-row {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.oce-metric-pill {
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.oce-metric-lbl {
  font-size: 10px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}

.oce-metric-val {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.oce-psct-box {
  background: var(--bg-input);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.oce-section-label {
  font-size: 10.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}

.oce-psct-text {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--text-primary);
  white-space: pre-wrap;
  max-height: 155px;
  overflow-y: auto;
}

.oce-inspect-cta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.oce-inspect-hint {
  font-size: 11.5px;
  color: var(--text-muted);
}

.oce-clone-box {
  border-top: 1px solid var(--border-subtle);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.oce-clone-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 700;
  color: var(--text-primary);
}

.oce-clone-form {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  align-items: end;
}

.oce-clone-actions {
  grid-column: 1 / -1;
  display: flex;
  justify-content: flex-end;
}

.oce-unavailable {
  margin: 12px 0;
}

@media (max-width: 820px) {
  .oce-split-body {
    grid-template-columns: 1fr;
    overflow-y: auto;
  }
  .oce-list-pane {
    max-height: 240px;
  }
  .oce-metrics-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .oce-clone-form {
    grid-template-columns: 1fr;
  }
}
`;
