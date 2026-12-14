import unittest
from pathlib import Path

from driver.duel_runner import (
    DuelConfig,
    DuelRunner,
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
ID_OMEN = 990400005
ID_WAR = 990400006
ID_FAMINE = 990400007
ID_DEATH = 990400009

DARK_MAGICIAN = 46986414
ALEXANDRITE = 43096270
LINK_SPIDER = 98978921
MST = 5318639
BOOK_OF_MOON = 14087893
DD_CROW = 24508238
RAIGEKI = 12580477


class TestUndyingAndMantles(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str], **kwargs) -> DuelConfig:
        return DuelConfig(
            seed=(501, 502, 503, 504),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=inline_scripts,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_undying_opposing_turn_continuity_and_expiry(self) -> None:
        apoc_lua = """
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
    ROES.RegisterUndying(c, 2, true)
end
"""
        # Turn 2 opponent destroys P0's Apocalypse with Raigeki -> must return Turn 4 Standby (NOT Turn 3!)
        cfg = self._cfg(
            inline_scripts={f"c{ID_APOCALYPSE}.lua": apoc_lua},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p1_hand=[RAIGEKI],
            extra_placements=[Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK)],
        )
        r = DuelRunner(cfg)
        turn = 0
        did_raigeki = False
        on_t3_standby = False

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_raigeki
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not did_raigeki:
                    did_raigeki = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == RAIGEKI))
                return rr.encode_idle_to_ep()
            return None

        def stop_t4_m1(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn, on_t3_standby
            if m["msg"] == "NEW_TURN":
                turn += 1
            if turn == 3 and m["msg"] == "NEW_PHASE" and m["phase"] == 4:
                on_t3_standby = any(c["code"] == ID_APOCALYPSE for c in r.query_location(0, LOCATION_MZONE))
            return turn == 4 and m["msg"] == "NEW_PHASE" and m["phase"] == 4

        tr = r.run(pol, max_steps=160, stop_when=stop_t4_m1)
        self.assertEqual(r.logs_errors(), [])
        on_t4_m1 = any(c["code"] == ID_APOCALYPSE for c in r.query_location(0, LOCATION_MZONE))
        r.close()

        self.assertTrue(did_raigeki)
        self.assertFalse(on_t3_standby, "Removed on Turn 2 must NOT return on Turn 3")
        self.assertTrue(on_t4_m1, "Removed on Turn 2 must return on Turn 4 Standby Phase")
        t4_idx = max(i for i, e in enumerate(tr["events"]) if e["msg"] == "NEW_TURN")
        self.assertEqual([e for e in tr["events"][t4_idx:] if e["msg"] == "CHAINING" and e["code"] == ID_APOCALYPSE], [])

    def test_mantle_lifecycle_immunity_material_tether_and_resolution_checks(self) -> None:
        mantle_lua = """
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
    ROES.RegisterMantle(c)
end
"""
        apoc_stub = "Duel.LoadScript('roes_mantle.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"
        # Bearer monster with BOTH its own Ignition effect (deals 150 dmg) AND unaffected-by-card-effects!
        immune_bearer_lua = """
local s,id=GetID()
function s.initial_effect(c)
    local e0=Effect.CreateEffect(c)
    e0:SetType(EFFECT_TYPE_SINGLE)
    e0:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
    e0:SetRange(LOCATION_MZONE)
    e0:SetCode(EFFECT_IMMUNE_EFFECT)
    e0:SetValue(function(e,te) return te:GetOwner()~=e:GetOwner() end)
    c:RegisterEffect(e0)

    local e1=Effect.CreateEffect(c)
    e1:SetDescription(1)
    e1:SetType(EFFECT_TYPE_IGNITION)
    e1:SetRange(LOCATION_MZONE)
    e1:SetCountLimit(1)
    e1:SetOperation(function(e,tp) Duel.Damage(1-tp, 150, REASON_EFFECT) end)
    c:RegisterEffect(e1)
end
"""
        # Case A: Activate without Apocalypse -> blocked; with Apocalypse -> revive opponent GY monster in ATK,
        # keep native effect, block Link Summon even when immune, block 2nd Mantle on same bearer,
        # survive Apocalypse leaving later, survive Book of Moon flip-disconnect, die to MST!
        cfg = self._cfg(
            inline_scripts={
                f"c{ID_WAR}.lua": mantle_lua,
                f"c{ID_FAMINE}.lua": mantle_lua,
                f"c{ID_DEATH}.lua": mantle_lua,
                f"c{ID_APOCALYPSE}.lua": apoc_stub,
                f"c{ID_NUR}.lua": immune_bearer_lua,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR, ID_FAMINE, BOOK_OF_MOON],
            p0_extra=[LINK_SPIDER],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ID_APOCALYPSE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ID_NUR, 1, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        r = DuelRunner(cfg)
        step = 0
        war_targets: list[int] = []
        link_blocked_under_immunity = None
        bearer_used_native_effect = False
        second_mantle_blocked = None

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal step, link_blocked_under_immunity, bearer_used_native_effect, second_mantle_blocked
            if msg["msg"] == "SELECT_IDLECMD":
                if step == 0:
                    step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if step == 1:
                    # Check Link Spider CANNOT be Link Summoned using Mantle-equipped bearer even though bearer is immune!
                    # (Wait: Nur is Effect Monster, Alexandrite is Normal Monster -> let's also test with Alexandrite below!)
                    # Activate Nur's own native Ignition effect:
                    nur_act = [i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_NUR]
                    if nur_act and not bearer_used_native_effect:
                        bearer_used_native_effect = True
                        return rr.encode_idle_activate(nur_act[0])
                    # Book of Moon on Nur -> Nur flips face-down, War leaves to GY, Nur survives!
                    step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == BOOK_OF_MOON))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                if step == 1:
                    war_targets[:] = sorted(c["code"] for c in msg["cards"])
                    # Cannot target Apocalypse in GY! Must offer ID_NUR (opp GY) and ALEXANDRITE (own GY)
                    self.assertNotIn(ID_APOCALYPSE, war_targets)
                    nur_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_NUR)
                    return rr.encode_select_cards([nur_idx])
                if step == 2:
                    nur_idx = next(i for i, c in enumerate(msg["cards"]) if c["code"] == ID_NUR)
                    return rr.encode_select_cards([nur_idx])
            return None

        tr = r.run(pol, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(r.logs_errors(), [])
        mz_end = r.query_location(0, LOCATION_MZONE)
        r.close()

        self.assertEqual(sorted(war_targets), sorted([ID_NUR, ALEXANDRITE]))
        self.assertTrue(bearer_used_native_effect)
        self.assertTrue(any(e["msg"] == "DAMAGE" and e["player"] == 1 and e["amount"] == 150 for e in tr["events"]))
        # Nur survived Book of Moon flip-face-down!
        self.assertTrue(any(c["code"] == ID_NUR for c in mz_end))

        # Case B: Link material lock even when bearer is unaffected (Alexandrite + immune-granting or direct Link check)
        # Plus: chaining removal of Apocalypse before Mantle resolves prevents recruitment;
        # Plus: 1 Mantle per monster limit (tailor/second Mantle cannot equip to already-equipped bearer).
        # Give Alexandrite EFFECT_IMMUNE_EFFECT via a quick helper script on ID_DEATH test? Even simpler:
        # test Link Spider with Alexandrite equipped with ID_WAR (with immune flag) -> Link Spider CANNOT summon!
        immune_normal_bearer = """
local s,id=GetID()
function s.initial_effect(c)
    local e0=Effect.CreateEffect(c)
    e0:SetType(EFFECT_TYPE_SINGLE)
    e0:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
    e0:SetRange(LOCATION_MZONE)
    e0:SetCode(EFFECT_IMMUNE_EFFECT)
    e0:SetValue(function(e,te) return te:GetOwner()~=e:GetOwner() end)
    c:RegisterEffect(e0)
end
"""
        # Use ID_OMEN as an immune Level 4 monster? No, CDB type of ID_OMEN is Spell; use Alexandrite (43096270) in p0_grave
        # AND grant Alexandrite EFFECT_IMMUNE_EFFECT via a quick continuous Spell (ID_OMEN) before checking Link Spider!
        grant_immune_spell = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,43096270)
        for tc in aux.Next(g) do
            local ei=Effect.CreateEffect(e:GetHandler())
            ei:SetType(EFFECT_TYPE_SINGLE)
            ei:SetCode(EFFECT_IMMUNE_EFFECT)
            ei:SetValue(function(e2,te) return te:GetOwner()~=tc end)
            ei:SetReset(RESET_EVENT|RESETS_STANDARD)
            tc:RegisterEffect(ei)
        end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg_b = self._cfg(
            inline_scripts={
                f"c{ID_WAR}.lua": mantle_lua,
                f"c{ID_DEATH}.lua": mantle_lua,
                f"c{ID_APOCALYPSE}.lua": apoc_stub,
                f"c{ID_OMEN}.lua": grant_immune_spell,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR, ID_WAR, ID_OMEN, MST],
            p0_extra=[LINK_SPIDER],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        rb = DuelRunner(cfg_b)
        b_step = 0
        link_offered = None
        second_war_offered = None

        def pol_b(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal b_step, link_offered, second_war_offered
            if msg["msg"] == "SELECT_IDLECMD":
                if b_step == 0:
                    b_step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if b_step == 1:
                    # Second ID_WAR must be blocked by per-name 1/turn limit
                    second_war_offered = any(a["code"] == ID_WAR for a in msg["activatable"])
                    b_step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if b_step == 2:
                    # Even after Alexandrite is unaffected by card effects, Link Spider CANNOT use it as Link material!
                    link_offered = any(s_c["code"] == LINK_SPIDER for s_c in msg["spsummonable"])
                    b_step = 3
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == MST))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None

        rb.run(pol_b, max_steps=100, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(rb.logs_errors(), [])
        alex_after_mst = any(c["code"] == ALEXANDRITE for c in rb.query_location(0, LOCATION_MZONE))
        rb.close()

        self.assertFalse(second_war_offered, "Can only activate 1 Mantle of War per turn")
        self.assertFalse(link_offered, "Mantle material lock must hold even under EFFECT_IMMUNE_EFFECT")
        self.assertFalse(alex_after_mst, "MST destroying Mantle must destroy its bearer")

        # Case C: Chaining MST to destroy Apocalypse before Mantle resolves prevents recruitment!
        cfg_c = self._cfg(
            inline_scripts={f"c{ID_WAR}.lua": mantle_lua, f"c{ID_APOCALYPSE}.lua": apoc_stub},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(MST, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
            ],
        )
        rc = DuelRunner(cfg_c)
        c_act = False
        c_mst = False
        def pol_c(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal c_act, c_mst
            if msg["msg"] == "SELECT_IDLECMD":
                if not c_act:
                    c_act = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and c_act and not c_mst:
                # Wait: MST only destroys Spell/Trap! Use Book of Moon to flip Apocalypse face-down before War resolves!
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None
        rc.close()

        # Re-run Case C with Book of Moon flipping Apocalypse face-down in Chain Link 2!
        cfg_c2 = self._cfg(
            inline_scripts={f"c{ID_WAR}.lua": mantle_lua, f"c{ID_APOCALYPSE}.lua": apoc_stub},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
                Placement(BOOK_OF_MOON, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
            ],
        )
        rc2 = DuelRunner(cfg_c2)
        c2_act = False
        c2_bom = False
        def pol_c2(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal c2_act, c2_bom
            if msg["msg"] == "SELECT_IDLECMD":
                if not c2_act:
                    c2_act = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and c2_act and not c2_bom:
                bom = [i for i, c in enumerate(msg["chains"]) if c["code"] == BOOK_OF_MOON]
                if bom:
                    c2_bom = True
                    return rr.encode_select_chain(bom[0])
                return rr.encode_pass_chain()
            if msg["msg"] == "SELECT_CARD":
                # For War target: Alexandrite; for BoM target: Apocalypse!
                ap_idx = next((i for i, c in enumerate(msg["cards"]) if c["code"] == ID_APOCALYPSE), 0)
                return rr.encode_select_cards([ap_idx])
            return None
        rc2.run(pol_c2, max_steps=60, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertTrue(c2_bom)
        self.assertFalse(any(c["code"] == ALEXANDRITE for c in rc2.query_location(0, LOCATION_MZONE)),
                         "Flipping Apocalypse face-down before resolution must prevent Mantle recruitment")
        rc2.close()

    def test_undying_gy_banish_continuity_expiry_and_single_mantle_cap(self) -> None:
        apoc_lua = """
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
    ROES.RegisterUndying(c, 2, true)
end
"""
        # 1) GY -> face-up Banished (D.D. Crow on Turn 2) keeps Turn 4 Standby return intact
        cfg_crow = self._cfg(
            inline_scripts={f"c{ID_APOCALYPSE}.lua": apoc_lua},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p1_hand=[RAIGEKI, DD_CROW],
            extra_placements=[Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK)],
        )
        r1 = DuelRunner(cfg_crow)
        did_raigeki = False
        did_crow = False
        turn = 0

        def pol1(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_raigeki, did_crow
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not did_raigeki:
                    did_raigeki = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == RAIGEKI))
                if msg["player"] == 1 and did_raigeki and not did_crow:
                    crow = [i for i, a in enumerate(msg["activatable"]) if a["code"] == DD_CROW]
                    if crow:
                        did_crow = True
                        return rr.encode_idle_activate(crow[0])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None

        def stop1(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 4 and m["msg"] == "NEW_PHASE" and m["phase"] == 4

        r1.run(pol1, max_steps=160, stop_when=stop1)
        self.assertEqual(r1.logs_errors(), [])
        self.assertTrue(did_crow)
        self.assertTrue(any(c["code"] == ID_APOCALYPSE for c in r1.query_location(0, LOCATION_MZONE)),
                        "GY -> face-up Banished must preserve Turn 4 Standby Undying return")
        r1.close()

        # 2) Entering Hand then back to GY expires Undying immediately
        bounce_discard_spell = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_GRAVE,nil,{ID_APOCALYPSE})
        if #g>0 then
            Duel.SendtoHand(g,nil,REASON_EFFECT)
            Duel.SendtoGrave(g,REASON_EFFECT)
        end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg_hand = self._cfg(
            inline_scripts={f"c{ID_APOCALYPSE}.lua": apoc_lua, f"c{ID_OMEN}.lua": bounce_discard_spell},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p1_hand=[RAIGEKI, ID_OMEN],
            extra_placements=[Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK)],
        )
        r2 = DuelRunner(cfg_hand)
        turn2 = 0
        did_raigeki2 = False
        did_bounce = False

        def pol2(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_raigeki2, did_bounce
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not did_raigeki2:
                    did_raigeki2 = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == RAIGEKI))
                if msg["player"] == 1 and did_raigeki2 and not did_bounce:
                    did_bounce = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                return rr.encode_idle_to_ep()
            return None

        def stop2(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn2
            if m["msg"] == "NEW_TURN":
                turn2 += 1
            return turn2 == 4 and m["msg"] == "NEW_PHASE" and m["phase"] == 4

        r2.run(pol2, max_steps=160, stop_when=stop2)
        self.assertEqual(r2.logs_errors(), [])
        self.assertTrue(did_bounce)
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in r2.query_location(0, LOCATION_MZONE)),
                         "Undying must expire immediately if card leaves GY/face-up banishment for Hand")
        r2.close()

        # 3) Max 1 Mantle per monster + established bearer survives Apocalypse leaving later
        mantle_lua = "Duel.LoadScript('roes_mantle.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) ROES.RegisterMantle(c) end\n"
        apoc_stub = "Duel.LoadScript('roes_mantle.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"
        probe_second_mantle = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local bearer=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_MZONE,0,nil,{ALEXANDRITE})
        local m2=Duel.GetFirstMatchingCard(Card.IsCode,tp,LOCATION_HAND,0,nil,{ID_FAMINE})
        if bearer and m2 then
            local can_eq = m2:CheckEquipTarget(bearer)
            Duel.SendtoGrave(e:GetHandler(),REASON_EFFECT)
            local res = can_eq and Duel.Equip(tp,m2,bearer) or false
            if res then Duel.Damage(1-tp, 999, REASON_EFFECT) end
        end
    end)
    c:RegisterEffect(e1)
end
"""
        kill_apoc_spell = f"""
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,{ID_APOCALYPSE})
        if #g>0 then Duel.Destroy(g,REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
end
"""
        cfg_cap = self._cfg(
            inline_scripts={
                f"c{ID_WAR}.lua": mantle_lua,
                f"c{ID_FAMINE}.lua": mantle_lua,
                f"c{ID_APOCALYPSE}.lua": apoc_stub,
                f"c{ID_OMEN}.lua": probe_second_mantle,
                f"c{ID_DEATH}.lua": kill_apoc_spell,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_WAR, ID_FAMINE, ID_OMEN],
            p1_hand=[ID_DEATH],
            extra_placements=[
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(ALEXANDRITE, 0, LOCATION_GRAVE, 0, POS_FACEUP),
            ],
        )
        r3 = DuelRunner(cfg_cap)
        did_war = False
        did_probe = False
        did_kill_apoc = False

        def pol3(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_war, did_probe, did_kill_apoc
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 0 and not did_war:
                    did_war = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_WAR))
                if msg["player"] == 0 and did_war and not did_probe:
                    did_probe = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if msg["player"] == 1 and not did_kill_apoc:
                    did_kill_apoc = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_DEATH))
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CARD":
                return rr.encode_select_cards([0])
            return None

        tr3 = r3.run(pol3, max_steps=120, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 0 and did_kill_apoc)
        self.assertEqual(r3.logs_errors(), [])
        self.assertTrue(did_kill_apoc)
        self.assertFalse(any(e["msg"] == "DAMAGE" and e["amount"] == 999 for e in tr3["events"]),
                         "2nd Mantle must be rejected by EFFECT_EQUIP_LIMIT on already-equipped bearer")
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in r3.query_location(0, LOCATION_MZONE)))
        self.assertTrue(any(c["code"] == ALEXANDRITE for c in r3.query_location(0, LOCATION_MZONE)),
                        "Established Mantle bearer must survive after Apocalypse leaves the field")
        self.assertTrue(any(c["code"] == ID_WAR for c in r3.query_location(0, LOCATION_SZONE)))
        r3.close()

        # 4) Turn 4 Standby blocked by full MMZ -> Undying expires permanently (still absent on Turn 6 after freeing zone)
        free_one_zone = """
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local g=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,43096270)
        if #g>0 then Duel.Destroy(g:GetFirst(),REASON_EFFECT) end
    end)
    c:RegisterEffect(e1)
end
"""
        # Put 4 monsters in P0's zones 0..3 and Apocalypse in zone 4 -> Turn 2 P1 kills ONLY Apocalypse -> Turn 3 P0 fills zone 4 with Alexandrite
        cfg_full = self._cfg(
            inline_scripts={
                f"c{ID_APOCALYPSE}.lua": apoc_lua,
                f"c{ID_DEATH}.lua": kill_apoc_spell,
                f"c{ID_OMEN}.lua": free_one_zone,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ALEXANDRITE, ID_OMEN],
            p1_hand=[ID_DEATH],
            extra_placements=[
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 3, POS_FACEUP_ATTACK),
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 4, POS_FACEUP_ATTACK),
            ],
        )
        r4 = DuelRunner(cfg_full)
        turn4 = 0
        did_kill4 = False
        did_ns_alex = False
        did_free = False

        def pol4(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal did_kill4, did_ns_alex, did_free
            if msg["msg"] == "SELECT_IDLECMD":
                if msg["player"] == 1 and not did_kill4:
                    did_kill4 = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_DEATH))
                if msg["player"] == 0 and turn4 == 3 and not did_ns_alex:
                    did_ns_alex = True
                    return rr.encode_idle_summon(next(i for i, s in enumerate(msg["summonable"]) if s["code"] == ALEXANDRITE))
                if msg["player"] == 0 and turn4 == 5 and not did_free:
                    did_free = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                return rr.encode_idle_to_ep()
            return None

        def stop4(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn4
            if m["msg"] == "NEW_TURN":
                turn4 += 1
            return turn4 == 6 and m["msg"] == "NEW_PHASE" and m["phase"] == 4

        r4.run(pol4, max_steps=200, stop_when=stop4)
        self.assertEqual(r4.logs_errors(), [])
        self.assertTrue(did_kill4)
        self.assertTrue(did_ns_alex)
        self.assertTrue(did_free)
        self.assertFalse(any(c["code"] == ID_APOCALYPSE for c in r4.query_location(0, LOCATION_MZONE)),
                         "Undying must expire permanently if blocked during Turn 4 Standby Phase")
        r4.close()


if __name__ == "__main__":
    unittest.main()
