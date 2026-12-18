import { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Search,
  ShieldAlert,
  X,
} from "lucide-react";
import { studioApi, type OfficialCardSummary } from "../../api/client";
import {
  ATTRIBUTE_DARK,
  ATTRIBUTE_DIVINE,
  ATTRIBUTE_EARTH,
  ATTRIBUTE_FIRE,
  ATTRIBUTE_LIGHT,
  ATTRIBUTE_WATER,
  ATTRIBUTE_WIND,
  POS_FACEDOWN_ATTACK,
  POS_FACEDOWN_DEFENSE,
  POS_FACEUP_ATTACK,
  POS_FACEUP_DEFENSE,
  buildAnnounceAttribResponse,
  buildAnnounceCardResponse,
  buildAnnounceNumberResponse,
  buildAnnounceRaceResponse,
  buildEffectYnResponse,
  buildOptionResponse,
  buildPositionResponse,
  buildRockPaperScissorsResponse,
  buildSelectCardResponse,
  buildSelectChainResponse,
  buildSelectCounterResponse,
  buildSelectSumResponse,
  buildSelectUnselectCardResponse,
  buildSortCardResponse,
  buildSortChainResponse,
  buildTributeResponse,
  buildYesNoResponse,
  type ParsedPromptMessage,
  type SelectSumOption,
} from "../../duel/ocgMessages";
import {
  CardArtThumb,
  describeHintSelectMsg,
  describeLocation,
  describeOcgDesc,
  type CardInspectorData,
  type CardLookupFn,
} from "./CardInspectorPanel";
import { useDebugMode } from "../../context/DebugModeContext";

const RACE_CHOICES: ReadonlyArray<{ bit: bigint; label: string }> = [
  { bit: 0x1n, label: "Warrior" },
  { bit: 0x2n, label: "Spellcaster" },
  { bit: 0x4n, label: "Fairy" },
  { bit: 0x8n, label: "Fiend" },
  { bit: 0x10n, label: "Zombie" },
  { bit: 0x20n, label: "Machine" },
  { bit: 0x40n, label: "Aqua" },
  { bit: 0x80n, label: "Pyro" },
  { bit: 0x100n, label: "Rock" },
  { bit: 0x200n, label: "Winged Beast" },
  { bit: 0x400n, label: "Plant" },
  { bit: 0x800n, label: "Insect" },
  { bit: 0x1000n, label: "Thunder" },
  { bit: 0x2000n, label: "Dragon" },
  { bit: 0x4000n, label: "Beast" },
  { bit: 0x8000n, label: "Beast-Warrior" },
  { bit: 0x10000n, label: "Dinosaur" },
  { bit: 0x20000n, label: "Fish" },
  { bit: 0x40000n, label: "Sea Serpent" },
  { bit: 0x80000n, label: "Reptile" },
  { bit: 0x100000n, label: "Psychic" },
  { bit: 0x200000n, label: "Divine-Beast" },
  { bit: 0x400000n, label: "Creator God" },
  { bit: 0x800000n, label: "Wyrm" },
  { bit: 0x1000000n, label: "Cyberse" },
  { bit: 0x2000000n, label: "Illusion" },
  { bit: 0x4000000n, label: "Cyborg" },
  { bit: 0x8000000n, label: "Magical Knight" },
  { bit: 0x10000000n, label: "High Dragon" },
  { bit: 0x20000000n, label: "Omega Psychic" },
  { bit: 0x40000000n, label: "Celestial Warrior" },
  { bit: 0x80000000n, label: "Galaxy" },
  { bit: 0x200000000n, label: "Celestial" },
  { bit: 0x4000000000000000n, label: "Yokai" },
];

const ATTRIB_CHOICES: ReadonlyArray<{ bit: number; label: string }> = [
  { bit: ATTRIBUTE_EARTH, label: "EARTH" },
  { bit: ATTRIBUTE_WATER, label: "WATER" },
  { bit: ATTRIBUTE_FIRE, label: "FIRE" },
  { bit: ATTRIBUTE_WIND, label: "WIND" },
  { bit: ATTRIBUTE_LIGHT, label: "LIGHT" },
  { bit: ATTRIBUTE_DARK, label: "DARK" },
  { bit: ATTRIBUTE_DIVINE, label: "DIVINE" },
];

function selectSumCheckExact(
  oparam: number[],
  index: number,
  acc: number
): boolean {
  if (acc === 0 || index === oparam.length) return false;
  const param = oparam[index] ?? 0;
  const o1 = param & 0xffff;
  const o2 = (param >>> 16) & 0xffff;
  if (index === oparam.length - 1) {
    return acc === o1 || (o2 > 0 && acc === o2);
  }
  return (
    (acc > o1 && selectSumCheckExact(oparam, index + 1, acc - o1)) ||
    (o2 > 0 && acc > o2 && selectSumCheckExact(oparam, index + 1, acc - o2))
  );
}

function isSumSelectionValid(
  selectMode: number,
  targetSum: number,
  min: number,
  max: number,
  mustSelect: SelectSumOption[],
  selected: SelectSumOption[]
): boolean {
  if (selectMode === 0) {
    if (selected.length < min || selected.length > max) return false;
    const params = [
      ...mustSelect.map((c) => c.sumParam),
      ...selected.map((c) => c.sumParam),
    ];
    return selectSumCheckExact(params, 0, targetSum);
  }
  if (selected.length === 0 && mustSelect.length === 0) return false;
  let sum = 0;
  let mx = 0;
  let mn = 0x7fffffff;
  for (const item of [...mustSelect, ...selected]) {
    const o1 = item.sumParam & 0xffff;
    const o2 = (item.sumParam >>> 16) & 0xffff;
    const ms = o2 > 0 && o2 < o1 ? o2 : o1;
    sum += ms;
    mx += o2 > o1 ? o2 : o1;
    if (ms < mn) mn = ms;
  }
  return mx >= targetSum && sum - mn < targetSum;
}

export interface PromptModalProps {
  prompt: ParsedPromptMessage;
  playerName: string;
  lastHint?: { hintType: number; player: number; data: bigint } | null;
  lookupCard: CardLookupFn;
  knownCards?: CardInspectorData[];
  onInspectCard: (card: CardInspectorData) => void;
  onSubmitResponse: (responseBytes: Uint8Array) => void;
}

const COMMON_COUNTER_NAMES: Record<number, string> = {
  0x1: "Spell Counter",
  0x1009: "Venom Counter",
  0x100e: "A-Counter",
  0x1015: "Ice Counter",
  0x1019: "Fog Counter",
  0x1021: "Guard Counter",
  0x1024: "Bushido Counter",
  0x1041: "Predator Counter",
};

export function PromptModal({
  prompt,
  playerName,
  lastHint,
  lookupCard,
  knownCards = [],
  onInspectCard,
  onSubmitResponse,
}: PromptModalProps) {
  const { debugMode } = useDebugMode();
  const [selectedIndices, setSelectedIndices] = useState<number[]>([]);
  const [counterCounts, setCounterCounts] = useState<number[]>([]);
  const [sortOrder, setSortOrder] = useState<number[]>([]);
  const [raceMask, setRaceMask] = useState<bigint>(0n);
  const [attribMask, setAttribMask] = useState<number>(0);
  const [announceQuery, setAnnounceQuery] = useState("");
  const [announceCodeInput, setAnnounceCodeInput] = useState("");
  const [officialResults, setOfficialResults] = useState<OfficialCardSummary[]>([]);
  const [searchingOfficial, setSearchingOfficial] = useState(false);

  // Reset local modal selection state whenever the prompt changes.
  useEffect(() => {
    setSelectedIndices([]);
    setRaceMask(0n);
    setAttribMask(0);
    setAnnounceQuery("");
    setAnnounceCodeInput("");
    setOfficialResults([]);
    if (prompt.type === "MSG_SELECT_COUNTER") {
      setCounterCounts(new Array(prompt.cards.length).fill(0));
    } else {
      setCounterCounts([]);
    }
    if (prompt.type === "MSG_SORT_CARD" || prompt.type === "MSG_SORT_CHAIN") {
      setSortOrder(prompt.cards.map((_, i) => i));
    } else {
      setSortOrder([]);
    }
  }, [prompt]);

  const filteredKnownCards = useMemo(() => {
    if (prompt.type !== "MSG_ANNOUNCE_CARD") return [];
    const q = announceQuery.trim().toLowerCase();
    const list = knownCards.filter((c) => c.code > 0);
    if (!q) return list.slice(0, 24);
    return list
      .filter(
        (c) =>
          (c.name ?? "").toLowerCase().includes(q) || String(c.code).includes(q)
      )
      .slice(0, 24);
  }, [announceQuery, knownCards, prompt.type]);

  // These prompts are handled directly on DuelField rather than a blocking modal.
  if (
    prompt.type === "MSG_SELECT_IDLECMD" ||
    prompt.type === "MSG_SELECT_BATTLECMD" ||
    prompt.type === "MSG_SELECT_PLACE" ||
    prompt.type === "MSG_SELECT_DISFIELD"
  ) {
    return null;
  }

  const hintText =
    lastHint && lastHint.hintType === 3 && lastHint.data > 0n
      ? describeHintSelectMsg(lastHint.data)
      : null;

  const formatCardLocation = (
    controler: number,
    location: number,
    sequence?: number
  ) => {
    const loc = describeLocation(location);
    if (debugMode) {
      const slot = sequence !== undefined ? ` #${sequence + 1}` : "";
      return `P${controler + 1} ${loc}${slot}`;
    }
    const actingPlayer = "player" in prompt ? prompt.player : 0;
    const owner = controler === actingPlayer ? "Your" : "Opponent's";
    return `${owner} ${loc}`;
  };

  const inspectCode = (code: number) => {
    if (code <= 0) return;
    const info = lookupCard(code);
    onInspectCard(info ?? { code });
  };

  const toggleIndex = (idx: number, maxPick: number) => {
    setSelectedIndices((prev) => {
      if (prev.includes(idx)) {
        return prev.filter((i) => i !== idx);
      }
      if (maxPick === 1) {
        return [idx];
      }
      if (prev.length >= maxPick) {
        return prev;
      }
      return [...prev, idx];
    });
  };

  const handleSearchOfficialAnnounce = async () => {
    const q = announceQuery.trim();
    if (!q) return;
    setSearchingOfficial(true);
    try {
      const res = await studioApi.searchOfficialCards({ query: q, limit: 20 });
      setOfficialResults(res.items ?? []);
    } catch {
      setOfficialResults([]);
    } finally {
      setSearchingOfficial(false);
    }
  };

  const renderCardButton = (
    item: { code: number; locationLabel: string; subtitle?: string },
    idx: number,
    isSelected: boolean,
    onClick: () => void
  ) => {
    const meta = item.code > 0 ? lookupCard(item.code) : undefined;
    const title =
      item.code <= 0
        ? "Hidden Card"
        : meta?.name || `Card #${item.code}`;
    return (
      <button
        key={`${item.code}-${idx}`}
        type="button"
        className={`duel-prompt-card-btn ${isSelected ? "selected" : ""}`}
        onClick={() => {
          if (item.code > 0) inspectCode(item.code);
          onClick();
        }}
      >
        {item.code > 0 ? (
          <CardArtThumb
            code={item.code}
            artUrl={meta?.artUrl}
            packKey={meta?.packKey}
            alt={title}
            className="duel-prompt-card-img"
          />
        ) : (
          <div className="duel-card-back" style={{ width: 40, height: 58 }}>
            ?
          </div>
        )}
        <div style={{ minWidth: 0, flex: 1 }}>
          <div
            style={{
              fontSize: 12,
              fontWeight: 600,
              color: "var(--text-primary)",
              overflow: "hidden",
              textOverflow: "ellipsis",
              whiteSpace: "nowrap",
            }}
          >
            {title}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
            {item.locationLabel}
          </div>
          {item.subtitle ? (
            <div style={{ fontSize: 10.5, color: "var(--accent-cyan)", marginTop: 2 }}>
              {item.subtitle}
            </div>
          ) : null}
        </div>
      </button>
    );
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Duel Prompt">
      <div className="modal">
        <div className="modal-header">
          <div>
            <h3 className="modal-title">
              {prompt.type === "MSG_SELECT_CARD" && (hintText || "Select Card(s)")}
              {prompt.type === "MSG_SELECT_CHAIN" &&
                (prompt.forced ? "Mandatory Chain Trigger" : "Activate Chain Effect?")}
              {prompt.type === "MSG_SELECT_YESNO" && "Confirm Decision"}
              {prompt.type === "MSG_SELECT_EFFECTYN" && "Activate Optional Effect?"}
              {prompt.type === "MSG_SELECT_OPTION" && "Choose Effect Option"}
              {prompt.type === "MSG_SELECT_POSITION" && "Select Battle Position"}
              {prompt.type === "MSG_SELECT_TRIBUTE" && "Select Monster(s) to Tribute"}
              {prompt.type === "MSG_SELECT_SUM" && "Select Material(s) Matching Sum"}
              {prompt.type === "MSG_SELECT_UNSELECT_CARD" && "Select or Unselect Card"}
              {prompt.type === "MSG_SELECT_COUNTER" && "Select Counters to Remove"}
              {prompt.type === "MSG_ANNOUNCE_RACE" && "Declare Monster Type"}
              {prompt.type === "MSG_ANNOUNCE_ATTRIB" && "Declare Attribute"}
              {prompt.type === "MSG_ANNOUNCE_CARD" && "Declare a Card Name"}
              {prompt.type === "MSG_ANNOUNCE_NUMBER" && "Declare a Number"}
              {(prompt.type === "MSG_SORT_CARD" || prompt.type === "MSG_SORT_CHAIN") &&
                (prompt.type === "MSG_SORT_CHAIN" ? "Order Simultaneous Chains" : "Order Cards")}
              {prompt.type === "MSG_ROCK_PAPER_SCISSORS" && "Rock-Paper-Scissors"}
            </h3>
            <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
              Decision for <strong style={{ color: "var(--accent-amber)" }}>{playerName}</strong>
            </div>
          </div>
          {debugMode ? (
            <span className="badge badge-cyan">{prompt.type.replace("MSG_", "")}</span>
          ) : null}
        </div>

        {/* MSG_SELECT_YESNO */}
        {prompt.type === "MSG_SELECT_YESNO" && (
          <div>
            <p style={{ margin: "0 0 14px", color: "var(--text-primary)" }}>
              {describeOcgDesc(prompt.desc, lookupCard)}
            </p>
            <div className="modal-footer" style={{ marginTop: 12 }}>
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => onSubmitResponse(buildYesNoResponse(false))}
              >
                <X size={14} />
                <span>No</span>
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => onSubmitResponse(buildYesNoResponse(true))}
              >
                <Check size={14} />
                <span>Yes</span>
              </button>
            </div>
          </div>
        )}

        {/* MSG_SELECT_EFFECTYN */}
        {prompt.type === "MSG_SELECT_EFFECTYN" && (() => {
          const meta = lookupCard(prompt.code);
          const descLabel = describeOcgDesc(
            prompt.desc,
            lookupCard,
            prompt.code
          );
          return (
            <div>
              <div className="preview-card-item" style={{ marginBottom: 14 }}>
                <CardArtThumb
                  code={prompt.code}
                  artUrl={meta?.artUrl}
                  packKey={meta?.packKey}
                  alt={meta?.name || `Card #${prompt.code}`}
                  className="preview-card-art"
                />
                <div>
                  <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                    {meta?.name || `Card #${prompt.code}`}
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
                    Location: {describeLocation(prompt.location.location)}
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--accent-cyan)", marginTop: 6 }}>
                    {descLabel}
                  </div>
                </div>
              </div>
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => {
                    inspectCode(prompt.code);
                    onSubmitResponse(buildEffectYnResponse(false));
                  }}
                >
                  <X size={14} />
                  <span>Decline</span>
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => {
                    inspectCode(prompt.code);
                    onSubmitResponse(buildEffectYnResponse(true));
                  }}
                >
                  <Check size={14} />
                  <span>Activate</span>
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_SELECT_OPTION */}
        {prompt.type === "MSG_SELECT_OPTION" && (
          <div className="duel-option-list">
            {prompt.options.map((optDesc, idx) => (
              <button
                key={`${optDesc.toString()}-${idx}`}
                type="button"
                className="duel-option-btn"
                onClick={() => onSubmitResponse(buildOptionResponse(idx))}
              >
                <span>
                  {describeOcgDesc(optDesc, lookupCard)}
                </span>
                {debugMode ? (
                  <span className="badge badge-amber">Option {idx + 1}</span>
                ) : null}
              </button>
            ))}
          </div>
        )}

        {/* MSG_SELECT_POSITION */}
        {prompt.type === "MSG_SELECT_POSITION" && (() => {
          const meta = lookupCard(prompt.code);
          const choices = [
            { pos: POS_FACEUP_ATTACK, label: "Face-Up Attack" },
            { pos: POS_FACEDOWN_ATTACK, label: "Face-Down Attack" },
            { pos: POS_FACEUP_DEFENSE, label: "Face-Up Defense" },
            { pos: POS_FACEDOWN_DEFENSE, label: "Face-Down Defense" },
          ].filter((c) => (prompt.positions & c.pos) !== 0);

          return (
            <div>
              <div className="preview-card-item" style={{ marginBottom: 14 }}>
                <CardArtThumb
                  code={prompt.code}
                  artUrl={meta?.artUrl}
                  packKey={meta?.packKey}
                  alt={meta?.name || `Card #${prompt.code}`}
                  className="preview-card-art"
                />
                <div>
                  <div style={{ fontWeight: 600 }}>{meta?.name || `Card #${prompt.code}`}</div>
                  <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 4 }}>
                    Choose the battle position for this card.
                  </div>
                </div>
              </div>
              <div className="duel-option-list">
                {choices.map((c) => (
                  <button
                    key={c.pos}
                    type="button"
                    className="duel-option-btn"
                    onClick={() => onSubmitResponse(buildPositionResponse(c.pos))}
                  >
                    <span>{c.label}</span>
                    <span className="badge badge-cyan">Select</span>
                  </button>
                ))}
              </div>
            </div>
          );
        })()}

        {/* MSG_SELECT_CHAIN */}
        {prompt.type === "MSG_SELECT_CHAIN" && (
          <div>
            <div className="duel-prompt-list">
              {prompt.chains.map((ch, idx) =>
                renderCardButton(
                  {
                    code: ch.code,
                    locationLabel: formatCardLocation(
                      ch.location.controler,
                      ch.location.location
                    ),
                    subtitle: describeOcgDesc(
                      ch.desc,
                      lookupCard,
                      ch.code
                    ),
                  },
                  idx,
                  false,
                  () => onSubmitResponse(buildSelectChainResponse(idx))
                )
              )}
            </div>
            {!prompt.forced ? (
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => onSubmitResponse(buildSelectChainResponse(null))}
                >
                  Pass / Do Not Chain
                </button>
              </div>
            ) : null}
          </div>
        )}

        {/* MSG_SELECT_CARD */}
        {prompt.type === "MSG_SELECT_CARD" && (() => {
          const canConfirm =
            selectedIndices.length >= prompt.min && selectedIndices.length <= prompt.max;
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                Select between <strong>{prompt.min}</strong> and{" "}
                <strong>{prompt.max}</strong> card(s) ({selectedIndices.length} selected).
              </div>
              <div className="duel-prompt-list">
                {prompt.cards.map((c, idx) =>
                  renderCardButton(
                    {
                      code: c.code,
                      locationLabel: formatCardLocation(
                        c.location.controler,
                        c.location.location,
                        c.location.sequence
                      ),
                    },
                    idx,
                    selectedIndices.includes(idx),
                    () => toggleIndex(idx, prompt.max)
                  )
                )}
              </div>
              <div className="modal-footer">
                {prompt.cancelable ? (
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => onSubmitResponse(buildSelectCardResponse(null))}
                  >
                    Cancel
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!canConfirm}
                  onClick={() => onSubmitResponse(buildSelectCardResponse(selectedIndices))}
                >
                  Confirm ({selectedIndices.length})
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_SELECT_TRIBUTE */}
        {prompt.type === "MSG_SELECT_TRIBUTE" && (() => {
          const totalValue = selectedIndices.reduce(
            (sum, idx) => sum + (prompt.cards[idx]?.tributeValue ?? 1),
            0
          );
          const canConfirm =
            totalValue >= prompt.min && selectedIndices.length <= prompt.max;
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                Tribute value required: <strong>{prompt.min}</strong>–
                <strong>{prompt.max}</strong> (current value: <strong>{totalValue}</strong>).
              </div>
              <div className="duel-prompt-list">
                {prompt.cards.map((c, idx) =>
                  renderCardButton(
                    {
                      code: c.code,
                      locationLabel: formatCardLocation(c.controler, c.location),
                      subtitle: `${c.tributeValue} Tribute${c.tributeValue > 1 ? "s" : ""}`,
                    },
                    idx,
                    selectedIndices.includes(idx),
                    () => toggleIndex(idx, prompt.max)
                  )
                )}
              </div>
              <div className="modal-footer">
                {prompt.cancelable ? (
                  <button
                    type="button"
                    className="btn btn-ghost"
                    onClick={() => onSubmitResponse(buildTributeResponse(null))}
                  >
                    Cancel
                  </button>
                ) : null}
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!canConfirm}
                  onClick={() => onSubmitResponse(buildTributeResponse(selectedIndices))}
                >
                  Confirm Tribute ({totalValue})
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_SELECT_SUM */}
        {prompt.type === "MSG_SELECT_SUM" && (() => {
          const selectedCards = selectedIndices
            .map((idx) => prompt.cards[idx])
            .filter((c): c is SelectSumOption => Boolean(c));
          const canConfirm = isSumSelectionValid(
            prompt.selectMode,
            prompt.targetSum,
            prompt.min,
            prompt.max,
            prompt.mustSelect,
            selectedCards
          );
          const formatSumParam = (sp: number) => {
            const v1 = sp & 0xffff;
            const v2 = (sp >>> 16) & 0xffff;
            return v2 > 0 && v2 !== v1 ? `Value: ${v1} or ${v2}` : `Value: ${v1}`;
          };
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                Target sum:{" "}
                <strong>
                  {prompt.selectMode === 0 ? `Exact ${prompt.targetSum}` : `At least ${prompt.targetSum}`}
                </strong>
                {prompt.selectMode === 0
                  ? ` (pick ${prompt.min}–${prompt.max} optional cards)`
                  : ""}
              </div>

              {prompt.mustSelect.length > 0 ? (
                <div style={{ marginBottom: 10 }}>
                  <div className="field-label" style={{ marginBottom: 5 }}>
                    Required Material(s)
                  </div>
                  <div className="duel-prompt-list">
                    {prompt.mustSelect.map((c, idx) =>
                      renderCardButton(
                        {
                          code: c.code,
                          locationLabel: describeLocation(c.location.location),
                          subtitle: `Required • ${formatSumParam(c.sumParam)}`,
                        },
                        idx,
                        true,
                        () => inspectCode(c.code)
                      )
                    )}
                  </div>
                </div>
              ) : null}

              <div className="field-label" style={{ marginBottom: 5 }}>
                Available Material(s)
              </div>
              <div className="duel-prompt-list">
                {prompt.cards.map((c, idx) =>
                  renderCardButton(
                    {
                      code: c.code,
                      locationLabel: formatCardLocation(
                        c.location.controler,
                        c.location.location
                      ),
                      subtitle: formatSumParam(c.sumParam),
                    },
                    idx,
                    selectedIndices.includes(idx),
                    () =>
                      toggleIndex(
                        idx,
                        prompt.selectMode === 0 ? Math.max(1, prompt.max) : prompt.cards.length
                      )
                  )
                )}
              </div>
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!canConfirm}
                  onClick={() => onSubmitResponse(buildSelectSumResponse(selectedIndices))}
                >
                  Confirm Sum Selection ({selectedIndices.length})
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_SELECT_UNSELECT_CARD */}
        {prompt.type === "MSG_SELECT_UNSELECT_CARD" && (
          <div>
            <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
              Click a card to select or unselect it (required {prompt.min}–{prompt.max}).
            </div>
            {prompt.selectableCards.length > 0 ? (
              <div style={{ marginBottom: 10 }}>
                <div className="field-label" style={{ marginBottom: 5 }}>
                  Selectable
                </div>
                <div className="duel-prompt-list">
                  {prompt.selectableCards.map((c, idx) =>
                    renderCardButton(
                      {
                        code: c.code,
                        locationLabel: formatCardLocation(
                          c.location.controler,
                          c.location.location
                        ),
                      },
                      idx,
                      false,
                      () => onSubmitResponse(buildSelectUnselectCardResponse(idx))
                    )
                  )}
                </div>
              </div>
            ) : null}

            {prompt.unselectableCards.length > 0 ? (
              <div>
                <div className="field-label" style={{ marginBottom: 5 }}>
                  Already Selected (click to remove)
                </div>
                <div className="duel-prompt-list">
                  {prompt.unselectableCards.map((c, idx) =>
                    renderCardButton(
                      {
                        code: c.code,
                        locationLabel: formatCardLocation(
                          c.location.controler,
                          c.location.location
                        ),
                        subtitle: "Selected",
                      },
                      idx,
                      true,
                      () =>
                        onSubmitResponse(
                          buildSelectUnselectCardResponse(prompt.selectableCards.length + idx)
                        )
                    )
                  )}
                </div>
              </div>
            ) : null}

            {(prompt.finishable || prompt.cancelable) && (
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => onSubmitResponse(buildSelectUnselectCardResponse(null))}
                >
                  {prompt.finishable ? "Finish Selection" : "Cancel"}
                </button>
              </div>
            )}
          </div>
        )}

        {/* MSG_SELECT_COUNTER */}
        {prompt.type === "MSG_SELECT_COUNTER" && (() => {
          const sum = counterCounts.reduce((a, b) => a + b, 0);
          const updateCount = (idx: number, delta: number) => {
            setCounterCounts((prev) => {
              const next = prev.slice();
              const maxCard = prompt.cards[idx]?.counterCount ?? 0;
              const cur = next[idx] ?? 0;
              const target = Math.max(0, Math.min(maxCard, cur + delta));
              next[idx] = target;
              return next;
            });
          };
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                {debugMode ? (
                  <>
                    Remove <strong>{prompt.count}</strong> counter(s) of type{" "}
                    <span className="mono">0x{prompt.counterType.toString(16)}</span> ({sum}/
                    {prompt.count} chosen).
                  </>
                ) : (
                  <>
                    Remove <strong>{prompt.count}</strong>{" "}
                    {COMMON_COUNTER_NAMES[prompt.counterType]
                      ? `${COMMON_COUNTER_NAMES[prompt.counterType]}(s)`
                      : "counter(s)"}{" "}
                    ({sum}/{prompt.count} chosen).
                  </>
                )}
              </div>
              <div className="duel-option-list">
                {prompt.cards.map((c, idx) => {
                  const meta = lookupCard(c.code);
                  const val = counterCounts[idx] ?? 0;
                  return (
                    <div key={`${c.code}-${idx}`} className="list-row">
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 13 }}>
                          {meta?.name || `Card #${c.code}`}
                        </div>
                        <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                          Available: {c.counterCount}
                        </div>
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          onClick={() => updateCount(idx, -1)}
                          disabled={val <= 0}
                        >
                          -
                        </button>
                        <span className="mono" style={{ minWidth: 24, textAlign: "center" }}>
                          {val}
                        </span>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          onClick={() => updateCount(idx, 1)}
                          disabled={val >= c.counterCount || sum >= prompt.count}
                        >
                          +
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={sum !== prompt.count}
                  onClick={() => onSubmitResponse(buildSelectCounterResponse(counterCounts))}
                >
                  Confirm Counters ({sum}/{prompt.count})
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_ANNOUNCE_RACE */}
        {prompt.type === "MSG_ANNOUNCE_RACE" && (() => {
          const availableChoices = RACE_CHOICES.filter(
            (r) => (prompt.available & r.bit) !== 0n
          );
          let selectedCount = 0;
          for (const c of availableChoices) {
            if ((raceMask & c.bit) !== 0n) selectedCount++;
          }
          const toggleRace = (bit: bigint) => {
            setRaceMask((prev) => {
              const has = (prev & bit) !== 0n;
              if (has) return prev & ~bit;
              if (prompt.count === 1) return bit;
              if (selectedCount >= prompt.count) return prev;
              return prev | bit;
            });
          };
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                Select <strong>{prompt.count}</strong> Monster Type(s) ({selectedCount}/
                {prompt.count}).
              </div>
              <div className="duel-checkbox-grid">
                {availableChoices.map((r) => {
                  const checked = (raceMask & r.bit) !== 0n;
                  return (
                    <button
                      key={r.label}
                      type="button"
                      className={`duel-check-pill ${checked ? "checked" : ""}`}
                      onClick={() => toggleRace(r.bit)}
                    >
                      <span>{checked ? "✓" : "○"}</span>
                      <span>{r.label}</span>
                    </button>
                  );
                })}
              </div>
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={selectedCount !== prompt.count}
                  onClick={() => onSubmitResponse(buildAnnounceRaceResponse(raceMask))}
                >
                  Declare ({selectedCount}/{prompt.count})
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_ANNOUNCE_ATTRIB */}
        {prompt.type === "MSG_ANNOUNCE_ATTRIB" && (() => {
          const availableChoices = ATTRIB_CHOICES.filter(
            (a) => (prompt.available & a.bit) !== 0
          );
          let selectedCount = 0;
          for (const a of availableChoices) {
            if ((attribMask & a.bit) !== 0) selectedCount++;
          }
          const toggleAttrib = (bit: number) => {
            setAttribMask((prev) => {
              const has = (prev & bit) !== 0;
              if (has) return prev & ~bit;
              if (prompt.count === 1) return bit;
              if (selectedCount >= prompt.count) return prev;
              return prev | bit;
            });
          };
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                Select <strong>{prompt.count}</strong> Attribute(s) ({selectedCount}/
                {prompt.count}).
              </div>
              <div className="duel-checkbox-grid">
                {availableChoices.map((a) => {
                  const checked = (attribMask & a.bit) !== 0;
                  return (
                    <button
                      key={a.label}
                      type="button"
                      className={`duel-check-pill ${checked ? "checked" : ""}`}
                      onClick={() => toggleAttrib(a.bit)}
                    >
                      <span>{checked ? "✓" : "○"}</span>
                      <span>{a.label}</span>
                    </button>
                  );
                })}
              </div>
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={selectedCount !== prompt.count}
                  onClick={() => onSubmitResponse(buildAnnounceAttribResponse(attribMask))}
                >
                  Declare ({selectedCount}/{prompt.count})
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_ANNOUNCE_CARD */}
        {prompt.type === "MSG_ANNOUNCE_CARD" && (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div className="inline-form">
              <div className="input-grow">
                <input
                  type="text"
                  className="input"
                  value={announceQuery}
                  onChange={(e) => setAnnounceQuery(e.target.value)}
                  placeholder={debugMode ? "Search card name or passcode..." : "Search card name..."}
                  aria-label="Search card to declare"
                />
              </div>
              <button
                type="button"
                className="btn btn-cyan"
                disabled={searchingOfficial || !announceQuery.trim()}
                onClick={() => void handleSearchOfficialAnnounce()}
              >
                <Search size={14} />
                <span>{searchingOfficial ? "Searching..." : "Search Official"}</span>
              </button>
            </div>

            {debugMode ? (
              <div className="inline-form">
                <div className="input-grow">
                  <input
                    type="text"
                    className="input mono"
                    value={announceCodeInput}
                    onChange={(e) => setAnnounceCodeInput(e.target.value)}
                    placeholder="Or enter exact passcode (e.g. 46986414)"
                    aria-label="Card passcode to declare"
                  />
                </div>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!Number.isFinite(Number(announceCodeInput)) || Number(announceCodeInput) <= 0}
                  onClick={() =>
                    onSubmitResponse(buildAnnounceCardResponse(Math.trunc(Number(announceCodeInput))))
                  }
                >
                  Declare Code
                </button>
              </div>
            ) : null}

            <div className="duel-prompt-list">
              {officialResults.map((item, idx) =>
                renderCardButton(
                  debugMode
                    ? {
                        code: item.passcode,
                        locationLabel: `#${item.passcode}`,
                        subtitle: "Official Card",
                      }
                    : {
                        code: item.passcode,
                        locationLabel: "Official Card",
                      },
                  idx,
                  false,
                  () => onSubmitResponse(buildAnnounceCardResponse(item.passcode))
                )
              )}
              {filteredKnownCards.map((item, idx) =>
                renderCardButton(
                  debugMode
                    ? {
                        code: item.code,
                        locationLabel: `#${item.code}`,
                        subtitle: item.isCustom ? "Loaded Custom Card" : "Loaded Card",
                      }
                    : {
                        code: item.code,
                        locationLabel: item.isCustom ? "Loaded Custom Card" : "Loaded Card",
                      },
                  officialResults.length + idx,
                  false,
                  () => onSubmitResponse(buildAnnounceCardResponse(item.code))
                )
              )}
            </div>
          </div>
        )}

        {/* MSG_ANNOUNCE_NUMBER */}
        {prompt.type === "MSG_ANNOUNCE_NUMBER" && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            {prompt.options.map((num, idx) => (
              <button
                key={`${num.toString()}-${idx}`}
                type="button"
                className="btn btn-cyan"
                onClick={() => onSubmitResponse(buildAnnounceNumberResponse(idx))}
              >
                {num.toString()}
              </button>
            ))}
          </div>
        )}

        {/* MSG_SORT_CARD / MSG_SORT_CHAIN */}
        {(prompt.type === "MSG_SORT_CARD" || prompt.type === "MSG_SORT_CHAIN") && (() => {
          const moveItem = (pos: number, dir: -1 | 1) => {
            const target = pos + dir;
            if (target < 0 || target >= sortOrder.length) return;
            setSortOrder((prev) => {
              const next = prev.slice();
              const tmp = next[pos]!;
              next[pos] = next[target]!;
              next[target] = tmp;
              return next;
            });
          };
          return (
            <div>
              <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: 10 }}>
                Arrange the order from top/first to bottom/last.
              </div>
              <div className="list-stack">
                {sortOrder.map((origIdx, pos) => {
                  const c = prompt.cards[origIdx]!;
                  const meta = lookupCard(c.code);
                  return (
                    <div key={`${c.code}-${origIdx}`} className="list-row">
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="badge badge-amber">#{pos + 1}</span>
                        <div>
                          <div style={{ fontWeight: 600, fontSize: 13 }}>
                            {meta?.name || `Card #${c.code}`}
                          </div>
                          <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                            {describeLocation(c.location)}
                          </div>
                        </div>
                      </div>
                      <div style={{ display: "flex", gap: 4 }}>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          disabled={pos === 0}
                          onClick={() => moveItem(pos, -1)}
                          aria-label={`Move ${meta?.name || c.code} up`}
                        >
                          <ArrowUp size={13} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-ghost"
                          disabled={pos === sortOrder.length - 1}
                          onClick={() => moveItem(pos, 1)}
                          aria-label={`Move ${meta?.name || c.code} down`}
                        >
                          <ArrowDown size={13} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
              <div className="modal-footer">
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() =>
                    onSubmitResponse(
                      prompt.type === "MSG_SORT_CHAIN"
                        ? buildSortChainResponse(null)
                        : buildSortCardResponse(null)
                    )
                  }
                >
                  Auto-Order
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() =>
                    onSubmitResponse(
                      prompt.type === "MSG_SORT_CHAIN"
                        ? buildSortChainResponse(sortOrder)
                        : buildSortCardResponse(sortOrder)
                    )
                  }
                >
                  Confirm Order
                </button>
              </div>
            </div>
          );
        })()}

        {/* MSG_ROCK_PAPER_SCISSORS */}
        {prompt.type === "MSG_ROCK_PAPER_SCISSORS" && (
          <div>
            <div className="callout callout-cyan" style={{ marginBottom: 14 }}>
              <ShieldAlert size={16} />
              <span>Choose Rock, Paper, or Scissors to determine turn order choice.</span>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 10 }}>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => onSubmitResponse(buildRockPaperScissorsResponse(2))}
              >
                Rock
              </button>
              <button
                type="button"
                className="btn btn-cyan"
                onClick={() => onSubmitResponse(buildRockPaperScissorsResponse(3))}
              >
                Paper
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => onSubmitResponse(buildRockPaperScissorsResponse(1))}
              >
                Scissors
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
