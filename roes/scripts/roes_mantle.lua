-- Shared Undying and Mantle mechanics for Rocks of the Eternal Shore (ROES)
Duel.LoadScript("roes_lib.lua")

ROES = ROES or {}

function ROES.IsValidUndyingZone(c)
	return c ~= nil and (c:IsLocation(LOCATION_GRAVE) or (c:IsLocation(LOCATION_REMOVED) and c:IsFaceup()))
end

-- Register Undying return timing:
-- When this face-up monster leaves the field for the GY or face-up banishment, schedule its non-Chain
-- Special Summon during the Standby Phase `delay_turns` turns later (default 2 = turn after next).
function ROES.RegisterUndying(c, delay_turns, unnegatable)
	delay_turns = delay_turns or 2
	if unnegatable == nil then
		unnegatable = true
	end

	local e1 = Effect.CreateEffect(c)
	e1:SetDescription(aux.Stringid(c:GetOriginalCode(), 1))
	e1:SetCategory(CATEGORY_SPECIAL_SUMMON)
	e1:SetType(EFFECT_TYPE_SINGLE + EFFECT_TYPE_TRIGGER_F)
	e1:SetCode(EVENT_LEAVE_FIELD)
	local props = EFFECT_FLAG_DAMAGE_STEP
	if unnegatable then
		props = props | EFFECT_FLAG_CANNOT_INACTIVATE | EFFECT_FLAG_CANNOT_NEGATE | EFFECT_FLAG_CANNOT_DISABLE
	end
	e1:SetProperty(props)
	e1:SetCondition(function(e, tp, eg, ep, ev, re, r, rp)
		local h = e:GetHandler()
		return h:IsPreviousLocation(LOCATION_ONFIELD)
			and h:IsPreviousPosition(POS_FACEUP)
			and ROES.IsValidUndyingZone(h)
	end)
	e1:SetTarget(function(e, tp, eg, ep, ev, re, r, rp, chk)
		if chk == 0 then
			return true
		end
	end)
	e1:SetOperation(function(e, tp, eg, ep, ev, re, r, rp)
		local h = e:GetHandler()
		if not ROES.IsValidUndyingZone(h) then
			return
		end
		local target_turn = Duel.GetTurnCount() + delay_turns
		h:ResetFlagEffect(ROES.FLAG_UNDYING_TURN)
		h:RegisterFlagEffect(
			ROES.FLAG_UNDYING_TURN,
			RESET_EVENT | RESET_TOFIELD | RESET_TOHAND | RESET_TODECK | RESET_OVERLAY,
			0,
			1,
			target_turn
		)

		local active = true
		local e_ret, e_watch_adj, e_watch_rem

		local function cleanup()
			if not active then
				return
			end
			active = false
			h:ResetFlagEffect(ROES.FLAG_UNDYING_TURN)
			if e_ret then
				e_ret:Reset()
			end
			if e_watch_adj then
				e_watch_adj:Reset()
			end
			if e_watch_rem then
				e_watch_rem:Reset()
			end
		end

		local function check_continuity()
			if not active then
				return
			end
			if h:GetFlagEffectLabel(ROES.FLAG_UNDYING_TURN) ~= target_turn or not ROES.IsValidUndyingZone(h) then
				cleanup()
				return
			end
			local cur_turn = Duel.GetTurnCount()
			local cur_phase = Duel.GetCurrentPhase()
			if cur_turn > target_turn or (cur_turn == target_turn and cur_phase ~= PHASE_DRAW and cur_phase ~= PHASE_STANDBY) then
				cleanup()
			end
		end

		e_ret = Effect.CreateEffect(h)
		e_ret:SetType(EFFECT_TYPE_FIELD + EFFECT_TYPE_CONTINUOUS)
		e_ret:SetCode(EVENT_PHASE + PHASE_STANDBY)
		e_ret:SetCountLimit(1)
		if unnegatable then
			e_ret:SetProperty(EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE)
		end
		e_ret:SetCondition(function(ev_e, ev_tp, eg2, ep2, ev2, re2, r2, rp2)
			return active
				and Duel.GetTurnCount() == target_turn
				and h:GetFlagEffectLabel(ROES.FLAG_UNDYING_TURN) == target_turn
				and ROES.IsValidUndyingZone(h)
		end)
		e_ret:SetOperation(function(ev_e, ev_tp, eg2, ep2, ev2, re2, r2, rp2)
			local pos = h:IsCode(ID_APOCALYPSE) and POS_FACEUP_ATTACK or POS_FACEUP
			local can_sp = Duel.GetLocationCount(tp, LOCATION_MZONE) > 0
				and h:IsCanBeSpecialSummoned(ev_e, 0, tp, false, false, pos)
			cleanup()
			if can_sp then
				if Duel.SpecialSummon(h, 0, tp, tp, false, false, pos) > 0 and h:IsCode(ID_APOCALYPSE) then
					ROES.RecordApocalypseSummoned(tp)
				end
			end
		end)
		Duel.RegisterEffect(e_ret, tp)

		e_watch_adj = Effect.CreateEffect(h)
		e_watch_adj:SetType(EFFECT_TYPE_FIELD + EFFECT_TYPE_CONTINUOUS)
		e_watch_adj:SetCode(EVENT_ADJUST)
		e_watch_adj:SetOperation(function()
			check_continuity()
		end)
		Duel.RegisterEffect(e_watch_adj, tp)

		e_watch_rem = Effect.CreateEffect(h)
		e_watch_rem:SetType(EFFECT_TYPE_FIELD + EFFECT_TYPE_CONTINUOUS)
		e_watch_rem:SetCode(EVENT_REMOVE)
		e_watch_rem:SetOperation(function()
			check_continuity()
		end)
		Duel.RegisterEffect(e_watch_rem, tp)
	end)
	c:RegisterEffect(e1)
	return e1
end

-- Returns true if monster ec currently has a DIFFERENT face-up Apocalyptic Mantle equipped.
function ROES.HasOtherMantle(ec, self_c)
	if not ec then
		return false
	end
	local eqg = ec:GetEquipGroup()
	if not eqg then
		return false
	end
	for tc in aux.Next(eqg) do
		if tc ~= self_c and tc:IsFaceup() and ROES.IsApocalypticMantle(tc) then
			return true
		end
	end
	return false
end

-- Register inherited Mantle Equip Spell lifecycle and restrictions on c.
-- opts (optional):
--   extra_filter(tc, e, tp): additional target legality check
--   post_equip(c, tc, e, tp): hook invoked right after equipping succeeds
function ROES.RegisterMantle(c, opts)
	opts = opts or {}
	local id = c:GetOriginalCode()

	local function target_filter(tc, e, tp)
		if tc:IsCode(ID_APOCALYPSE) then
			return false
		end
		if not tc:IsCanBeSpecialSummoned(e, 0, tp, false, false, POS_FACEUP_ATTACK) then
			return false
		end
		if opts.extra_filter and not opts.extra_filter(tc, e, tp) then
			return false
		end
		return true
	end

	-- Base Equip Limit: never to Apocalypse, max 1 Mantle per monster, only to a face-up monster you control
	-- equipped by this card's own effect.
	local e_base_lim = Effect.CreateEffect(c)
	e_base_lim:SetType(EFFECT_TYPE_SINGLE)
	e_base_lim:SetProperty(EFFECT_FLAG_CANNOT_DISABLE)
	e_base_lim:SetCode(EFFECT_EQUIP_LIMIT)
	e_base_lim:SetValue(function(e, ec)
		local h = e:GetHandler()
		if not ec or ec:IsFacedown() or ec:IsCode(ID_APOCALYPSE) then
			return false
		end
		if not ec:IsControler(e:GetHandlerPlayer()) then
			return false
		end
		if ROES.HasOtherMantle(ec, h) then
			return false
		end
		if ROES._equipping_mantle == h and ROES._equipping_target == ec then
			return true
		end
		local eq_t = h:GetEquipTarget()
		return eq_t ~= nil and ec == eq_t
	end)
	c:RegisterEffect(e_base_lim)

	-- Card activation: only while you control "Apocalypse", target 1 monster in either GY, Special Summon in ATK and equip.
	local e1 = Effect.CreateEffect(c)
	e1:SetDescription(aux.Stringid(id, 0))
	e1:SetCategory(CATEGORY_SPECIAL_SUMMON)
	e1:SetType(EFFECT_TYPE_ACTIVATE)
	e1:SetCode(EVENT_FREE_CHAIN)
	e1:SetProperty(EFFECT_FLAG_CARD_TARGET)
	e1:SetCountLimit(1, id, EFFECT_COUNT_CODE_OATH)
	e1:SetCondition(function(e, tp, eg, ep, ev, re, r, rp)
		return ROES.ControlsFaceup(tp, ID_APOCALYPSE)
	end)
	e1:SetTarget(function(e, tp, eg, ep, ev, re, r, rp, chk, chkc)
		if chkc then
			return chkc:IsLocation(LOCATION_GRAVE) and target_filter(chkc, e, tp)
		end
		if chk == 0 then
			return Duel.GetLocationCount(tp, LOCATION_MZONE) > 0
				and Duel.IsExistingTarget(target_filter, tp, LOCATION_GRAVE, LOCATION_GRAVE, 1, nil, e, tp)
		end
		Duel.Hint(HINT_SELECTMSG, tp, HINTMSG_SPSUMMON)
		local g = Duel.SelectTarget(tp, target_filter, tp, LOCATION_GRAVE, LOCATION_GRAVE, 1, 1, nil, e, tp)
		Duel.SetOperationInfo(0, CATEGORY_SPECIAL_SUMMON, g, 1, 0, 0)
		Duel.SetOperationInfo(0, CATEGORY_EQUIP, e:GetHandler(), 1, 0, 0)
	end)
	e1:SetOperation(function(e, tp, eg, ep, ev, re, r, rp)
		if not ROES.ControlsFaceup(tp, ID_APOCALYPSE) then
			return
		end
		local h = e:GetHandler()
		local tc = Duel.GetFirstTarget()
		if not h:IsRelateToEffect(e) or not tc or not tc:IsRelateToEffect(e) or tc:IsCode(ID_APOCALYPSE) then
			return
		end
		if Duel.SpecialSummon(tc, 0, tp, tp, false, false, POS_FACEUP_ATTACK) == 0 then
			return
		end
		local prev_m, prev_t = ROES._equipping_mantle, ROES._equipping_target
		ROES._equipping_mantle = h
		ROES._equipping_target = tc
		local equipped = Duel.Equip(tp, h, tc)
		ROES._equipping_mantle = prev_m
		ROES._equipping_target = prev_t
		if equipped then
			local e_lim = Effect.CreateEffect(h)
			e_lim:SetType(EFFECT_TYPE_SINGLE)
			e_lim:SetProperty(EFFECT_FLAG_CANNOT_DISABLE)
			e_lim:SetCode(EFFECT_EQUIP_LIMIT)
			e_lim:SetReset(RESET_EVENT | RESETS_STANDARD)
			e_lim:SetLabelObject(tc)
			e_lim:SetValue(function(ev_e, ec)
				local lo = ev_e:GetLabelObject()
				return ec == lo
					and ec:IsFaceup()
					and ec:IsControler(ev_e:GetHandlerPlayer())
					and not ec:IsCode(ID_APOCALYPSE)
					and not ROES.HasOtherMantle(ec, ev_e:GetHandler())
			end)
			h:RegisterEffect(e_lim)
			if opts.post_equip then
				opts.post_equip(h, tc, e, tp)
			end
		end
	end)
	c:RegisterEffect(e1)

	-- Equipped monster cannot be used as material for a Summon, even if unaffected by card effects
	local mat_codes = {
		EFFECT_CANNOT_BE_MATERIAL,
		EFFECT_CANNOT_BE_FUSION_MATERIAL,
		EFFECT_CANNOT_BE_SYNCHRO_MATERIAL,
		EFFECT_CANNOT_BE_XYZ_MATERIAL,
		EFFECT_CANNOT_BE_LINK_MATERIAL,
	}
	for _, code in ipairs(mat_codes) do
		local em = Effect.CreateEffect(c)
		em:SetType(EFFECT_TYPE_EQUIP)
		em:SetProperty(EFFECT_FLAG_IGNORE_IMMUNE | EFFECT_FLAG_CANNOT_DISABLE)
		em:SetCode(code)
		em:SetValue(1)
		c:RegisterEffect(em)
	end

	-- Bearer tether: if this card leaves the field while still connected to its face-up bearer, destroy bearer.
	-- If bearer was flipped face-down, Mantle is destroyed with REASON_LOST_TARGET so bearer survives.
	local et = Effect.CreateEffect(c)
	et:SetType(EFFECT_TYPE_SINGLE + EFFECT_TYPE_CONTINUOUS)
	et:SetProperty(EFFECT_FLAG_IGNORE_IMMUNE | EFFECT_FLAG_CANNOT_DISABLE)
	et:SetCode(EVENT_LEAVE_FIELD)
	et:SetCondition(function(e, tp, eg, ep, ev, re, r, rp)
		local h = e:GetHandler()
		local ec = h:GetEquipTarget()
		return ec ~= nil and ec:IsOnField() and ec:IsFaceup() and not h:IsReason(REASON_LOST_TARGET)
	end)
	et:SetOperation(function(e, tp, eg, ep, ev, re, r, rp)
		local h = e:GetHandler()
		local ec = h:GetEquipTarget()
		if ec and ec:IsOnField() and ec:IsFaceup() then
			Duel.Destroy(ec, REASON_EFFECT)
		end
	end)
	c:RegisterEffect(et)

	return e1
end

return ROES
