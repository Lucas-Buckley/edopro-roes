import { useState, type CSSProperties } from "react";
import {
  BookOpen,
  CheckCircle2,
  Download,
  Layers,
  Shield,
  Sparkles,
  UserCheck,
} from "lucide-react";
import { createArtErrorHandler, useArtUrl } from "../../api/useArtUrl";
import { useDebugMode } from "../../context/DebugModeContext";
import {
  ATTRIBUTE_DARK,
  ATTRIBUTE_DIVINE,
  ATTRIBUTE_EARTH,
  ATTRIBUTE_FIRE,
  ATTRIBUTE_LIGHT,
  ATTRIBUTE_WATER,
  ATTRIBUTE_WIND,
  LOCATION_DECK,
  LOCATION_EXTRA,
  LOCATION_GRAVE,
  LOCATION_HAND,
  LOCATION_MZONE,
  LOCATION_OVERLAY,
  LOCATION_REMOVED,
  LOCATION_SZONE,
  TYPE_CONTINUOUS,
  TYPE_COUNTER,
  TYPE_EFFECT,
  TYPE_EQUIP,
  TYPE_FIELD,
  TYPE_FLIP,
  TYPE_FUSION,
  TYPE_GEMINI,
  TYPE_LINK,
  TYPE_MAXIMUM,
  TYPE_MONSTER,
  TYPE_NORMAL,
  TYPE_PENDULUM,
  TYPE_QUICKPLAY,
  TYPE_RITUAL,
  TYPE_SPELL,
  TYPE_SPIRIT,
  TYPE_SPSUMMON,
  TYPE_SYNCHRO,
  TYPE_TOKEN,
  TYPE_TOON,
  TYPE_TRAP,
  TYPE_TRAPMONSTER,
  TYPE_TUNER,
  TYPE_UNION,
  TYPE_XYZ,
} from "../../duel/ocgMessages";

export interface CustomMechanicDefinition {
  name: string;
  summary: string;
  category?: string;
  helper?: string;
}

export interface CardInspectorData {
  code: number;
  name?: string;
  desc?: string;
  pendulumDesc?: string;
  artUrl?: string | null;
  packId?: string | null;
  packKey?: string | null;
  packDisplayName?: string | null;
  creatorId?: string | null;
  creatorAnchor?: string | null;
  creatorDisplayName?: string | null;
  sourceUrl?: string | null;
  type?: number;
  atk?: number;
  def?: number;
  baseAttack?: number;
  baseDefense?: number;
  level?: number;
  rank?: number;
  lscale?: number | null;
  rscale?: number | null;
  link?: number;
  linkMarker?: number;
  attribute?: number;
  race?: bigint | number | string;
  strings?: string[];
  counters?: Array<{ type: number; count: number }>;
  overlayCards?: Array<{ code: number; name?: string }>;
  customTypeLabel?: string;
  customMechanics?: CustomMechanicDefinition[];
  isCustom?: boolean;
  isSubscribed?: boolean;
  isWorkspace?: boolean;
  isFaceDown?: boolean;
}

export type CardLookupFn = (code: number) => CardInspectorData | undefined;

const ATTRIBUTE_LABELS: ReadonlyArray<[number, string]> = [
  [ATTRIBUTE_EARTH, "EARTH"],
  [ATTRIBUTE_WATER, "WATER"],
  [ATTRIBUTE_FIRE, "FIRE"],
  [ATTRIBUTE_WIND, "WIND"],
  [ATTRIBUTE_LIGHT, "LIGHT"],
  [ATTRIBUTE_DARK, "DARK"],
  [ATTRIBUTE_DIVINE, "DIVINE"],
];

const RACE_LABELS: ReadonlyArray<[bigint, string]> = [
  [0x1n, "Warrior"],
  [0x2n, "Spellcaster"],
  [0x4n, "Fairy"],
  [0x8n, "Fiend"],
  [0x10n, "Zombie"],
  [0x20n, "Machine"],
  [0x40n, "Aqua"],
  [0x80n, "Pyro"],
  [0x100n, "Rock"],
  [0x200n, "Winged Beast"],
  [0x400n, "Plant"],
  [0x800n, "Insect"],
  [0x1000n, "Thunder"],
  [0x2000n, "Dragon"],
  [0x4000n, "Beast"],
  [0x8000n, "Beast-Warrior"],
  [0x10000n, "Dinosaur"],
  [0x20000n, "Fish"],
  [0x40000n, "Sea Serpent"],
  [0x80000n, "Reptile"],
  [0x100000n, "Psychic"],
  [0x200000n, "Divine-Beast"],
  [0x400000n, "Creator God"],
  [0x800000n, "Wyrm"],
  [0x1000000n, "Cyberse"],
  [0x2000000n, "Illusion"],
  [0x4000000n, "Cyborg"],
  [0x8000000n, "Magical Knight"],
  [0x10000000n, "High Dragon"],
  [0x20000000n, "Omega Psychic"],
  [0x40000000n, "Celestial Warrior"],
  [0x80000000n, "Galaxy"],
  [0x200000000n, "Celestial"],
  [0x4000000000000000n, "Yokai"],
];

const SYSTEM_DESC_LABELS: Record<number, string> = {
  0: "Activate Effect",
  1: "Activate",
  2: "Special Summon",
  3: "Normal Summon",
  1100: "Normal Summon",
  1150: "Activate",
  1151: "Normal Summon",
  1152: "Special Summon",
  1153: "Set",
  1154: "Pendulum Summon",
  1155: "Flip Summon",
  1160: "Place in Pendulum Zone",
  1161: "Activate Effect",
  1162: "Flip Summon",
  1163: "Link Summon",
  1164: "Synchro Summon",
  1165: "Xyz Summon",
  1166: "Ritual Summon",
  1167: "Fusion Summon",
};

const HINT_SELECT_LABELS: Record<number, string> = {
  500: "Select card(s)",
  501: "Select card(s) to discard",
  502: "Select card(s) to destroy",
  503: "Select card(s) to banish",
  504: "Select card(s) to send to the GY",
  505: "Select card(s) to return to hand",
  506: "Select card(s) to add to your hand",
  507: "Select card(s) to return to the Deck",
  508: "Select monster(s) to Summon",
  509: "Select monster(s) to Special Summon",
  510: "Select card(s) to activate",
  511: "Select card(s) to remove",
  512: "Select card(s) to equip",
  513: "Select monster(s) to Tribute",
  514: "Select card(s) to reveal",
  515: "Select card(s) to Set",
  516: "Select monster(s) to change position",
  517: "Select a battle position",
  518: "Select monster(s) to take control of",
  519: "Select Xyz Material(s)",
  526: "Select monster(s)",
  532: "Select Fusion Material(s)",
  533: "Select Synchro Material(s)",
  534: "Select Xyz Material(s)",
  535: "Select Link Material(s)",
  549: "Select target(s)",
  551: "Select a zone",
  560: "Select card(s) to declare",
  562: "Select Attribute(s)",
  563: "Select Monster Type(s)",
};

export function describeLocation(location: number): string {
  const base = location & ~LOCATION_OVERLAY;
  const parts: string[] = [];
  if (base & LOCATION_DECK) parts.push("Deck");
  if (base & LOCATION_HAND) parts.push("Hand");
  if (base & LOCATION_MZONE) parts.push("Monster Zone");
  if (base & LOCATION_SZONE) parts.push("Spell/Trap Zone");
  if (base & LOCATION_GRAVE) parts.push("GY");
  if (base & LOCATION_REMOVED) parts.push("Banished");
  if (base & LOCATION_EXTRA) parts.push("Extra Deck");
  const label = parts.join("/") || `Loc(${location})`;
  return location & LOCATION_OVERLAY ? `${label} (Overlay)` : label;
}

export function describeHintSelectMsg(hintData: bigint): string {
  const num = Number(hintData);
  return HINT_SELECT_LABELS[num] ?? `Selection (#${num})`;
}

export function describeOcgDesc(
  desc: bigint,
  lookupCard: CardLookupFn,
  fallbackCode?: number
): string {
  if (desc === 0n) {
    return "Activate Effect";
  }
  if (desc < 10000n) {
    const sys = SYSTEM_DESC_LABELS[Number(desc)];
    if (sys) return sys;
  }
  if (desc >= 16n) {
    const cardCode = Number(desc >> 4n);
    const strIdx = Number(desc & 0xfn);
    const fromDesc = lookupCard(cardCode)?.strings?.[strIdx];
    if (fromDesc && fromDesc.trim()) return fromDesc;
    if (fallbackCode && fallbackCode !== cardCode) {
      const fromFallback = lookupCard(fallbackCode)?.strings?.[strIdx];
      if (fromFallback && fromFallback.trim()) return fromFallback;
    }
    return `Effect #${strIdx + 1}`;
  }
  return `Option #${desc.toString()}`;
}

export function formatAttributeLabel(attribute?: number): string {
  if (!attribute) return "";
  const names: string[] = [];
  for (const [bit, label] of ATTRIBUTE_LABELS) {
    if ((attribute & bit) !== 0) names.push(label);
  }
  return names.join(" / ");
}

export function formatRaceLabel(
  race?: bigint | number | string,
  debugMode = false
): string {
  if (race === undefined || race === null || race === 0 || race === 0n || race === "0") {
    return "";
  }
  let val = 0n;
  try {
    val = typeof race === "bigint" ? race : BigInt(race);
  } catch {
    return "";
  }
  const names: string[] = [];
  for (const [bit, label] of RACE_LABELS) {
    if ((val & bit) !== 0n) names.push(label);
  }
  if (names.length === 0 && val > 0n) {
    return debugMode ? `Custom Type (0x${val.toString(16)})` : "Custom Type";
  }
  return names.join(" / ");
}

export function formatCardTypeLabel(type?: number, customTypeLabel?: string): string {
  if (customTypeLabel) return customTypeLabel;
  if (!type) return "Card";
  if (type & TYPE_MONSTER) {
    const subs: string[] = [];
    if (type & TYPE_FUSION) subs.push("Fusion");
    if (type & TYPE_RITUAL) subs.push("Ritual");
    if (type & TYPE_SYNCHRO) subs.push("Synchro");
    if (type & TYPE_XYZ) subs.push("Xyz");
    if (type & TYPE_PENDULUM) subs.push("Pendulum");
    if (type & TYPE_LINK) subs.push("Link");
    if (type & TYPE_MAXIMUM) subs.push("Maximum");
    if (type & TYPE_SPSUMMON) subs.push("Special Summon");
    if (type & TYPE_SPIRIT) subs.push("Spirit");
    if (type & TYPE_UNION) subs.push("Union");
    if (type & TYPE_GEMINI) subs.push("Gemini");
    if (type & TYPE_FLIP) subs.push("Flip");
    if (type & TYPE_TOON) subs.push("Toon");
    if (type & TYPE_TUNER) subs.push("Tuner");
    if (type & TYPE_TOKEN) subs.push("Token");
    if (type & TYPE_NORMAL) subs.push("Normal");
    else if (type & TYPE_EFFECT) subs.push("Effect");
    return subs.length > 0 ? `Monster (${subs.join(" / ")})` : "Monster";
  }
  if (type & TYPE_SPELL) {
    if (type & TYPE_QUICKPLAY) return "Quick-Play Spell";
    if (type & TYPE_CONTINUOUS) return "Continuous Spell";
    if (type & TYPE_EQUIP) return "Equip Spell";
    if (type & TYPE_FIELD) return "Field Spell";
    if (type & TYPE_RITUAL) return "Ritual Spell";
    return "Normal Spell";
  }
  if (type & TYPE_TRAP) {
    if (type & TYPE_COUNTER) return "Counter Trap";
    if (type & TYPE_CONTINUOUS) return "Continuous Trap";
    if (type & TYPE_TRAPMONSTER) return "Trap Monster";
    return "Normal Trap";
  }
  return "Card";
}

export const BUILTIN_MECHANIC_GLOSSARY: ReadonlyArray<{
  key: string;
  name: string;
  summary: string;
}> = [
  {
    key: "seal",
    name: "Seal",
    summary:
      "Sealed monsters are locked face-down or bound in-place on the field: they cannot be used as material, cannot attack, and their effects are suppressed until unsealed.",
  },
  {
    key: "undying",
    name: "Undying",
    summary:
      "Schedules this monster to return by Special Summon during the designated Standby Phase after leaving the field; this trigger and its activation cannot be negated.",
  },
  {
    key: "transcendent",
    name: "Transcendent",
    summary:
      "Custom boss subtype representing cards placed/invoked beyond normal Summoning limits, often paired with Pendulum/Extra Deck persistence and non-negatable judgment effects.",
  },
  {
    key: "mantle",
    name: "Mantle",
    summary:
      "Equip/Attachment Spell archetype that grants escalating ATK/protection bonuses and interacts with Sealed or Undying cards.",
  },
];

export interface CardArtThumbProps {
  code: number;
  artUrl?: string | null;
  packKey?: string | null;
  alt: string;
  className?: string;
  style?: CSSProperties;
  size?: "small" | "full";
}

export function CardArtThumb({
  code,
  artUrl,
  packKey,
  alt,
  className,
  style,
  size = "small",
}: CardArtThumbProps) {
  const src = useArtUrl(artUrl || packKey || undefined, code, {
    size,
    fallback: true,
  });
  const handleError = createArtErrorHandler({
    pathOrEndpoint: artUrl,
    officialCode: code,
    packRef: packKey,
  });

  return (
    <img
      src={src}
      alt={alt}
      className={className}
      style={style}
      onError={handleError}
      loading="lazy"
    />
  );
}

export interface CardInspectorPanelProps {
  card: CardInspectorData | null;
  lookupCard?: CardLookupFn;
  onInspectCode?: (code: number) => void;
  onSubscribePack?: (card: CardInspectorData) => Promise<void> | void;
  subscribingPackKey?: string | null;
}

export function CardInspectorPanel({
  card,
  lookupCard,
  onInspectCode,
  onSubscribePack,
  subscribingPackKey,
}: CardInspectorPanelProps) {
  const { debugMode } = useDebugMode();
  const [tab, setTab] = useState<"card" | "mechanics">("card");

  const resolvedCard =
    card && !card.isFaceDown && card.code > 0
      ? { ...(lookupCard?.(card.code) ?? {}), ...card }
      : card;

  const isVisibleCard = Boolean(resolvedCard && resolvedCard.code > 0 && !resolvedCard.isFaceDown);

  const detectedMechanics: CustomMechanicDefinition[] = (() => {
    if (!isVisibleCard || !resolvedCard) return [];
    const list: CustomMechanicDefinition[] = [];
    const seen = new Set<string>();
    for (const m of resolvedCard.customMechanics ?? []) {
      const k = m.name.trim().toLowerCase();
      if (k && !seen.has(k)) {
        seen.add(k);
        list.push(m);
      }
    }
    const textBlob = `${resolvedCard.desc ?? ""}\n${resolvedCard.pendulumDesc ?? ""}\n${
      resolvedCard.customTypeLabel ?? ""
    }`.toLowerCase();
    for (const item of BUILTIN_MECHANIC_GLOSSARY) {
      if (textBlob.includes(item.key) && !seen.has(item.name.toLowerCase())) {
        seen.add(item.name.toLowerCase());
        list.push({
          name: item.name,
          summary: item.summary,
          category: "Custom Mechanic",
        });
      }
    }
    return list;
  })();

  const isCustomPackCard = Boolean(
    isVisibleCard &&
      resolvedCard &&
      (resolvedCard.isCustom ||
        resolvedCard.packKey ||
        resolvedCard.packId ||
        resolvedCard.creatorAnchor ||
        resolvedCard.creatorId ||
        resolvedCard.code >= 990000000)
  );

  const subscribeBusy = Boolean(
    subscribingPackKey &&
      resolvedCard &&
      (subscribingPackKey === resolvedCard.packKey || subscribingPackKey === resolvedCard.packId)
  );

  return (
    <aside className="inspector-panel" aria-label="Card Inspector">
      <div className="inspector-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "card"}
          className={`inspector-tab ${tab === "card" ? "active" : ""}`}
          onClick={() => setTab("card")}
        >
          <BookOpen size={14} />
          <span>Card &amp; PSCT</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "mechanics"}
          className={`inspector-tab ${tab === "mechanics" ? "active" : ""}`}
          onClick={() => setTab("mechanics")}
        >
          <Sparkles size={14} />
          <span>
            Custom Mechanics
            {detectedMechanics.length > 0 ? ` (${detectedMechanics.length})` : ""}
          </span>
        </button>
      </div>

      {!resolvedCard ? (
        <div className="empty-state" style={{ padding: "26px 14px" }}>
          <Layers size={22} color="var(--text-muted)" />
          <h3>Inspect Any Card</h3>
          <p>
            Click any card on the field, in your hand, in the GY/Banish piles, or in a selection
            prompt to inspect artwork, live ATK/DEF, PSCT text, and custom mechanics.
          </p>
        </div>
      ) : resolvedCard.isFaceDown || resolvedCard.code <= 0 ? (
        <div className="empty-state" style={{ padding: "26px 14px" }}>
          <Shield size={22} color="var(--text-muted)" />
          <h3>Face-Down / Hidden Card</h3>
          <p>This card is private to its controller until flipped face-up or revealed.</p>
        </div>
      ) : tab === "card" ? (
        <>
          <div className="inspector-hero">
            <CardArtThumb
              code={resolvedCard.code}
              artUrl={resolvedCard.artUrl}
              packKey={resolvedCard.packKey}
              alt={resolvedCard.name || `Card #${resolvedCard.code}`}
              className="inspector-art"
              size="full"
            />
            <div style={{ minWidth: 0, flex: 1 }}>
              <h3 className="inspector-title">
                {resolvedCard.name || `Card #${resolvedCard.code}`}
              </h3>
              {debugMode ? (
                <div className="inspector-code">#{resolvedCard.code}</div>
              ) : null}

              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  gap: 5,
                  marginTop: 7,
                }}
              >
                <span className="badge badge-amber">
                  {formatCardTypeLabel(resolvedCard.type, resolvedCard.customTypeLabel)}
                </span>
                {resolvedCard.attribute ? (
                  <span className="badge badge-cyan">
                    {formatAttributeLabel(resolvedCard.attribute)}
                  </span>
                ) : null}
                {resolvedCard.race ? (
                  <span className="badge">{formatRaceLabel(resolvedCard.race, debugMode)}</span>
                ) : null}
                {resolvedCard.rank ? (
                  <span className="badge">Rank {resolvedCard.rank}</span>
                ) : resolvedCard.link ? (
                  <span className="badge">LINK-{resolvedCard.link}</span>
                ) : resolvedCard.level ? (
                  <span className="badge">Lv {resolvedCard.level}</span>
                ) : null}
                {(resolvedCard.lscale !== undefined && resolvedCard.lscale !== null) ||
                (resolvedCard.rscale !== undefined && resolvedCard.rscale !== null) ? (
                  <span className="badge badge-cyan">
                    Scale {resolvedCard.lscale ?? 0}/{resolvedCard.rscale ?? 0}
                  </span>
                ) : null}
              </div>

              {(resolvedCard.type === undefined || (resolvedCard.type & TYPE_MONSTER) !== 0) &&
              (resolvedCard.atk !== undefined || resolvedCard.def !== undefined) ? (
                <div
                  className="mono"
                  style={{
                    marginTop: 8,
                    fontSize: 12.5,
                    fontWeight: 700,
                    color: "var(--text-primary)",
                  }}
                >
                  ATK {resolvedCard.atk !== undefined ? (resolvedCard.atk < 0 ? "?" : resolvedCard.atk) : "?"}
                  {resolvedCard.baseAttack !== undefined &&
                  resolvedCard.atk !== resolvedCard.baseAttack ? (
                    <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                      {" "}
                      ({resolvedCard.baseAttack})
                    </span>
                  ) : null}
                  {(resolvedCard.type ?? 0) & TYPE_LINK ? null : (
                    <>
                      {" / DEF "}
                      {resolvedCard.def !== undefined
                        ? resolvedCard.def < 0
                          ? "?"
                          : resolvedCard.def
                        : "?"}
                      {resolvedCard.baseDefense !== undefined &&
                      resolvedCard.def !== resolvedCard.baseDefense ? (
                        <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                          {" "}
                          ({resolvedCard.baseDefense})
                        </span>
                      ) : null}
                    </>
                  )}
                </div>
              ) : null}
            </div>
          </div>

          {resolvedCard.counters && resolvedCard.counters.length > 0 ? (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
              {resolvedCard.counters.map((c) => (
                <span key={c.type} className="badge badge-cyan">
                  {debugMode
                    ? `Counter 0x${c.type.toString(16)}: ${c.count}`
                    : `Counters: ${c.count}`}
                </span>
              ))}
            </div>
          ) : null}

          {resolvedCard.pendulumDesc ? (
            <div>
              <div className="field-label" style={{ marginBottom: 4 }}>
                Pendulum Effect
              </div>
              <div className="inspector-psct">{resolvedCard.pendulumDesc}</div>
            </div>
          ) : null}

          <div>
            <div className="field-label" style={{ marginBottom: 4 }}>
              Card Text / PSCT
            </div>
            <div className="inspector-psct">
              {resolvedCard.desc?.trim() || "No card description available."}
            </div>
          </div>

          {resolvedCard.overlayCards && resolvedCard.overlayCards.length > 0 ? (
            <div>
              <div className="field-label" style={{ marginBottom: 4 }}>
                Xyz Materials ({resolvedCard.overlayCards.length})
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
                {resolvedCard.overlayCards.map((ov, idx) => (
                  <button
                    key={`${ov.code}-${idx}`}
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => ov.code > 0 && onInspectCode?.(ov.code)}
                  >
                    {ov.name || `#${ov.code}`}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {detectedMechanics.length > 0 ? (
            detectedMechanics.map((mech) => (
              <div key={mech.name} className="inspector-mechanic-card">
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 6,
                  }}
                >
                  <strong style={{ fontSize: 13, color: "var(--accent-amber)" }}>
                    {mech.name}
                  </strong>
                  {mech.category ? (
                    <span className="badge badge-cyan">{mech.category}</span>
                  ) : null}
                </div>
                <div style={{ fontSize: 12, color: "var(--text-secondary)", lineHeight: 1.45 }}>
                  {mech.summary}
                </div>
                {debugMode && mech.helper ? (
                  <div className="mono" style={{ fontSize: 11, color: "var(--text-muted)" }}>
                    {mech.helper}
                  </div>
                ) : null}
              </div>
            ))
          ) : (
            <div className="callout">
              <Sparkles size={16} color="var(--text-muted)" />
              <span>
                No custom mechanic glossary entries attached to this card. Official Yu-Gi-Oh! PSCT
                rules apply.
              </span>
            </div>
          )}

          {isCustomPackCard ? (
            <div className="inspector-creator-box">
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                }}
              >
                <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                  <UserCheck
                    size={14}
                    style={{ verticalAlign: "text-bottom", marginRight: 5 }}
                  />
                  Creator Attribution
                </span>
                {resolvedCard.isWorkspace ? (
                  <span className="badge badge-amber">Workspace Pack</span>
                ) : resolvedCard.isSubscribed ? (
                  <span className="badge badge-emerald">
                    <CheckCircle2 size={12} />
                    Subscribed
                  </span>
                ) : (
                  <span className="badge badge-cyan">Custom Pack</span>
                )}
              </div>

              {resolvedCard.creatorDisplayName || resolvedCard.creatorAnchor || resolvedCard.creatorId ? (
                <div style={{ color: "var(--text-secondary)" }}>
                  Creator:{" "}
                  <span
                    className={debugMode ? "mono" : undefined}
                    style={{ color: "var(--text-primary)" }}
                  >
                    {resolvedCard.creatorDisplayName ||
                      resolvedCard.creatorAnchor ||
                      resolvedCard.creatorId}
                  </span>
                </div>
              ) : null}

              {resolvedCard.packDisplayName || resolvedCard.packKey || resolvedCard.packId ? (
                <div style={{ color: "var(--text-secondary)" }}>
                  Pack:{" "}
                  <span
                    className={debugMode ? "mono" : undefined}
                    style={{ color: "var(--accent-cyan)" }}
                  >
                    {debugMode
                      ? resolvedCard.packKey || resolvedCard.packId
                      : resolvedCard.packDisplayName ||
                        resolvedCard.packId ||
                        "Custom Pack"}
                  </span>
                </div>
              ) : null}

              {debugMode && resolvedCard.sourceUrl ? (
                <div
                  className="mono"
                  style={{
                    fontSize: 11,
                    color: "var(--text-muted)",
                    wordBreak: "break-all",
                  }}
                >
                  {resolvedCard.sourceUrl}
                </div>
              ) : null}

              {onSubscribePack &&
              !resolvedCard.isSubscribed &&
              !resolvedCard.isWorkspace &&
              (resolvedCard.sourceUrl || resolvedCard.packKey || resolvedCard.packId) ? (
                <button
                  type="button"
                  className="btn btn-cyan btn-sm"
                  disabled={subscribeBusy}
                  onClick={() => void onSubscribePack(resolvedCard)}
                >
                  <Download size={13} />
                  <span>{subscribeBusy ? "Subscribing..." : "Subscribe to Pack"}</span>
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      )}
    </aside>
  );
}
