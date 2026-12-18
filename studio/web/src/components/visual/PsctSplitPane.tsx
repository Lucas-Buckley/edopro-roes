import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeftRight,
  BookOpenText,
  Check,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  Minus,
  RefreshCw,
  Sparkles,
} from "lucide-react";
import type { BlockDescriptor } from "../../api/client";
import { useDebugMode } from "../../context/DebugModeContext";
import { blockCanonicalId, blockDisplayName } from "./HybridCanvas";

export interface PsctFallbackHighlight {
  start?: number;
  end?: number;
  lane?: string;
  clause?: string;
  text?: string;
  reason?: string;
  suggested?: string[];
}

interface PsctSplitPaneProps {
  psctText: string;
  onChangePsct: (nextPsct: string) => void;
  onParsePsct: (psct: string) => Promise<void>;
  onCopyPsctToCard: (psct: string) => void | Promise<void>;
  fallbackHighlights: PsctFallbackHighlight[];
  blocks: BlockDescriptor[];
  coverageRatio?: number | null;
  pendulumPsct?: string;
  monsterPsct?: string;
  warnings?: string[];
  translating?: boolean;
  parsing?: boolean;
  isDirtyPsct?: boolean;
  canSaveToCard?: boolean;
  onReplaceSuggestedBlock?: (
    highlight: PsctFallbackHighlight,
    suggestedBlockId: string
  ) => void;
}

interface TextSegment {
  text: string;
  highlight?: PsctFallbackHighlight;
  index: number;
}

function buildHighlightedSegments(
  source: string,
  highlights: PsctFallbackHighlight[]
): TextSegment[] {
  if (!source) return [];
  const valid = highlights
    .map((h, i) => ({ h, i }))
    .filter(({ h }) => {
      if (typeof h.start !== "number" || typeof h.end !== "number") return false;
      if (h.start < 0 || h.end <= h.start || h.end > source.length) return false;
      const expected = (h.clause || h.text || "").trim();
      if (!expected) return true;
      const slice = source.slice(h.start, h.end).trim();
      return (
        slice === expected ||
        slice.toLowerCase() === expected.toLowerCase() ||
        slice.includes(expected) ||
        expected.includes(slice)
      );
    })
    .sort((a, b) => (a.h.start ?? 0) - (b.h.start ?? 0));

  if (valid.length === 0) {
    return [{ text: source, index: 0 }];
  }

  const segments: TextSegment[] = [];
  let cursor = 0;
  let segKey = 0;

  for (const { h } of valid) {
    const start = Math.max(cursor, h.start ?? 0);
    const end = Math.max(start, h.end ?? start);
    if (start > cursor) {
      segments.push({
        text: source.slice(cursor, start),
        index: segKey++,
      });
    }
    if (end > start) {
      segments.push({
        text: source.slice(start, end),
        highlight: h,
        index: segKey++,
      });
    }
    cursor = Math.max(cursor, end);
  }

  if (cursor < source.length) {
    segments.push({
      text: source.slice(cursor),
      index: segKey++,
    });
  }
  return segments;
}

function resolveSuggestedLabel(
  blocks: BlockDescriptor[],
  blockId: string
): string {
  const short = blockId.includes(":") ? blockId.split(":", 2)[1] : blockId;
  const found = blocks.find(
    (b) =>
      blockCanonicalId(b) === blockId ||
      b.block_id === blockId ||
      b.short_id === short
  );
  return found ? blockDisplayName(found) : short;
}

export function PsctSplitPane({
  psctText,
  onChangePsct,
  onParsePsct,
  onCopyPsctToCard,
  fallbackHighlights,
  blocks,
  coverageRatio = null,
  pendulumPsct = "",
  monsterPsct = "",
  warnings = [],
  translating = false,
  parsing = false,
  isDirtyPsct = false,
  canSaveToCard = false,
  onReplaceSuggestedBlock,
}: PsctSplitPaneProps): JSX.Element {
  const { debugMode } = useDebugMode();
  const [autoSync, setAutoSync] = useState(false);
  const [copiedClipboard, setCopiedClipboard] = useState(false);
  const [copiedCard, setCopiedCard] = useState(false);
  const [activeHighlightIdx, setActiveHighlightIdx] = useState<number | null>(
    null
  );

  const debounceRef = useRef<number | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const backdropRef = useRef<HTMLDivElement | null>(null);
  const prePendulumPsctRef = useRef<string | null>(null);
  const lastPendulumBodyRef = useRef<string>("");

  useEffect(() => {
    if (!autoSync || !isDirtyPsct || !psctText.trim()) return;
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(() => {
      void onParsePsct(psctText);
    }, 650);
    return () => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
    };
  }, [autoSync, isDirtyPsct, psctText, onParsePsct]);

  const segments = useMemo(
    () =>
      isDirtyPsct
        ? [{ text: psctText, index: 0 }]
        : buildHighlightedSegments(psctText, fallbackHighlights),
    [psctText, fallbackHighlights, isDirtyPsct]
  );

  const hasPendulumSection = useMemo(
    () =>
      /\[\s*Pendulum Effect\s*\]/i.test(psctText) ||
      (!isDirtyPsct && Boolean(pendulumPsct.trim())),
    [isDirtyPsct, pendulumPsct, psctText]
  );

  const syncScroll = () => {
    if (backdropRef.current && textareaRef.current) {
      backdropRef.current.scrollTop = textareaRef.current.scrollTop;
      backdropRef.current.scrollLeft = textareaRef.current.scrollLeft;
    }
  };

  useEffect(() => {
    syncScroll();
  }, [psctText, fallbackHighlights]);

  const handleCopyClipboard = async () => {
    try {
      await navigator.clipboard.writeText(psctText);
      setCopiedClipboard(true);
      window.setTimeout(() => setCopiedClipboard(false), 1600);
    } catch {
      // Clipboard may be unavailable in restricted contexts
    }
  };

  const handleCopyToCard = async () => {
    await onCopyPsctToCard(psctText);
    setCopiedCard(true);
    window.setTimeout(() => setCopiedCard(false), 1600);
  };

  const handleInsertPendulumScaffold = () => {
    if (/\[\s*Pendulum Effect\s*\]/i.test(psctText)) return;
    prePendulumPsctRef.current = psctText;
    const pendBody =
      lastPendulumBodyRef.current.trim() ||
      "Once per turn: You can draw 1 card.";
    const monBody = psctText.trim() || "Once per turn: You can draw 1 card.";
    const scaffold =
      `[ Pendulum Effect ]\n${pendBody}\n` +
      `----------------------------------------\n` +
      `[ Monster Effect ]\n${monBody}`;
    onChangePsct(scaffold);
  };

  const handleRemovePendulumScaffold = () => {
    const text = psctText;
    const pendHeaderRe = /\[\s*Pendulum Effect\s*\][^\r\n]*(?:\r?\n)?/i;
    const monHeaderRe = /\[\s*(?:Monster|Card) Effect\s*\][^\r\n]*(?:\r?\n)?/i;
    const pendMatch = pendHeaderRe.exec(text);
    const monMatch = monHeaderRe.exec(text);

    if (pendMatch && monMatch && monMatch.index > pendMatch.index) {
      const between = text
        .slice(pendMatch.index + pendMatch[0].length, monMatch.index)
        .replace(/^\s*-{3,}\s*$/gm, "")
        .trim();
      if (between) {
        lastPendulumBodyRef.current = between;
      }
      const extractedMonster = text
        .slice(monMatch.index + monMatch[0].length)
        .trim();
      const hadEmptyPre =
        prePendulumPsctRef.current !== null &&
        prePendulumPsctRef.current.trim() === "";
      const nextText =
        hadEmptyPre &&
        extractedMonster === "Once per turn: You can draw 1 card."
          ? ""
          : extractedMonster;
      prePendulumPsctRef.current = null;
      onChangePsct(nextText);
      return;
    }

    if (pendMatch) {
      const stripped = text
        .replace(pendHeaderRe, "")
        .replace(/^\s*-{3,}\s*(?:\r?\n)?/gm, "")
        .trim();
      prePendulumPsctRef.current = null;
      onChangePsct(stripped);
      return;
    }

    const fallbackText = monsterPsct.trim() || text;
    prePendulumPsctRef.current = null;
    onChangePsct(fallbackText);
  };

  const focusSpanInTextarea = (hl: PsctFallbackHighlight, idx: number) => {
    setActiveHighlightIdx(idx);
    const el = textareaRef.current;
    if (!el) return;
    el.focus();
    if (
      typeof hl.start === "number" &&
      typeof hl.end === "number" &&
      hl.start >= 0 &&
      hl.end <= psctText.length
    ) {
      el.setSelectionRange(hl.start, hl.end);
    }
  };

  const coveragePct =
    typeof coverageRatio === "number"
      ? Math.round(coverageRatio * 100)
      : fallbackHighlights.length === 0
      ? 100
      : null;

  return (
    <section className="ve-psct-pane">
      <div className="ve-lua-header">
        <div className="ve-lua-title-row">
          <BookOpenText size={15} color="var(--accent-amber)" />
          <span className="ve-lua-title">
            {debugMode ? "Bidirectional PSCT Card Text" : "Card Effect Text"}
          </span>

          {translating ? (
            <span className="badge badge-cyan">
              <RefreshCw size={11} className="spin" />
              <span>Translating...</span>
            </span>
          ) : parsing ? (
            <span className="badge badge-amber">
              <RefreshCw size={11} className="spin" />
              <span>Parsing PSCT...</span>
            </span>
          ) : isDirtyPsct ? (
            <span className="badge badge-amber">Edited (unsynced)</span>
          ) : fallbackHighlights.length > 0 ? (
            <span className="badge ve-badge-fallback">
              <AlertTriangle size={11} />
              <span>
                {debugMode
                  ? `${fallbackHighlights.length} Fallback(s)`
                  : "Unrecognized Card Text"}
              </span>
            </span>
          ) : (
            <span className="badge badge-emerald">
              <CheckCircle2 size={11} />
              <span>
                {debugMode
                  ? coveragePct !== null
                    ? `${coveragePct}% Deterministic`
                    : "PSCT Synced"
                  : "Synced"}
              </span>
            </span>
          )}

          {hasPendulumSection && (
            <span className="badge badge-cyan">
              Pendulum{monsterPsct.trim() ? " + Monster" : ""}
            </span>
          )}
        </div>

        <div className="ve-lua-actions">
          <label
            className="ve-autosync-toggle"
            title="Automatically parse PSCT edits into Visual Blocks & Lua after typing stops"
          >
            <input
              type="checkbox"
              checked={autoSync}
              onChange={(e) => setAutoSync(e.target.checked)}
            />
            <span>Auto-Sync</span>
          </label>

          <button
            type="button"
            className="btn btn-sm btn-primary"
            disabled={parsing || !psctText.trim()}
            onClick={() => void onParsePsct(psctText)}
            title="Parse PSCT card text into Visual Blocks and YGOPro Lua"
          >
            <ArrowLeftRight size={12} />
            <span>Parse PSCT → Visual Blocks</span>
          </button>

          <button
            type="button"
            className="btn btn-sm btn-cyan"
            disabled={!psctText.trim()}
            onClick={() => void handleCopyToCard()}
            title={
              canSaveToCard
                ? debugMode
                  ? "Copy generated PSCT directly into the workspace card's effect_text"
                  : "Copy generated card text directly into the card form"
                : "Copy card text to clipboard (select a Workspace card to update its Card Form directly)"
            }
          >
            {copiedCard ? <Check size={12} /> : <ClipboardCheck size={12} />}
            <span>
              {copiedCard ? "Updated Card Text" : "Copy PSCT to Card Form"}
            </span>
          </button>

          {hasPendulumSection ? (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={handleRemovePendulumScaffold}
              title="Remove [ Pendulum Effect ] section and switch back to normal card effect PSCT"
            >
              <Minus size={12} />
              <span>Remove Pendulum</span>
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={handleInsertPendulumScaffold}
              title="Wrap with [ Pendulum Effect ] and [ Monster Effect ] headers"
            >
              <Sparkles size={12} />
              <span>+ Pendulum</span>
            </button>
          )}

          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => void handleCopyClipboard()}
            title="Copy PSCT text to clipboard"
          >
            {copiedClipboard ? <Check size={12} /> : <Copy size={12} />}
          </button>
        </div>
      </div>

      {/* Synchronized Highlight Overlay + Interactive PSCT Textarea */}
      <div className="ve-psct-editor-wrap">
        <div
          ref={backdropRef}
          className="ve-psct-backdrop"
          aria-hidden="true"
        >
          {segments.map((seg) =>
            seg.highlight ? (
              <mark
                key={seg.index}
                className="ve-psct-fallback-mark"
                title={
                  debugMode
                    ? seg.highlight.reason || "Unparsed PSCT fragment"
                    : "Unrecognized card text"
                }
              >
                {seg.text}
              </mark>
            ) : (
              <React.Fragment key={seg.index}>{seg.text}</React.Fragment>
            )
          )}
          {psctText.endsWith("\n") ? "\n" : ""}
        </div>

        <textarea
          ref={textareaRef}
          className="ve-psct-textarea"
          value={psctText}
          spellCheck={false}
          onChange={(e) => onChangePsct(e.target.value)}
          onScroll={syncScroll}
          placeholder={
            "Type or paste Yu-Gi-Oh! PSCT effect text...\n" +
            "Example: Once per turn: You can pay 500 LP; draw 1 card, then if your LP is lower than 4000, inflict 800 damage to your opponent."
          }
        />
      </div>

      {/* Live In-Place Fallback Highlights Inspector */}
      {fallbackHighlights.length > 0 && (
        <div className="ve-psct-fallbacks-panel">
          <div className="ve-psct-fallbacks-hdr">
            <span className="ve-psct-fallbacks-title">
              <AlertTriangle size={12} color="var(--accent-amber)" />
              <span>
                {debugMode
                  ? `In-Place PSCT Fallbacks (${fallbackHighlights.length})`
                  : `Unrecognized Card Text (${fallbackHighlights.length})`}
              </span>
            </span>
            <span className="ve-psct-fallbacks-sub">
              {debugMode
                ? "Amber dashed spans preserved in their exact lane — swap on canvas or click a suggestion"
                : "Highlighted phrases could not be matched automatically — click a suggestion below or edit on the canvas"}
            </span>
          </div>

          <div className="ve-psct-fallback-list">
            {fallbackHighlights.map((hl, idx) => {
              const clause = hl.clause || hl.text || "(fragment)";
              const hasSpan =
                typeof hl.start === "number" && typeof hl.end === "number";
              const suggestions = Array.isArray(hl.suggested)
                ? hl.suggested
                : [];
              return (
                <div
                  key={`${idx}-${hl.lane || "op"}-${hl.start ?? 0}`}
                  className={`ve-psct-fallback-item ${
                    activeHighlightIdx === idx ? "is-focused" : ""
                  }`}
                >
                  <div className="ve-psct-fallback-top">
                    {debugMode && (
                      <span className="ve-fallback-lane-badge">
                        {(hl.lane || "operations").toUpperCase()}
                      </span>
                    )}
                    {debugMode && hasSpan && (
                      <button
                        type="button"
                        className="ve-span-jump-btn mono"
                        onClick={() => focusSpanInTextarea(hl, idx)}
                        title="Highlight span in PSCT editor"
                      >
                        chars {hl.start}–{hl.end}
                      </button>
                    )}
                    <span
                      className="ve-psct-clause-preview"
                      title={debugMode ? hl.reason : undefined}
                      style={hasSpan && !debugMode ? { cursor: "pointer" } : undefined}
                      onClick={
                        hasSpan && !debugMode
                          ? () => focusSpanInTextarea(hl, idx)
                          : undefined
                      }
                    >
                      "{clause}"
                    </span>
                  </div>
                  {debugMode && hl.reason && (
                    <div className="ve-psct-fallback-reason">{hl.reason}</div>
                  )}
                  {suggestions.length > 0 && (
                    <div className="ve-psct-suggested-row">
                      <span className="ve-psct-sugg-lbl">Suggested:</span>
                      {suggestions.map((sugId) => {
                        const label = resolveSuggestedLabel(blocks, sugId);
                        return onReplaceSuggestedBlock ? (
                          <button
                            key={sugId}
                            type="button"
                            className="ve-chip-btn"
                            onClick={() => onReplaceSuggestedBlock(hl, sugId)}
                            title={
                              debugMode
                                ? `Replace fallback with ${sugId}`
                                : `Replace with ${label}`
                            }
                          >
                            Replace → {label}
                          </button>
                        ) : (
                          <span key={sugId} className="badge badge-cyan">
                            {label}
                          </span>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {warnings.length > 0 && (
        <div className="ve-psct-warnings">
          {warnings.map((w, i) => (
            <div key={i} className="ve-psct-warn-row">
              <AlertTriangle size={11} />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
