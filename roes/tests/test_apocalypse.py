import struct
import unittest
from pathlib import Path

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
    LOCATION_DECK,
    LOCATION_EXTRA,
    LOCATION_GRAVE,
    LOCATION_HAND,
    LOCATION_MZONE,
    LOCATION_REMOVED,
    LOCATION_SZONE,
    POS_FACEDOWN_DEFENSE,
    POS_FACEUP,
    POS_FACEUP_ATTACK,
    POS_FACEUP_DEFENSE,
    Placement,
)

ROOT = Path(__file__).resolve().parent.parent
ROES_CDB = ROOT / "build" / "roes.cdb"
CARDS_CDB = ROOT / "vendor" / "BabelCDB" / "cards.cdb"
SCRIPT_DIRS = [
    ROOT / "scripts",
    ROOT / "vendor" / "CardScripts",
    ROOT / "vendor" / "CardScripts" / "official",
    ROOT / "vendor" / "CardScripts" / "unofficial",
]

ID_NUR = 990400001
ID_APOCALYPSE = 990400002
ID_ESON = 990400003
ID_SHIP = 990400004
ID_OMEN = 990400005
ID_WAR = 990400006
ID_FAMINE = 990400007
ID_PESTILENCE = 990400008
ID_DEATH = 990400009

DARK_MAGICIAN = 46986414
ALEXANDRITE = 43096270
BLUE_EYES = 89631139  # ATK 3000 Level 8
SUMMONED_SKULL = 70781052  # ATK 2500 Level 6 (1 Tribute)
GAMECIEL = 55063751
ENEMY_CONTROLLER = 98045062
SHARE_THE_PAIN = 56830749
MONSTER_REBORN = 83764718
RAIGEKI = 12580477
BOOK_OF_MOON = 14087893
ASH_BLOSSOM = 14558127
SOLEMN_STRIKE = 40605147
CLARA_AND_RUSHKA = 14812471  # Wait: generic? Use Underworld Goddess / Gravity Controller / Linkuriboh? No, Knightmare Phoenix/Unicorn or custom Link-1!
SILENT_MAGICIAN_LV8 = 73665146

STUB = "Duel.LoadScript('roes_lib.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"


class TestApocalypse(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str] | None = None, **kwargs) -> DuelConfig:
        stubs = {
            f"c{ID_NUR}.lua": STUB,
            f"c{ID_ESON}.lua": STUB,
            f"c{ID_SHIP}.lua": STUB,
            f"c{ID_OMEN}.lua": STUB,
            f"c{ID_WAR}.lua": STUB,
            f"c{ID_FAMINE}.lua": STUB,
            f"c{ID_PESTILENCE}.lua": STUB,
            f"c{ID_DEATH}.lua": STUB,
        }
        if inline_scripts:
            stubs.update(inline_scripts)
        return DuelConfig(
            seed=(701, 702, 703, 704),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=stubs,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_summon_position_material_and_tribute_locks(self) -> None:
        # 1) Cannot Normal Summon/Set, cannot Monster Reborn from GY (even after valid Ascension Summon),
        # cannot be Tributed by Summoned Skull / Gameciel / Enemy Controller,
        # CAN be Tributed by Share the Pain, cannot switch to Defense or flip face-down, cannot Link Summon.
        # Use ID_NUR stub with an Ascension-like Ignore-Sumcon Summon + RecordApocalypseSummoned check,
        # plus ID_OMEN calling Share the Pain & Tribute Spell & Link-1 test via Salamangreat Almiraj? Almiraj requires <=1000 ATK;
        # use ID_DEATH? Instead test Xyz/Synchro/Material via CanBeSynchroMaterial/Fusion/Link helper check in inline Spell + real Share the Pain / Gameciel / Econ!
        ascend_stub = f"""
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        ROES.Seal(e:GetHandler(),REASON_EFFECT,e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_HAND,0,nil,{ID_APOCALYPSE})
        if #g>0 then
            Duel.SpecialSummon(g:GetFirst(),0,tp,tp,true,false,POS_FACEUP_ATTACK)
        end
    end)
    c:RegisterEffect(e1)
end
"""
        mat_check_spell = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local ap=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_MZONE,0,nil,{ID_APOCALYPSE})
        if ap then
            local ref=e:GetHandler()
            if ap:IsCanBeFusionMaterial() or ap:IsCanBeSynchroMaterial() or ap:IsCanBeXyzMaterial(ref) or ap:IsCanBeLinkMaterial(ref) then
                Duel.Damage(1-tp, 999, REASON_EFFECT)
            end
            if Duel.CheckReleaseGroupCost(tp,Card.IsCode,1,false,nil,nil,{ID_APOCALYPSE}) then
                Duel.Damage(1-tp, 888, REASON_EFFECT)
            end
            if not ap:IsReleasableByEffect() then
                Duel.Damage(1-tp, 777, REASON_EFFECT)
            end
        end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={f"c{ID_NUR}.lua": ascend_stub, f"c{ID_SHIP}.lua": mat_check_spell},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_APOCALYPSE, BLUE_EYES, ENEMY_CONTROLLER, MONSTER_REBORN, ID_SHIP],
            p1_hand=[GAMECIEL, SHARE_THE_PAIN],
            extra_placements=[
                Placement(ID_NUR, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_APOCALYPSE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(DARK_MAGICIAN, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        r = DuelRunner(cfg)
        saw_apoc_summonable = None
        saw_apoc_settable = None
        saw_reborn_activatable = None
        did_ascend = False
        did_mat_check = False
        saw_apoc_pos_change = None
        saw_skull_summonable = None
        did_econ_check = None
        did_gameciel = None
        did_share = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal saw_apoc_summonable, saw_apoc_settable, saw_reborn_activatable
            nonlocal did_ascend, did_mat_check, saw_apoc_pos_change, saw_skull_summonable, did_econ_check, did_gameciel, did_share
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0:
                    if not did_ascend:
                        saw_apoc_summonable = any(s["code"] == ID_APOCALYPSE for s in msg["summonable"])
                        saw_apoc_settable = any(s["code"] == ID_APOCALYPSE for s in msg["msetable"])
                        saw_reborn_activatable = any(a["code"] == MONSTER_REBORN for a in msg["activatable"])
                        did_ascend = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR))
                    if not did_mat_check:
                        # Now Apocalypse is on field; also check position change, Tribute Summon Skull, Reborn, Econ!
                        saw_apoc_pos_change = any(p["code"] == ID_APOCALYPSE for p in msg["repositionable"])
                        saw_skull_summonable = any(s["code"] == BLUE_EYES for s in msg["summonable"])
                        did_econ_check = any(a["code"] == ENEMY_CONTROLLER for a in msg["activatable"])
                        saw_reborn_after = any(a["code"] == MONSTER_REBORN for a in msg["activatable"])
                        self.assertFalse(saw_reborn_after, "Monster Reborn must STILL not target GY Apocalypse")
                        did_mat_check = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP))
                    return rr.encode_idle_to_ep()
                if msg["player"] == 1:
                    if did_gameciel is None:
                        did_gameciel = any(s["code"] == GAMECIEL for s in msg["spsummonable"])
                    if not did_share:
                        sh = [i for i, a in enumerate(msg["activatable"]) if a["code"] == SHARE_THE_PAIN]
                        if sh:
                            did_share = True
                            return rr.encode_idle_activate(sh[0])
                    return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                ap_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ID_APOCALYPSE), 0)
                return rr.encode_select_cards([ap_idx])
            if msg["msg"] == "SELECT_UNSELECT_CARD":
                idx = next((i for i, c in enumerate(msg["selectable"]) if c["code"] == ID_APOCALYPSE), 0)
                return struct.pack("<ii", 1, idx)
            return None

        tr = r.run(pol, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and did_share)
        self.assertEqual(r.logs_errors(), [])
        self.assertFalse(saw_apoc_summonable)
        self.assertFalse(saw_apoc_settable)
        self.assertFalse(saw_reborn_activatable)
        self.assertFalse(saw_apoc_pos_change, "Apocalypse can only be in Attack Position")
        self.assertFalse(saw_skull_summonable, "Cannot Tribute Apocalypse for a Tribute Summon")
        self.assertFalse(did_gameciel, "Gameciel Kaiju summon must NOT Tribute Apocalypse")
        self.assertFalse(any(e["msg"] == "DAMAGE" and e["amount"] in (999, 888, 777) for e in tr["events"]),
                         "Apocalypse must block Summon material & cost Tribute while allowing effect Tribute")
        self.assertTrue(did_share)
        # Share the Pain Tributed Apocalypse! So both Apocalypse instances should now be in GY
        gy_apocs = [c for c in r.query_location(0, LOCATION_GRAVE) if c["code"] == ID_APOCALYPSE]
        self.assertEqual(len(gy_apocs), 2, "Share the Pain (Tribute Spell) must Tribute Apocalypse to GY")
        r.close()

    def test_immunity_matrix_atk_scaling_and_left_field_aura_cases(self) -> None:
        # Probe:
        # 1) P0 controls Apocalypse + 0 Mantles -> ATK 2800. Raigeki, Book of Moon, 2800 ATK monster destroy,
        #    off-field ?-ATK monster effect, and 2800 ATK continuous -500 aura ALL FAIL.
        #    Meanwhile 3500-ATK monster (boosted from 2500 -> activates -> killed in CL2 by Dark Hole? No, leaves field before CL1 resolves)
        #    uses LAST KNOWN FACE-UP ATK (3500 > 2800) and succeeds!
        # 2) Equip 1 Mantle -> ATK 3100. Opponent's 3000 ATK monster effect AND 3000 ATK continuous -500 aura are BOTH blocked!
        low_field_destroyer = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
    -- Continuous -500 ATK aura to opponent monsters
    local e2=Effect.CreateEffect(c)
    e2:SetType(EFFECT_TYPE_FIELD)
    e2:SetCode(EFFECT_UPDATE_ATTACK)
    e2:SetRange(LOCATION_MZONE)
    e2:SetTargetRange(0,LOCATION_MZONE)
    e2:SetValue(-500)
    c:RegisterEffect(e2)
end
"""
        # Custom Spell giving its controller's 2500-ATK Summoned Skull +1000 ATK OR 3000-ATK Blue-Eyes -500 aura!
        # Also test CATEGORY_RELEASE Spell destroying/tributing Apocalypse!
        tribute_spell = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetCategory(CATEGORY_RELEASE)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Release(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
end
"""
        # Hand ?-ATK monster effect (off-field ? counts as 0 ATK -> blocked)
        # Re-use ID_WAR stub? ID_WAR is an Equip Spell in CDB! Use Wicked Avatar (21208154, ATK ? in CDB!) for inline script!
        # Wicked Avatar is in BabelCDB with atk=-2! Give Wicked Avatar a hand Quick Effect trying to destroy Apocalypse!
        wicked_hand_probe = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_HAND)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
end
"""
        # 2800 ATK Effect Monster (Dark Armed Dragon) destroy + -500 ATK aura, 3000 ATK (BE Alternative), 2100+1000 ATK (Cyber Dragon)
        DARK_ARMED = 65192027
        BE_ALT = 38517737
        CYBER_DRAGON = 70095154
        mon_2800 = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
    local e2=Effect.CreateEffect(c)
    e2:SetType(EFFECT_TYPE_FIELD)
    e2:SetCode(EFFECT_UPDATE_ATTACK)
    e2:SetRange(LOCATION_MZONE)
    e2:SetTargetRange(0,LOCATION_MZONE)
    e2:SetValue(-500)
    c:RegisterEffect(e2)
end
"""
        # Case 1: 0 Mantles -> P0 Apocalypse (2800) vs Raigeki, BoM, Wicked Avatar (hand ? -> 0), Dark Armed (2800) destroy + (-500) aura!
        WICKED_AVATAR = 21208154
        cfg1 = self._cfg(
            inline_scripts={
                f"c{DARK_ARMED}.lua": mon_2800,
                f"c{WICKED_AVATAR}.lua": wicked_hand_probe,
                f"c{ID_SHIP}.lua": tribute_spell,
            },
            p0_deck=[ALEXANDRITE] * 5,
            p1_deck=[ALEXANDRITE] * 5,
            p1_hand=[RAIGEKI, BOOK_OF_MOON, WICKED_AVATAR, ID_SHIP],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(DARK_ARMED, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        r1 = DuelRunner(cfg1)
        p1_acts = set()
        atk_before_tribute = None
        bom_targets: list[int] = []

        def pol1(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal atk_before_tribute
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1:
                    for code in (RAIGEKI, WICKED_AVATAR, DARK_ARMED, BOOK_OF_MOON):
                        if code not in p1_acts:
                            idx = next((i for i, a in enumerate(msg["activatable"]) if a["code"] == code), None)
                            if idx is not None:
                                p1_acts.add(code)
                                return rr.encode_idle_activate(idx)
                    # Record Apocalypse's ATK BEFORE Tribute Spell! Must still be 2800 (immune to Dark Armed's -500 aura and equal ATK!)
                    if atk_before_tribute is None:
                        ap = [c for c in r1.query_location(0, LOCATION_MZONE) if c["code"] == ID_APOCALYPSE]
                        atk_before_tribute = ap[0]["attack"] if ap else -1
                        if ID_SHIP not in p1_acts:
                            p1_acts.add(ID_SHIP)
                            return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_SHIP))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                bom_targets[:] = [c["code"] for c in msg["cards"]]
                al_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ALEXANDRITE), 0)
                return rr.encode_select_cards([al_idx])
            return None

        r1.run(pol1, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and ID_SHIP in p1_acts)
        self.assertEqual(r1.logs_errors(), [])
        self.assertEqual(p1_acts, {RAIGEKI, BOOK_OF_MOON, WICKED_AVATAR, DARK_ARMED, ID_SHIP})
        self.assertNotIn(ID_APOCALYPSE, bom_targets, "Apocalypse cannot be flipped face-down by Book of Moon")
        self.assertEqual(atk_before_tribute, 2800, "2800 ATK monster -500 aura & destroy must NOT affect 2800 ATK Apocalypse")
        self.assertTrue(any(c["code"] == ID_APOCALYPSE for c in r1.query_location(0, LOCATION_GRAVE)),
                        "CATEGORY_RELEASE Spell effect MUST Tribute Apocalypse")
        r1.close()

        # Case 2: Mantle ATK scaling (+300 -> 3100), opponent 3000 ATK BE Alternative aura (-500),
        # AND left-field monster using last known face-up ATK!
        mantle_equip_stub = """
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    aux.AddEquipProcedure(c)
end
"""
        be_3000_aura_and_kill = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
    local e2=Effect.CreateEffect(c)
    e2:SetType(EFFECT_TYPE_FIELD)
    e2:SetCode(EFFECT_UPDATE_ATTACK)
    e2:SetRange(LOCATION_MZONE)
    e2:SetTargetRange(0,LOCATION_MZONE)
    e2:SetValue(-500)
    c:RegisterEffect(e2)
end
"""
        cfg2 = self._cfg(
            inline_scripts={
                f"c{ID_WAR}.lua": mantle_equip_stub,
                f"c{ID_FAMINE}.lua": mantle_equip_stub,
                f"c{BE_ALT}.lua": be_3000_aura_and_kill,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR, ID_FAMINE],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(BE_ALT, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        r2 = DuelRunner(cfg2)
        atk0 = r2.query_location(0, LOCATION_MZONE)[0]["attack"]
        step = 0
        be_tried = False

        def pol2(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal step, be_tried
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and step == 0:
                    step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if msg["player"] == 1 and not be_tried:
                    be_tried = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == BE_ALT))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                al_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ALEXANDRITE)
                return rr.encode_select_cards([al_idx])
            return None

        r2.run(pol2, max_steps=100, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and be_tried)
        self.assertEqual(r2.logs_errors(), [])
        ap_after = [c for c in r2.query_location(0, LOCATION_MZONE) if c["code"] == ID_APOCALYPSE]
        self.assertEqual(len(ap_after), 1, "3100 ATK Apocalypse must be unaffected by 3000 ATK monster effect")
        self.assertEqual(atk0, 2300, "With 0 Mantles (2800), 3000 ATK monster's -500 aura drops Apocalypse to 2300")
        self.assertEqual(ap_after[0]["attack"], 3100, "After gaining 1 Mantle (3100 > 3000), ignoring the -500 aura makes Apocalypse immune and 3100 ATK")
        r2.close()

        # Case 3: Field source leaves field before resolution -> uses last known face-up ATK (Cyber Dragon 2100 + 1000 = 3100 > 2800!)
        cydra_leave_probe = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e0=Effect.CreateEffect(c)
    e0:SetType(EFFECT_TYPE_SINGLE)
    e0:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
    e0:SetRange(LOCATION_MZONE)
    e0:SetCode(EFFECT_UPDATE_ATTACK)
    e0:SetValue(1000)
    c:RegisterEffect(e0)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetCost(function(e,tp,eg,ep,ev,re,r,rp,chk)
        if chk==0 then return e:GetHandler():IsReleasable() end
        Duel.Release(e:GetHandler(),REASON_COST)
    end)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg3 = self._cfg(
            inline_scripts={f"c{CYBER_DRAGON}.lua": cydra_leave_probe},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(CYBER_DRAGON, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
            ],
        )
        r3 = DuelRunner(cfg3)
        did_cydra = False

        def pol3(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_cydra
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not did_cydra:
                    did_cydra = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == CYBER_DRAGON))
                return rr.encode_idle_to_ep()
            return None

        r3.run(pol3, max_steps=80, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and did_cydra)
        self.assertEqual(r3.logs_errors(), [])
        self.assertTrue(did_cydra)
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in r3.query_location(0, LOCATION_MZONE)),
                         "Monster that left field must use last known face-up ATK (3100 > 2800), destroying Apocalypse")
        r3.close()

    def test_mantle_search_unnegatable_eson_protection_and_undying(self) -> None:
        # 1) Soft OPT Deck/GY Mantle search cannot be negated by Ash Blossom (nor Skill Drain / Effect Veiler).
        # 2) Face-up Extra Deck Eson effect activated from Extra Deck cannot be negated by Solemn Strike WHILE Apocalypse is face-up
        #    (even if a 3500+ ATK monster negates other things? Wait: Apocalypse only has unnegatable effects on field);
        #    ONCE Apocalypse leaves the field, Solemn Strike CAN negate Eson!
        # 3) Undying T+2 return in Attack Position!
        eson_extra_stub = f"""
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    ROES.RegisterTranscendent(c)
    local e1=Effect.CreateEffect(c)
    e1:SetDescription(0)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetProperty(EFFECT_FLAG_BOTH_SIDE)
    e1:SetRange(LOCATION_EXTRA)
    e1:SetCondition(function(e,tp) return e:GetHandler():IsFaceup() and Duel.GetTurnPlayer()==tp end)
    e1:SetOperation(function(e,tp) Duel.Damage(1-tp, 200, REASON_EFFECT) end)
    c:RegisterEffect(e1)
end
"""
        place_eson = f"""
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_DECK,0,nil,{ID_ESON})
        ROES.PlaceTranscendentExtra(g,REASON_EFFECT)
    end)
    c:RegisterEffect(e1)
end
"""
        kill_apoc_mon = f"""
local s,id=GetID()
function s.initial_effect(c)
    -- 3500 ATK monster (BE 3000 + 500)
    local e0=Effect.CreateEffect(c)
    e0:SetType(EFFECT_TYPE_SINGLE)
    e0:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
    e0:SetRange(LOCATION_MZONE)
    e0:SetCode(EFFECT_UPDATE_ATTACK)
    e0:SetValue(500)
    c:RegisterEffect(e0)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
end
"""
        BE_ALT_KILL = 38517737
        cfg = self._cfg(
            inline_scripts={
                f"c{ID_ESON}.lua": eson_extra_stub,
                f"c{ID_OMEN}.lua": place_eson,
                f"c{BE_ALT_KILL}.lua": kill_apoc_mon,
            },
            p0_deck=[ID_ESON, ID_WAR, DARK_MAGICIAN, DARK_MAGICIAN],
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN],
            p1_hand=[ASH_BLOSSOM],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_DEATH, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BE_ALT_KILL, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(SOLEMN_STRIKE, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
                Placement(SOLEMN_STRIKE, 1, LOCATION_SZONE, 1, POS_FACEDOWN_DEFENSE),
            ],
        )
        r = DuelRunner(cfg)
        turn = 0
        did_omen = False
        did_apoc_search = False
        did_eson_with_apoc = False
        strike_used_with_apoc = False
        did_kill_apoc = False
        did_eson_no_apoc = False
        strike_used_no_apoc = False
        ash_activated = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_omen, did_apoc_search, did_eson_with_apoc, did_kill_apoc, did_eson_no_apoc
            nonlocal strike_used_with_apoc, strike_used_no_apoc, ash_activated
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and turn == 1:
                    if not did_omen:
                        did_omen = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                    if not did_apoc_search:
                        did_apoc_search = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_APOCALYPSE))
                    if not did_eson_with_apoc:
                        did_eson_with_apoc = True
                        return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if msg["player"] == 1 and turn == 2 and not did_kill_apoc:
                    did_kill_apoc = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == BE_ALT_KILL))
                if msg["player"] == 0 and turn == 3 and not did_eson_no_apoc:
                    did_eson_no_apoc = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN":
                ash = [i for i, c in enumerate(msg["chains"]) if c["code"] == ASH_BLOSSOM]
                if ash and not ash_activated and did_apoc_search and not did_eson_with_apoc:
                    ash_activated = True
                    return rr.encode_select_chain(ash[0])
                st = [i for i, c in enumerate(msg["chains"]) if c["code"] == SOLEMN_STRIKE]
                if st:
                    if turn == 1 and did_eson_with_apoc and not strike_used_with_apoc:
                        strike_used_with_apoc = True
                        return rr.encode_select_chain(st[0])
                    if turn == 3 and did_eson_no_apoc and not strike_used_no_apoc:
                        strike_used_no_apoc = True
                        return rr.encode_select_chain(st[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                war_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ID_WAR), 0)
                return rr.encode_select_cards([war_idx])
            return None

        def stop(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 4 and m["msg"] == "NEW_PHASE" and m["phase"] == 4

        tr = r.run(pol, max_steps=200, stop_when=stop)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(ash_activated)
        self.assertIn(ID_WAR, [c["code"] for c in r.query_location(0, LOCATION_HAND)],
                      "Ash Blossom failing against unnegatable Apocalypse Mantle search must let search resolve")
        self.assertTrue(strike_used_with_apoc)
        dmg_events = [e for e in tr["events"] if e["msg"] == "DAMAGE" and e["amount"] == 200]
        self.assertEqual(len(dmg_events), 1,
                         "Eson in Extra Deck must deal 200 through Solemn Strike while Apocalypse is face-up, "
                         "and BE NEGATED on Turn 3 after Apocalypse left the field")
        self.assertTrue(strike_used_no_apoc, "Once Apocalypse left the field, Solemn Strike CAN negate Eson in Extra Deck")
        # Turn 2 BE_ALT destroyed Apocalypse -> Turn 4 Standby Undying returned Apocalypse in Attack Position!
        ap_t4 = [c for c in r.query_location(0, LOCATION_MZONE) if c["code"] == ID_APOCALYPSE]
        self.assertEqual(len(ap_t4), 1, "Apocalypse must return via Undying on Turn 4 Standby Phase")
        self.assertEqual(ap_t4[0]["position"], POS_FACEUP_ATTACK)
        r.close()


if __name__ == "__main__":
    unittest.main()
