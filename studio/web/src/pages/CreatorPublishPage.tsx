import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Blocks,
  Check,
  Cpu,
  FolderPlus,
  Image as ImageIcon,
  Layers,
  Link2,
  Plus,
  RefreshCw,
  Rocket,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import {
  getStudioTransport,
  isWebMode,
  studioApi,
  type CardRecord,
  type CreatorIdentityResponse,
  type MechanicsDescriptor,
  type WorkspacePackSummary,
} from "../api/client";
import { createArtErrorHandler, useArtUrl } from "../api/useArtUrl";
import { FieldLabel } from "../components/FieldLabel";
import { CardFormEditor } from "../components/creator/CardFormEditor";
import {
  MechanicsEditor,
  type BlockRange,
} from "../components/creator/MechanicsEditor";
import {
  PublishPanel,
  type CardVerifyResult,
} from "../components/creator/PublishPanel";
import { useDebugMode } from "../context/DebugModeContext";

type SubView = "cards" | "mechanics" | "publish";

interface WorkspaceManifest {
  creator_id: string;
  pack_id: string;
  pack_key: string;
  display_name?: string;
  pack_version?: string;
  source_url?: string;
  creator_anchor?: string;
  creator_handle?: string;
  identity_locked?: boolean;
  moved_to?: string;
  art_privacy?: string;
  art_fallback_mode?: string;
  passcode_block?: BlockRange;
  setcode_block?: BlockRange;
  counter_block?: BlockRange;
  [key: string]: unknown;
}

interface PreviewBlocks {
  passcode: { start: number; end: number; block_index: number };
  setcode: { start: number; end: number };
  counter: { start: number; end: number };
}

function normalizeCreatorSlug(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/[\s./\\]+/g, "-")
    .replace(/-{2,}/g, "-")
    .replace(/^[_-]+|[_-]+$/g, "");
}

function readUint64BigEndianPrefix(bytes: Uint8Array): bigint {
  let out = 0n;
  for (let i = 0; i < 8; i += 1) {
    out = (out << 8n) | BigInt(bytes[i] ?? 0);
  }
  return out;
}

async function computePreviewBlocks(rawCreatorId: string): Promise<PreviewBlocks | null> {
  const norm = normalizeCreatorSlug(rawCreatorId);
  if (!norm) return null;

  if (norm === "lucas-buckley") {
    return {
      passcode: { block_index: 400, start: 990400000, end: 990400999 },
      setcode: { start: 0x0e00, end: 0x0e0f },
      counter: { start: 0x1e00, end: 0x1e0f },
    };
  }

  if (typeof crypto === "undefined" || !crypto.subtle) {
    return null;
  }

  const enc = new TextEncoder();
  const [pHash, sHash, cHash] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(norm)),
    crypto.subtle.digest("SHA-256", enc.encode(`setcode:${norm}`)),
    crypto.subtle.digest("SHA-256", enc.encode(`counter:${norm}`)),
  ]);

  let pIdx = Number(readUint64BigEndianPrefix(new Uint8Array(pHash)) % 9999n);
  if (pIdx >= 400) pIdx += 1;
  const pStart = 990000000 + pIdx * 1000;

  const sSpan = 0x8fff - 0x8000 + 1;
  const sNumBlocks = BigInt(Math.floor(sSpan / 16));
  const sIdx = Number(readUint64BigEndianPrefix(new Uint8Array(sHash)) % sNumBlocks);
  const sStart = 0x8000 + sIdx * 16;

  const cSpan = 0x1eff - 0x1e10 + 1;
  const cNumBlocks = BigInt(Math.floor(cSpan / 16));
  const cIdx = Number(readUint64BigEndianPrefix(new Uint8Array(cHash)) % cNumBlocks);
  const cStart = 0x1e10 + cIdx * 16;

  return {
    passcode: { block_index: pIdx, start: pStart, end: pStart + 999 },
    setcode: { start: sStart, end: sStart + 15 },
    counter: { start: cStart, end: cStart + 15 },
  };
}

function toHex4(val: number): string {
  return `0x${Math.max(0, val).toString(16).padStart(4, "0")}`;
}

const MAX_ART_UPLOAD_BYTES = 16 * 1024 * 1024;
const MAX_CANVAS_ART_WIDTH = 842;
const MAX_CANVAS_ART_HEIGHT = 1228;

function readBlobAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        resolve(reader.result);
      } else {
        reject(new Error("Could not read image file"));
      }
    };
    reader.onerror = () => {
      reject(reader.error ?? new Error("FileReader failed to read image"));
    };
    reader.readAsDataURL(file);
  });
}

function loadImageElement(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Could not decode image file"));
    img.src = src;
  });
}

async function normalizeArtworkFileForUpload(
  file: File
): Promise<{ imageBase64: string; filename: string }> {
  const lower = file.name.toLowerCase();
  const isPng = file.type === "image/png" || lower.endsWith(".png");
  const isJpeg =
    file.type === "image/jpeg" ||
    lower.endsWith(".jpg") ||
    lower.endsWith(".jpeg");
  const isWebp = file.type === "image/webp" || lower.endsWith(".webp");

  if (!isPng && !isJpeg && !isWebp) {
    throw new Error("Unsupported image format. Choose a PNG, JPEG, or WebP file.");
  }
  if (file.size <= 0 || file.size > MAX_ART_UPLOAD_BYTES) {
    throw new Error("Image file must be between 1 byte and 16 MiB.");
  }

  const rawDataUrl = await readBlobAsDataUrl(file);
  if (!isWebp && file.size <= 4 * 1024 * 1024) {
    return { imageBase64: rawDataUrl, filename: file.name };
  }

  const img = await loadImageElement(rawDataUrl);
  const srcW = Math.max(1, img.naturalWidth || 421);
  const srcH = Math.max(1, img.naturalHeight || 614);
  const scale = Math.min(
    1,
    MAX_CANVAS_ART_WIDTH / srcW,
    MAX_CANVAS_ART_HEIGHT / srcH
  );
  const targetW = Math.max(1, Math.round(srcW * scale));
  const targetH = Math.max(1, Math.round(srcH * scale));

  const canvas = document.createElement("canvas");
  canvas.width = targetW;
  canvas.height = targetH;
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    if (isWebp) {
      throw new Error("Canvas 2D context unavailable to convert WebP to PNG.");
    }
    return { imageBase64: rawDataUrl, filename: file.name };
  }
  ctx.drawImage(img, 0, 0, targetW, targetH);
  const pngDataUrl = canvas.toDataURL("image/png");
  const baseName = file.name.replace(/\.[^.]+$/, "") || "card_art";
  return { imageBase64: pngDataUrl, filename: `${baseName}.png` };
}

function CreatorPackCardThumb({
  packKey,
  card,
  revision,
  selected,
  onSelect,
}: {
  packKey: string;
  card: CardRecord;
  revision: number;
  selected: boolean;
  onSelect: (passcode: number) => void;
}) {
  const endpoint = `/api/art/preview/${encodeURIComponent(packKey)}/${
    card.passcode
  }.png?fallback=1${revision ? `&v=${revision}` : ""}`;
  const artSrc = useArtUrl(endpoint, card.passcode);
  const onArtError = useMemo(
    () =>
      createArtErrorHandler({
        pathOrEndpoint: endpoint,
        officialCode: card.passcode,
        packRef: packKey,
      }),
    [endpoint, card.passcode, packKey]
  );

  return (
    <button
      type="button"
      onClick={() => onSelect(card.passcode)}
      title={`${card.name} (${card.passcode})`}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 7,
        padding: "4px 8px 4px 5px",
        borderRadius: "var(--radius-sm)",
        border: `1px solid ${
          selected ? "var(--accent-cyan-border)" : "var(--border-subtle)"
        }`,
        background: selected ? "var(--accent-cyan-dim)" : "var(--bg-elevated)",
        color: "var(--text-primary)",
        cursor: "pointer",
        flexShrink: 0,
        maxWidth: 195,
      }}
    >
      <img
        key={`${endpoint}`}
        src={artSrc}
        onError={onArtError}
        alt={card.name}
        style={{
          width: 24,
          height: 35,
          objectFit: "cover",
          borderRadius: 3,
          border: "1px solid var(--border-strong)",
          background: "var(--bg-input)",
          flexShrink: 0,
        }}
      />
      <span
        style={{
          fontSize: 11.5,
          fontWeight: selected ? 600 : 500,
          overflow: "hidden",
          textOverflow: "ellipsis",
          whiteSpace: "nowrap",
        }}
      >
        {card.name}
      </span>
    </button>
  );
}

export function CreatorPublishPage(props: {
  onToast?: (kind: "success" | "error" | "info", msg: string) => void;
  onOpenVisualEditor?: (workspaceKey: string, passcode: number) => void;
}): JSX.Element {
  const { onToast, onOpenVisualEditor } = props;

  const [inlineToast, setInlineToast] = useState<{
    kind: "success" | "error" | "info";
    msg: string;
  } | null>(null);

  const emitToast = useCallback(
    (kind: "success" | "error" | "info", msg: string) => {
      if (onToast) {
        onToast(kind, msg);
      } else {
        setInlineToast({ kind, msg });
        window.setTimeout(() => setInlineToast(null), 5000);
      }
    },
    [onToast]
  );

  // Workspace Pack State
  const [packs, setPacks] = useState<WorkspacePackSummary[]>([]);
  const [loadingPacks, setLoadingPacks] = useState(true);
  const [selectedPackKey, setSelectedPackKey] = useState<string>("");
  const [loadingPackDetail, setLoadingPackDetail] = useState(false);

  const [manifest, setManifest] = useState<WorkspaceManifest | null>(null);
  const [mechanics, setMechanics] = useState<MechanicsDescriptor>({
    schema_version: 1,
    custom_types: [],
    custom_races: [],
    custom_counters: [],
    custom_setcodes: [],
    keywords: [],
  });
  const [allMechanicsByPack, setAllMechanicsByPack] = useState<
    Record<string, MechanicsDescriptor>
  >({});
  const [cards, setCards] = useState<CardRecord[]>([]);
  const [selectedPasscode, setSelectedPasscode] = useState<number | null>(null);

  const { debugMode } = useDebugMode();
  const webMode = isWebMode();
  const quickArtInputRef = useRef<HTMLInputElement | null>(null);
  const [draggingQuickArt, setDraggingQuickArt] = useState(false);
  const [uploadingQuickArt, setUploadingQuickArt] = useState(false);
  const [showPathImport, setShowPathImport] = useState(false);
  const [quickArtPath, setQuickArtPath] = useState("");
  const [copiedShareLink, setCopiedShareLink] = useState(false);

  // Per-pack UI metadata & shared state
  const [subView, setSubView] = useState<SubView>("cards");
  const [setCodeByPack, setSetCodeByPack] = useState<Record<string, string>>({});
  const [verifyResults, setVerifyResults] = useState<
    Record<number, CardVerifyResult>
  >({});
  const [artRevisions, setArtRevisions] = useState<Record<number, number>>({});
  const [artSubstantive, setArtSubstantive] = useState(false);
  const [artChangeNote, setArtChangeNote] = useState("");

  // New Custom Pack Modal
  const [creatorIdentity, setCreatorIdentity] =
    useState<CreatorIdentityResponse | null>(null);
  const [newPackModalOpen, setNewPackModalOpen] = useState(false);
  const [showAdvancedIdentity, setShowAdvancedIdentity] = useState(false);
  const [newCreatorId, setNewCreatorId] = useState("");
  const [newPackId, setNewPackId] = useState("");
  const [newSetCode, setNewSetCode] = useState("");
  const [newSetTitle, setNewSetTitle] = useState("");
  const [newSourceUrl, setNewSourceUrl] = useState("");
  const [newPackVersion, setNewPackVersion] = useState("1.0.0");
  const [newArtPrivacy, setNewArtPrivacy] = useState<"public" | "private_vault">(
    "public"
  );
  const [creatingPack, setCreatingPack] = useState(false);
  const [previewBlocks, setPreviewBlocks] = useState<PreviewBlocks | null>(null);

  const loadCreatorIdentity = useCallback(async () => {
    try {
      const ident = await studioApi.getCreatorIdentity();
      setCreatorIdentity(ident);
    } catch {
      // Offline/fallback handled cleanly via default state
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    const effectiveCreator =
      normalizeCreatorSlug(newCreatorId) || creatorIdentity?.creator_id || "";
    computePreviewBlocks(effectiveCreator).then((blocks) => {
      if (!cancelled) setPreviewBlocks(blocks);
    });
    return () => {
      cancelled = true;
    };
  }, [newCreatorId, creatorIdentity]);

  const loadAllMechanics = useCallback(async () => {
    try {
      const res = await studioApi.listMechanics();
      if (res.mechanics_by_pack) {
        setAllMechanicsByPack(res.mechanics_by_pack);
      }
    } catch {
      // Optional enrichment; ignore errors
    }
  }, []);

  const loadWorkspaceList = useCallback(
    async (preferPackKey?: string) => {
      setLoadingPacks(true);
      try {
        const res = await studioApi.listWorkspace();
        const nextPacks = res.packs || [];
        setPacks(nextPacks);
        setSelectedPackKey((prev) => {
          const target = preferPackKey || prev;
          if (target && nextPacks.some((p) => p.pack_key === target)) {
            return target;
          }
          return nextPacks[0]?.pack_key || "";
        });
      } catch (err) {
        emitToast(
          "error",
          err instanceof Error ? err.message : "Failed to load workspace packs"
        );
      } finally {
        setLoadingPacks(false);
      }
    },
    [emitToast]
  );

  const loadSelectedPackDetail = useCallback(
    async (packKey: string) => {
      if (!packKey) {
        setManifest(null);
        setCards([]);
        return;
      }
      setLoadingPackDetail(true);
      try {
        const [infoRes, mechAllRes] = await Promise.all([
          studioApi.getWorkspaceInfo(packKey),
          studioApi.listMechanics().catch(() => null),
        ]);
        const man = (infoRes.manifest ?? null) as WorkspaceManifest | null;
        const mech = (infoRes.mechanics ?? {
          schema_version: 1,
          custom_types: [],
          custom_races: [],
          custom_counters: [],
          custom_setcodes: [],
          keywords: [],
        }) as MechanicsDescriptor;
        const nextCards = Array.isArray(infoRes.cards)
          ? (infoRes.cards as CardRecord[])
          : [];
        setManifest(man);
        setMechanics(mech);
        setCards(nextCards);
        if (mechAllRes?.mechanics_by_pack) {
          setAllMechanicsByPack(mechAllRes.mechanics_by_pack);
        }
        setSelectedPasscode((prev) =>
          prev && nextCards.some((c) => c.passcode === prev)
            ? prev
            : nextCards[0]?.passcode ?? null
        );
      } catch (err) {
        emitToast(
          "error",
          err instanceof Error
            ? err.message
            : `Failed to load pack ${packKey}`
        );
      } finally {
        setLoadingPackDetail(false);
      }
    },
    [emitToast]
  );

  useEffect(() => {
    loadWorkspaceList();
    loadAllMechanics();
    loadCreatorIdentity();
  }, [loadWorkspaceList, loadAllMechanics, loadCreatorIdentity]);

  useEffect(() => {
    if (newPackModalOpen) {
      loadCreatorIdentity();
    }
  }, [newPackModalOpen, loadCreatorIdentity]);

  useEffect(() => {
    if (selectedPackKey) {
      setVerifyResults({});
      loadSelectedPackDetail(selectedPackKey);
    }
  }, [selectedPackKey, loadSelectedPackDetail]);

  const handleCreatePack = async (e: React.FormEvent) => {
    e.preventDefault();
    const pid = normalizeCreatorSlug(newPackId);
    const cidOverride = normalizeCreatorSlug(newCreatorId);
    if (!pid) {
      emitToast("error", "Pack ID is required.");
      return;
    }
    setCreatingPack(true);
    try {
      const res = await studioApi.initWorkspace({
        ...(cidOverride ? { creator_id: cidOverride } : {}),
        pack_id: pid,
        display_name: newSetTitle.trim() || pid,
        pack_version: newPackVersion.trim() || "1.0.0",
        source_url: newSourceUrl.trim() || undefined,
        art_privacy: newArtPrivacy,
        art_fallback_mode: "procedural",
      });
      const fallbackCid = cidOverride || creatorIdentity?.creator_id || "local";
      const createdKey = String(res.pack_key || `${fallbackCid}/${pid}`);
      const trimmedSetCode = newSetCode.trim().toUpperCase();
      if (trimmedSetCode) {
        setSetCodeByPack((prev) => ({ ...prev, [createdKey]: trimmedSetCode }));
      }
      setNewPackModalOpen(false);
      setNewCreatorId("");
      setNewPackId("");
      setNewSetCode("");
      setNewSetTitle("");
      setNewSourceUrl("");

      const pb = res.passcode_block as BlockRange | undefined;
      const displayLabel = newSetTitle.trim() || pid;
      emitToast(
        "success",
        debugMode
          ? `Created ${createdKey}${
              pb ? ` (Passcodes ${pb.start}..${pb.end} reserved)` : ""
            }!`
          : `Created custom pack "${displayLabel}"!`
      );
      await loadWorkspaceList(createdKey);
      await loadSelectedPackDetail(createdKey);
    } catch (err) {
      emitToast(
        "error",
        err instanceof Error ? err.message : "Failed to initialize custom pack"
      );
    } finally {
      setCreatingPack(false);
    }
  };

  const handleCardsChanged = async () => {
    if (!selectedPackKey) return;
    await loadSelectedPackDetail(selectedPackKey);
    await loadWorkspaceList(selectedPackKey);
  };

  const handleArtUpdated = (passcode: number, _kind: "uploaded" | "fallback") => {
    if (selectedPackKey) {
      const transport = getStudioTransport() as {
        invalidateArtCache?: (prefix?: string) => void;
      };
      transport.invalidateArtCache?.(
        `/api/art/preview/${encodeURIComponent(selectedPackKey)}/${passcode}`
      );
    }
    setArtRevisions((prev) => ({
      ...prev,
      [passcode]: (prev[passcode] || 0) + 1,
    }));
    setCards((prev) =>
      prev.map((c) => (c.passcode === passcode ? { ...c, has_art: true } : c))
    );
  };

  const selectedCard = useMemo(
    () => cards.find((c) => c.passcode === selectedPasscode) ?? null,
    [cards, selectedPasscode]
  );

  const selectedCardArtEndpoint = useMemo(() => {
    if (!selectedPackKey || !selectedCard) return undefined;
    const rev = artRevisions[selectedCard.passcode] || 0;
    return `/api/art/preview/${encodeURIComponent(selectedPackKey)}/${
      selectedCard.passcode
    }.png?fallback=1${rev ? `&v=${rev}` : ""}`;
  }, [artRevisions, selectedCard, selectedPackKey]);

  const selectedCardArtUrl = useArtUrl(
    selectedCardArtEndpoint,
    selectedCard?.passcode
  );

  const handleSelectedCardArtError = useMemo(
    () =>
      createArtErrorHandler({
        pathOrEndpoint: selectedCardArtEndpoint,
        officialCode: selectedCard?.passcode,
        packRef: selectedPackKey || undefined,
      }),
    [selectedCard?.passcode, selectedCardArtEndpoint, selectedPackKey]
  );

  const packShareLink = useMemo(() => {
    if (!selectedPackKey) return "";
    const rawSource =
      typeof manifest?.source_url === "string"
        ? manifest.source_url.trim()
        : "";
    if (rawSource) {
      if (/\.json(\?.*)?$/i.test(rawSource)) {
        return rawSource;
      }
      const gh = rawSource.match(/github\.com[/:]([^/]+)\/([^/.#?]+)/i);
      if (gh) {
        return `https://github.com/${gh[1]}/${gh[2]}/releases/latest/download/pack.json`;
      }
      return rawSource;
    }
    const handle =
      typeof manifest?.creator_handle === "string"
        ? manifest.creator_handle.trim()
        : "";
    if (handle) {
      return `https://github.com/${handle}/edopro-custom-packs/releases/latest/download/pack.json`;
    }
    return selectedPackKey;
  }, [manifest, selectedPackKey]);

  const handleCopyPackShareLink = async () => {
    if (!packShareLink) return;
    try {
      await navigator.clipboard.writeText(packShareLink);
      setCopiedShareLink(true);
      window.setTimeout(() => setCopiedShareLink(false), 1800);
      emitToast("success", `Copied Pack Share Link: ${packShareLink}`);
    } catch {
      emitToast("error", "Clipboard access unavailable in this context.");
    }
  };

  const handleQuickArtFileUpload = async (file: File) => {
    if (!selectedPackKey || !selectedCard) {
      emitToast("error", "Select or create a card before uploading artwork.");
      return;
    }
    setUploadingQuickArt(true);
    try {
      const { imageBase64, filename } = await normalizeArtworkFileForUpload(file);
      await studioApi.importCardArt({
        pack: selectedPackKey,
        passcode: selectedCard.passcode,
        image_base64: imageBase64,
        filename,
      });
      handleArtUpdated(selectedCard.passcode, "uploaded");
      emitToast(
        "success",
        `Imported artwork for ${selectedCard.name} (${filename}).`
      );
    } catch (err) {
      emitToast(
        "error",
        err instanceof Error ? err.message : "Failed to import card artwork"
      );
    } finally {
      setUploadingQuickArt(false);
    }
  };

  const handleQuickArtPathImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedPackKey || !selectedCard) return;
    const trimmed = quickArtPath.trim();
    if (!trimmed) {
      emitToast("error", "Enter a local PNG or JPG file path first.");
      return;
    }
    setUploadingQuickArt(true);
    try {
      await studioApi.importCardArt({
        pack: selectedPackKey,
        passcode: selectedCard.passcode,
        src_path: trimmed,
      });
      setQuickArtPath("");
      handleArtUpdated(selectedCard.passcode, "uploaded");
      emitToast(
        "success",
        `Imported artwork from path for ${selectedCard.name}.`
      );
    } catch (err) {
      emitToast(
        "error",
        err instanceof Error ? err.message : "Failed to import artwork from path"
      );
    } finally {
      setUploadingQuickArt(false);
    }
  };

  const handleMechanicsSaved = (next: MechanicsDescriptor) => {
    setMechanics(next);
    setAllMechanicsByPack((prev) => ({
      ...prev,
      [`workspace:${selectedPackKey}`]: next,
    }));
  };

  const activeSetCodePrefix = useMemo(() => {
    if (selectedPackKey && setCodeByPack[selectedPackKey]) {
      return setCodeByPack[selectedPackKey];
    }
    const fromMech =
      typeof mechanics?.set_code === "string" ? mechanics.set_code : "";
    if (fromMech) return fromMech;
    const pid = manifest?.pack_id || selectedPackKey.split("/")[1] || "CUST";
    return pid.slice(0, 4).toUpperCase();
  }, [selectedPackKey, setCodeByPack, mechanics, manifest]);

  return (
    <div>
      {/* Page Header & Pack Switcher */}
      <header className="page-header">
        <div>
          <h1 className="page-title">
            <Sparkles size={22} color="var(--accent-amber)" />
            <span>Card Creator &amp; Publish</span>
          </h1>
          <p className="page-subtitle">
            {debugMode ? (
              <>
                Author custom Yu-Gi-Oh! cards, import drag-and-drop PNG/JPG art or
                copyright-safe frames, define custom Monster Types &amp; Mechanics,
                verify in <span className="mono">ocgcore</span>, and publish
                1-click to GitHub Releases.
              </>
            ) : (
              "Author custom Yu-Gi-Oh! cards, drag-and-drop PNG/JPG art or auto-generated frames, define custom Monster Types & Mechanics, verify card scripts, and publish in 1 click to GitHub Releases."
            )}
          </p>
        </div>

        <div className="header-actions">
          {packs.length > 0 ? (
            <select
              className="select"
              style={{ minWidth: 250 }}
              value={selectedPackKey}
              onChange={(e) => setSelectedPackKey(e.target.value)}
              aria-label="Select workspace pack"
            >
              {packs.map((p) => (
                <option key={p.pack_key} value={p.pack_key}>
                  {debugMode
                    ? `${p.display_name} (${p.pack_key}) · ${p.card_count} cards`
                    : `${p.display_name} · ${p.card_count} cards`}
                </option>
              ))}
            </select>
          ) : null}

          <button
            type="button"
            className="btn btn-ghost"
            disabled={loadingPacks || loadingPackDetail}
            onClick={() => {
              loadWorkspaceList(selectedPackKey);
              if (selectedPackKey) loadSelectedPackDetail(selectedPackKey);
            }}
            title="Reload workspace packs"
          >
            <RefreshCw
              size={14}
              className={loadingPacks || loadingPackDetail ? "spin" : ""}
            />
          </button>

          <button
            type="button"
            className="btn btn-primary"
            onClick={() => setNewPackModalOpen(true)}
          >
            <Plus size={15} />
            <span>+ New Custom Pack</span>
          </button>
        </div>
      </header>

      {/* Fallback Toast Banner when parent doesn't supply onToast */}
      {inlineToast ? (
        <div
          className={`callout ${
            inlineToast.kind === "success"
              ? "callout-emerald"
              : inlineToast.kind === "error"
              ? "callout-rose"
              : "callout-cyan"
          }`}
          style={{ marginBottom: 14, justifyContent: "space-between" }}
        >
          <span>{inlineToast.msg}</span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setInlineToast(null)}
            style={{ padding: "2px 5px" }}
          >
            <X size={13} />
          </button>
        </div>
      ) : null}

      {/* Empty Workspace State */}
      {!loadingPacks && packs.length === 0 ? (
        <div className="panel">
          <div className="empty-state">
            <FolderPlus size={38} color="var(--accent-amber)" />
            <h3>Create Your First Custom Pack</h3>
            <p>
              {debugMode
                ? "Start a local creator workspace pack to automatically reserve your collision-free passcode, setcode, and counter blocks."
                : "Start a custom pack workspace to create cards, import artwork, define custom mechanics, and share releases with friends."}
            </p>
            <div style={{ marginTop: 18 }}>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setNewPackModalOpen(true)}
              >
                <Plus size={15} />
                <span>+ New Custom Pack</span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Active Pack Workspace */}
      {selectedPackKey ? (
        <>
          {/* Subview Tabs + Reserved Namespace Strip */}
          <div className="toolbar-strip">
            <div className="toolbar-group">
              <button
                type="button"
                className={`btn btn-sm ${
                  subView === "cards" ? "btn-primary" : "btn-ghost"
                }`}
                onClick={() => setSubView("cards")}
              >
                <Layers size={14} />
                <span>Cards &amp; Art ({cards.length})</span>
              </button>
              <button
                type="button"
                className={`btn btn-sm ${
                  subView === "mechanics" ? "btn-primary" : "btn-ghost"
                }`}
                onClick={() => setSubView("mechanics")}
              >
                <Cpu size={14} />
                <span>Mechanics &amp; Definitions</span>
              </button>
              <button
                type="button"
                className={`btn btn-sm ${
                  subView === "publish" ? "btn-primary" : "btn-ghost"
                }`}
                onClick={() => setSubView("publish")}
              >
                <Rocket size={14} />
                <span>Test &amp; Publish</span>
              </button>
            </div>

            {manifest && (packShareLink || debugMode) ? (
              <div className="toolbar-group">
                {packShareLink ? (
                  <button
                    type="button"
                    className="btn btn-cyan btn-sm"
                    onClick={handleCopyPackShareLink}
                    title={`Copy pack share link: ${packShareLink}`}
                  >
                    {copiedShareLink ? <Check size={13} /> : <Link2 size={13} />}
                    <span>
                      {copiedShareLink
                        ? "Copied Share Link"
                        : "Copy Pack Share Link"}
                    </span>
                  </button>
                ) : null}
                {debugMode && manifest.passcode_block ? (
                  <span
                    className="badge badge-cyan mono"
                    title="Automatically reserved 1,000-passcode creator block"
                  >
                    Passcodes {manifest.passcode_block.start}..
                    {manifest.passcode_block.end}
                  </span>
                ) : null}
                {debugMode && manifest.setcode_block ? (
                  <span
                    className="badge badge-amber mono"
                    title="Automatically reserved 16-slot setcode block"
                  >
                    Setcodes {toHex4(manifest.setcode_block.start)}..
                    {toHex4(manifest.setcode_block.end)}
                  </span>
                ) : null}
                {debugMode && manifest.counter_block ? (
                  <span
                    className="badge badge-emerald mono"
                    title="Automatically reserved 16-slot counter block"
                  >
                    Counters {toHex4(manifest.counter_block.start)}..
                    {toHex4(manifest.counter_block.end)}
                  </span>
                ) : null}
              </div>
            ) : null}
          </div>

          {loadingPackDetail && !manifest ? (
            <div className="panel" style={{ textAlign: "center", padding: 36 }}>
              <RefreshCw
                size={22}
                className="spin"
                color="var(--accent-cyan)"
              />
              <p style={{ color: "var(--text-secondary)", marginTop: 10 }}>
                Loading workspace pack{debugMode ? ` ${selectedPackKey}` : ""}...
              </p>
            </div>
          ) : null}

          {manifest && subView === "cards" && cards.length > 0 ? (
            <div
              className="panel"
              style={{
                padding: "10px 14px",
                marginBottom: 14,
                display: "flex",
                flexDirection: "column",
                gap: 10,
              }}
            >
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                    overflowX: "auto",
                    maxWidth: "100%",
                    paddingBottom: 2,
                  }}
                >
                  {cards.map((c) => (
                    <CreatorPackCardThumb
                      key={c.passcode}
                      packKey={selectedPackKey}
                      card={c}
                      revision={artRevisions[c.passcode] || 0}
                      selected={selectedPasscode === c.passcode}
                      onSelect={setSelectedPasscode}
                    />
                  ))}
                </div>

                {selectedCard ? (
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 8,
                      flexWrap: "wrap",
                    }}
                  >
                    <img
                      key={selectedCardArtEndpoint || String(selectedCard.passcode)}
                      src={selectedCardArtUrl}
                      onError={handleSelectedCardArtError}
                      alt={selectedCard.name}
                      style={{
                        width: 32,
                        height: 46,
                        objectFit: "cover",
                        borderRadius: 4,
                        border: "1px solid var(--border-strong)",
                        background: "var(--bg-input)",
                      }}
                    />
                    <input
                      ref={quickArtInputRef}
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      style={{ display: "none" }}
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        e.target.value = "";
                        if (file) {
                          await handleQuickArtFileUpload(file);
                        }
                      }}
                    />
                    <div
                      role="button"
                      tabIndex={0}
                      onClick={() => {
                        if (!uploadingQuickArt) {
                          quickArtInputRef.current?.click();
                        }
                      }}
                      onKeyDown={(e) => {
                        if (
                          (e.key === "Enter" || e.key === " ") &&
                          !uploadingQuickArt
                        ) {
                          e.preventDefault();
                          quickArtInputRef.current?.click();
                        }
                      }}
                      onDragEnter={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setDraggingQuickArt(true);
                      }}
                      onDragOver={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setDraggingQuickArt(true);
                      }}
                      onDragLeave={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setDraggingQuickArt(false);
                      }}
                      onDrop={async (e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setDraggingQuickArt(false);
                        const file = e.dataTransfer.files?.[0];
                        if (file) {
                          await handleQuickArtFileUpload(file);
                        }
                      }}
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 6,
                        padding: "5px 10px",
                        borderRadius: "var(--radius-sm)",
                        border: `1px dashed ${
                          draggingQuickArt
                            ? "var(--accent-cyan)"
                            : "var(--border-strong)"
                        }`,
                        background: draggingQuickArt
                          ? "var(--accent-cyan-dim)"
                          : "var(--bg-elevated)",
                        fontSize: 12,
                        cursor: uploadingQuickArt ? "wait" : "pointer",
                      }}
                      title="Drop or select PNG, JPEG, or WebP artwork for the selected card"
                    >
                      {uploadingQuickArt ? (
                        <RefreshCw size={13} className="spin" />
                      ) : (
                        <Upload size={13} color="var(--accent-cyan)" />
                      )}
                      <span>
                        {uploadingQuickArt
                          ? "Importing..."
                          : "Drop/Upload Art (PNG/JPG/WebP)"}
                      </span>
                    </div>

                    {debugMode && !webMode ? (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={() => setShowPathImport((v) => !v)}
                      >
                        <ImageIcon size={13} />
                        <span>{showPathImport ? "Hide Path" : "From Path"}</span>
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>

              {debugMode && !webMode && showPathImport && selectedCard ? (
                <form
                  onSubmit={handleQuickArtPathImport}
                  className="inline-form"
                  style={{
                    paddingTop: 6,
                    borderTop: "1px solid var(--border-subtle)",
                    alignItems: "flex-end",
                  }}
                >
                  <div className="field-group input-grow">
                    <FieldLabel
                      htmlFor="quick-art-path-input"
                      label="Local Image Path"
                      optional={false}
                      tooltip="Absolute path on your computer to a PNG, JPG, or WebP artwork image."
                    />
                    <input
                      id="quick-art-path-input"
                      type="text"
                      className="input mono"
                      value={quickArtPath}
                      onChange={(e) => setQuickArtPath(e.target.value)}
                      placeholder="/path/to/card-art.png (Desktop local file path)"
                    />
                  </div>
                  <button
                    type="submit"
                    className="btn btn-cyan btn-sm"
                    disabled={uploadingQuickArt}
                  >
                    <span>Import Path</span>
                  </button>
                </form>
              ) : null}
            </div>
          ) : null}

          {manifest && subView === "cards" ? (
            <CardFormEditor
              packKey={selectedPackKey}
              setCodePrefix={activeSetCodePrefix}
              passcodeBlock={manifest.passcode_block}
              cards={cards}
              mechanics={mechanics}
              allMechanicsByPack={allMechanicsByPack}
              selectedPasscode={selectedPasscode}
              onSelectPasscode={setSelectedPasscode}
              onCardsChanged={handleCardsChanged}
              verifyResults={verifyResults}
              onVerifyResult={(res) =>
                setVerifyResults((prev) => ({
                  ...prev,
                  [res.passcode]: res,
                }))
              }
              artRevisions={artRevisions}
              onArtUpdated={handleArtUpdated}
              artSubstantive={artSubstantive}
              artChangeNote={artChangeNote}
              onArtSubstantiveChange={setArtSubstantive}
              onArtChangeNoteChange={setArtChangeNote}
              onOpenVisualEditor={onOpenVisualEditor}
              onToast={emitToast}
            />
          ) : null}

          {manifest && subView === "mechanics" ? (
            <MechanicsEditor
              packKey={selectedPackKey}
              mechanics={mechanics}
              allMechanicsByPack={allMechanicsByPack}
              setcodeBlock={manifest.setcode_block}
              counterBlock={manifest.counter_block}
              onMechanicsSaved={handleMechanicsSaved}
              onToast={emitToast}
            />
          ) : null}

          {manifest && subView === "publish" ? (
            <PublishPanel
              packKey={selectedPackKey}
              creatorId={manifest.creator_id}
              packId={manifest.pack_id}
              packVersion={String(manifest.pack_version || "1.0.0")}
              sourceUrl={
                typeof manifest.source_url === "string"
                  ? manifest.source_url
                  : undefined
              }
              creatorAnchor={
                typeof manifest.creator_anchor === "string"
                  ? manifest.creator_anchor
                  : undefined
              }
              identityLocked={Boolean(manifest.identity_locked)}
              movedTo={
                typeof manifest.moved_to === "string"
                  ? manifest.moved_to
                  : undefined
              }
              defaultArtPrivacy={
                typeof manifest.art_privacy === "string"
                  ? manifest.art_privacy
                  : "public"
              }
              cards={cards}
              artSubstantive={artSubstantive}
              artChangeNote={artChangeNote}
              verifyResults={verifyResults}
              onVerifyResultsUpdate={setVerifyResults}
              onPackUpdated={(nextKey) => {
                const target = nextKey || selectedPackKey;
                loadWorkspaceList(target);
                loadSelectedPackDetail(target);
              }}
              onToast={emitToast}
            />
          ) : null}
        </>
      ) : null}

      {/* + New Custom Pack Modal */}
      {newPackModalOpen ? (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-labelledby="new-pack-modal-title"
        >
          <div className="modal">
            <div className="modal-header">
              <div>
                <h2 id="new-pack-modal-title" className="modal-title">
                  Create New Custom Pack
                </h2>
                <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 3 }}>
                  {debugMode
                    ? "Initializes a local pack workspace and reserves collision-free passcode, setcode, and counter namespaces."
                    : "Set up a new custom pack workspace with your title, version, and artwork privacy setting."}
                </div>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setNewPackModalOpen(false)}
                aria-label="Close modal"
              >
                <X size={15} />
              </button>
            </div>

            <form onSubmit={handleCreatePack}>
              {/* Verified Creator Identity Banner (Debug Mode only) */}
              {debugMode ? (
                <div
                  style={{
                    padding: "10px 12px",
                    borderRadius: "var(--radius-sm)",
                    background: creatorIdentity?.verified
                      ? "var(--accent-emerald-dim)"
                      : "var(--bg-elevated)",
                    border: `1px solid ${
                      creatorIdentity?.verified
                        ? "var(--accent-emerald-border)"
                        : "var(--border-subtle)"
                    }`,
                    marginBottom: 12,
                    fontSize: 12,
                    lineHeight: 1.45,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 8,
                      flexWrap: "wrap",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                      <ShieldCheck
                        size={14}
                        color={
                          creatorIdentity?.verified
                            ? "var(--accent-emerald)"
                            : "var(--accent-cyan)"
                        }
                      />
                      <strong>
                        {creatorIdentity?.verified
                          ? `Publishing as ${creatorIdentity.creator_id}`
                          : `Local Draft (${
                              creatorIdentity?.creator_id || "auto-assigned"
                            })`}
                      </strong>
                    </div>
                    {creatorIdentity?.creator_anchor ? (
                      <span className="badge badge-emerald mono">
                        {creatorIdentity.creator_anchor}
                      </span>
                    ) : (
                      <span className="badge badge-cyan">Binds on First Publish</span>
                    )}
                  </div>
                  <div style={{ color: "var(--text-secondary)", marginTop: 4 }}>
                    {creatorIdentity?.verified
                      ? "Bound to your verified GitHub account to prevent ID fragmentation and impersonation."
                      : "Work offline right away — on first publish to GitHub, this draft automatically binds to your verified GitHub identity while preserving all passcodes and playtest decks."}
                  </div>
                </div>
              ) : null}

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: 12,
                  marginBottom: 12,
                }}
              >
                <div className="field-group">
                  <FieldLabel
                    htmlFor="new-pack-id-input"
                    label="Pack ID"
                    optional={false}
                    tooltip="Short lowercase slug for this pack (letters, numbers, and hyphens, e.g. astral-knights)."
                  />
                  <input
                    id="new-pack-id-input"
                    type="text"
                    className="input mono"
                    value={newPackId}
                    onChange={(e) => setNewPackId(e.target.value)}
                    placeholder="e.g. astral-knights"
                    required
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="new-set-title-input"
                    label="Set / Pack Title"
                    optional={true}
                    tooltip="Friendly pack name shown in lists and to subscribers. Defaults to your Pack ID if left blank."
                  />
                  <input
                    id="new-set-title-input"
                    type="text"
                    className="input"
                    value={newSetTitle}
                    onChange={(e) => setNewSetTitle(e.target.value)}
                    placeholder="e.g. Astral Knights"
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="new-set-code-input"
                    label="Set Code (Card Prefix)"
                    optional={true}
                    tooltip="Short 3–4 character prefix used when generating card Set IDs (e.g. ASTR-EN001)."
                  />
                  <input
                    id="new-set-code-input"
                    type="text"
                    className="input mono"
                    value={newSetCode}
                    onChange={(e) => setNewSetCode(e.target.value)}
                    placeholder="e.g. ASTR"
                  />
                </div>

                <div className="field-group">
                  <FieldLabel
                    htmlFor="new-pack-version-input"
                    label="Version"
                    optional={true}
                    tooltip="Initial release version number for this pack (defaults to 1.0.0)."
                  />
                  <input
                    id="new-pack-version-input"
                    type="text"
                    className="input mono"
                    value={newPackVersion}
                    onChange={(e) => setNewPackVersion(e.target.value)}
                    placeholder="1.0.0"
                  />
                </div>

                <div className="field-group" style={{ gridColumn: "1 / -1" }}>
                  <FieldLabel
                    htmlFor="new-art-privacy-select"
                    label="Default Art Privacy"
                    optional={false}
                    tooltip="Choose whether card artwork is included publicly with releases or kept in a private friends-only vault."
                  />
                  <select
                    id="new-art-privacy-select"
                    className="select"
                    value={newArtPrivacy}
                    onChange={(e) =>
                      setNewArtPrivacy(
                        e.target.value as "public" | "private_vault"
                      )
                    }
                  >
                    <option value="public">Public GitHub Release Art</option>
                    <option value="private_vault">
                      Friends-Only Private Art Vault
                    </option>
                  </select>
                </div>
              </div>

              <div style={{ marginBottom: 12 }}>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setShowAdvancedIdentity((prev) => !prev)}
                  style={{ paddingLeft: 2, paddingRight: 8, marginBottom: showAdvancedIdentity ? 8 : 0 }}
                >
                  <span>
                    {debugMode
                      ? showAdvancedIdentity
                        ? "Hide Advanced Identity & Repo Options"
                        : "Advanced Identity & Repo Options"
                      : showAdvancedIdentity
                      ? "Hide Repository Options"
                      : "Repository Options"}
                  </span>
                </button>
                {showAdvancedIdentity ? (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: debugMode ? "1fr 1fr" : "1fr",
                      gap: 10,
                      padding: 10,
                      borderRadius: "var(--radius-sm)",
                      background: "var(--bg-elevated)",
                      border: "1px solid var(--border-subtle)",
                    }}
                  >
                    {debugMode ? (
                      <div className="field-group">
                        <FieldLabel
                          htmlFor="new-creator-id-input"
                          label="Custom Creator ID Override"
                          optional={true}
                          tooltip="Optional creator handle override used to derive deterministic passcode, setcode, and counter blocks."
                        />
                        <input
                          id="new-creator-id-input"
                          type="text"
                          className="input mono"
                          value={newCreatorId}
                          onChange={(e) => setNewCreatorId(e.target.value)}
                          placeholder={
                            creatorIdentity?.creator_id || "auto-inherited"
                          }
                        />
                      </div>
                    ) : null}
                    <div className="field-group">
                      <FieldLabel
                        htmlFor="new-source-url-input"
                        label="Source Repo URL"
                        optional={true}
                        tooltip="GitHub repository URL for this pack. Leave blank to auto-fill when you publish."
                      />
                      <input
                        id="new-source-url-input"
                        type="text"
                        className="input mono"
                        value={newSourceUrl}
                        onChange={(e) => setNewSourceUrl(e.target.value)}
                        placeholder="https://github.com/your-handle/edopro-custom-packs"
                      />
                    </div>
                  </div>
                ) : null}
              </div>

              {/* Reserved Block Preview (Debug Mode only) */}
              {debugMode ? (
                <div
                  style={{
                    padding: 12,
                    borderRadius: "var(--radius-md)",
                    background: "var(--bg-elevated)",
                    border: "1px solid var(--border-subtle)",
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 7,
                      fontSize: 12.5,
                      fontWeight: 600,
                      marginBottom: 8,
                    }}
                  >
                    <Blocks size={14} color="var(--accent-cyan)" />
                    <span>Automatically Reserved Creator Blocks</span>
                  </div>
                  {previewBlocks ? (
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      <span className="badge badge-cyan mono">
                        Passcodes: {previewBlocks.passcode.start}..
                        {previewBlocks.passcode.end} (Block #
                        {previewBlocks.passcode.block_index})
                      </span>
                      <span className="badge badge-amber mono">
                        Setcodes: {toHex4(previewBlocks.setcode.start)}..
                        {toHex4(previewBlocks.setcode.end)}
                      </span>
                      <span className="badge badge-emerald mono">
                        Counters: {toHex4(previewBlocks.counter.start)}..
                        {toHex4(previewBlocks.counter.end)}
                      </span>
                    </div>
                  ) : (
                    <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      Enter a Creator ID to preview your deterministic 1,000-card
                      passcode block, 16 setcodes, and 16 counters.
                    </div>
                  )}
                </div>
              ) : null}

              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => setNewPackModalOpen(false)}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={creatingPack}
                >
                  {creatingPack ? (
                    <RefreshCw size={14} className="spin" />
                  ) : (
                    <FolderPlus size={14} />
                  )}
                  <span>
                    {creatingPack ? "Creating Pack..." : "Create Custom Pack"}
                  </span>
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default CreatorPublishPage;
