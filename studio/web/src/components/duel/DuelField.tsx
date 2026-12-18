import { useEffect, useMemo, useState } from "react";
import {
  Flag,
  Layers,
  Shield,
  Swords,
  Trophy,
  X,
  Zap,
} from "lucide-react";
import {
  LOCATION_EXTRA,
  LOCATION_GRAVE,
  LOCATION_HAND,
  LOCATION_MZONE,
  LOCATION_REMOVED,
  LOCATION_SZONE,
  PHASE_BATTLE,
  PHASE_BATTLE_START,
  PHASE_BATTLE_STEP,
  PHASE_DAMAGE,
  PHASE_DAMAGE_CAL,
  PHASE_DRAW,
  PHASE_END,
  PHASE_MAIN1,
  PHASE_MAIN2,
  PHASE_STANDBY,
  POS_DEFENSE,
  POS_FACEUP,
  buildBattleCmdResponse,
  buildIdleCmdResponse,
  buildSelectPlaceResponse,
  getAvailablePlaces,
  type BoardCard,
  type DuelBoardState,
  type ParsedPromptMessage,
} from "../../duel/ocgMessages";
import {
  CardArtThumb,
  describeLocation,
  describeOcgDesc,
  type CardInspectorData,
  type CardLookupFn,
} from "./CardInspectorPanel";
import { useDebugMode } from "../../context/DebugModeContext";

export interface CardActionPill {
  id: string;
  label: string;
  variant: "primary" | "cyan" | "ghost";
  responseBytes: Uint8Array;
}

export interface SelectedCardContext {
  player: number;
  location: number;
  sequence: number;
  card: BoardCard;
}

export interface DuelFieldProps {
  boardState: DuelBoardState;
  playerNames: [string, string];
  canAct: boolean;
  lookupCard: CardLookupFn;
  selectedCard: CardInspectorData | null;
  onInspectCard: (card: CardInspectorData) => void;
  onSubmitResponse: (responseBytes: Uint8Array) => void;
  onSurrender?: () => void;
  surrenderDisabled?: boolean;
}

const PHASE_STEPS: ReadonlyArray<{ key: string; label: string; mask: number }> = [
  { key: "dp", label: "DP", mask: PHASE_DRAW },
  { key: "sp", label: "SP", mask: PHASE_STANDBY },
  {
    key: "m1",
    label: "M1",
    mask: PHASE_MAIN1,
  },
  {
    key: "bp",
    label: "BP",
    mask:
      PHASE_BATTLE_START |
      PHASE_BATTLE_STEP |
      PHASE_DAMAGE |
      PHASE_DAMAGE_CAL |
      PHASE_BATTLE,
  },
  { key: "m2", label: "M2", mask: PHASE_MAIN2 },
  { key: "ep", label: "EP", mask: PHASE_END },
];

function isZoneDisabled(
  disabledMask: number,
  perspectivePlayer: number,
  targetPlayer: number,
  location: number,
  sequence: number
): boolean {
  if (!disabledMask) return false;
  const pOffset = targetPlayer === perspectivePlayer ? 0 : 1;
  const shift = pOffset * 16 + (location === LOCATION_SZONE ? 8 : 0) + sequence;
  return ((disabledMask >>> shift) & 1) !== 0;
}

function getActionsForLocation(
  player: number,
  location: number,
  sequence: number,
  prompt: ParsedPromptMessage | null,
  canAct: boolean,
  lookupCard: CardLookupFn
): CardActionPill[] {
  if (!canAct || !prompt || prompt.player !== player) return [];
  const actions: CardActionPill[] = [];

  if (prompt.type === "MSG_SELECT_IDLECMD") {
    prompt.summonable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        actions.push({
          id: `summon-${idx}`,
          label: "Normal Summon",
          variant: "primary",
          responseBytes: buildIdleCmdResponse({ kind: "summon", index: idx }),
        });
      }
    });
    prompt.spsummonable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        actions.push({
          id: `spsummon-${idx}`,
          label: "Special Summon",
          variant: "primary",
          responseBytes: buildIdleCmdResponse({ kind: "spsummon", index: idx }),
        });
      }
    });
    prompt.activatable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        const desc = describeOcgDesc(opt.desc, lookupCard, opt.code);
        actions.push({
          id: `act-${idx}`,
          label: desc === "Activate Effect" ? "Activate Effect" : `Activate: ${desc}`,
          variant: "cyan",
          responseBytes: buildIdleCmdResponse({ kind: "activate", index: idx }),
        });
      }
    });
    prompt.msetable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        actions.push({
          id: `mset-${idx}`,
          label: "Set Monster",
          variant: "ghost",
          responseBytes: buildIdleCmdResponse({ kind: "mset", index: idx }),
        });
      }
    });
    prompt.ssetable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        actions.push({
          id: `sset-${idx}`,
          label: "Set Spell/Trap",
          variant: "ghost",
          responseBytes: buildIdleCmdResponse({ kind: "sset", index: idx }),
        });
      }
    });
    prompt.repositionable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        actions.push({
          id: `repo-${idx}`,
          label: "Change Position",
          variant: "ghost",
          responseBytes: buildIdleCmdResponse({ kind: "reposition", index: idx }),
        });
      }
    });
  } else if (prompt.type === "MSG_SELECT_BATTLECMD") {
    prompt.attackable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        actions.push({
          id: `atk-${idx}`,
          label: opt.directAttackable ? "Direct Attack" : "Attack",
          variant: "primary",
          responseBytes: buildBattleCmdResponse({ kind: "attack", index: idx }),
        });
      }
    });
    prompt.activatable.forEach((opt, idx) => {
      if (opt.controler === player && opt.location === location && opt.sequence === sequence) {
        const desc = describeOcgDesc(opt.desc, lookupCard, opt.code);
        actions.push({
          id: `bat-act-${idx}`,
          label: desc === "Activate Effect" ? "Activate Effect" : `Activate: ${desc}`,
          variant: "cyan",
          responseBytes: buildBattleCmdResponse({ kind: "activate", index: idx }),
        });
      }
    });
  }

  return actions;
}

function pileHasActionable(
  player: number,
  location: number,
  prompt: ParsedPromptMessage | null,
  canAct: boolean
): boolean {
  if (!canAct || !prompt || prompt.player !== player) return false;
  if (prompt.type === "MSG_SELECT_IDLECMD") {
    return (
      prompt.activatable.some((o) => o.controler === player && o.location === location) ||
      prompt.spsummonable.some((o) => o.controler === player && o.location === location)
    );
  }
  if (prompt.type === "MSG_SELECT_BATTLECMD") {
    return prompt.activatable.some((o) => o.controler === player && o.location === location);
  }
  return false;
}

function toInspectorData(
  card: BoardCard,
  isPrivateOpponentHidden: boolean,
  lookupCard: CardLookupFn
): CardInspectorData {
  if (isPrivateOpponentHidden || card.code <= 0) {
    return { code: 0, isFaceDown: true };
  }
  const base = lookupCard(card.code);
  return {
    ...base,
    code: card.code,
    type: card.type ?? base?.type,
    atk: card.attack ?? base?.atk,
    def: card.defense ?? base?.def,
    baseAttack: card.baseAttack ?? base?.atk,
    baseDefense: card.baseDefense ?? base?.def,
    level: card.level ?? base?.level,
    rank: card.rank ?? base?.rank,
    lscale: card.lscale ?? base?.lscale,
    rscale: card.rscale ?? base?.rscale,
    link: card.link ?? base?.link,
    linkMarker: card.linkMarker ?? base?.linkMarker,
    attribute: card.attribute ?? base?.attribute,
    race: card.race ?? base?.race,
    counters: card.counters,
    overlayCards: card.overlayCards.map((ov) => ({
      code: ov.code,
      name: lookupCard(ov.code)?.name,
    })),
    isFaceDown: false,
  };
}

function formatWinReason(winType: number, isDraw: boolean): string {
  if (isDraw) return "Duel Ended in a Draw";
  switch (winType) {
    case 0:
      return "Victory by Surrender";
    case 1:
      return "Victory — Opponent's LP reached 0";
    case 2:
      return "Victory by Deck Out";
    case 3:
      return "Victory by Time Limit";
    case 4:
      return "Victory by Disconnect";
    default:
      return winType >= 0x10 ? "Victory by Special Condition" : "Victory";
  }
}

export function DuelField({
  boardState,
  playerNames,
  canAct,
  lookupCard,
  selectedCard,
  onInspectCard,
  onSubmitResponse,
  onSurrender,
  surrenderDisabled = false,
}: DuelFieldProps) {
  const { debugMode } = useDebugMode();
  const bottomIdx: 0 | 1 = boardState.localPlayer === 1 ? 1 : 0;
  const topIdx: 0 | 1 = bottomIdx === 0 ? 1 : 0;
  const bottomPlayer = boardState.players[bottomIdx];
  const topPlayer = boardState.players[topIdx];

  const [activeContext, setActiveContext] = useState<SelectedCardContext | null>(null);
  const [openPile, setOpenPile] = useState<{ player: 0 | 1; location: number } | null>(null);
  const [selectedPlaces, setSelectedPlaces] = useState<
    Array<{ player: number; location: number; sequence: number }>
  >([]);

  const prompt = boardState.activePrompt;

  // Clear temporary action/place selections when prompt changes.
  useEffect(() => {
    setActiveContext(null);
    setSelectedPlaces([]);
  }, [prompt]);

  const isPlacePrompt =
    canAct &&
    prompt !== null &&
    (prompt.type === "MSG_SELECT_PLACE" || prompt.type === "MSG_SELECT_DISFIELD");

  const availablePlaces = useMemo(() => {
    if (!isPlacePrompt || !prompt) return [];
    if (prompt.type !== "MSG_SELECT_PLACE" && prompt.type !== "MSG_SELECT_DISFIELD") {
      return [];
    }
    return getAvailablePlaces(prompt.player, prompt.flag);
  }, [isPlacePrompt, prompt]);

  const isPlaceAvailable = (player: number, location: number, sequence: number) =>
    availablePlaces.some(
      (p) => p.player === player && p.location === location && p.sequence === sequence
    );

  const isPlacePicked = (player: number, location: number, sequence: number) =>
    selectedPlaces.some(
      (p) => p.player === player && p.location === location && p.sequence === sequence
    );

  const handlePlaceClick = (player: number, location: number, sequence: number) => {
    if (!isPlacePrompt || !prompt) return;
    if (prompt.type !== "MSG_SELECT_PLACE" && prompt.type !== "MSG_SELECT_DISFIELD") {
      return;
    }
    if (!isPlaceAvailable(player, location, sequence)) return;

    if (prompt.count <= 1) {
      onSubmitResponse(buildSelectPlaceResponse([{ player, location, sequence }]));
      return;
    }

    setSelectedPlaces((prev) => {
      const exists = prev.some(
        (p) => p.player === player && p.location === location && p.sequence === sequence
      );
      if (exists) {
        return prev.filter(
          (p) => !(p.player === player && p.location === location && p.sequence === sequence)
        );
      }
      if (prev.length >= prompt.count) {
        return prev;
      }
      return [...prev, { player, location, sequence }];
    });
  };

  const handleCardZoneClick = (
    player: 0 | 1,
    location: number,
    sequence: number,
    card: BoardCard | null
  ) => {
    if (isPlacePrompt && isPlaceAvailable(player, location, sequence)) {
      handlePlaceClick(player, location, sequence);
      return;
    }
    if (!card) {
      setActiveContext(null);
      return;
    }
    const isHiddenOpp =
      player !== bottomIdx &&
      card.code <= 0 &&
      (card.position & POS_FACEUP) === 0 &&
      !card.isPublic;
    onInspectCard(toInspectorData(card, isHiddenOpp, lookupCard));

    const actions = getActionsForLocation(player, location, sequence, prompt, canAct, lookupCard);
    if (actions.length > 0) {
      setActiveContext({ player, location, sequence, card });
    } else {
      setActiveContext(null);
    }
  };

  const contextActions = useMemo(() => {
    if (!activeContext) return [];
    return getActionsForLocation(
      activeContext.player,
      activeContext.location,
      activeContext.sequence,
      prompt,
      canAct,
      lookupCard
    );
  }, [activeContext, canAct, lookupCard, prompt]);

  const canToBp =
    canAct && prompt?.type === "MSG_SELECT_IDLECMD" && prompt.toBp;
  const canToM2 =
    canAct && prompt?.type === "MSG_SELECT_BATTLECMD" && prompt.toM2;
  const canToEp =
    canAct &&
    ((prompt?.type === "MSG_SELECT_IDLECMD" && prompt.toEp) ||
      (prompt?.type === "MSG_SELECT_BATTLECMD" && prompt.toEp));

  const lpClass = (lp: number) => {
    if (lp <= 1500) return "duel-lp-readout is-critical";
    if (lp <= 4000) return "duel-lp-readout is-low";
    return "duel-lp-readout";
  };

  const renderZoneCard = (
    player: 0 | 1,
    location: number,
    sequence: number,
    card: BoardCard | null,
    tag: string,
    extraClasses = ""
  ) => {
    const isOpp = player !== bottomIdx;
    const placeTarget = isPlaceAvailable(player, location, sequence);
    const placePicked = isPlacePicked(player, location, sequence);
    const disabled = isZoneDisabled(
      boardState.disabledZonesMask,
      bottomIdx,
      player,
      location,
      sequence
    );
    const actions = card
      ? getActionsForLocation(player, location, sequence, prompt, canAct, lookupCard)
      : [];
    const actionable = actions.length > 0;
    const isSelected =
      Boolean(
        activeContext &&
          activeContext.player === player &&
          activeContext.location === location &&
          activeContext.sequence === sequence
      ) ||
      Boolean(card && card.code > 0 && selectedCard?.code === card.code);

    const isFaceUp = card
      ? (card.position & POS_FACEUP) !== 0 || card.code > 0 && player === bottomIdx && location === LOCATION_HAND
      : false;
    const isDefense = card ? (card.position & POS_DEFENSE) !== 0 : false;
    const showFace = card
      ? card.code > 0 && ((card.position & POS_FACEUP) !== 0 || Boolean(card.isPublic))
      : false;
    const meta = card && card.code > 0 ? lookupCard(card.code) : undefined;
    const displayName = showFace ? meta?.name || `#${card?.code}` : "Set Card";

    const scaleValue =
      card && location === LOCATION_SZONE && showFace
        ? sequence === 0 || sequence === 6
          ? card.lscale ?? meta?.lscale
          : sequence === 4 || sequence === 7
            ? card.rscale ?? meta?.rscale
            : undefined
        : undefined;

    const totalCounters = card
      ? card.counters.reduce((sum, c) => sum + c.count, 0)
      : 0;

    return (
      <button
        key={`${player}-${location}-${sequence}`}
        type="button"
        className={[
          "duel-zone-slot",
          extraClasses,
          disabled ? "is-disabled" : "",
          actionable ? "is-actionable" : "",
          isSelected ? "is-selected" : "",
          placeTarget ? "is-place-target" : "",
          placePicked ? "is-place-picked" : "",
        ]
          .filter(Boolean)
          .join(" ")}
        onClick={() => handleCardZoneClick(player, location, sequence, card)}
        title={card ? displayName : tag}
      >
        <span className="duel-zone-tag">{tag}</span>
        {actionable ? <span className="duel-zone-action-dot" title="Actionable" /> : null}

        {card ? (
          showFace || (player === bottomIdx && card.code > 0 && isFaceUp) ? (
            <CardArtThumb
              code={card.code}
              artUrl={meta?.artUrl}
              packKey={meta?.packKey}
              alt={displayName}
              className={[
                "duel-card-thumb",
                isDefense ? "is-defense" : "",
                isOpp ? "is-opponent" : "",
              ]
                .filter(Boolean)
                .join(" ")}
            />
          ) : (
            <div
              className={`duel-card-back ${isDefense ? "is-defense" : ""}`}
              title={player === bottomIdx && card.code > 0 ? meta?.name || `#${card.code}` : "Face-Down Card"}
            >
              SET
            </div>
          )
        ) : null}

        {card && location === LOCATION_MZONE && showFace ? (
          <span className="duel-card-stats-chip">
            {card.attack !== undefined ? (card.attack < 0 ? "?" : card.attack) : meta?.atk ?? "?"}
            {"/"}
            {card.defense !== undefined ? (card.defense < 0 ? "?" : card.defense) : meta?.def ?? "?"}
          </span>
        ) : null}

        {card && card.overlayCards.length > 0 ? (
          <span className="duel-overlay-pill" title="Xyz Materials">
            XYZ {card.overlayCards.length}
          </span>
        ) : null}

        {totalCounters > 0 ? (
          <span className="duel-counter-pill" title="Counters">
            C:{totalCounters}
          </span>
        ) : null}

        {scaleValue !== undefined && scaleValue !== null ? (
          <span className="duel-pscale-badge" title="Pendulum Scale">
            P:{scaleValue}
          </span>
        ) : null}
      </button>
    );
  };

  const renderPileSlot = (
    player: 0 | 1,
    location: number,
    cards: BoardCard[],
    label: string,
    clickable: boolean
  ) => {
    const topCard = cards.length > 0 ? cards[cards.length - 1] : null;
    const isFaceUpTop =
      topCard &&
      topCard.code > 0 &&
      (location === LOCATION_GRAVE ||
        (location === LOCATION_REMOVED && (topCard.position & POS_FACEUP) !== 0));
    const meta = isFaceUpTop ? lookupCard(topCard.code) : undefined;
    const hasAction = pileHasActionable(player, location, prompt, canAct);

    return (
      <button
        key={`pile-${player}-${location}`}
        type="button"
        className={`duel-zone-slot ${hasAction ? "is-actionable" : ""}`}
        onClick={() => {
          if (clickable) {
            setOpenPile((prev) =>
              prev && prev.player === player && prev.location === location
                ? null
                : { player, location }
            );
          }
        }}
        title={`${label} (${cards.length})`}
      >
        <span className="duel-zone-tag">{label}</span>
        {hasAction ? <span className="duel-zone-action-dot" title="Actionable cards inside" /> : null}
        {isFaceUpTop ? (
          <CardArtThumb
            code={topCard.code}
            artUrl={meta?.artUrl}
            packKey={meta?.packKey}
            alt={meta?.name || `#${topCard.code}`}
            className="duel-card-thumb"
          />
        ) : cards.length > 0 ? (
          <div className="duel-card-back">{label}</div>
        ) : null}
        <span className="duel-zone-count">{cards.length}</span>
      </button>
    );
  };

  const renderEmzSlot = (slotCol: "left" | "right") => {
    // From bottom player's perspective:
    // Left EMZ (col 2, above M1) = bottom.mzone[5] or top.mzone[6]
    // Right EMZ (col 4, above M3) = bottom.mzone[6] or top.mzone[5]
    const bottomSeq = slotCol === "left" ? 5 : 6;
    const topSeq = slotCol === "left" ? 6 : 5;
    const bottomCard = bottomPlayer.mzone[bottomSeq] ?? null;
    const topCard = topPlayer.mzone[topSeq] ?? null;

    if (topCard) {
      return renderZoneCard(topIdx, LOCATION_MZONE, topSeq, topCard, "EMZ", "is-emz");
    }
    if (bottomCard) {
      return renderZoneCard(bottomIdx, LOCATION_MZONE, bottomSeq, bottomCard, "EMZ", "is-emz");
    }

    // Empty shared EMZ: highlight if place prompt targets bottomSeq (for prompt.player)
    const targetPlayer = prompt && "player" in prompt ? (prompt.player as 0 | 1) : bottomIdx;
    const targetSeq =
      targetPlayer === bottomIdx ? bottomSeq : topSeq;
    const placeTarget = isPlaceAvailable(targetPlayer, LOCATION_MZONE, targetSeq);
    const placePicked = isPlacePicked(targetPlayer, LOCATION_MZONE, targetSeq);

    return (
      <button
        type="button"
        className={[
          "duel-zone-slot is-emz",
          placeTarget ? "is-place-target" : "",
          placePicked ? "is-place-picked" : "",
        ]
          .filter(Boolean)
          .join(" ")}
        onClick={() => handlePlaceClick(targetPlayer, LOCATION_MZONE, targetSeq)}
        title={slotCol === "left" ? "Extra Monster Zone Left" : "Extra Monster Zone Right"}
      >
        <span className="duel-zone-tag">{slotCol === "left" ? "EMZ-L" : "EMZ-R"}</span>
      </button>
    );
  };

  const openPileCards = useMemo(() => {
    if (!openPile) return [];
    const p = boardState.players[openPile.player];
    if (openPile.location === LOCATION_GRAVE) return p.grave;
    if (openPile.location === LOCATION_REMOVED) return p.removed;
    if (openPile.location === LOCATION_EXTRA) return p.extra;
    return [];
  }, [boardState.players, openPile]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      {/* Winner Banner */}
      {boardState.winner ? (
        <div className="duel-winner-banner">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <Trophy size={20} color="var(--accent-amber)" />
            <div>
              <strong>
                {boardState.winner.player <= 1
                  ? `${playerNames[boardState.winner.player] ?? `Player ${boardState.winner.player + 1}`} Wins!`
                  : "Duel Ended in a Draw"}
              </strong>
              <span style={{ fontSize: 12, color: "var(--text-secondary)", marginLeft: 8 }}>
                {formatWinReason(boardState.winner.winType, boardState.winner.player > 1)}
                {debugMode ? ` (Reason code: ${boardState.winner.winType})` : ""}
              </span>
            </div>
          </div>
        </div>
      ) : null}

      {/* Header HUD Bar */}
      <div className="duel-hud-bar">
        <div className="duel-player-hud">
          <span
            className={`duel-player-badge ${boardState.turnPlayer === bottomIdx ? "is-turn" : ""}`}
            title={boardState.turnPlayer === bottomIdx ? "Turn Player" : undefined}
          >
            P{bottomIdx + 1}
          </span>
          <div className="duel-player-meta">
            <div className="duel-player-name">{playerNames[bottomIdx]} (You)</div>
            <div className={lpClass(bottomPlayer.lp)}>{bottomPlayer.lp} LP</div>
          </div>
        </div>

        <div className="duel-phase-center">
          <div className="duel-turn-pill">
            Turn {boardState.turn} • {playerNames[boardState.turnPlayer] ?? `P${boardState.turnPlayer + 1}`}
          </div>
          <div className="duel-phase-pills" aria-label="Duel Phases">
            {PHASE_STEPS.map((ph) => (
              <span
                key={ph.key}
                className={`duel-phase-chip ${(boardState.phase & ph.mask) !== 0 ? "active" : ""}`}
              >
                {ph.label}
              </span>
            ))}
          </div>
          <div className="duel-phase-actions">
            {canToBp ? (
              <button
                type="button"
                className="btn btn-sm btn-primary"
                onClick={() => onSubmitResponse(buildIdleCmdResponse({ kind: "toBp" }))}
              >
                <Swords size={12} />
                <span>Battle Phase</span>
              </button>
            ) : null}
            {canToM2 ? (
              <button
                type="button"
                className="btn btn-sm btn-cyan"
                onClick={() => onSubmitResponse(buildBattleCmdResponse({ kind: "toM2" }))}
              >
                <span>Main Phase 2</span>
              </button>
            ) : null}
            {canToEp ? (
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() =>
                  onSubmitResponse(
                    prompt?.type === "MSG_SELECT_BATTLECMD"
                      ? buildBattleCmdResponse({ kind: "toEp" })
                      : buildIdleCmdResponse({ kind: "toEp" })
                  )
                }
              >
                <span>End Turn</span>
              </button>
            ) : null}
            {onSurrender && !boardState.winner ? (
              <button
                type="button"
                className="btn btn-sm btn-danger"
                disabled={surrenderDisabled}
                onClick={onSurrender}
              >
                <Flag size={12} />
                <span>Surrender</span>
              </button>
            ) : null}
          </div>
        </div>

        <div className="duel-player-hud is-right">
          <div className="duel-player-meta">
            <div className="duel-player-name">{playerNames[topIdx]} (Opponent)</div>
            <div className={lpClass(topPlayer.lp)}>{topPlayer.lp} LP</div>
          </div>
          <span
            className={`duel-player-badge ${boardState.turnPlayer === topIdx ? "is-turn" : ""}`}
            title={boardState.turnPlayer === topIdx ? "Turn Player" : undefined}
          >
            P{topIdx + 1}
          </span>
        </div>
      </div>

      {/* Interactive Duel Board */}
      <div className="duel-board-shell">
        {isPlacePrompt && prompt && (prompt.type === "MSG_SELECT_PLACE" || prompt.type === "MSG_SELECT_DISFIELD") ? (
          <div className="duel-place-banner">
            <span>
              {prompt.type === "MSG_SELECT_DISFIELD"
                ? `Click ${prompt.count} highlighted zone(s) to disable`
                : `Click ${prompt.count} highlighted zone(s) on the board to place card`}
              {prompt.count > 1 ? ` (${selectedPlaces.length}/${prompt.count} picked)` : ""}
            </span>
            {prompt.count > 1 ? (
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={selectedPlaces.length !== prompt.count}
                onClick={() => onSubmitResponse(buildSelectPlaceResponse(selectedPlaces))}
              >
                Confirm Zones ({selectedPlaces.length}/{prompt.count})
              </button>
            ) : null}
          </div>
        ) : null}

        {/* Top Opponent Hand */}
        <div className="duel-hand-strip is-opponent" aria-label="Opponent Hand">
          <span className="duel-hand-label">OPP HAND ({topPlayer.hand.length})</span>
          <div className="duel-hand-cards">
            {topPlayer.hand.map((card, seq) => {
              const revealed =
                card.code > 0 && ((card.position & POS_FACEUP) !== 0 || Boolean(card.isPublic));
              const meta = revealed ? lookupCard(card.code) : undefined;
              const actions = getActionsForLocation(
                topIdx,
                LOCATION_HAND,
                seq,
                prompt,
                canAct,
                lookupCard
              );
              return (
                <button
                  key={`top-hand-${seq}`}
                  type="button"
                  className={`duel-hand-card ${actions.length > 0 ? "is-actionable" : ""}`}
                  onClick={() => handleCardZoneClick(topIdx, LOCATION_HAND, seq, card)}
                  title={revealed ? meta?.name || `#${card.code}` : "Hidden Opponent Card"}
                >
                  {revealed ? (
                    <CardArtThumb
                      code={card.code}
                      artUrl={meta?.artUrl}
                      packKey={meta?.packKey}
                      alt={meta?.name || `#${card.code}`}
                      style={{ width: "100%", height: "100%", objectFit: "cover" }}
                    />
                  ) : (
                    <div className="duel-card-back" style={{ maxWidth: "none", maxHeight: "none" }}>
                      ?
                    </div>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Row 1: Opponent Backrow (Deck | S4..S0 | Extra) */}
        <div className="duel-grid-row">
          {renderPileSlot(topIdx, 0x01, topPlayer.deck, "DECK", false)}
          {[4, 3, 2, 1, 0].map((seq) => {
            const separateP =
              seq === 4 && !topPlayer.szone[4] && topPlayer.szone[7]
                ? { seq: 7, card: topPlayer.szone[7] ?? null, tag: "P-R" }
                : seq === 0 && !topPlayer.szone[0] && topPlayer.szone[6]
                  ? { seq: 6, card: topPlayer.szone[6] ?? null, tag: "P-L" }
                  : {
                      seq,
                      card: topPlayer.szone[seq] ?? null,
                      tag: seq === 4 ? "S4/P" : seq === 0 ? "S0/P" : `S${seq}`,
                    };
            return renderZoneCard(
              topIdx,
              LOCATION_SZONE,
              separateP.seq,
              separateP.card,
              separateP.tag,
              `is-spell ${seq === 0 || seq === 4 ? "is-pendulum" : ""}`
            );
          })}
          {renderPileSlot(topIdx, LOCATION_EXTRA, topPlayer.extra, "EXTRA", true)}
        </div>

        {/* Row 2: Opponent Monsters (GY | M4..M0 | Banish) */}
        <div className="duel-grid-row">
          {renderPileSlot(topIdx, LOCATION_GRAVE, topPlayer.grave, "GY", true)}
          {[4, 3, 2, 1, 0].map((seq) =>
            renderZoneCard(
              topIdx,
              LOCATION_MZONE,
              seq,
              topPlayer.mzone[seq] ?? null,
              `M${seq}`,
              "is-monster"
            )
          )}
          {renderPileSlot(topIdx, LOCATION_REMOVED, topPlayer.removed, "BANISH", true)}
        </div>

        {/* Row 3: Shared Center Row (Player Field | Opp Field | EMZ-L | Chain | EMZ-R) */}
        <div className="duel-emz-row">
          {renderZoneCard(
            bottomIdx,
            LOCATION_SZONE,
            5,
            bottomPlayer.szone[5] ?? null,
            "FIELD",
            "is-field"
          )}
          <div className="duel-emz-spacer" />
          {renderEmzSlot("left")}
          <div className="duel-center-divider" style={{ gridColumn: "span 1" }}>
            {boardState.chains.length > 0 ? (
              <span className="badge badge-amber">
                <Zap size={12} />
                Chain {boardState.chains.length}
              </span>
            ) : boardState.waiting ? (
              <span className="badge badge-cyan">Opponent Thinking...</span>
            ) : (
              <span className="mono" style={{ fontSize: 10.5, color: "var(--text-muted)" }}>
                FIELD
              </span>
            )}
          </div>
          {renderEmzSlot("right")}
          <div className="duel-emz-spacer" />
          {renderZoneCard(
            topIdx,
            LOCATION_SZONE,
            5,
            topPlayer.szone[5] ?? null,
            "FIELD",
            "is-field"
          )}
        </div>

        {/* Row 4: Local Player Monsters (Banish | M0..M4 | GY) */}
        <div className="duel-grid-row">
          {renderPileSlot(bottomIdx, LOCATION_REMOVED, bottomPlayer.removed, "BANISH", true)}
          {[0, 1, 2, 3, 4].map((seq) =>
            renderZoneCard(
              bottomIdx,
              LOCATION_MZONE,
              seq,
              bottomPlayer.mzone[seq] ?? null,
              `M${seq}`,
              "is-monster"
            )
          )}
          {renderPileSlot(bottomIdx, LOCATION_GRAVE, bottomPlayer.grave, "GY", true)}
        </div>

        {/* Row 5: Local Player Backrow (Extra | S0..S4 | Deck) */}
        <div className="duel-grid-row">
          {renderPileSlot(bottomIdx, LOCATION_EXTRA, bottomPlayer.extra, "EXTRA", true)}
          {[0, 1, 2, 3, 4].map((seq) => {
            const separateP =
              seq === 0 && !bottomPlayer.szone[0] && bottomPlayer.szone[6]
                ? { seq: 6, card: bottomPlayer.szone[6] ?? null, tag: "P-L" }
                : seq === 4 && !bottomPlayer.szone[4] && bottomPlayer.szone[7]
                  ? { seq: 7, card: bottomPlayer.szone[7] ?? null, tag: "P-R" }
                  : {
                      seq,
                      card: bottomPlayer.szone[seq] ?? null,
                      tag: seq === 0 ? "S0/P" : seq === 4 ? "S4/P" : `S${seq}`,
                    };
            return renderZoneCard(
              bottomIdx,
              LOCATION_SZONE,
              separateP.seq,
              separateP.card,
              separateP.tag,
              `is-spell ${seq === 0 || seq === 4 ? "is-pendulum" : ""}`
            );
          })}
          {renderPileSlot(bottomIdx, 0x01, bottomPlayer.deck, "DECK", false)}
        </div>

        {/* Bottom Local Player Hand */}
        <div className="duel-hand-strip" aria-label="Your Hand">
          <span className="duel-hand-label">HAND ({bottomPlayer.hand.length})</span>
          <div className="duel-hand-cards">
            {bottomPlayer.hand.map((card, seq) => {
              const meta = card.code > 0 ? lookupCard(card.code) : undefined;
              const actions = getActionsForLocation(
                bottomIdx,
                LOCATION_HAND,
                seq,
                prompt,
                canAct,
                lookupCard
              );
              const isSelected = Boolean(
                activeContext &&
                  activeContext.player === bottomIdx &&
                  activeContext.location === LOCATION_HAND &&
                  activeContext.sequence === seq
              );
              return (
                <button
                  key={`bot-hand-${seq}`}
                  type="button"
                  className={[
                    "duel-hand-card",
                    actions.length > 0 ? "is-actionable" : "",
                    isSelected ? "is-selected" : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                  onClick={() => handleCardZoneClick(bottomIdx, LOCATION_HAND, seq, card)}
                  title={card.code > 0 ? meta?.name || `#${card.code}` : "Hand Card"}
                >
                  {card.code > 0 ? (
                    <CardArtThumb
                      code={card.code}
                      artUrl={meta?.artUrl}
                      packKey={meta?.packKey}
                      alt={meta?.name || `#${card.code}`}
                      style={{ width: "100%", height: "100%", objectFit: "cover" }}
                    />
                  ) : (
                    <div className="duel-card-back" style={{ maxWidth: "none", maxHeight: "none" }}>
                      ?
                    </div>
                  )}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Floating Context Action Menu for clicked card */}
      {activeContext && contextActions.length > 0 ? (
        <div className="duel-action-menu" role="region" aria-label="Card Actions">
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Zap size={15} color="var(--accent-cyan)" />
            <strong style={{ fontSize: 13 }}>
              {lookupCard(activeContext.card.code)?.name || `Card #${activeContext.card.code}`}
            </strong>
            <span className="badge">{describeLocation(activeContext.location)}</span>
          </div>
          <div className="duel-action-pills">
            {contextActions.map((act) => (
              <button
                key={act.id}
                type="button"
                className={`btn btn-sm ${
                  act.variant === "primary"
                    ? "btn-primary"
                    : act.variant === "cyan"
                      ? "btn-cyan"
                      : "btn-ghost"
                }`}
                onClick={() => {
                  setActiveContext(null);
                  onSubmitResponse(act.responseBytes);
                }}
              >
                {act.label}
              </button>
            ))}
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setActiveContext(null)}
              aria-label="Close card actions"
            >
              <X size={13} />
            </button>
          </div>
        </div>
      ) : null}

      {/* Pile Viewer (GY / Banished / Extra Deck) */}
      {openPile ? (
        <div className="duel-pile-viewer" role="region" aria-label="Zone Pile Viewer">
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 8,
            }}
          >
            <strong style={{ fontSize: 13, display: "flex", alignItems: "center", gap: 6 }}>
              <Layers size={14} color="var(--accent-amber)" />
              {playerNames[openPile.player]} — {describeLocation(openPile.location)} (
              {openPileCards.length})
            </strong>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setOpenPile(null)}
              aria-label="Close pile viewer"
            >
              <X size={13} />
            </button>
          </div>

          {openPileCards.length === 0 ? (
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>No cards in this zone.</div>
          ) : (
            <div className="duel-pile-cards">
              {openPileCards.map((card, seq) => {
                const isPrivateExtra =
                  openPile.location === LOCATION_EXTRA &&
                  openPile.player !== bottomIdx &&
                  (card.position & POS_FACEUP) === 0;
                const isPrivateRemoved =
                  openPile.location === LOCATION_REMOVED &&
                  openPile.player !== bottomIdx &&
                  (card.position & POS_FACEUP) === 0;
                const hidden = (isPrivateExtra || isPrivateRemoved) && card.code <= 0;
                const meta = !hidden && card.code > 0 ? lookupCard(card.code) : undefined;
                const actions = getActionsForLocation(
                  openPile.player,
                  openPile.location,
                  seq,
                  prompt,
                  canAct,
                  lookupCard
                );
                return (
                  <button
                    key={`pile-item-${seq}-${card.code}`}
                    type="button"
                    className={`duel-pile-card-item ${actions.length > 0 ? "is-actionable" : ""}`}
                    onClick={() =>
                      handleCardZoneClick(openPile.player, openPile.location, seq, card)
                    }
                  >
                    {!hidden && card.code > 0 ? (
                      <CardArtThumb
                        code={card.code}
                        artUrl={meta?.artUrl}
                        packKey={meta?.packKey}
                        alt={meta?.name || `#${card.code}`}
                        className="duel-card-thumb"
                      />
                    ) : (
                      <div className="duel-card-back" style={{ width: 46, height: 66 }}>
                        <Shield size={14} />
                      </div>
                    )}
                    <span className="duel-pile-card-name">
                      {hidden ? "Face-Down" : meta?.name || `#${card.code}`}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}
