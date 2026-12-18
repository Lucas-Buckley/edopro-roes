import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeftRight,
  Check,
  CheckCircle2,
  Copy,
  FileCode2,
  PackageCheck,
  RefreshCw,
} from "lucide-react";
import type { BlockDescriptor } from "../../api/client";
import { useDebugMode } from "../../context/DebugModeContext";

interface LuaSplitPaneProps {
  luaSource: string;
  onChangeLua: (nextLua: string) => void;
  onParseLua: (lua: string) => Promise<void>;
  helpers: string[];
  derivedBlocks: BlockDescriptor[];
  syntaxErrors: string[];
  engineErrors: string[];
  compiling?: boolean;
  parsing?: boolean;
  isDirtyLua?: boolean;
}

function extractErrorLines(messages: string[]): Set<number> {
  const lines = new Set<number>();
  for (const msg of messages) {
    const mLine = msg.match(/\bLine\s+(\d+)\b/i);
    if (mLine) lines.add(Number(mLine[1]));
    const mColon = msg.match(/\.lua:(\d+):/);
    if (mColon) lines.add(Number(mColon[1]));
  }
  return lines;
}

function getDerivedLabel(blk: BlockDescriptor): string {
  const name =
    ((blk as { name?: unknown }).name as string | undefined) ||
    blk.label ||
    blk.short_id ||
    blk.block_id;
  const srcPack = blk.source_pack;
  if (srcPack && srcPack !== "builtin") {
    return `${srcPack} → ${name}`;
  }
  return name;
}

export function LuaSplitPane({
  luaSource,
  onChangeLua,
  onParseLua,
  helpers,
  derivedBlocks,
  syntaxErrors,
  engineErrors,
  compiling = false,
  parsing = false,
  isDirtyLua = false,
}: LuaSplitPaneProps): JSX.Element {
  const { debugMode } = useDebugMode();
  const [autoSync, setAutoSync] = useState(false);
  const [copied, setCopied] = useState(false);
  const debounceRef = useRef<number | null>(null);
  const gutterRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const allErrors = useMemo(
    () => [...syntaxErrors, ...engineErrors],
    [syntaxErrors, engineErrors]
  );

  const errorLineNumbers = useMemo(
    () => extractErrorLines(allErrors),
    [allErrors]
  );

  const lineCount = useMemo(
    () => Math.max(1, luaSource.split("\n").length),
    [luaSource]
  );

  // Debounced auto-sync when enabled and user edits Lua directly
  useEffect(() => {
    if (!autoSync || !isDirtyLua) return;
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(() => {
      void onParseLua(luaSource);
    }, 650);
    return () => {
      if (debounceRef.current) window.clearTimeout(debounceRef.current);
    };
  }, [autoSync, isDirtyLua, luaSource, onParseLua]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(luaSource);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard may be unavailable in restricted contexts
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Tab") {
      e.preventDefault();
      const el = e.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const next =
        luaSource.slice(0, start) + "\t" + luaSource.slice(end);
      onChangeLua(next);
      window.requestAnimationFrame(() => {
        if (textareaRef.current) {
          textareaRef.current.selectionStart = start + 1;
          textareaRef.current.selectionEnd = start + 1;
        }
      });
    }
  };

  const syncScroll = () => {
    if (gutterRef.current && textareaRef.current) {
      gutterRef.current.scrollTop = textareaRef.current.scrollTop;
    }
  };

  return (
    <section className="ve-lua-pane">
      <div className="ve-lua-header">
        <div className="ve-lua-title-row">
          <FileCode2 size={15} color="var(--accent-cyan)" />
          <span className="ve-lua-title">
            {debugMode ? "Bidirectional YGOPro Lua" : "Card Script (Lua)"}
          </span>
          {compiling ? (
            <span className="badge badge-cyan">
              <RefreshCw size={11} className="spin" />
              <span>Compiling...</span>
            </span>
          ) : parsing ? (
            <span className="badge badge-amber">
              <RefreshCw size={11} className="spin" />
              <span>Parsing...</span>
            </span>
          ) : isDirtyLua ? (
            <span className="badge badge-amber">Edited (unsynced)</span>
          ) : allErrors.length === 0 ? (
            <span className="badge badge-emerald">
              <CheckCircle2 size={11} />
              <span>Syntax Valid</span>
            </span>
          ) : (
            <span className="badge badge-rose">
              <AlertTriangle size={11} />
              <span>{allErrors.length} Issue(s)</span>
            </span>
          )}
        </div>

        <div className="ve-lua-actions">
          <label
            className="ve-autosync-toggle"
            title="Automatically parse Lua edits back into Visual Blocks & PSCT after typing stops"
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
            disabled={parsing || !luaSource.trim()}
            onClick={() => void onParseLua(luaSource)}
            title="Reverse-parse Lua source into Visual Blocks and regenerate PSCT text"
          >
            <ArrowLeftRight size={12} />
            <span>Parse Lua → Visual &amp; PSCT</span>
          </button>

          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => void handleCopy()}
            title="Copy Lua to clipboard"
          >
            {copied ? <Check size={12} /> : <Copy size={12} />}
            <span>{copied ? "Copied" : "Copy"}</span>
          </button>
        </div>
      </div>

      {/* Auto-bundled helpers & derived blocks attribution (Debug Mode only) */}
      {debugMode && (helpers.length > 0 || derivedBlocks.length > 0) && (
        <div className="ve-lua-badges-bar">
          {helpers.map((hmod) => (
            <span key={hmod} className="badge badge-emerald">
              <PackageCheck size={11} />
              <span>Auto-bundled helper: {hmod}</span>
            </span>
          ))}
          {derivedBlocks.map((db) => (
            <span key={db.block_id} className="badge badge-cyan">
              <span>Derived: {getDerivedLabel(db)}</span>
            </span>
          ))}
        </div>
      )}

      {/* Line-numbered monospace Lua editor */}
      <div className="ve-lua-editor-wrap">
        <div className="ve-lua-gutter mono" ref={gutterRef} aria-hidden="true">
          {Array.from({ length: lineCount }, (_, i) => {
            const ln = i + 1;
            const hasErr = errorLineNumbers.has(ln);
            return (
              <div
                key={ln}
                className={`ve-gutter-line ${hasErr ? "is-error" : ""}`}
              >
                {ln}
              </div>
            );
          })}
        </div>
        <textarea
          ref={textareaRef}
          className="ve-lua-textarea mono"
          value={luaSource}
          spellCheck={false}
          onChange={(e) => onChangeLua(e.target.value)}
          onKeyDown={handleKeyDown}
          onScroll={syncScroll}
          placeholder="-- Write or compile YGOPro card Lua here..."
        />
      </div>

      {/* Syntax / Engine Errors */}
      {allErrors.length > 0 && (
        <div className="ve-lua-errors">
          {allErrors.map((err, i) => (
            <div key={i} className="ve-lua-error-row">
              <AlertTriangle size={12} />
              <span className="mono">{err}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
