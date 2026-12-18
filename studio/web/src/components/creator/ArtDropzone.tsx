import { useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Image as ImageIcon,
  RefreshCw,
  Sparkles,
  Upload,
} from "lucide-react";
import { studioApi } from "../../api/client";
import { createArtErrorHandler, useArtUrl } from "../../api/useArtUrl";
import { FieldLabel } from "../../components/FieldLabel";
import { useDebugMode } from "../../context/DebugModeContext";

export interface ArtDropzoneProps {
  packKey: string;
  passcode: number | null;
  cardName: string;
  hasArt?: boolean;
  artRevision: number;
  artSubstantive: boolean;
  artChangeNote: string;
  onArtSubstantiveChange: (next: boolean) => void;
  onArtChangeNoteChange: (next: string) => void;
  onArtUpdated: (passcode: number, kind: "uploaded" | "fallback") => void;
  onToast: (kind: "success" | "error" | "info", msg: string) => void;
}

const MAX_UPLOAD_BYTES = 16 * 1024 * 1024;

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        resolve(reader.result);
      } else {
        reject(new Error("Could not read image file as base64 data URL"));
      }
    };
    reader.onerror = () => {
      reject(reader.error ?? new Error("FileReader failed to read image"));
    };
    reader.readAsDataURL(file);
  });
}

export function ArtDropzone({
  packKey,
  passcode,
  cardName,
  hasArt,
  artRevision,
  artSubstantive,
  artChangeNote,
  onArtSubstantiveChange,
  onArtChangeNoteChange,
  onArtUpdated,
  onToast,
}: ArtDropzoneProps) {
  const { debugMode } = useDebugMode();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [renderingFallback, setRenderingFallback] = useState(false);
  const [lastUploadInfo, setLastUploadInfo] = useState<{
    filename?: string;
    sizeBytes?: number;
    sha256?: string;
    isFallback?: boolean;
  } | null>(null);

  const canOperate = Boolean(packKey && passcode && passcode > 0);
  const rawPreviewSrc = useArtUrl(
    canOperate ? packKey : null,
    canOperate ? (passcode as number) : null,
    { fallback: true }
  );
  const previewSrc =
    artRevision > 0 &&
    rawPreviewSrc &&
    !rawPreviewSrc.startsWith("blob:") &&
    !rawPreviewSrc.startsWith("data:")
      ? `${rawPreviewSrc}${rawPreviewSrc.includes("?") ? "&" : "?"}v=${artRevision}`
      : rawPreviewSrc;
  const handlePreviewError = createArtErrorHandler(
    canOperate ? { packRef: packKey, officialCode: passcode as number } : undefined
  );

  const handleFileUpload = async (file: File) => {
    if (!canOperate || !passcode) {
      onToast("error", "Save or select a card before uploading artwork.");
      return;
    }
    const lowerName = file.name.toLowerCase();
    const validMime =
      file.type === "image/png" ||
      file.type === "image/jpeg" ||
      lowerName.endsWith(".png") ||
      lowerName.endsWith(".jpg") ||
      lowerName.endsWith(".jpeg");
    if (!validMime) {
      onToast("error", "Unsupported file type. Please choose a PNG or JPG image.");
      return;
    }
    if (file.size <= 0 || file.size > MAX_UPLOAD_BYTES) {
      onToast("error", "Image must be between 1 byte and 16 MiB.");
      return;
    }

    setUploading(true);
    try {
      const dataUrl = await readFileAsDataUrl(file);
      const res = await studioApi.importCardArt({
        pack: packKey,
        passcode,
        image_base64: dataUrl,
        filename: file.name,
      });
      setLastUploadInfo({
        filename: file.name,
        sizeBytes: typeof res.size_bytes === "number" ? res.size_bytes : file.size,
        sha256: typeof res.sha256 === "string" ? res.sha256 : undefined,
        isFallback: false,
      });
      onArtUpdated(passcode, "uploaded");
      onToast("success", `Imported artwork for ${cardName || passcode} (${file.name}).`);
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to import card artwork"
      );
    } finally {
      setUploading(false);
    }
  };

  const handleFileInputChange = async (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) {
      await handleFileUpload(file);
    }
  };

  const handleDrop = async (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) {
      await handleFileUpload(file);
    }
  };

  const handleGenerateFallback = async () => {
    if (!canOperate || !passcode) {
      onToast("error", "Save or select a card before generating a fallback frame.");
      return;
    }
    setRenderingFallback(true);
    try {
      const res = await studioApi.renderFallbackArt(packKey, passcode);
      setLastUploadInfo({
        filename: `${passcode}.png`,
        sizeBytes: typeof res.size_bytes === "number" ? res.size_bytes : undefined,
        sha256: typeof res.sha256 === "string" ? res.sha256 : undefined,
        isFallback: true,
      });
      onArtUpdated(passcode, "fallback");
      onToast(
        "success",
        debugMode
          ? `Generated 421x614 copyright-safe fallback frame for ${cardName || passcode}.`
          : `Generated auto artwork frame for ${cardName || passcode}.`
      );
    } catch (err) {
      onToast(
        "error",
        err instanceof Error ? err.message : "Failed to generate fallback frame"
      );
    } finally {
      setRenderingFallback(false);
    }
  };

  return (
    <div
      className="panel"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 14,
        background: "var(--bg-elevated)",
      }}
    >
      <div className="panel-header" style={{ marginBottom: 0 }}>
        <h3 className="panel-title" style={{ fontSize: 14 }}>
          <ImageIcon size={16} color="var(--accent-cyan)" />
          <span>Card Artwork &amp; Frame</span>
        </h3>
        {canOperate ? (
          <span className={`badge ${hasArt ? "badge-emerald" : "badge-amber"}`}>
            <CheckCircle2 size={11} />
            <span>
              {hasArt
                ? "Custom PNG/JPG"
                : debugMode
                ? "Procedural Fallback"
                : "Auto Artwork"}
            </span>
          </span>
        ) : (
          <span className="badge">Unsaved Card</span>
        )}
      </div>

      {/* Live 421x614 Card Art Preview */}
      <div
        style={{
          display: "flex",
          justifyContent: "center",
          padding: 12,
          borderRadius: "var(--radius-md)",
          background: "var(--bg-input)",
          border: "1px solid var(--border-subtle)",
        }}
      >
        {canOperate ? (
          <img
            key={`${packKey}-${passcode}-${artRevision}`}
            src={previewSrc}
            alt={cardName || `Card ${passcode}`}
            onError={handlePreviewError}
            style={{
              width: "100%",
              maxWidth: 230,
              aspectRatio: "421 / 614",
              objectFit: "cover",
              borderRadius: 6,
              border: "1px solid var(--border-strong)",
              boxShadow: "0 10px 26px rgba(0, 0, 0, 0.55)",
              background: "#090d14",
            }}
          />
        ) : (
          <div
            style={{
              width: 210,
              aspectRatio: "421 / 614",
              display: "grid",
              placeItems: "center",
              textAlign: "center",
              padding: 16,
              color: "var(--text-muted)",
              border: "1px dashed var(--border-strong)",
              borderRadius: 6,
              fontSize: 12,
            }}
          >
            Save the new card first to enable live{" "}
            {debugMode ? "421x614 " : ""}artwork preview and import.
          </div>
        )}
      </div>

      {/* Drag & Drop + Native WKWebView File Picker */}
      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg"
        onChange={handleFileInputChange}
        style={{ display: "none" }}
      />

      <div
        role="button"
        tabIndex={0}
        onClick={() => {
          if (canOperate && !uploading) fileInputRef.current?.click();
        }}
        onKeyDown={(e) => {
          if ((e.key === "Enter" || e.key === " ") && canOperate && !uploading) {
            e.preventDefault();
            fileInputRef.current?.click();
          }
        }}
        onDragEnter={(e) => {
          e.preventDefault();
          e.stopPropagation();
          if (canOperate) setDragging(true);
        }}
        onDragOver={(e) => {
          e.preventDefault();
          e.stopPropagation();
          if (canOperate) setDragging(true);
        }}
        onDragLeave={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setDragging(false);
        }}
        onDrop={handleDrop}
        style={{
          border: `1.5px dashed ${
            dragging ? "var(--accent-cyan)" : "var(--border-strong)"
          }`,
          background: dragging
            ? "var(--accent-cyan-dim)"
            : "rgba(14, 20, 32, 0.72)",
          borderRadius: "var(--radius-md)",
          padding: "16px 14px",
          textAlign: "center",
          cursor: canOperate ? "pointer" : "not-allowed",
          opacity: canOperate ? 1 : 0.6,
          transition: "border-color 140ms ease, background 140ms ease",
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 6,
          }}
        >
          {uploading ? (
            <RefreshCw size={20} className="spin" color="var(--accent-cyan)" />
          ) : (
            <Upload size={20} color="var(--accent-cyan)" />
          )}
          <div style={{ fontSize: 13, fontWeight: 600 }}>
            {uploading
              ? "Importing artwork..."
              : "Drop PNG or JPG artwork here"}
          </div>
          <div style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
            {debugMode
              ? "Or click to browse local files (native macOS file picker)"
              : "Click to browse files"}
          </div>
        </div>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
        <button
          type="button"
          className="btn btn-cyan btn-sm"
          disabled={!canOperate || uploading}
          onClick={() => fileInputRef.current?.click()}
          style={{ flex: "1 1 140px" }}
        >
          <Upload size={13} />
          <span>Choose Image File...</span>
        </button>

        <button
          type="button"
          className="btn btn-sm"
          disabled={!canOperate || renderingFallback}
          onClick={handleGenerateFallback}
          style={{ flex: "1 1 180px" }}
        >
          {renderingFallback ? (
            <RefreshCw size={13} className="spin" />
          ) : (
            <Sparkles size={13} color="var(--accent-amber)" />
          )}
          <span>
            {debugMode
              ? "Generate Copyright-Safe Fallback Frame"
              : "Generate Auto Artwork"}
          </span>
        </button>
      </div>

      {debugMode && lastUploadInfo ? (
        <div
          style={{
            fontSize: 11.5,
            color: "var(--text-secondary)",
            background: "var(--bg-input)",
            border: "1px solid var(--border-subtle)",
            borderRadius: "var(--radius-sm)",
            padding: "7px 10px",
          }}
        >
          <span className="mono" style={{ color: "var(--accent-emerald)" }}>
            {lastUploadInfo.isFallback ? "Fallback 421x614 PNG" : lastUploadInfo.filename}
          </span>
          {lastUploadInfo.sizeBytes ? (
            <span> · {(lastUploadInfo.sizeBytes / 1024).toFixed(1)} KiB</span>
          ) : null}
          {lastUploadInfo.sha256 ? (
            <span className="mono" style={{ color: "var(--text-muted)" }}>
              {" "}
              · sha256:{lastUploadInfo.sha256.slice(0, 12)}
            </span>
          ) : null}
        </div>
      ) : null}

      {/* Substantive Graphic / Card-Text Change Notice */}
      <div
        style={{
          borderTop: "1px solid var(--border-subtle)",
          paddingTop: 12,
          display: "flex",
          flexDirection: "column",
          gap: 8,
        }}
      >
        <div className="checkbox-row">
          <input
            id="art-substantive-checkbox"
            type="checkbox"
            checked={artSubstantive}
            onChange={(e) => onArtSubstantiveChange(e.target.checked)}
          />
          <FieldLabel
            htmlFor="art-substantive-checkbox"
            label="Substantive Graphic / Card-Text Change"
            optional={true}
            tooltip="Check this if card text or gameplay-relevant artwork details changed so subscribed friends get an update alert."
          />
        </div>

        {artSubstantive ? (
          <div className="callout callout-amber" style={{ padding: "8px 10px" }}>
            <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
            <span style={{ fontSize: 11.5 }}>
              Friends subscribed to this pack will receive an update alert when
              card text or graphic readability on the artwork changed.
            </span>
          </div>
        ) : null}

        <div className="field-group">
          <FieldLabel
            htmlFor="art-change-note-input"
            label={
              debugMode
                ? "Artwork Change Note (art_change_note)"
                : "Artwork Update Note"
            }
            optional={true}
            tooltip="Optional short description of what changed in the card artwork, shown to subscribers when substantive changes are flagged."
          />
          <input
            id="art-change-note-input"
            type="text"
            className="input"
            value={artChangeNote}
            onChange={(e) => onArtChangeNoteChange(e.target.value)}
            placeholder="e.g. Updated PSCT effect box & ATK value on card image"
          />
        </div>
      </div>
    </div>
  );
}
