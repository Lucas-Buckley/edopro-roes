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
    POS_FACEDOWN,
    POS_FACEDOWN_DEFENSE,
    POS_FACEUP,
    POS_FACEUP_ATTACK,
    Placement,
    QUERY_CODE,
    QUERY_IS_PUBLIC,
    QUERY_POSITION,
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
ID_PESTILENCE = 990400008

DARK_MAGICIAN = 46986414
BEWD = 89631139
NECROFACE = 28297833
SOLEMN_JUDGMENT = 41420027


class TestCoreMechanics(unittest.TestCase):
    def _cfg(self, inline_scripts: dict[str, str], **kwargs) -> DuelConfig:
        return DuelConfig(
            seed=(401, 402, 403, 404),
            cdb_paths=[ROES_CDB, CARDS_CDB],
            script_dirs=SCRIPT_DIRS,
            inline_scripts=inline_scripts,
            starting_draw=0,
            draw_per_turn=0,
            pseudo_shuffle=True,
            **kwargs,
        )

    def test_seal_eson_redirect_and_exceptions(self) -> None:
        # Test ROES.Seal, Necroface resistance, QUERY_IS_PUBLIC==False,
        # and Eson face-up banishment redirect + exceptions
        tester_spell = """
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    -- Mode 1 (description 1): Seal Dark Magician, ordinary-fd BEWD, and attempt fd banish Apocalypse under Eson
    local e1=Effect.CreateEffect(c)
    e1:SetDescription(1)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetOperation(function(e,tp)
        local dm=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,46986414):GetFirst()
        local bw=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,89631139):GetFirst()
        local ap=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_MZONE,0,nil,990400002):GetFirst()
        local sh=Duel.GetMatchingGroup(Card.IsCode,tp,LOCATION_SZONE,0,nil,990400004):GetFirst()
        if dm then ROES.Seal(dm, REASON_EFFECT, e, tp) end
        if bw then Duel.Remove(bw, POS_FACEDOWN, REASON_EFFECT) end
        -- Non-Eson effect trying to banish face-up Apocalypse face-down -> redirected face-up, NOT sealed!
        if ap then ROES.Seal(ap, REASON_EFFECT, e, tp) end
        -- Sealing SHIP -> allowed exception ("or to seal 'SHIP'") -> banished face-down AND sealed!
        if sh then ROES.Seal(sh, REASON_EFFECT, e, tp, {sealing_ship=true}) end
    end)
    c:RegisterEffect(e1)
end
"""
        eson_lua = """
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    ROES.RegisterTranscendent(c)
    ROES.RegisterEsonBanishRedirect(c)
    -- Setup helper: move Eson from hand to Extra Deck face-up
    local es=Effect.CreateEffect(c)
    es:SetDescription(1)
    es:SetType(EFFECT_TYPE_IGNITION)
    es:SetRange(LOCATION_HAND)
    es:SetOperation(function(e,tp)
        ROES.PlaceTranscendentExtra(Group.FromCards(e:GetHandler()), REASON_EFFECT)
    end)
    c:RegisterEffect(es)
    -- Eson's own Seal exception test (description 2): Eson sealing Apocalypse must NOT be redirected face-up
    local es2=Effect.CreateEffect(c)
    es2:SetDescription(2)
    es2:SetType(EFFECT_TYPE_IGNITION)
    es2:SetRange(LOCATION_EXTRA)
    es2:SetOperation(function(e,tp)
        local ap=Duel.GetMatchingGroup(Card.IsCode,tp,0,LOCATION_MZONE,nil,990400002):GetFirst()
        if ap then ROES.Seal(ap, REASON_EFFECT, e, tp) end
    end)
    c:RegisterEffect(es2)
end
"""
        apoc_stub = "Duel.LoadScript('roes_lib.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"
        ship_stub = "Duel.LoadScript('roes_lib.lua')\nlocal s,id=GetID()\nfunction s.initial_effect(c) end\n"

        cfg = self._cfg(
            inline_scripts={
                f"c{ID_OMEN}.lua": tester_spell,
                f"c{ID_ESON}.lua": eson_lua,
                f"c{ID_APOCALYPSE}.lua": apoc_stub,
                f"c{ID_SHIP}.lua": ship_stub,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_ESON, ID_OMEN, NECROFACE],
            extra_placements=[
                Placement(DARK_MAGICIAN, 0, LOCATION_MZONE, 0, POS_FACEUP_ATTACK),
                Placement(BEWD, 0, LOCATION_MZONE, 1, POS_FACEUP_ATTACK),
                Placement(ID_APOCALYPSE, 0, LOCATION_MZONE, 2, POS_FACEUP_ATTACK),
                Placement(ID_SHIP, 0, LOCATION_SZONE, 5, POS_FACEUP),
            ],
        )
        r = DuelRunner(cfg)
        step = 0

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal step
            if msg["msg"] == "SELECT_IDLECMD":
                if step == 0:
                    step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON))
                if step == 1:
                    step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if step == 2:
                    step = 3
                    return rr.encode_idle_summon(next(i for i, s_c in enumerate(msg["summonable"]) if s_c["code"] == NECROFACE))
                return rr.encode_idle_to_ep()
            return None

        r.run(pol, max_steps=80, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertEqual(r.logs_errors(), [])

        rem = {c["code"]: c for c in r.query_location(0, LOCATION_REMOVED, flags=QUERY_CODE | QUERY_POSITION | QUERY_IS_PUBLIC)}
        deck = [c["code"] for c in r.query_location(0, LOCATION_DECK)]
        # DM and SHIP were sealed -> stayed in LOCATION_REMOVED face-down despite Necroface!
        self.assertIn(DARK_MAGICIAN, rem)
        self.assertFalse(rem[DARK_MAGICIAN]["is_public"])
        self.assertIn(ID_SHIP, rem)
        self.assertFalse(rem[ID_SHIP]["is_public"])
        # BEWD (ordinary fd) and Apocalypse (redirected to face-up banishment!) were shuffled back by Necroface!
        self.assertNotIn(BEWD, rem)
        self.assertIn(BEWD, deck)
        self.assertNotIn(ID_APOCALYPSE, rem)
        self.assertIn(ID_APOCALYPSE, deck)
        r.close()

        # Verify Eson's own Seal on opponent's face-up Apocalypse banishes it face-down (exception applies!)
        cfg_es = self._cfg(
            inline_scripts={
                f"c{ID_ESON}.lua": eson_lua,
                f"c{ID_APOCALYPSE}.lua": apoc_stub,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_ESON],
            extra_placements=[Placement(ID_APOCALYPSE, 1, LOCATION_MZONE, 0, POS_FACEUP_ATTACK)],
        )
        res = DuelRunner(cfg_es)
        es_step = 0
        def pol_es(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal es_step
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if es_step == 0:
                    es_step = 1
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON and a["description"] == 1))
                if es_step == 1:
                    es_step = 2
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_ESON and a["description"] == 2))
                return rr.encode_idle_to_ep()
            return None
        res.run(pol_es, max_steps=40, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        p1_rem = {c["code"]: c for c in res.query_location(1, LOCATION_REMOVED, flags=QUERY_CODE | QUERY_IS_PUBLIC)}
        res.close()
        self.assertIn(ID_APOCALYPSE, p1_rem)
        self.assertFalse(p1_rem[ID_APOCALYPSE]["is_public"], "Eson's own Seal must banish Apocalypse face-down")

    def test_intervention_budget_mirror_dedup_and_duel_reset(self) -> None:
        # Test shared intervention limit (consumed on negation, independent per player)
        # and non-stacking mirror deduplication (turn player copy takes priority)
        interv_lua = """
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetDescription(1)
    e1:SetType(EFFECT_TYPE_ACTIVATE)
    e1:SetCode(EVENT_FREE_CHAIN)
    e1:SetCost(function(e,tp,eg,ep,ev,re,r,rp,chk)
        if chk==0 then return ROES.CanUseIntervention(tp) end
        ROES.MarkInterventionUsed(tp)
    end)
    e1:SetOperation(function(e,tp) end)
    c:RegisterEffect(e1)
end
"""
        mirror_lua = """
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
    local e1=Effect.CreateEffect(c)
    e1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
    e1:SetCode(EVENT_PHASE+PHASE_STANDBY)
    e1:SetRange(LOCATION_SZONE)
    e1:SetCountLimit(1)
    e1:SetCondition(function(e,tp)
        return ROES.IsPrimaryNonStackingCopy(e:GetHandler())
    end)
    e1:SetOperation(function(e,tp)
        Duel.Damage(1-tp, 250, REASON_EFFECT)
    end)
    c:RegisterEffect(e1)
end
"""
        cfg = self._cfg(
            inline_scripts={
                f"c{ID_OMEN}.lua": interv_lua,
                f"c{ID_WAR}.lua": mirror_lua,
            },
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN, ID_OMEN],
            extra_placements=[
                Placement(SOLEMN_JUDGMENT, 1, LOCATION_SZONE, 0, POS_FACEDOWN_DEFENSE),
                Placement(ID_WAR, 0, LOCATION_SZONE, 1, POS_FACEUP),
                Placement(ID_WAR, 1, LOCATION_SZONE, 1, POS_FACEUP),
            ],
        )
        r = DuelRunner(cfg)
        used_first = False
        negated = False
        second_blocked = None
        turn = 0

        def pol(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal used_first, negated, second_blocked
            if msg["msg"] == "SELECT_IDLECMD" and msg["player"] == 0:
                if not used_first:
                    used_first = True
                    return rr.encode_idle_activate(next(i for i, a in enumerate(msg["activatable"]) if a["code"] == ID_OMEN))
                if second_blocked is None:
                    second_blocked = not any(a["code"] == ID_OMEN for a in msg["activatable"])
                return rr.encode_idle_to_ep()
            if msg["msg"] == "SELECT_CHAIN" and used_first and not negated:
                sj = [i for i, c in enumerate(msg["chains"]) if c["code"] == SOLEMN_JUDGMENT]
                if sj:
                    negated = True
                    return rr.encode_select_chain(sj[0])
                return rr.encode_pass_chain()
            return None

        def stop_t3(_r: DuelRunner, m: dict) -> bool:
            nonlocal turn
            if m["msg"] == "NEW_TURN":
                turn += 1
            return turn == 3

        tr = r.run(pol, max_steps=100, stop_when=stop_t3)
        self.assertEqual(r.logs_errors(), [])
        self.assertTrue(negated)
        self.assertTrue(second_blocked, "Shared intervention budget must be consumed even when activation is negated")
        # Turn 1 had no Standby trigger?Wait: Turn 1 Standby ran before Turn 1 Main Phase -> P0 (turn player) dealt 250 to P1 ONLY once!
        # Turn 2 Standby -> P1 (turn player) dealt 250 to P0 ONLY once!
        dmgs = [(e["player"], e["amount"]) for e in tr["events"] if e["msg"] == "DAMAGE"]
        self.assertEqual(dmgs, [(1, 250), (0, 250)])
        r.close()

        # Verify duel-state reset: fresh duel with 1 Omen in hand MUST allow activation
        cfg2 = self._cfg(
            inline_scripts={f"c{ID_OMEN}.lua": interv_lua},
            p0_deck=[DARK_MAGICIAN] * 5,
            p1_deck=[DARK_MAGICIAN] * 5,
            p0_hand=[ID_OMEN],
        )
        r2 = DuelRunner(cfg2)
        can_use_fresh = None
        def pol2(rr: DuelRunner, msg: dict) -> bytes | None:
            nonlocal can_use_fresh
            if msg["msg"] == "SELECT_IDLECMD" and can_use_fresh is None:
                can_use_fresh = any(a["code"] == ID_OMEN for a in msg["activatable"])
                return rr.encode_idle_to_ep()
            return None
        r2.run(pol2, max_steps=20, stop_when=lambda _r, m: m["msg"] == "NEW_TURN" and m["player"] == 1)
        self.assertTrue(can_use_fresh)
        r2.close()


if __name__ == "__main__":
    unittest.main()
