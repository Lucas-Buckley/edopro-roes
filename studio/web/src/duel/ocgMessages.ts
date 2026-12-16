/**
 * ocgcore v11 binary message parser, response builders, query stream decoder,
 * and immutable DuelBoardState reducer.
 *
 * Verified against:
 * - subprojects/ocgcore/ocgapi_constants.h
 * - subprojects/ocgcore/ocgapi_types.h
 * - subprojects/ocgcore/playerop.cpp
 * - subprojects/ocgcore/card.cpp & field.cpp & operations.cpp & libduel.cpp
 * - gframe/core_utils.cpp & gframe/duelclient.cpp
 */

// ============================================================================
// Constants (subprojects/ocgcore/ocgapi_constants.h & ocgapi_types.h)
// ============================================================================

export const LOCATION_DECK = 0x01;
export const LOCATION_HAND = 0x02;
export const LOCATION_MZONE = 0x04;
export const LOCATION_SZONE = 0x08;
export const LOCATION_GRAVE = 0x10;
export const LOCATION_REMOVED = 0x20;
export const LOCATION_EXTRA = 0x40;
export const LOCATION_OVERLAY = 0x80;
export const LOCATION_ONFIELD = LOCATION_MZONE | LOCATION_SZONE;

export const POS_FACEUP_ATTACK = 0x1;
export const POS_FACEDOWN_ATTACK = 0x2;
export const POS_FACEUP_DEFENSE = 0x4;
export const POS_FACEDOWN_DEFENSE = 0x8;
export const POS_FACEUP = POS_FACEUP_ATTACK | POS_FACEUP_DEFENSE;
export const POS_FACEDOWN = POS_FACEDOWN_ATTACK | POS_FACEDOWN_DEFENSE;
export const POS_ATTACK = POS_FACEUP_ATTACK | POS_FACEDOWN_ATTACK;
export const POS_DEFENSE = POS_FACEUP_DEFENSE | POS_FACEDOWN_DEFENSE;

export const TYPE_MONSTER = 0x1;
export const TYPE_SPELL = 0x2;
export const TYPE_TRAP = 0x4;
export const TYPE_NORMAL = 0x10;
export const TYPE_EFFECT = 0x20;
export const TYPE_FUSION = 0x40;
export const TYPE_RITUAL = 0x80;
export const TYPE_TRAPMONSTER = 0x100;
export const TYPE_SPIRIT = 0x200;
export const TYPE_UNION = 0x400;
export const TYPE_GEMINI = 0x800;
export const TYPE_TUNER = 0x1000;
export const TYPE_SYNCHRO = 0x2000;
export const TYPE_TOKEN = 0x4000;
export const TYPE_MAXIMUM = 0x8000;
export const TYPE_QUICKPLAY = 0x10000;
export const TYPE_CONTINUOUS = 0x20000;
export const TYPE_EQUIP = 0x40000;
export const TYPE_FIELD = 0x80000;
export const TYPE_COUNTER = 0x100000;
export const TYPE_FLIP = 0x200000;
export const TYPE_TOON = 0x400000;
export const TYPE_XYZ = 0x800000;
export const TYPE_PENDULUM = 0x1000000;
export const TYPE_SPSUMMON = 0x2000000;
export const TYPE_LINK = 0x4000000;
export const TYPE_EXTRA_DECK = TYPE_FUSION | TYPE_SYNCHRO | TYPE_XYZ | TYPE_LINK;

export const ATTRIBUTE_EARTH = 0x01;
export const ATTRIBUTE_WATER = 0x02;
export const ATTRIBUTE_FIRE = 0x04;
export const ATTRIBUTE_WIND = 0x08;
export const ATTRIBUTE_LIGHT = 0x10;
export const ATTRIBUTE_DARK = 0x20;
export const ATTRIBUTE_DIVINE = 0x40;
export const ATTRIBUTE_ALL =
  ATTRIBUTE_DARK |
  ATTRIBUTE_DIVINE |
  ATTRIBUTE_EARTH |
  ATTRIBUTE_FIRE |
  ATTRIBUTE_LIGHT |
  ATTRIBUTE_WATER |
  ATTRIBUTE_WIND;

export const RACE_WARRIOR = 0x1n;
export const RACE_SPELLCASTER = 0x2n;
export const RACE_FAIRY = 0x4n;
export const RACE_FIEND = 0x8n;
export const RACE_ZOMBIE = 0x10n;
export const RACE_MACHINE = 0x20n;
export const RACE_AQUA = 0x40n;
export const RACE_PYRO = 0x80n;
export const RACE_ROCK = 0x100n;
export const RACE_WINGEDBEAST = 0x200n;
export const RACE_PLANT = 0x400n;
export const RACE_INSECT = 0x800n;
export const RACE_THUNDER = 0x1000n;
export const RACE_DRAGON = 0x2000n;
export const RACE_BEAST = 0x4000n;
export const RACE_BEASTWARRIOR = 0x8000n;
export const RACE_DINOSAUR = 0x10000n;
export const RACE_FISH = 0x20000n;
export const RACE_SEASERPENT = 0x40000n;
export const RACE_REPTILE = 0x80000n;
export const RACE_PSYCHIC = 0x100000n;
export const RACE_DIVINE = 0x200000n;
export const RACE_CREATORGOD = 0x400000n;
export const RACE_WYRM = 0x800000n;
export const RACE_CYBERSE = 0x1000000n;
export const RACE_ILLUSION = 0x2000000n;
export const RACE_CYBORG = 0x4000000n;
export const RACE_MAGICALKNIGHT = 0x8000000n;
export const RACE_HIGHDRAGON = 0x10000000n;
export const RACE_OMEGAPSYCHIC = 0x20000000n;
export const RACE_CELESTIALWARRIOR = 0x40000000n;
export const RACE_GALAXY = 0x80000000n;
export const RACE_YOKAI = 0x4000000000000000n;

export const QUERY_CODE = 0x1;
export const QUERY_POSITION = 0x2;
export const QUERY_ALIAS = 0x4;
export const QUERY_TYPE = 0x8;
export const QUERY_LEVEL = 0x10;
export const QUERY_RANK = 0x20;
export const QUERY_ATTRIBUTE = 0x40;
export const QUERY_RACE = 0x80;
export const QUERY_ATTACK = 0x100;
export const QUERY_DEFENSE = 0x200;
export const QUERY_BASE_ATTACK = 0x400;
export const QUERY_BASE_DEFENSE = 0x800;
export const QUERY_REASON = 0x1000;
export const QUERY_REASON_CARD = 0x2000;
export const QUERY_EQUIP_CARD = 0x4000;
export const QUERY_TARGET_CARD = 0x8000;
export const QUERY_OVERLAY_CARD = 0x10000;
export const QUERY_COUNTERS = 0x20000;
export const QUERY_OWNER = 0x40000;
export const QUERY_STATUS = 0x80000;
export const QUERY_IS_PUBLIC = 0x100000;
export const QUERY_LSCALE = 0x200000;
export const QUERY_RSCALE = 0x400000;
export const QUERY_LINK = 0x800000;
export const QUERY_IS_HIDDEN = 0x1000000;
export const QUERY_COVER = 0x2000000;
export const QUERY_END = 0x80000000;

export const QUERY_REFRESH_DEFAULT = 0x3781fff;
export const QUERY_REFRESH_FIELD_DEFAULT = 0x3181fff;

export const MSG_RETRY = 1;
export const MSG_HINT = 2;
export const MSG_WAITING = 3;
export const MSG_START = 4;
export const MSG_WIN = 5;
export const MSG_UPDATE_DATA = 6;
export const MSG_UPDATE_CARD = 7;
export const MSG_REQUEST_DECK = 8;
export const MSG_SELECT_BATTLECMD = 10;
export const MSG_SELECT_IDLECMD = 11;
export const MSG_SELECT_EFFECTYN = 12;
export const MSG_SELECT_YESNO = 13;
export const MSG_SELECT_OPTION = 14;
export const MSG_SELECT_CARD = 15;
export const MSG_SELECT_CHAIN = 16;
export const MSG_SELECT_PLACE = 18;
export const MSG_SELECT_POSITION = 19;
export const MSG_SELECT_TRIBUTE = 20;
export const MSG_SORT_CHAIN = 21;
export const MSG_SELECT_COUNTER = 22;
export const MSG_SELECT_SUM = 23;
export const MSG_SELECT_DISFIELD = 24;
export const MSG_SORT_CARD = 25;
export const MSG_SELECT_UNSELECT_CARD = 26;
export const MSG_CONFIRM_DECKTOP = 30;
export const MSG_CONFIRM_CARDS = 31;
export const MSG_SHUFFLE_DECK = 32;
export const MSG_SHUFFLE_HAND = 33;
export const MSG_REFRESH_DECK = 34;
export const MSG_SWAP_GRAVE_DECK = 35;
export const MSG_SHUFFLE_SET_CARD = 36;
export const MSG_REVERSE_DECK = 37;
export const MSG_DECK_TOP = 38;
export const MSG_SHUFFLE_EXTRA = 39;
export const MSG_NEW_TURN = 40;
export const MSG_NEW_PHASE = 41;
export const MSG_CONFIRM_EXTRATOP = 42;
export const MSG_MOVE = 50;
export const MSG_POS_CHANGE = 53;
export const MSG_SET = 54;
export const MSG_SWAP = 55;
export const MSG_FIELD_DISABLED = 56;
export const MSG_SUMMONING = 60;
export const MSG_SUMMONED = 61;
export const MSG_SPSUMMONING = 62;
export const MSG_SPSUMMONED = 63;
export const MSG_FLIPSUMMONING = 64;
export const MSG_FLIPSUMMONED = 65;
export const MSG_CHAINING = 70;
export const MSG_CHAINED = 71;
export const MSG_CHAIN_SOLVING = 72;
export const MSG_CHAIN_SOLVED = 73;
export const MSG_CHAIN_END = 74;
export const MSG_CHAIN_NEGATED = 75;
export const MSG_CHAIN_DISABLED = 76;
export const MSG_CARD_SELECTED = 80;
export const MSG_RANDOM_SELECTED = 81;
export const MSG_BECOME_TARGET = 83;
export const MSG_DRAW = 90;
export const MSG_DAMAGE = 91;
export const MSG_RECOVER = 92;
export const MSG_EQUIP = 93;
export const MSG_LPUPDATE = 94;
export const MSG_UNEQUIP = 95;
export const MSG_CARD_TARGET = 96;
export const MSG_CANCEL_TARGET = 97;
export const MSG_PAY_LPCOST = 100;
export const MSG_ADD_COUNTER = 101;
export const MSG_REMOVE_COUNTER = 102;
export const MSG_ATTACK = 110;
export const MSG_BATTLE = 111;
export const MSG_ATTACK_DISABLED = 112;
export const MSG_DAMAGE_STEP_START = 113;
export const MSG_DAMAGE_STEP_END = 114;
export const MSG_MISSED_EFFECT = 120;
export const MSG_BE_CHAIN_TARGET = 121;
export const MSG_CREATE_RELATION = 122;
export const MSG_RELEASE_RELATION = 123;
export const MSG_TOSS_COIN = 130;
export const MSG_TOSS_DICE = 131;
export const MSG_ROCK_PAPER_SCISSORS = 132;
export const MSG_HAND_RES = 133;
export const MSG_ANNOUNCE_RACE = 140;
export const MSG_ANNOUNCE_ATTRIB = 141;
export const MSG_ANNOUNCE_CARD = 142;
export const MSG_ANNOUNCE_NUMBER = 143;
export const MSG_CARD_HINT = 160;
export const MSG_TAG_SWAP = 161;
export const MSG_RELOAD_FIELD = 162;
export const MSG_AI_NAME = 163;
export const MSG_SHOW_HINT = 164;
export const MSG_PLAYER_HINT = 165;
export const MSG_MATCH_KILL = 170;
export const MSG_CUSTOM_MSG = 180;
export const MSG_REMOVE_CARDS = 190;

export const HINT_EVENT = 1;
export const HINT_MESSAGE = 2;
export const HINT_SELECTMSG = 3;
export const HINT_OPSELECTED = 4;
export const HINT_EFFECT = 5;
export const HINT_RACE = 6;
export const HINT_ATTRIB = 7;
export const HINT_CODE = 8;
export const HINT_NUMBER = 9;
export const HINT_CARD = 10;
export const HINT_ZONE = 11;
export const HINT_SKILL = 200;
export const HINT_SKILL_COVER = 201;
export const HINT_SKILL_FLIP = 202;
export const HINT_SKILL_REMOVE = 203;

export const CHINT_TURN = 1;
export const CHINT_CARD = 2;
export const CHINT_RACE = 3;
export const CHINT_ATTRIBUTE = 4;
export const CHINT_NUMBER = 5;
export const CHINT_DESC_ADD = 6;
export const CHINT_DESC_REMOVE = 7;

export const PHINT_DESC_ADD = 6;
export const PHINT_DESC_REMOVE = 7;

export const EFFECT_CLIENT_MODE_NORMAL = 0;
export const EFFECT_CLIENT_MODE_RESOLVE = 1;
export const EFFECT_CLIENT_MODE_RESET = 2;

export const PLAYER_NONE = 2;
export const PLAYER_ALL = 3;

export const PHASE_DRAW = 0x01;
export const PHASE_STANDBY = 0x02;
export const PHASE_MAIN1 = 0x04;
export const PHASE_BATTLE_START = 0x08;
export const PHASE_BATTLE_STEP = 0x10;
export const PHASE_DAMAGE = 0x20;
export const PHASE_DAMAGE_CAL = 0x40;
export const PHASE_BATTLE = 0x80;
export const PHASE_MAIN2 = 0x100;
export const PHASE_END = 0x200;

export const DUEL_TEST_MODE = 0x01;
export const DUEL_ATTACK_FIRST_TURN = 0x02;
export const DUEL_USE_TRAPS_IN_NEW_CHAIN = 0x04;
export const DUEL_6_STEP_BATLLE_STEP = 0x08;
export const DUEL_PSEUDO_SHUFFLE = 0x10;
export const DUEL_TRIGGER_WHEN_PRIVATE_KNOWLEDGE = 0x20;
export const DUEL_SIMPLE_AI = 0x40;
export const DUEL_RELAY = 0x80;
export const DUEL_OCG_OBSOLETE_IGNITION = 0x100;
export const DUEL_1ST_TURN_DRAW = 0x200;
export const DUEL_1_FACEUP_FIELD = 0x400;
export const DUEL_PZONE = 0x800;
export const DUEL_SEPARATE_PZONE = 0x1000;
export const DUEL_EMZONE = 0x2000;
export const DUEL_FSX_MMZONE = 0x4000;
export const DUEL_TRAP_MONSTERS_NOT_USE_ZONE = 0x8000;
export const DUEL_RETURN_TO_DECK_TRIGGERS = 0x10000;
export const DUEL_TRIGGER_ONLY_IN_LOCATION = 0x20000;
export const DUEL_SPSUMMON_ONCE_OLD_NEGATE = 0x40000;
export const DUEL_CANNOT_SUMMON_OATH_OLD = 0x80000;
export const DUEL_NO_STANDBY_PHASE = 0x100000;
export const DUEL_NO_MAIN_PHASE_2 = 0x200000;
export const DUEL_3_COLUMNS_FIELD = 0x400000;
export const DUEL_DRAW_UNTIL_5 = 0x800000;
export const DUEL_NO_HAND_LIMIT = 0x1000000;
export const DUEL_UNLIMITED_SUMMONS = 0x2000000;

export const DUEL_MODE_MR1 =
  DUEL_OCG_OBSOLETE_IGNITION |
  DUEL_1ST_TURN_DRAW |
  DUEL_1_FACEUP_FIELD |
  DUEL_SPSUMMON_ONCE_OLD_NEGATE |
  DUEL_RETURN_TO_DECK_TRIGGERS |
  DUEL_CANNOT_SUMMON_OATH_OLD;
export const DUEL_MODE_MR2 =
  DUEL_1ST_TURN_DRAW |
  DUEL_1_FACEUP_FIELD |
  DUEL_SPSUMMON_ONCE_OLD_NEGATE |
  DUEL_RETURN_TO_DECK_TRIGGERS |
  DUEL_CANNOT_SUMMON_OATH_OLD;
export const DUEL_MODE_MR3 =
  DUEL_PZONE |
  DUEL_SEPARATE_PZONE |
  DUEL_SPSUMMON_ONCE_OLD_NEGATE |
  DUEL_RETURN_TO_DECK_TRIGGERS |
  DUEL_CANNOT_SUMMON_OATH_OLD;
export const DUEL_MODE_MR4 =
  DUEL_PZONE |
  DUEL_EMZONE |
  DUEL_SPSUMMON_ONCE_OLD_NEGATE |
  DUEL_RETURN_TO_DECK_TRIGGERS |
  DUEL_CANNOT_SUMMON_OATH_OLD;
export const DUEL_MODE_MR5 =
  DUEL_PZONE |
  DUEL_EMZONE |
  DUEL_FSX_MMZONE |
  DUEL_TRAP_MONSTERS_NOT_USE_ZONE |
  DUEL_TRIGGER_ONLY_IN_LOCATION;

// ============================================================================
// Binary Reader & Wire Structures
// ============================================================================

export class OcgBinaryReader {
  private readonly bytes: Uint8Array;
  private readonly view: DataView;
  pos = 0;

  constructor(bytes: Uint8Array) {
    this.bytes = bytes;
    this.view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  }

  get remaining(): number {
    return Math.max(0, this.bytes.byteLength - this.pos);
  }

  u8(): number {
    const v = this.view.getUint8(this.pos);
    this.pos += 1;
    return v;
  }

  u16(): number {
    const v = this.view.getUint16(this.pos, true);
    this.pos += 2;
    return v;
  }

  u32(): number {
    const v = this.view.getUint32(this.pos, true);
    this.pos += 4;
    return v;
  }

  i32(): number {
    const v = this.view.getInt32(this.pos, true);
    this.pos += 4;
    return v;
  }

  u64(): bigint {
    const lo = BigInt(this.view.getUint32(this.pos, true));
    const hi = BigInt(this.view.getUint32(this.pos + 4, true));
    this.pos += 8;
    return (hi << 32n) | lo;
  }

  bytesSlice(length: number): Uint8Array {
    const slice = this.bytes.slice(this.pos, this.pos + length);
    this.pos += length;
    return slice;
  }

  skip(length: number): void {
    this.pos += length;
  }

  locInfo(): LocInfo {
    const controler = this.u8();
    const location = this.u8();
    const sequence = this.u32();
    const position = this.u32();
    return { controler, location, sequence, position };
  }
}

export interface LocInfo {
  controler: number;
  location: number;
  sequence: number;
  position: number;
}

export interface CardQueryData {
  flags: number;
  code?: number;
  position?: number;
  alias?: number;
  type?: number;
  level?: number;
  rank?: number;
  attribute?: number;
  race?: bigint;
  attack?: number;
  defense?: number;
  baseAttack?: number;
  baseDefense?: number;
  reason?: number;
  reasonCard?: LocInfo;
  equipCard?: LocInfo;
  targetCards?: LocInfo[];
  overlayCards?: number[];
  counters?: Array<{ type: number; count: number }>;
  owner?: number;
  status?: number;
  isPublic?: boolean;
  lscale?: number;
  rscale?: number;
  link?: number;
  linkMarker?: number;
  isHidden?: boolean;
  cover?: number;
}

/**
 * Parse one card query block from OCG_DuelQuery / CoreUtils::Query.
 * Returns null if the slot is empty (uint16 size == 0).
 */
export function parseCardQuery(reader: OcgBinaryReader): CardQueryData | null {
  let flags = 0;
  const card: CardQueryData = { flags: 0 };
  let readAny = false;

  while (reader.remaining >= 2) {
    const blockSize = reader.u16();
    if (blockSize === 0) {
      return readAny ? card : null;
    }
    if (reader.remaining < blockSize || blockSize < 4) {
      break;
    }
    const blockStart = reader.pos;
    const curFlag = reader.u32();
    readAny = true;
    flags = (flags | curFlag) >>> 0;

    if (curFlag === QUERY_END) {
      card.flags = flags;
      return card;
    }

    switch (curFlag) {
      case QUERY_CODE:
        card.code = reader.u32();
        break;
      case QUERY_POSITION:
        card.position = reader.u32();
        break;
      case QUERY_ALIAS:
        card.alias = reader.u32();
        break;
      case QUERY_TYPE:
        card.type = reader.u32();
        break;
      case QUERY_LEVEL:
        card.level = reader.u32();
        break;
      case QUERY_RANK:
        card.rank = reader.u32();
        break;
      case QUERY_ATTRIBUTE:
        card.attribute = reader.u32();
        break;
      case QUERY_RACE:
        card.race = blockSize === 8 ? BigInt(reader.u32()) : reader.u64();
        break;
      case QUERY_ATTACK:
        card.attack = reader.i32();
        break;
      case QUERY_DEFENSE:
        card.defense = reader.i32();
        break;
      case QUERY_BASE_ATTACK:
        card.baseAttack = reader.i32();
        break;
      case QUERY_BASE_DEFENSE:
        card.baseDefense = reader.i32();
        break;
      case QUERY_REASON:
        card.reason = reader.u32();
        break;
      case QUERY_OWNER:
        card.owner = reader.u8();
        break;
      case QUERY_STATUS:
        card.status = reader.u32();
        break;
      case QUERY_IS_PUBLIC:
        card.isPublic = reader.u8() !== 0;
        break;
      case QUERY_LSCALE:
        card.lscale = reader.u32();
        break;
      case QUERY_RSCALE:
        card.rscale = reader.u32();
        break;
      case QUERY_IS_HIDDEN:
        card.isHidden = reader.u8() !== 0;
        break;
      case QUERY_COVER:
        card.cover = reader.u32();
        break;
      case QUERY_REASON_CARD:
        card.reasonCard = reader.locInfo();
        break;
      case QUERY_EQUIP_CARD:
        card.equipCard = reader.locInfo();
        break;
      case QUERY_TARGET_CARD: {
        const count = reader.u32();
        const targets: LocInfo[] = [];
        for (let i = 0; i < count; i++) {
          targets.push(reader.locInfo());
        }
        card.targetCards = targets;
        break;
      }
      case QUERY_OVERLAY_CARD: {
        const count = reader.u32();
        const overlays: number[] = [];
        for (let i = 0; i < count; i++) {
          overlays.push(reader.u32());
        }
        card.overlayCards = overlays;
        break;
      }
      case QUERY_COUNTERS: {
        const count = reader.u32();
        const counters: Array<{ type: number; count: number }> = [];
        for (let i = 0; i < count; i++) {
          const packed = reader.u32();
          counters.push({ type: packed & 0xffff, count: (packed >>> 16) & 0xffff });
        }
        card.counters = counters;
        break;
      }
      case QUERY_LINK:
        card.link = reader.u32();
        card.linkMarker = reader.u32();
        break;
      default:
        break;
    }
    reader.pos = blockStart + blockSize;
  }

  card.flags = flags;
  return readAny ? card : null;
}

/**
 * Parse a QueryStream buffer ([uint32_le byteSize][CardQuery...]).
 */
export function parseLocationQueryStream(bytes: Uint8Array): Array<CardQueryData | null> {
  if (bytes.byteLength < 4) {
    return [];
  }
  const reader = new OcgBinaryReader(bytes);
  const totalBytes = reader.u32();
  const limit = Math.min(bytes.byteLength, 4 + totalBytes);
  const limited = new OcgBinaryReader(bytes.subarray(0, limit));
  limited.pos = 4;
  const results: Array<CardQueryData | null> = [];
  while (limited.remaining >= 2) {
    results.push(parseCardQuery(limited));
  }
  return results;
}

// ============================================================================
// Parsed Message Types
// ============================================================================

export interface IdleCardOption {
  code: number;
  controler: number;
  location: number;
  sequence: number;
}

export interface ActivatableOption extends IdleCardOption {
  desc: bigint;
  clientMode: number;
}

export interface AttackableOption extends IdleCardOption {
  directAttackable: boolean;
}

export interface SelectCardOption {
  code: number;
  location: LocInfo;
}

export interface SelectChainOption {
  code: number;
  location: LocInfo;
  desc: bigint;
  clientMode: number;
}

export interface SelectTributeOption extends IdleCardOption {
  tributeValue: number;
}

export interface SelectCounterOption extends IdleCardOption {
  counterCount: number;
}

export interface SelectSumOption {
  code: number;
  location: LocInfo;
  sumParam: number;
}

export type ParsedOcgMessage =
  | { msgId: typeof MSG_RETRY; type: "MSG_RETRY" }
  | { msgId: typeof MSG_HINT; type: "MSG_HINT"; hintType: number; player: number; data: bigint }
  | { msgId: typeof MSG_WAITING; type: "MSG_WAITING" }
  | {
      msgId: typeof MSG_START;
      type: "MSG_START";
      playerType: number;
      lp0: number;
      lp1: number;
      deckCount0: number;
      extraCount0: number;
      deckCount1: number;
      extraCount1: number;
    }
  | { msgId: typeof MSG_WIN; type: "MSG_WIN"; player: number; winType: number }
  | {
      msgId: typeof MSG_UPDATE_DATA;
      type: "MSG_UPDATE_DATA";
      player: number;
      location: number;
      cards: Array<CardQueryData | null>;
    }
  | {
      msgId: typeof MSG_UPDATE_CARD;
      type: "MSG_UPDATE_CARD";
      player: number;
      location: number;
      sequence: number;
      card: CardQueryData | null;
    }
  | {
      msgId: typeof MSG_SELECT_BATTLECMD;
      type: "MSG_SELECT_BATTLECMD";
      player: number;
      activatable: ActivatableOption[];
      attackable: AttackableOption[];
      toM2: boolean;
      toEp: boolean;
    }
  | {
      msgId: typeof MSG_SELECT_IDLECMD;
      type: "MSG_SELECT_IDLECMD";
      player: number;
      summonable: IdleCardOption[];
      spsummonable: IdleCardOption[];
      repositionable: IdleCardOption[];
      msetable: IdleCardOption[];
      ssetable: IdleCardOption[];
      activatable: ActivatableOption[];
      toBp: boolean;
      toEp: boolean;
      canShuffle: boolean;
    }
  | {
      msgId: typeof MSG_SELECT_EFFECTYN;
      type: "MSG_SELECT_EFFECTYN";
      player: number;
      code: number;
      location: LocInfo;
      desc: bigint;
    }
  | { msgId: typeof MSG_SELECT_YESNO; type: "MSG_SELECT_YESNO"; player: number; desc: bigint }
  | { msgId: typeof MSG_SELECT_OPTION; type: "MSG_SELECT_OPTION"; player: number; options: bigint[] }
  | {
      msgId: typeof MSG_SELECT_CARD;
      type: "MSG_SELECT_CARD";
      player: number;
      cancelable: boolean;
      min: number;
      max: number;
      cards: SelectCardOption[];
    }
  | {
      msgId: typeof MSG_SELECT_CHAIN;
      type: "MSG_SELECT_CHAIN";
      player: number;
      speCount: number;
      forced: boolean;
      hintTimingSelf: number;
      hintTimingOppo: number;
      chains: SelectChainOption[];
    }
  | {
      msgId: typeof MSG_SELECT_PLACE | typeof MSG_SELECT_DISFIELD;
      type: "MSG_SELECT_PLACE" | "MSG_SELECT_DISFIELD";
      player: number;
      count: number;
      flag: number;
    }
  | {
      msgId: typeof MSG_SELECT_POSITION;
      type: "MSG_SELECT_POSITION";
      player: number;
      code: number;
      positions: number;
    }
  | {
      msgId: typeof MSG_SELECT_TRIBUTE;
      type: "MSG_SELECT_TRIBUTE";
      player: number;
      cancelable: boolean;
      min: number;
      max: number;
      cards: SelectTributeOption[];
    }
  | {
      msgId: typeof MSG_SORT_CARD | typeof MSG_SORT_CHAIN;
      type: "MSG_SORT_CARD" | "MSG_SORT_CHAIN";
      player: number;
      cards: IdleCardOption[];
    }
  | {
      msgId: typeof MSG_SELECT_COUNTER;
      type: "MSG_SELECT_COUNTER";
      player: number;
      counterType: number;
      count: number;
      cards: SelectCounterOption[];
    }
  | {
      msgId: typeof MSG_SELECT_SUM;
      type: "MSG_SELECT_SUM";
      player: number;
      selectMode: number;
      targetSum: number;
      min: number;
      max: number;
      mustSelect: SelectSumOption[];
      cards: SelectSumOption[];
    }
  | {
      msgId: typeof MSG_SELECT_UNSELECT_CARD;
      type: "MSG_SELECT_UNSELECT_CARD";
      player: number;
      finishable: boolean;
      cancelable: boolean;
      min: number;
      max: number;
      selectableCards: SelectCardOption[];
      unselectableCards: SelectCardOption[];
    }
  | {
      msgId: typeof MSG_CONFIRM_DECKTOP | typeof MSG_CONFIRM_EXTRATOP | typeof MSG_CONFIRM_CARDS;
      type: "MSG_CONFIRM_DECKTOP" | "MSG_CONFIRM_EXTRATOP" | "MSG_CONFIRM_CARDS";
      player: number;
      cards: IdleCardOption[];
    }
  | { msgId: typeof MSG_SHUFFLE_DECK; type: "MSG_SHUFFLE_DECK"; player: number }
  | { msgId: typeof MSG_SHUFFLE_HAND; type: "MSG_SHUFFLE_HAND"; player: number; codes: number[] }
  | { msgId: typeof MSG_REFRESH_DECK; type: "MSG_REFRESH_DECK"; player: number }
  | {
      msgId: typeof MSG_SWAP_GRAVE_DECK;
      type: "MSG_SWAP_GRAVE_DECK";
      player: number;
      extraDeckCount: number;
      extraBitmap: Uint8Array;
    }
  | {
      msgId: typeof MSG_SHUFFLE_SET_CARD;
      type: "MSG_SHUFFLE_SET_CARD";
      location: number;
      previous: LocInfo[];
      current: LocInfo[];
    }
  | { msgId: typeof MSG_REVERSE_DECK; type: "MSG_REVERSE_DECK" }
  | {
      msgId: typeof MSG_DECK_TOP;
      type: "MSG_DECK_TOP";
      player: number;
      sequence: number;
      code: number;
      position: number;
    }
  | { msgId: typeof MSG_SHUFFLE_EXTRA; type: "MSG_SHUFFLE_EXTRA"; player: number; codes: number[] }
  | { msgId: typeof MSG_NEW_TURN; type: "MSG_NEW_TURN"; player: number }
  | { msgId: typeof MSG_NEW_PHASE; type: "MSG_NEW_PHASE"; phase: number }
  | {
      msgId: typeof MSG_MOVE;
      type: "MSG_MOVE";
      code: number;
      previous: LocInfo;
      current: LocInfo;
      reason: number;
    }
  | {
      msgId: typeof MSG_POS_CHANGE;
      type: "MSG_POS_CHANGE";
      code: number;
      controler: number;
      location: number;
      sequence: number;
      prevPosition: number;
      curPosition: number;
    }
  | { msgId: typeof MSG_SET; type: "MSG_SET"; code: number; location: LocInfo }
  | {
      msgId: typeof MSG_SWAP;
      type: "MSG_SWAP";
      code1: number;
      loc1: LocInfo;
      code2: number;
      loc2: LocInfo;
    }
  | { msgId: typeof MSG_FIELD_DISABLED; type: "MSG_FIELD_DISABLED"; disabledMask: number }
  | {
      msgId: typeof MSG_SUMMONING | typeof MSG_SPSUMMONING | typeof MSG_FLIPSUMMONING;
      type: "MSG_SUMMONING" | "MSG_SPSUMMONING" | "MSG_FLIPSUMMONING";
      code: number;
      location: LocInfo;
    }
  | {
      msgId: typeof MSG_SUMMONED | typeof MSG_SPSUMMONED | typeof MSG_FLIPSUMMONED;
      type: "MSG_SUMMONED" | "MSG_SPSUMMONED" | "MSG_FLIPSUMMONED";
    }
  | {
      msgId: typeof MSG_CHAINING;
      type: "MSG_CHAINING";
      code: number;
      location: LocInfo;
      triggeringControler: number;
      triggeringLocation: number;
      triggeringSequence: number;
      desc: bigint;
      chainCount: number;
    }
  | {
      msgId:
        | typeof MSG_CHAINED
        | typeof MSG_CHAIN_SOLVING
        | typeof MSG_CHAIN_SOLVED
        | typeof MSG_CHAIN_NEGATED
        | typeof MSG_CHAIN_DISABLED;
      type:
        | "MSG_CHAINED"
        | "MSG_CHAIN_SOLVING"
        | "MSG_CHAIN_SOLVED"
        | "MSG_CHAIN_NEGATED"
        | "MSG_CHAIN_DISABLED";
      chainCount: number;
    }
  | { msgId: typeof MSG_CHAIN_END; type: "MSG_CHAIN_END" }
  | { msgId: typeof MSG_CARD_SELECTED; type: "MSG_CARD_SELECTED"; cards: LocInfo[] }
  | { msgId: typeof MSG_RANDOM_SELECTED; type: "MSG_RANDOM_SELECTED"; player: number; cards: LocInfo[] }
  | { msgId: typeof MSG_BECOME_TARGET; type: "MSG_BECOME_TARGET"; cards: LocInfo[] }
  | {
      msgId: typeof MSG_DRAW;
      type: "MSG_DRAW";
      player: number;
      cards: Array<{ code: number; position: number }>;
    }
  | { msgId: typeof MSG_DAMAGE; type: "MSG_DAMAGE"; player: number; amount: number }
  | { msgId: typeof MSG_RECOVER; type: "MSG_RECOVER"; player: number; amount: number }
  | { msgId: typeof MSG_EQUIP; type: "MSG_EQUIP"; equipCard: LocInfo; targetCard: LocInfo }
  | { msgId: typeof MSG_LPUPDATE; type: "MSG_LPUPDATE"; player: number; lp: number }
  | { msgId: typeof MSG_UNEQUIP; type: "MSG_UNEQUIP"; equipCard: LocInfo }
  | { msgId: typeof MSG_CARD_TARGET; type: "MSG_CARD_TARGET"; card: LocInfo; target: LocInfo }
  | { msgId: typeof MSG_CANCEL_TARGET; type: "MSG_CANCEL_TARGET"; card: LocInfo; target: LocInfo }
  | { msgId: typeof MSG_PAY_LPCOST; type: "MSG_PAY_LPCOST"; player: number; amount: number }
  | {
      msgId: typeof MSG_ADD_COUNTER | typeof MSG_REMOVE_COUNTER;
      type: "MSG_ADD_COUNTER" | "MSG_REMOVE_COUNTER";
      counterType: number;
      controler: number;
      location: number;
      sequence: number;
      count: number;
    }
  | { msgId: typeof MSG_ATTACK; type: "MSG_ATTACK"; attacker: LocInfo; target: LocInfo }
  | {
      msgId: typeof MSG_BATTLE;
      type: "MSG_BATTLE";
      attacker: LocInfo;
      attackerAtk: number;
      attackerDef: number;
      attackerDirect: boolean;
      target: LocInfo;
      targetAtk: number;
      targetDef: number;
      targetDirect: boolean;
    }
  | { msgId: typeof MSG_ATTACK_DISABLED; type: "MSG_ATTACK_DISABLED" }
  | { msgId: typeof MSG_DAMAGE_STEP_START; type: "MSG_DAMAGE_STEP_START" }
  | { msgId: typeof MSG_DAMAGE_STEP_END; type: "MSG_DAMAGE_STEP_END" }
  | { msgId: typeof MSG_MISSED_EFFECT; type: "MSG_MISSED_EFFECT"; location: LocInfo; code: number }
  | { msgId: typeof MSG_TOSS_COIN; type: "MSG_TOSS_COIN"; player: number; results: boolean[] }
  | { msgId: typeof MSG_TOSS_DICE; type: "MSG_TOSS_DICE"; player: number; results: number[] }
  | { msgId: typeof MSG_ROCK_PAPER_SCISSORS; type: "MSG_ROCK_PAPER_SCISSORS"; player: number }
  | { msgId: typeof MSG_HAND_RES; type: "MSG_HAND_RES"; res1: number; res2: number; raw: number }
  | {
      msgId: typeof MSG_ANNOUNCE_RACE;
      type: "MSG_ANNOUNCE_RACE";
      player: number;
      count: number;
      available: bigint;
    }
  | {
      msgId: typeof MSG_ANNOUNCE_ATTRIB;
      type: "MSG_ANNOUNCE_ATTRIB";
      player: number;
      count: number;
      available: number;
    }
  | {
      msgId: typeof MSG_ANNOUNCE_CARD;
      type: "MSG_ANNOUNCE_CARD";
      player: number;
      opcodes: bigint[];
    }
  | {
      msgId: typeof MSG_ANNOUNCE_NUMBER;
      type: "MSG_ANNOUNCE_NUMBER";
      player: number;
      options: bigint[];
    }
  | {
      msgId: typeof MSG_CARD_HINT;
      type: "MSG_CARD_HINT";
      location: LocInfo;
      hintType: number;
      value: bigint;
    }
  | {
      msgId: typeof MSG_TAG_SWAP;
      type: "MSG_TAG_SWAP";
      player: number;
      mainCount: number;
      extraCount: number;
      extraFaceupCount: number;
      handCount: number;
      topDeckCode: number;
      handCards: Array<{ code: number; position: number }>;
      extraCards: Array<{ code: number; position: number }>;
    }
  | {
      msgId: typeof MSG_PLAYER_HINT;
      type: "MSG_PLAYER_HINT";
      player: number;
      hintType: number;
      value: bigint;
    }
  | { msgId: typeof MSG_MATCH_KILL; type: "MSG_MATCH_KILL"; code: number }
  | { msgId: typeof MSG_REMOVE_CARDS; type: "MSG_REMOVE_CARDS"; cards: LocInfo[] }
  | { msgId: number; type: "MSG_UNKNOWN"; rawPayload: Uint8Array };

export type ParsedPromptMessage = Extract<
  ParsedOcgMessage,
  {
    msgId:
      | typeof MSG_SELECT_BATTLECMD
      | typeof MSG_SELECT_IDLECMD
      | typeof MSG_SELECT_EFFECTYN
      | typeof MSG_SELECT_YESNO
      | typeof MSG_SELECT_OPTION
      | typeof MSG_SELECT_CARD
      | typeof MSG_SELECT_CHAIN
      | typeof MSG_SELECT_PLACE
      | typeof MSG_SELECT_DISFIELD
      | typeof MSG_SELECT_POSITION
      | typeof MSG_SELECT_TRIBUTE
      | typeof MSG_SORT_CARD
      | typeof MSG_SORT_CHAIN
      | typeof MSG_SELECT_COUNTER
      | typeof MSG_SELECT_SUM
      | typeof MSG_SELECT_UNSELECT_CARD
      | typeof MSG_ROCK_PAPER_SCISSORS
      | typeof MSG_ANNOUNCE_RACE
      | typeof MSG_ANNOUNCE_ATTRIB
      | typeof MSG_ANNOUNCE_CARD
      | typeof MSG_ANNOUNCE_NUMBER;
  }
>;

export function isPromptMessage(msg: ParsedOcgMessage): msg is ParsedPromptMessage {
  switch (msg.msgId) {
    case MSG_SELECT_BATTLECMD:
    case MSG_SELECT_IDLECMD:
    case MSG_SELECT_EFFECTYN:
    case MSG_SELECT_YESNO:
    case MSG_SELECT_OPTION:
    case MSG_SELECT_CARD:
    case MSG_SELECT_CHAIN:
    case MSG_SELECT_PLACE:
    case MSG_SELECT_DISFIELD:
    case MSG_SELECT_POSITION:
    case MSG_SELECT_TRIBUTE:
    case MSG_SORT_CARD:
    case MSG_SORT_CHAIN:
    case MSG_SELECT_COUNTER:
    case MSG_SELECT_SUM:
    case MSG_SELECT_UNSELECT_CARD:
    case MSG_ROCK_PAPER_SCISSORS:
    case MSG_ANNOUNCE_RACE:
    case MSG_ANNOUNCE_ATTRIB:
    case MSG_ANNOUNCE_CARD:
    case MSG_ANNOUNCE_NUMBER:
      return true;
    default:
      return false;
  }
}

function readIdleCardList(r: OcgBinaryReader, seqIsU8 = false): IdleCardOption[] {
  const count = r.u32();
  const out: IdleCardOption[] = [];
  for (let i = 0; i < count; i++) {
    const code = r.u32();
    const controler = r.u8();
    const location = r.u8();
    const sequence = seqIsU8 ? r.u8() : r.u32();
    out.push({ code, controler, location, sequence });
  }
  return out;
}

function readActivatableList(r: OcgBinaryReader): ActivatableOption[] {
  const count = r.u32();
  const out: ActivatableOption[] = [];
  for (let i = 0; i < count; i++) {
    const code = r.u32();
    const controler = r.u8();
    const location = r.u8();
    const sequence = r.u32();
    const desc = r.u64();
    const clientMode = r.u8();
    out.push({ code, controler, location, sequence, desc, clientMode });
  }
  return out;
}

function readSelectCardList(r: OcgBinaryReader): SelectCardOption[] {
  const count = r.u32();
  const out: SelectCardOption[] = [];
  for (let i = 0; i < count; i++) {
    const code = r.u32();
    const location = r.locInfo();
    out.push({ code, location });
  }
  return out;
}

/**
 * Parse a single ocgcore message payload (starting with uint8 msgId, as carried by STOC_GAME_MSG).
 */
export function parseOcgMessage(payload: Uint8Array): ParsedOcgMessage {
  if (payload.byteLength === 0) {
    return { msgId: 0, type: "MSG_UNKNOWN", rawPayload: new Uint8Array(0) };
  }
  const r = new OcgBinaryReader(payload);
  const msgId = r.u8();

  switch (msgId) {
    case MSG_RETRY:
      return { msgId, type: "MSG_RETRY" };
    case MSG_HINT:
      return { msgId, type: "MSG_HINT", hintType: r.u8(), player: r.u8(), data: r.u64() };
    case MSG_WAITING:
      return { msgId, type: "MSG_WAITING" };
    case MSG_START:
      return {
        msgId,
        type: "MSG_START",
        playerType: r.u8(),
        lp0: r.u32(),
        lp1: r.u32(),
        deckCount0: r.u16(),
        extraCount0: r.u16(),
        deckCount1: r.u16(),
        extraCount1: r.u16(),
      };
    case MSG_WIN:
      return { msgId, type: "MSG_WIN", player: r.u8(), winType: r.u8() };
    case MSG_UPDATE_DATA: {
      const player = r.u8();
      const location = r.u8();
      const cards = parseLocationQueryStream(payload.subarray(r.pos));
      return { msgId, type: "MSG_UPDATE_DATA", player, location, cards };
    }
    case MSG_UPDATE_CARD: {
      const player = r.u8();
      const location = r.u8();
      const sequence = r.u8();
      const card = parseCardQuery(new OcgBinaryReader(payload.subarray(r.pos)));
      return { msgId, type: "MSG_UPDATE_CARD", player, location, sequence, card };
    }
    case MSG_SELECT_BATTLECMD: {
      const player = r.u8();
      const activatable = readActivatableList(r);
      const atkCount = r.u32();
      const attackable: AttackableOption[] = [];
      for (let i = 0; i < atkCount; i++) {
        const code = r.u32();
        const controler = r.u8();
        const location = r.u8();
        const sequence = r.u8();
        const directAttackable = r.u8() !== 0;
        attackable.push({ code, controler, location, sequence, directAttackable });
      }
      const toM2 = r.u8() !== 0;
      const toEp = r.u8() !== 0;
      return { msgId, type: "MSG_SELECT_BATTLECMD", player, activatable, attackable, toM2, toEp };
    }
    case MSG_SELECT_IDLECMD: {
      const player = r.u8();
      const summonable = readIdleCardList(r, false);
      const spsummonable = readIdleCardList(r, false);
      const repositionable = readIdleCardList(r, true);
      const msetable = readIdleCardList(r, false);
      const ssetable = readIdleCardList(r, false);
      const activatable = readActivatableList(r);
      const toBp = r.u8() !== 0;
      const toEp = r.u8() !== 0;
      const canShuffle = r.u8() !== 0;
      return {
        msgId,
        type: "MSG_SELECT_IDLECMD",
        player,
        summonable,
        spsummonable,
        repositionable,
        msetable,
        ssetable,
        activatable,
        toBp,
        toEp,
        canShuffle,
      };
    }
    case MSG_SELECT_EFFECTYN:
      return {
        msgId,
        type: "MSG_SELECT_EFFECTYN",
        player: r.u8(),
        code: r.u32(),
        location: r.locInfo(),
        desc: r.u64(),
      };
    case MSG_SELECT_YESNO:
      return { msgId, type: "MSG_SELECT_YESNO", player: r.u8(), desc: r.u64() };
    case MSG_SELECT_OPTION: {
      const player = r.u8();
      const count = r.u8();
      const options: bigint[] = [];
      for (let i = 0; i < count; i++) {
        options.push(r.u64());
      }
      return { msgId, type: "MSG_SELECT_OPTION", player, options };
    }
    case MSG_SELECT_CARD: {
      const player = r.u8();
      const cancelable = r.u8() !== 0;
      const min = r.u32();
      const max = r.u32();
      const cards = readSelectCardList(r);
      return { msgId, type: "MSG_SELECT_CARD", player, cancelable, min, max, cards };
    }
    case MSG_SELECT_CHAIN: {
      const player = r.u8();
      const speCount = r.u8();
      const forced = r.u8() !== 0;
      const hintTimingSelf = r.u32();
      const hintTimingOppo = r.u32();
      const count = r.u32();
      const chains: SelectChainOption[] = [];
      for (let i = 0; i < count; i++) {
        const code = r.u32();
        const location = r.locInfo();
        const desc = r.u64();
        const clientMode = r.u8();
        chains.push({ code, location, desc, clientMode });
      }
      return {
        msgId,
        type: "MSG_SELECT_CHAIN",
        player,
        speCount,
        forced,
        hintTimingSelf,
        hintTimingOppo,
        chains,
      };
    }
    case MSG_SELECT_PLACE:
    case MSG_SELECT_DISFIELD:
      return {
        msgId,
        type: msgId === MSG_SELECT_PLACE ? "MSG_SELECT_PLACE" : "MSG_SELECT_DISFIELD",
        player: r.u8(),
        count: r.u8(),
        flag: r.u32(),
      };
    case MSG_SELECT_POSITION:
      return {
        msgId,
        type: "MSG_SELECT_POSITION",
        player: r.u8(),
        code: r.u32(),
        positions: r.u8(),
      };
    case MSG_SELECT_TRIBUTE: {
      const player = r.u8();
      const cancelable = r.u8() !== 0;
      const min = r.u32();
      const max = r.u32();
      const count = r.u32();
      const cards: SelectTributeOption[] = [];
      for (let i = 0; i < count; i++) {
        const code = r.u32();
        const controler = r.u8();
        const location = r.u8();
        const sequence = r.u32();
        const tributeValue = r.u8();
        cards.push({ code, controler, location, sequence, tributeValue });
      }
      return { msgId, type: "MSG_SELECT_TRIBUTE", player, cancelable, min, max, cards };
    }
    case MSG_SORT_CARD:
    case MSG_SORT_CHAIN: {
      const player = r.u8();
      const count = r.u32();
      const cards: IdleCardOption[] = [];
      for (let i = 0; i < count; i++) {
        const code = r.u32();
        const controler = r.u8();
        const location = r.u32();
        const sequence = r.u32();
        cards.push({ code, controler, location, sequence });
      }
      return {
        msgId,
        type: msgId === MSG_SORT_CARD ? "MSG_SORT_CARD" : "MSG_SORT_CHAIN",
        player,
        cards,
      };
    }
    case MSG_SELECT_COUNTER: {
      const player = r.u8();
      const counterType = r.u16();
      const count = r.u16();
      const cardCount = r.u32();
      const cards: SelectCounterOption[] = [];
      for (let i = 0; i < cardCount; i++) {
        const code = r.u32();
        const controler = r.u8();
        const location = r.u8();
        const sequence = r.u8();
        const cardCounterCount = r.u16();
        cards.push({ code, controler, location, sequence, counterCount: cardCounterCount });
      }
      return { msgId, type: "MSG_SELECT_COUNTER", player, counterType, count, cards };
    }
    case MSG_SELECT_SUM: {
      const player = r.u8();
      const selectMode = r.u8();
      const targetSum = r.u32();
      const min = r.u32();
      const max = r.u32();
      const readSumOptions = (): SelectSumOption[] => {
        const n = r.u32();
        const list: SelectSumOption[] = [];
        for (let i = 0; i < n; i++) {
          const code = r.u32();
          const location = r.locInfo();
          const sumParam = r.u32();
          list.push({ code, location, sumParam });
        }
        return list;
      };
      const mustSelect = readSumOptions();
      const cards = readSumOptions();
      return {
        msgId,
        type: "MSG_SELECT_SUM",
        player,
        selectMode,
        targetSum,
        min,
        max,
        mustSelect,
        cards,
      };
    }
    case MSG_SELECT_UNSELECT_CARD: {
      const player = r.u8();
      const finishable = r.u8() !== 0;
      const cancelable = r.u8() !== 0;
      const min = r.u32();
      const max = r.u32();
      const selectableCards = readSelectCardList(r);
      const unselectableCards = readSelectCardList(r);
      return {
        msgId,
        type: "MSG_SELECT_UNSELECT_CARD",
        player,
        finishable,
        cancelable,
        min,
        max,
        selectableCards,
        unselectableCards,
      };
    }
    case MSG_CONFIRM_DECKTOP:
    case MSG_CONFIRM_EXTRATOP:
    case MSG_CONFIRM_CARDS: {
      const player = r.u8();
      const cards = readIdleCardList(r, false);
      const type =
        msgId === MSG_CONFIRM_DECKTOP
          ? "MSG_CONFIRM_DECKTOP"
          : msgId === MSG_CONFIRM_EXTRATOP
            ? "MSG_CONFIRM_EXTRATOP"
            : "MSG_CONFIRM_CARDS";
      return { msgId, type, player, cards };
    }
    case MSG_SHUFFLE_DECK:
      return { msgId, type: "MSG_SHUFFLE_DECK", player: r.u8() };
    case MSG_SHUFFLE_HAND: {
      const player = r.u8();
      const count = r.u32();
      const codes: number[] = [];
      for (let i = 0; i < count; i++) {
        codes.push(r.u32());
      }
      return { msgId: MSG_SHUFFLE_HAND, type: "MSG_SHUFFLE_HAND", player, codes };
    }
    case MSG_SHUFFLE_EXTRA: {
      const player = r.u8();
      const count = r.u32();
      const codes: number[] = [];
      for (let i = 0; i < count; i++) {
        codes.push(r.u32());
      }
      return { msgId: MSG_SHUFFLE_EXTRA, type: "MSG_SHUFFLE_EXTRA", player, codes };
    }
    case MSG_REFRESH_DECK:
      return { msgId, type: "MSG_REFRESH_DECK", player: r.u8() };
    case MSG_SWAP_GRAVE_DECK: {
      const player = r.u8();
      const extraDeckCount = r.u32();
      const bitmapLen = r.u32();
      const extraBitmap = r.bytesSlice(bitmapLen);
      return { msgId, type: "MSG_SWAP_GRAVE_DECK", player, extraDeckCount, extraBitmap };
    }
    case MSG_SHUFFLE_SET_CARD: {
      const location = r.u8();
      const count = r.u8();
      const previous: LocInfo[] = [];
      const current: LocInfo[] = [];
      for (let i = 0; i < count; i++) {
        previous.push(r.locInfo());
      }
      for (let i = 0; i < count; i++) {
        current.push(r.locInfo());
      }
      return { msgId, type: "MSG_SHUFFLE_SET_CARD", location, previous, current };
    }
    case MSG_REVERSE_DECK:
      return { msgId, type: "MSG_REVERSE_DECK" };
    case MSG_DECK_TOP:
      return {
        msgId,
        type: "MSG_DECK_TOP",
        player: r.u8(),
        sequence: r.u32(),
        code: r.u32(),
        position: r.u32(),
      };
    case MSG_NEW_TURN:
      return { msgId, type: "MSG_NEW_TURN", player: r.u8() };
    case MSG_NEW_PHASE:
      return { msgId, type: "MSG_NEW_PHASE", phase: r.u16() };
    case MSG_MOVE:
      return {
        msgId,
        type: "MSG_MOVE",
        code: r.u32(),
        previous: r.locInfo(),
        current: r.locInfo(),
        reason: r.u32(),
      };
    case MSG_POS_CHANGE:
      return {
        msgId,
        type: "MSG_POS_CHANGE",
        code: r.u32(),
        controler: r.u8(),
        location: r.u8(),
        sequence: r.u8(),
        prevPosition: r.u8(),
        curPosition: r.u8(),
      };
    case MSG_SET:
      return { msgId, type: "MSG_SET", code: r.u32(), location: r.locInfo() };
    case MSG_SWAP:
      return {
        msgId,
        type: "MSG_SWAP",
        code1: r.u32(),
        loc1: r.locInfo(),
        code2: r.u32(),
        loc2: r.locInfo(),
      };
    case MSG_FIELD_DISABLED:
      return { msgId, type: "MSG_FIELD_DISABLED", disabledMask: r.u32() };
    case MSG_SUMMONING:
      return { msgId, type: "MSG_SUMMONING", code: r.u32(), location: r.locInfo() };
    case MSG_SUMMONED:
      return { msgId, type: "MSG_SUMMONED" };
    case MSG_SPSUMMONING:
      return { msgId, type: "MSG_SPSUMMONING", code: r.u32(), location: r.locInfo() };
    case MSG_SPSUMMONED:
      return { msgId, type: "MSG_SPSUMMONED" };
    case MSG_FLIPSUMMONING:
      return { msgId, type: "MSG_FLIPSUMMONING", code: r.u32(), location: r.locInfo() };
    case MSG_FLIPSUMMONED:
      return { msgId, type: "MSG_FLIPSUMMONED" };
    case MSG_CHAINING:
      return {
        msgId,
        type: "MSG_CHAINING",
        code: r.u32(),
        location: r.locInfo(),
        triggeringControler: r.u8(),
        triggeringLocation: r.u8(),
        triggeringSequence: r.u32(),
        desc: r.u64(),
        chainCount: r.u32(),
      };
    case MSG_CHAINED:
      return { msgId, type: "MSG_CHAINED", chainCount: r.u8() };
    case MSG_CHAIN_SOLVING:
      return { msgId, type: "MSG_CHAIN_SOLVING", chainCount: r.u8() };
    case MSG_CHAIN_SOLVED:
      return { msgId, type: "MSG_CHAIN_SOLVED", chainCount: r.u8() };
    case MSG_CHAIN_END:
      return { msgId, type: "MSG_CHAIN_END" };
    case MSG_CHAIN_NEGATED:
      return { msgId, type: "MSG_CHAIN_NEGATED", chainCount: r.u8() };
    case MSG_CHAIN_DISABLED:
      return { msgId, type: "MSG_CHAIN_DISABLED", chainCount: r.u8() };
    case MSG_CARD_SELECTED: {
      const count = r.u32();
      const cards: LocInfo[] = [];
      for (let i = 0; i < count; i++) {
        cards.push(r.locInfo());
      }
      return { msgId: MSG_CARD_SELECTED, type: "MSG_CARD_SELECTED", cards };
    }
    case MSG_BECOME_TARGET: {
      const count = r.u32();
      const cards: LocInfo[] = [];
      for (let i = 0; i < count; i++) {
        cards.push(r.locInfo());
      }
      return { msgId: MSG_BECOME_TARGET, type: "MSG_BECOME_TARGET", cards };
    }
    case MSG_RANDOM_SELECTED: {
      const player = r.u8();
      const count = r.u32();
      const cards: LocInfo[] = [];
      for (let i = 0; i < count; i++) {
        cards.push(r.locInfo());
      }
      return { msgId, type: "MSG_RANDOM_SELECTED", player, cards };
    }
    case MSG_DRAW: {
      const player = r.u8();
      const count = r.u32();
      const cards: Array<{ code: number; position: number }> = [];
      for (let i = 0; i < count; i++) {
        cards.push({ code: r.u32(), position: r.u32() });
      }
      return { msgId, type: "MSG_DRAW", player, cards };
    }
    case MSG_DAMAGE:
      return { msgId, type: "MSG_DAMAGE", player: r.u8(), amount: r.u32() };
    case MSG_RECOVER:
      return { msgId, type: "MSG_RECOVER", player: r.u8(), amount: r.u32() };
    case MSG_EQUIP:
      return { msgId, type: "MSG_EQUIP", equipCard: r.locInfo(), targetCard: r.locInfo() };
    case MSG_LPUPDATE:
      return { msgId, type: "MSG_LPUPDATE", player: r.u8(), lp: r.u32() };
    case MSG_UNEQUIP:
      return { msgId, type: "MSG_UNEQUIP", equipCard: r.locInfo() };
    case MSG_CARD_TARGET:
      return { msgId, type: "MSG_CARD_TARGET", card: r.locInfo(), target: r.locInfo() };
    case MSG_CANCEL_TARGET:
      return { msgId, type: "MSG_CANCEL_TARGET", card: r.locInfo(), target: r.locInfo() };
    case MSG_PAY_LPCOST:
      return { msgId, type: "MSG_PAY_LPCOST", player: r.u8(), amount: r.u32() };
    case MSG_ADD_COUNTER:
    case MSG_REMOVE_COUNTER:
      return {
        msgId,
        type: msgId === MSG_ADD_COUNTER ? "MSG_ADD_COUNTER" : "MSG_REMOVE_COUNTER",
        counterType: r.u16(),
        controler: r.u8(),
        location: r.u8(),
        sequence: r.u8(),
        count: r.u16(),
      };
    case MSG_ATTACK:
      return { msgId, type: "MSG_ATTACK", attacker: r.locInfo(), target: r.locInfo() };
    case MSG_BATTLE:
      return {
        msgId,
        type: "MSG_BATTLE",
        attacker: r.locInfo(),
        attackerAtk: r.i32(),
        attackerDef: r.i32(),
        attackerDirect: r.u8() !== 0,
        target: r.locInfo(),
        targetAtk: r.i32(),
        targetDef: r.i32(),
        targetDirect: r.u8() !== 0,
      };
    case MSG_ATTACK_DISABLED:
      return { msgId, type: "MSG_ATTACK_DISABLED" };
    case MSG_DAMAGE_STEP_START:
      return { msgId, type: "MSG_DAMAGE_STEP_START" };
    case MSG_DAMAGE_STEP_END:
      return { msgId, type: "MSG_DAMAGE_STEP_END" };
    case MSG_MISSED_EFFECT:
      return { msgId, type: "MSG_MISSED_EFFECT", location: r.locInfo(), code: r.u32() };
    case MSG_TOSS_COIN: {
      const player = r.u8();
      const count = r.u8();
      const results: boolean[] = [];
      for (let i = 0; i < count; i++) {
        results.push(r.u8() !== 0);
      }
      return { msgId, type: "MSG_TOSS_COIN", player, results };
    }
    case MSG_TOSS_DICE: {
      const player = r.u8();
      const count = r.u8();
      const results: number[] = [];
      for (let i = 0; i < count; i++) {
        results.push(r.u8());
      }
      return { msgId, type: "MSG_TOSS_DICE", player, results };
    }
    case MSG_ROCK_PAPER_SCISSORS:
      return { msgId, type: "MSG_ROCK_PAPER_SCISSORS", player: r.u8() };
    case MSG_HAND_RES: {
      const raw = r.u8();
      return { msgId, type: "MSG_HAND_RES", res1: raw & 0x3, res2: (raw >> 2) & 0x3, raw };
    }
    case MSG_ANNOUNCE_RACE:
      return {
        msgId,
        type: "MSG_ANNOUNCE_RACE",
        player: r.u8(),
        count: r.u8(),
        available: r.u64(),
      };
    case MSG_ANNOUNCE_ATTRIB:
      return {
        msgId,
        type: "MSG_ANNOUNCE_ATTRIB",
        player: r.u8(),
        count: r.u8(),
        available: r.u32(),
      };
    case MSG_ANNOUNCE_CARD: {
      const player = r.u8();
      const count = r.u8();
      const opcodes: bigint[] = [];
      for (let i = 0; i < count; i++) {
        opcodes.push(r.u64());
      }
      return { msgId, type: "MSG_ANNOUNCE_CARD", player, opcodes };
    }
    case MSG_ANNOUNCE_NUMBER: {
      const player = r.u8();
      const count = r.u8();
      const options: bigint[] = [];
      for (let i = 0; i < count; i++) {
        options.push(r.u64());
      }
      return { msgId, type: "MSG_ANNOUNCE_NUMBER", player, options };
    }
    case MSG_CARD_HINT:
      return {
        msgId,
        type: "MSG_CARD_HINT",
        location: r.locInfo(),
        hintType: r.u8(),
        value: r.u64(),
      };
    case MSG_TAG_SWAP: {
      const player = r.u8();
      const mainCount = r.u32();
      const extraCount = r.u32();
      const extraFaceupCount = r.u32();
      const handCount = r.u32();
      const topDeckCode = r.u32();
      const handCards: Array<{ code: number; position: number }> = [];
      for (let i = 0; i < handCount; i++) {
        handCards.push({ code: r.u32(), position: r.u32() });
      }
      const extraCards: Array<{ code: number; position: number }> = [];
      for (let i = 0; i < extraCount; i++) {
        extraCards.push({ code: r.u32(), position: r.u32() });
      }
      return {
        msgId,
        type: "MSG_TAG_SWAP",
        player,
        mainCount,
        extraCount,
        extraFaceupCount,
        handCount,
        topDeckCode,
        handCards,
        extraCards,
      };
    }
    case MSG_PLAYER_HINT:
      return {
        msgId,
        type: "MSG_PLAYER_HINT",
        player: r.u8(),
        hintType: r.u8(),
        value: r.u64(),
      };
    case MSG_MATCH_KILL:
      return { msgId, type: "MSG_MATCH_KILL", code: r.u32() };
    case MSG_REMOVE_CARDS: {
      const count = r.u32();
      const cards: LocInfo[] = [];
      for (let i = 0; i < count; i++) {
        cards.push(r.locInfo());
      }
      return { msgId, type: "MSG_REMOVE_CARDS", cards };
    }
    default:
      return { msgId, type: "MSG_UNKNOWN", rawPayload: payload.slice(1) };
  }
}

/**
 * Split and parse a length-prefixed OCG_DuelGetMessage buffer ([uint32_le len][payload]...).
 */
export function parseOcgMessages(buffer: Uint8Array): ParsedOcgMessage[] {
  const messages: ParsedOcgMessage[] = [];
  const view = new DataView(buffer.buffer, buffer.byteOffset, buffer.byteLength);
  let offset = 0;
  while (offset + 4 <= buffer.byteLength) {
    const len = view.getUint32(offset, true);
    offset += 4;
    if (offset + len > buffer.byteLength) {
      throw new RangeError(
        `Truncated OCG message frame: declared len=${len}, remaining=${buffer.byteLength - offset}`
      );
    }
    const payload = buffer.subarray(offset, offset + len);
    offset += len;
    messages.push(parseOcgMessage(payload));
  }
  if (offset !== buffer.byteLength) {
    throw new RangeError(`Trailing ${buffer.byteLength - offset} bytes in OCG message buffer`);
  }
  return messages;
}

// ============================================================================
// Response Builders (matching subprojects/ocgcore/playerop.cpp)
// ============================================================================

function packInt32(value: number): Uint8Array {
  const buf = new Uint8Array(4);
  new DataView(buf.buffer).setInt32(0, value | 0, true);
  return buf;
}

function packUint32(value: number): Uint8Array {
  const buf = new Uint8Array(4);
  new DataView(buf.buffer).setUint32(0, value >>> 0, true);
  return buf;
}

export type IdleCmdAction =
  | { kind: "summon"; index: number }
  | { kind: "spsummon"; index: number }
  | { kind: "reposition"; index: number }
  | { kind: "mset"; index: number }
  | { kind: "sset"; index: number }
  | { kind: "activate"; index: number }
  | { kind: "toBp" }
  | { kind: "toEp" }
  | { kind: "shuffle" };

export function buildIdleCmdResponse(action: IdleCmdAction): Uint8Array {
  switch (action.kind) {
    case "summon":
      return packInt32(((action.index & 0xffff) << 16) | 0);
    case "spsummon":
      return packInt32(((action.index & 0xffff) << 16) | 1);
    case "reposition":
      return packInt32(((action.index & 0xffff) << 16) | 2);
    case "mset":
      return packInt32(((action.index & 0xffff) << 16) | 3);
    case "sset":
      return packInt32(((action.index & 0xffff) << 16) | 4);
    case "activate":
      return packInt32(((action.index & 0xffff) << 16) | 5);
    case "toBp":
      return packInt32(6);
    case "toEp":
      return packInt32(7);
    case "shuffle":
      return packInt32(8);
  }
}

export type BattleCmdAction =
  | { kind: "activate"; index: number }
  | { kind: "attack"; index: number }
  | { kind: "toM2" }
  | { kind: "toEp" };

export function buildBattleCmdResponse(action: BattleCmdAction): Uint8Array {
  switch (action.kind) {
    case "activate":
      return packInt32(((action.index & 0xffff) << 16) | 0);
    case "attack":
      return packInt32(((action.index & 0xffff) << 16) | 1);
    case "toM2":
      return packInt32(2);
    case "toEp":
      return packInt32(3);
  }
}

export function buildEffectYnResponse(yes: boolean): Uint8Array {
  return packInt32(yes ? 1 : 0);
}

export function buildYesNoResponse(yes: boolean): Uint8Array {
  return packInt32(yes ? 1 : 0);
}

export function buildOptionResponse(index: number): Uint8Array {
  return packInt32(index);
}

export function buildSelectCardResponse(indices: number[] | null): Uint8Array {
  if (indices === null) {
    return packInt32(-1);
  }
  const buf = new Uint8Array(8 + indices.length * 4);
  const view = new DataView(buf.buffer);
  view.setInt32(0, 0, true); // type = 0 (uint32 index array)
  view.setUint32(4, indices.length >>> 0, true);
  for (let i = 0; i < indices.length; i++) {
    view.setUint32(8 + i * 4, indices[i]! >>> 0, true);
  }
  return buf;
}

export function buildSelectUnselectCardResponse(index: number | null): Uint8Array {
  if (index === null) {
    return packInt32(-1);
  }
  const buf = new Uint8Array(8);
  const view = new DataView(buf.buffer);
  view.setInt32(0, 1, true);
  view.setInt32(4, index | 0, true);
  return buf;
}

export function buildSelectChainResponse(index: number | null): Uint8Array {
  return packInt32(index === null ? -1 : index);
}

export function buildSelectPlaceResponse(
  selections: Array<{ player: number; location: number; sequence: number }>
): Uint8Array {
  const buf = new Uint8Array(selections.length * 3);
  for (let i = 0; i < selections.length; i++) {
    const sel = selections[i]!;
    buf[i * 3] = sel.player & 0xff;
    buf[i * 3 + 1] = sel.location & 0xff;
    buf[i * 3 + 2] = sel.sequence & 0xff;
  }
  return buf;
}

/**
 * Decode the available zone slots from MSG_SELECT_PLACE / MSG_SELECT_DISFIELD bitmask
 * (matching subprojects/ocgcore/playerop.cpp).
 */
export function getAvailablePlaces(
  selectingPlayer: number,
  occupiedMask: number
): Array<{ player: number; location: number; sequence: number }> {
  const places: Array<{ player: number; location: number; sequence: number }> = [];
  for (let pOffset = 0; pOffset < 2; pOffset++) {
    const player = pOffset === 0 ? selectingPlayer : 1 - selectingPlayer;
    const shift = pOffset * 16;
    for (let seq = 0; seq < 7; seq++) {
      if (((occupiedMask >>> (shift + seq)) & 1) === 0) {
        places.push({ player, location: LOCATION_MZONE, sequence: seq });
      }
    }
    for (let seq = 0; seq < 8; seq++) {
      if (((occupiedMask >>> (shift + 8 + seq)) & 1) === 0) {
        places.push({ player, location: LOCATION_SZONE, sequence: seq });
      }
    }
  }
  return places;
}

export function buildPositionResponse(position: number): Uint8Array {
  return packInt32(position);
}

export function buildTributeResponse(indices: number[] | null): Uint8Array {
  return buildSelectCardResponse(indices);
}

export function buildSelectSumResponse(indices: number[]): Uint8Array {
  return buildSelectCardResponse(indices);
}

export function buildSelectCounterResponse(counts: number[]): Uint8Array {
  const buf = new Uint8Array(counts.length * 2);
  const view = new DataView(buf.buffer);
  for (let i = 0; i < counts.length; i++) {
    view.setInt16(i * 2, counts[i]! | 0, true);
  }
  return buf;
}

export function buildSortCardResponse(order: number[] | null): Uint8Array {
  if (order === null) {
    return packInt32(-1);
  }
  const buf = new Uint8Array(order.length);
  for (let i = 0; i < order.length; i++) {
    buf[i] = order[i]! & 0xff;
  }
  return buf;
}

export function buildSortChainResponse(order: number[] | null): Uint8Array {
  return buildSortCardResponse(order);
}

export function buildAnnounceRaceResponse(raceMask: bigint | number): Uint8Array {
  const mask = typeof raceMask === "bigint" ? raceMask : BigInt(raceMask >>> 0);
  const buf = new Uint8Array(8);
  const view = new DataView(buf.buffer);
  view.setUint32(0, Number(mask & 0xffffffffn), true);
  view.setUint32(4, Number((mask >> 32n) & 0xffffffffn), true);
  return buf;
}

export function buildAnnounceAttribResponse(attribMask: number): Uint8Array {
  return packUint32(attribMask);
}

export function buildAnnounceCardResponse(code: number): Uint8Array {
  return packInt32(code);
}

export function buildAnnounceNumberResponse(optionIndex: number): Uint8Array {
  return packInt32(optionIndex);
}

export function buildRockPaperScissorsResponse(hand: 1 | 2 | 3): Uint8Array {
  return packInt32(hand);
}

// ============================================================================
// Immutable DuelBoardState & Reducer
// ============================================================================

export interface BoardCard {
  code: number;
  alias?: number;
  position: number;
  type?: number;
  level?: number;
  rank?: number;
  attribute?: number;
  race?: bigint;
  attack?: number;
  defense?: number;
  baseAttack?: number;
  baseDefense?: number;
  lscale?: number;
  rscale?: number;
  link?: number;
  linkMarker?: number;
  status?: number;
  isPublic?: boolean;
  counters: Array<{ type: number; count: number }>;
  overlayCards: BoardCard[];
}

export interface PlayerBoardState {
  lp: number;
  deck: BoardCard[];
  hand: BoardCard[];
  mzone: Array<BoardCard | null>; // 7 slots: 0..4 MMZ, 5..6 EMZ
  szone: Array<BoardCard | null>; // 8 slots: 0..4 STZ, 5 Field, 6..7 Pendulum
  grave: BoardCard[];
  removed: BoardCard[];
  extra: BoardCard[];
  extraFaceupCount: number;
}

export interface ChainEntry {
  chainCount: number;
  code: number;
  location: LocInfo;
  triggeringControler: number;
  triggeringLocation: number;
  triggeringSequence: number;
  desc: bigint;
  solved: boolean;
  negated: boolean;
  disabled: boolean;
}

export interface DuelLogEntry {
  msgId: number;
  type: ParsedOcgMessage["type"];
  summary: string;
}

export interface DuelBoardState {
  started: boolean;
  localPlayer: number;
  turn: number;
  turnPlayer: number;
  phase: number;
  players: [PlayerBoardState, PlayerBoardState];
  chains: ChainEntry[];
  pendingChain: ChainEntry | null;
  lastHint: { hintType: number; player: number; data: bigint } | null;
  winner: { player: number; winType: number } | null;
  activePrompt: ParsedPromptMessage | null;
  waiting: boolean;
  disabledZonesMask: number;
  coinResults: boolean[];
  diceResults: number[];
  lastAttack: { attacker: LocInfo; target: LocInfo } | null;
  logs: DuelLogEntry[];
}

function createEmptyPlayerState(lp = 8000): PlayerBoardState {
  return {
    lp,
    deck: [],
    hand: [],
    mzone: new Array<BoardCard | null>(7).fill(null),
    szone: new Array<BoardCard | null>(8).fill(null),
    grave: [],
    removed: [],
    extra: [],
    extraFaceupCount: 0,
  };
}

export function createInitialDuelBoardState(localPlayer = 0): DuelBoardState {
  return {
    started: false,
    localPlayer,
    turn: 0,
    turnPlayer: 0,
    phase: 0,
    players: [createEmptyPlayerState(8000), createEmptyPlayerState(8000)],
    chains: [],
    pendingChain: null,
    lastHint: null,
    winner: null,
    activePrompt: null,
    waiting: false,
    disabledZonesMask: 0,
    coinResults: [],
    diceResults: [],
    lastAttack: null,
    logs: [],
  };
}

function makeBoardCard(code: number, position: number): BoardCard {
  return {
    code,
    position,
    counters: [],
    overlayCards: [],
  };
}

function mergeCardQuery(existing: BoardCard | null, query: CardQueryData | null): BoardCard | null {
  if (!query) {
    return null;
  }
  const base: BoardCard = existing
    ? {
        ...existing,
        counters: existing.counters.slice(),
        overlayCards: existing.overlayCards.slice(),
      }
    : makeBoardCard(query.code ?? 0, query.position ?? 0);

  if (query.code !== undefined) base.code = query.code;
  if (query.alias !== undefined) base.alias = query.alias;
  if (query.position !== undefined) base.position = query.position;
  if (query.type !== undefined) base.type = query.type;
  if (query.level !== undefined) base.level = query.level;
  if (query.rank !== undefined) base.rank = query.rank;
  if (query.attribute !== undefined) base.attribute = query.attribute;
  if (query.race !== undefined) base.race = query.race;
  if (query.attack !== undefined) base.attack = query.attack;
  if (query.defense !== undefined) base.defense = query.defense;
  if (query.baseAttack !== undefined) base.baseAttack = query.baseAttack;
  if (query.baseDefense !== undefined) base.baseDefense = query.baseDefense;
  if (query.lscale !== undefined) base.lscale = query.lscale;
  if (query.rscale !== undefined) base.rscale = query.rscale;
  if (query.link !== undefined) base.link = query.link;
  if (query.linkMarker !== undefined) base.linkMarker = query.linkMarker;
  if (query.status !== undefined) base.status = query.status;
  if (query.isPublic !== undefined) base.isPublic = query.isPublic;
  if (query.counters !== undefined) base.counters = query.counters.slice();
  if (query.overlayCards !== undefined) {
    base.overlayCards = query.overlayCards.map((code, idx) => ({
      ...(base.overlayCards[idx] ?? makeBoardCard(code, POS_FACEUP_ATTACK)),
      code,
    }));
  }
  return base;
}

function clonePlayer(p: PlayerBoardState): PlayerBoardState {
  return {
    ...p,
    deck: p.deck.slice(),
    hand: p.hand.slice(),
    mzone: p.mzone.slice(),
    szone: p.szone.slice(),
    grave: p.grave.slice(),
    removed: p.removed.slice(),
    extra: p.extra.slice(),
  };
}

function getPileByLocation(
  player: PlayerBoardState,
  location: number
): BoardCard[] | null {
  switch (location) {
    case LOCATION_DECK:
      return player.deck;
    case LOCATION_HAND:
      return player.hand;
    case LOCATION_GRAVE:
      return player.grave;
    case LOCATION_REMOVED:
      return player.removed;
    case LOCATION_EXTRA:
      return player.extra;
    default:
      return null;
  }
}

function getZoneArrayByLocation(
  player: PlayerBoardState,
  location: number
): Array<BoardCard | null> | null {
  if (location === LOCATION_MZONE) return player.mzone;
  if (location === LOCATION_SZONE) return player.szone;
  return null;
}

function removeCardAt(
  players: [PlayerBoardState, PlayerBoardState],
  loc: LocInfo
): BoardCard | null {
  if (loc.location === 0 || loc.controler > 1) {
    return null;
  }
  const p = players[loc.controler]!;
  if (loc.location & LOCATION_OVERLAY) {
    const baseLoc = loc.location & ~LOCATION_OVERLAY;
    const zones = getZoneArrayByLocation(p, baseLoc);
    const parent = zones?.[loc.sequence];
    if (!parent || loc.position >= parent.overlayCards.length) {
      return null;
    }
    const nextParent: BoardCard = {
      ...parent,
      overlayCards: parent.overlayCards.slice(),
    };
    const [removed] = nextParent.overlayCards.splice(loc.position, 1);
    zones![loc.sequence] = nextParent;
    return removed ?? null;
  }
  const zones = getZoneArrayByLocation(p, loc.location);
  if (zones) {
    const existing = zones[loc.sequence] ?? null;
    if (loc.sequence >= 0 && loc.sequence < zones.length) {
      zones[loc.sequence] = null;
    }
    return existing;
  }
  const pile = getPileByLocation(p, loc.location);
  if (pile && loc.sequence >= 0 && loc.sequence < pile.length) {
    const [removed] = pile.splice(loc.sequence, 1);
    return removed ?? null;
  }
  return null;
}

function addCardAt(
  players: [PlayerBoardState, PlayerBoardState],
  loc: LocInfo,
  card: BoardCard
): void {
  if (loc.location === 0 || loc.controler > 1) {
    return;
  }
  const p = players[loc.controler]!;
  if (loc.location & LOCATION_OVERLAY) {
    const baseLoc = loc.location & ~LOCATION_OVERLAY;
    const zones = getZoneArrayByLocation(p, baseLoc);
    const parent = zones?.[loc.sequence];
    if (parent) {
      const nextParent: BoardCard = {
        ...parent,
        overlayCards: [...parent.overlayCards, { ...card, position: loc.position }],
      };
      zones![loc.sequence] = nextParent;
    }
    return;
  }
  const zones = getZoneArrayByLocation(p, loc.location);
  if (zones) {
    while (zones.length <= loc.sequence) {
      zones.push(null);
    }
    zones[loc.sequence] = card;
    return;
  }
  const pile = getPileByLocation(p, loc.location);
  if (pile) {
    const idx = Math.max(0, Math.min(loc.sequence, pile.length));
    pile.splice(idx, 0, card);
  }
}

function updateCardInPlace(
  players: [PlayerBoardState, PlayerBoardState],
  controler: number,
  location: number,
  sequence: number,
  updater: (card: BoardCard) => BoardCard
): void {
  if (controler > 1 || location === 0) return;
  const p = players[controler]!;
  const zones = getZoneArrayByLocation(p, location);
  if (zones && zones[sequence]) {
    zones[sequence] = updater(zones[sequence]!);
    return;
  }
  const pile = getPileByLocation(p, location);
  if (pile && pile[sequence]) {
    pile[sequence] = updater(pile[sequence]!);
  }
}

function summarizeMessage(msg: ParsedOcgMessage): string {
  switch (msg.type) {
    case "MSG_START":
      return `Duel started (${msg.lp0} vs ${msg.lp1})`;
    case "MSG_NEW_TURN":
      return `Turn changed (player ${msg.player})`;
    case "MSG_NEW_PHASE":
      return `Phase 0x${msg.phase.toString(16)}`;
    case "MSG_DRAW":
      return `Player ${msg.player} drew ${msg.cards.length} card(s)`;
    case "MSG_SUMMONING":
      return `Summoning card ${msg.code}`;
    case "MSG_SUMMONED":
      return "Summon completed";
    case "MSG_SPSUMMONING":
      return `Special Summoning card ${msg.code}`;
    case "MSG_SPSUMMONED":
      return "Special Summon completed";
    case "MSG_ATTACK":
      return `Attack from P${msg.attacker.controler}[${msg.attacker.sequence}]`;
    case "MSG_DAMAGE":
      return `Player ${msg.player} took ${msg.amount} damage`;
    case "MSG_RECOVER":
      return `Player ${msg.player} gained ${msg.amount} LP`;
    case "MSG_PAY_LPCOST":
      return `Player ${msg.player} paid ${msg.amount} LP`;
    case "MSG_WIN":
      return `Player ${msg.player} wins (type=${msg.winType})`;
    default:
      return msg.type;
  }
}

export function reduceDuelBoardState(
  state: DuelBoardState,
  msg: ParsedOcgMessage,
  localPlayer = state.localPlayer
): DuelBoardState {
  const players: [PlayerBoardState, PlayerBoardState] = [
    clonePlayer(state.players[0]),
    clonePlayer(state.players[1]),
  ];
  const logs = [...state.logs, { msgId: msg.msgId, type: msg.type, summary: summarizeMessage(msg) }];
  const base: DuelBoardState = {
    ...state,
    localPlayer,
    players,
    logs,
  };

  if (isPromptMessage(msg)) {
    return {
      ...base,
      waiting: false,
      activePrompt: msg,
    };
  }

  switch (msg.type) {
    case "MSG_START": {
      const p0 = createEmptyPlayerState(msg.lp0);
      p0.deck = Array.from({ length: msg.deckCount0 }, () => makeBoardCard(0, POS_FACEDOWN_DEFENSE));
      p0.extra = Array.from({ length: msg.extraCount0 }, () => makeBoardCard(0, POS_FACEDOWN_DEFENSE));
      const p1 = createEmptyPlayerState(msg.lp1);
      p1.deck = Array.from({ length: msg.deckCount1 }, () => makeBoardCard(0, POS_FACEDOWN_DEFENSE));
      p1.extra = Array.from({ length: msg.extraCount1 }, () => makeBoardCard(0, POS_FACEDOWN_DEFENSE));
      return {
        ...base,
        started: true,
        turn: 0,
        phase: 0,
        players: [p0, p1],
        chains: [],
        pendingChain: null,
        winner: null,
        activePrompt: null,
        waiting: false,
      };
    }
    case "MSG_WIN":
      return {
        ...base,
        winner: { player: msg.player, winType: msg.winType },
        activePrompt: null,
        waiting: false,
      };
    case "MSG_WAITING":
      return {
        ...base,
        waiting: true,
        activePrompt: null,
      };
    case "MSG_HINT":
      return {
        ...base,
        lastHint: { hintType: msg.hintType, player: msg.player, data: msg.data },
      };
    case "MSG_NEW_TURN":
      return {
        ...base,
        turn: state.turn + 1,
        turnPlayer: msg.player,
      };
    case "MSG_NEW_PHASE":
      return {
        ...base,
        phase: msg.phase,
      };
    case "MSG_DRAW": {
      if (msg.player <= 1) {
        const p = players[msg.player]!;
        for (const drawn of msg.cards) {
          if (p.deck.length > 0) {
            p.deck.pop();
          }
          p.hand.push(makeBoardCard(drawn.code, drawn.position));
        }
      }
      return base;
    }
    case "MSG_MOVE": {
      const existing = removeCardAt(players, msg.previous);
      if (msg.current.location !== 0) {
        const nextCard: BoardCard = existing
          ? {
              ...existing,
              code: msg.code !== 0 ? msg.code : existing.code,
              position: msg.current.position,
              counters:
                (msg.previous.location & LOCATION_ONFIELD) !== 0 &&
                msg.current.location !== msg.previous.location
                  ? []
                  : existing.counters,
            }
          : makeBoardCard(msg.code, msg.current.position);
        addCardAt(players, msg.current, nextCard);
      }
      return base;
    }
    case "MSG_POS_CHANGE": {
      updateCardInPlace(players, msg.controler, msg.location, msg.sequence, (card) => ({
        ...card,
        code: msg.code !== 0 ? msg.code : card.code,
        position: msg.curPosition,
      }));
      return base;
    }
    case "MSG_SWAP": {
      const c1 = removeCardAt(players, msg.loc1);
      const c2 = removeCardAt(players, msg.loc2);
      if (c1) addCardAt(players, msg.loc2, c1);
      if (c2) addCardAt(players, msg.loc1, c2);
      return base;
    }
    case "MSG_SHUFFLE_HAND": {
      if (msg.player <= 1) {
        const hand = players[msg.player]!.hand;
        for (let i = 0; i < Math.min(hand.length, msg.codes.length); i++) {
          hand[i] = { ...hand[i]!, code: msg.codes[i]! };
        }
      }
      return base;
    }
    case "MSG_SHUFFLE_EXTRA": {
      if (msg.player <= 1) {
        const extra = players[msg.player]!.extra;
        let idx = 0;
        for (let i = 0; i < extra.length && idx < msg.codes.length; i++) {
          if ((extra[i]!.position & POS_FACEUP) === 0) {
            extra[i] = { ...extra[i]!, code: msg.codes[idx++]! };
          }
        }
      }
      return base;
    }
    case "MSG_UPDATE_DATA": {
      if (msg.player <= 1) {
        const p = players[msg.player]!;
        const zones = getZoneArrayByLocation(p, msg.location);
        if (zones) {
          for (let i = 0; i < Math.min(zones.length, msg.cards.length); i++) {
            zones[i] = mergeCardQuery(zones[i] ?? null, msg.cards[i] ?? null);
          }
        } else {
          const pile = getPileByLocation(p, msg.location);
          if (pile) {
            const updated: BoardCard[] = [];
            for (let i = 0; i < msg.cards.length; i++) {
              const merged = mergeCardQuery(pile[i] ?? null, msg.cards[i] ?? null);
              if (merged) updated.push(merged);
            }
            pile.splice(0, pile.length, ...updated);
          }
        }
      }
      return base;
    }
    case "MSG_UPDATE_CARD": {
      if (msg.player <= 1 && msg.card) {
        updateCardInPlace(players, msg.player, msg.location, msg.sequence, (existing) => {
          return mergeCardQuery(existing, msg.card) ?? existing;
        });
      }
      return base;
    }
    case "MSG_DAMAGE":
    case "MSG_PAY_LPCOST": {
      if (msg.player <= 1) {
        players[msg.player]!.lp = Math.max(0, players[msg.player]!.lp - msg.amount);
      }
      return base;
    }
    case "MSG_RECOVER": {
      if (msg.player <= 1) {
        players[msg.player]!.lp += msg.amount;
      }
      return base;
    }
    case "MSG_LPUPDATE": {
      if (msg.player <= 1) {
        players[msg.player]!.lp = msg.lp;
      }
      return base;
    }
    case "MSG_ADD_COUNTER": {
      updateCardInPlace(players, msg.controler, msg.location, msg.sequence, (card) => {
        const counters = card.counters.map((c) => ({ ...c }));
        const existing = counters.find((c) => c.type === msg.counterType);
        if (existing) existing.count += msg.count;
        else counters.push({ type: msg.counterType, count: msg.count });
        return { ...card, counters };
      });
      return base;
    }
    case "MSG_REMOVE_COUNTER": {
      updateCardInPlace(players, msg.controler, msg.location, msg.sequence, (card) => {
        const counters = card.counters
          .map((c) => (c.type === msg.counterType ? { ...c, count: c.count - msg.count } : { ...c }))
          .filter((c) => c.count > 0);
        return { ...card, counters };
      });
      return base;
    }
    case "MSG_CHAINING":
      return {
        ...base,
        pendingChain: {
          chainCount: msg.chainCount,
          code: msg.code,
          location: msg.location,
          triggeringControler: msg.triggeringControler,
          triggeringLocation: msg.triggeringLocation,
          triggeringSequence: msg.triggeringSequence,
          desc: msg.desc,
          solved: false,
          negated: false,
          disabled: false,
        },
      };
    case "MSG_CHAINED": {
      if (!state.pendingChain) return base;
      return {
        ...base,
        pendingChain: null,
        chains: [...state.chains, { ...state.pendingChain, chainCount: msg.chainCount }],
      };
    }
    case "MSG_CHAIN_SOLVING":
      return {
        ...base,
        chains: state.chains.map((c, i) =>
          i === msg.chainCount - 1 ? { ...c, solved: true } : c
        ),
      };
    case "MSG_CHAIN_NEGATED":
      return {
        ...base,
        chains: state.chains.map((c, i) =>
          i === msg.chainCount - 1 ? { ...c, negated: true } : c
        ),
      };
    case "MSG_CHAIN_DISABLED":
      return {
        ...base,
        chains: state.chains.map((c, i) =>
          i === msg.chainCount - 1 ? { ...c, disabled: true } : c
        ),
      };
    case "MSG_CHAIN_END":
      return {
        ...base,
        pendingChain: null,
        chains: [],
      };
    case "MSG_FIELD_DISABLED":
      return {
        ...base,
        disabledZonesMask: msg.disabledMask,
      };
    case "MSG_ATTACK":
      return {
        ...base,
        lastAttack: { attacker: msg.attacker, target: msg.target },
      };
    case "MSG_TOSS_COIN":
      return {
        ...base,
        coinResults: msg.results.slice(),
      };
    case "MSG_TOSS_DICE":
      return {
        ...base,
        diceResults: msg.results.slice(),
      };
    case "MSG_REMOVE_CARDS": {
      for (const loc of msg.cards) {
        removeCardAt(players, loc);
      }
      return base;
    }
    case "MSG_TAG_SWAP": {
      if (msg.player <= 1) {
        const p = players[msg.player]!;
        p.deck = Array.from({ length: msg.mainCount }, (_, i) =>
          makeBoardCard(
            i === msg.mainCount - 1 ? msg.topDeckCode : 0,
            POS_FACEDOWN_DEFENSE
          )
        );
        p.hand = msg.handCards.map((c) => makeBoardCard(c.code, c.position));
        p.extra = msg.extraCards.map((c) => makeBoardCard(c.code, c.position));
        p.extraFaceupCount = msg.extraFaceupCount;
      }
      return base;
    }
    default:
      return base;
  }
}
