-- Shared core mechanics library for Rocks of the Eternal Shore (ROES)
Duel.LoadScript("roes_constants.lua")

ROES = ROES or {}

-- Private Duel / Card flag IDs (no CLIENT_HINT on sealed cards -> zero identity leak)
ROES.FLAG_SEALED            = 99049001
ROES.FLAG_INTERVENTION_USED = 99049002
ROES.FLAG_NUR_PREPARED      = 99049003
ROES.FLAG_SHIP_PAID         = 99049004
ROES.FLAG_APOC_SUMMONED     = 99049005
ROES.FLAG_UNDYING_TURN      = 99049006
ROES.FLAG_DEATH_DOOMED      = 99049007

function ROES.IsApocalypticMantle(c)
	return c and c:IsSetCard(SETCODE_APOCALYPTIC) and c:IsSetCard(SETCODE_MANTLE)
end

function ROES.ControlsFaceup(tp, code)
	return Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsCode, code), tp, LOCATION_ONFIELD, 0, 1, nil)
end

function ROES.HasFaceupTranscendentInExtra(code)
	return Duel.IsExistingMatchingCard(aux.FaceupFilter(Card.IsCode, code), 0, LOCATION_EXTRA, LOCATION_EXTRA, 1, nil)
end

function ROES.HasFaceupEsonInExtra()
	return ROES.HasFaceupTranscendentInExtra(ID_ESON_THE_SEARCHER)
end

function ROES.IsSealed(c)
	return c and c:IsLocation(LOCATION_REMOVED) and c:IsFacedown() and c:GetFlagEffect(ROES.FLAG_SEALED) > 0
end

function ROES.ToGroup(target)
	local g = Group.CreateGroup()
	if not target then
		return g
	end
	if target.GetCode then
		g:AddCard(target)
	else
		g:Merge(target)
	end
	return g
end

-- Seal card(s): banish face-down and lock in banishment for the rest of the Duel.
-- opts: { by_eson = bool, sealing_ship = bool }
function ROES.Seal(target, reason, e, tp, opts)
	opts = opts or {}
	local g = ROES.ToGroup(target)
	if #g == 0 then
		return g
	end

	local prev_ctx = ROES._seal_ctx
	ROES._seal_ctx = {
		active = true,
		by_eson = opts.by_eson or (e ~= nil and e:GetHandler() ~= nil and e:GetHandler():IsCode(ID_ESON_THE_SEARCHER)),
		sealing_ship = opts.sealing_ship or false,
	}
	Duel.Remove(g, POS_FACEDOWN, reason or REASON_EFFECT)
	ROES._seal_ctx = prev_ctx

	local operated = Duel.GetOperatedGroup()
	local sealed = Group.CreateGroup()
	local props = EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE | EFFECT_FLAG_IGNORE_IMMUNE | EFFECT_FLAG_SET_AVAILABLE
	local reset = RESET_EVENT | RESET_TOFIELD | RESET_TOGRAVE | RESET_TOHAND | RESET_TODECK
	for sc in aux.Next(operated) do
		-- Only cards actually banished face-down are sealed (face-up redirection is NOT a Seal)
		if sc:IsLocation(LOCATION_REMOVED) and sc:IsFacedown() then
			sealed:AddCard(sc)
			if sc:GetFlagEffect(ROES.FLAG_SEALED) == 0 then
				sc:RegisterFlagEffect(ROES.FLAG_SEALED, 0, 0, 1)
				for _, eff_code in ipairs({
					EFFECT_CANNOT_TO_HAND,
					EFFECT_CANNOT_TO_DECK,
					EFFECT_CANNOT_TO_GRAVE,
					EFFECT_CANNOT_REMOVE,
					EFFECT_CANNOT_SPECIAL_SUMMON,
				}) do
					local ef = Effect.CreateEffect(sc)
					ef:SetType(EFFECT_TYPE_SINGLE)
					ef:SetProperty(props)
					ef:SetCode(eff_code)
					ef:SetValue(1)
					ef:SetReset(reset)
					sc:RegisterEffect(ef, true)
				end
			end
		end
	end
	return sealed
end

-- Eson continuous protection: face-up "Apocalypse" and "SHIP" are banished face-up instead of face-down,
-- except by Eson or to seal "SHIP".
function ROES.RegisterEsonBanishRedirect(c)
	local e1 = Effect.CreateEffect(c)
	e1:SetType(EFFECT_TYPE_FIELD)
	e1:SetProperty(EFFECT_FLAG_SET_AVAILABLE | EFFECT_FLAG_IGNORE_IMMUNE | EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE)
	e1:SetCode(EFFECT_LEAVE_FIELD_REDIRECT)
	e1:SetRange(LOCATION_EXTRA)
	e1:SetTargetRange(LOCATION_ONFIELD, LOCATION_ONFIELD)
	e1:SetCondition(function(e)
		return e:GetHandler():IsFaceup()
	end)
	e1:SetTarget(function(e, tc)
		return tc:IsFaceup() and (tc:IsCode(ID_APOCALYPSE) or tc:IsCode(ID_SHIP))
	end)
	e1:SetValue(function(e, tc, reason)
		if tc:GetDestination() ~= LOCATION_REMOVED then
			return 0
		end
		local re = tc:GetReasonEffect()
		if re and re:GetHandler() and re:GetHandler():IsCode(ID_ESON_THE_SEARCHER) then
			return 0
		end
		if ROES._seal_ctx then
			if ROES._seal_ctx.by_eson then
				return 0
			end
			if tc:IsCode(ID_SHIP) and ROES._seal_ctx.sealing_ship then
				return 0
			end
		end
		return LOCATION_REMOVED
	end)
	c:RegisterEffect(e1)
	return e1
end

-- Transcendent monster restrictions (cannot be Summoned/Normal Set, locked in face-up Extra Deck, max 1 face-up across both Extra Decks)
function ROES.RegisterTranscendent(c)
	c:EnableUnsummonable()
	local e_ns = Effect.CreateEffect(c)
	e_ns:SetType(EFFECT_TYPE_SINGLE)
	e_ns:SetProperty(EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE)
	e_ns:SetCode(EFFECT_CANNOT_SPECIAL_SUMMON)
	c:RegisterEffect(e_ns)

	local lock_props = EFFECT_FLAG_SINGLE_RANGE | EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE | EFFECT_FLAG_IGNORE_IMMUNE
	for _, eff_code in ipairs({
		EFFECT_CANNOT_TO_HAND,
		EFFECT_CANNOT_TO_DECK,
		EFFECT_CANNOT_TO_GRAVE,
		EFFECT_CANNOT_REMOVE,
	}) do
		local el = Effect.CreateEffect(c)
		el:SetType(EFFECT_TYPE_SINGLE)
		el:SetProperty(lock_props)
		el:SetRange(LOCATION_EXTRA)
		el:SetCode(eff_code)
		el:SetCondition(function(e)
			return e:GetHandler():IsFaceup()
		end)
		el:SetValue(1)
		c:RegisterEffect(el)
	end

	-- Field -> GY fallback when another copy of this Transcendent name is already face-up in either Extra Deck
	local ered = Effect.CreateEffect(c)
	ered:SetType(EFFECT_TYPE_SINGLE)
	ered:SetProperty(EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE | EFFECT_FLAG_IGNORE_IMMUNE)
	ered:SetCode(EFFECT_CANNOT_TO_DECK)
	ered:SetCondition(function(e)
		local h = e:GetHandler()
		return h:IsOnField() and Duel.IsExistingMatchingCard(function(tc, selfc)
			return tc ~= selfc and tc:IsFaceup() and tc:IsCode(selfc:GetCode())
		end, 0, LOCATION_EXTRA, LOCATION_EXTRA, 1, h, h)
	end)
	ered:SetValue(1)
	c:RegisterEffect(ered)
end

-- Place eligible Transcendent card(s) face-up into owner's Extra Deck with turn-player priority.
function ROES.PlaceTranscendentExtra(targets, reason)
	local g = ROES.ToGroup(targets)
	if #g == 0 then
		return 0
	end
	local turnp = Duel.GetTurnPlayer()
	local total = 0
	for _, p in ipairs({ turnp, 1 - turnp }) do
		local pg = g:Filter(Card.IsOwner, nil, p)
		if #pg > 0 then
			local code = pg:GetFirst():GetCode()
			if not ROES.HasFaceupTranscendentInExtra(code) then
				local chosen = pg
				if #pg > 1 then
					Duel.Hint(HINT_SELECTMSG, p, HINTMSG_TODECK)
					chosen = pg:Select(p, 1, 1, nil)
				end
				total = total + Duel.SendtoExtraP(chosen, p, reason or REASON_EFFECT)
			end
		end
	end
	return total
end

-- Shared intervention limit across Eson's judgment and SHIP's destroy/seal evolution modes
function ROES.CanUseIntervention(tp)
	return Duel.GetFlagEffect(tp, ROES.FLAG_INTERVENTION_USED) == 0
end

function ROES.MarkInterventionUsed(tp)
	Duel.RegisterFlagEffect(tp, ROES.FLAG_INTERVENTION_USED, RESET_PHASE | PHASE_END, 0, 1)
end

-- Non-stacking mirror deduplication (turn player's active copy supplies the effect for the event)
function ROES.GetPrimaryNonStackingCopy(code)
	local turnp = Duel.GetTurnPlayer()
	for _, p in ipairs({ turnp, 1 - turnp }) do
		local g = Duel.GetMatchingGroup(function(tc)
			return tc:IsFaceup() and tc:IsCode(code) and not tc:IsDisabled()
		end, p, LOCATION_SZONE, 0, nil)
		if #g > 0 then
			-- Deterministic lowest-sequence copy
			local best = g:GetFirst()
			for tc in aux.Next(g) do
				if tc:GetSequence() < best:GetSequence() then
					best = tc
				end
			end
			return best
		end
	end
	return nil
end

function ROES.IsPrimaryNonStackingCopy(c)
	if not c or not c:IsFaceup() or c:IsDisabled() then
		return false
	end
	return ROES.GetPrimaryNonStackingCopy(c:GetCode()) == c
end

-- Per-player Apocalypse prior-Summon history (for Omen of Apocalypse)
function ROES.RecordApocalypseSummoned(tp)
	if Duel.GetFlagEffect(tp, ROES.FLAG_APOC_SUMMONED) == 0 then
		Duel.RegisterFlagEffect(tp, ROES.FLAG_APOC_SUMMONED, 0, 0, 1)
	end
end

function ROES.HasSummonedApocalypse(tp)
	return Duel.GetFlagEffect(tp, ROES.FLAG_APOC_SUMMONED) > 0
end

function ROES.RegisterAttackPositionOnly(c)
	local emset = Effect.CreateEffect(c)
	emset:SetType(EFFECT_TYPE_FIELD)
	emset:SetProperty(EFFECT_FLAG_PLAYER_TARGET | EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE)
	emset:SetCode(EFFECT_CANNOT_MSET)
	emset:SetRange(LOCATION_HAND)
	emset:SetTargetRange(1, 1)
	emset:SetTarget(function(e, tc)
		return tc == e:GetHandler()
	end)
	c:RegisterEffect(emset)

	local epos = Effect.CreateEffect(c)
	epos:SetType(EFFECT_TYPE_SINGLE)
	epos:SetProperty(EFFECT_FLAG_SINGLE_RANGE | EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE)
	epos:SetRange(LOCATION_MZONE)
	epos:SetCode(EFFECT_CANNOT_CHANGE_POSITION)
	c:RegisterEffect(epos)

	local etset = epos:Clone()
	etset:SetCode(EFFECT_CANNOT_TURN_SET)
	c:RegisterEffect(etset)

	local epchange = epos:Clone()
	epchange:SetCode(EFFECT_CANNOT_CHANGE_POS_E)
	epchange:SetValue(POS_DEFENSE)
	c:RegisterEffect(epchange)

	local eforce = Effect.CreateEffect(c)
	eforce:SetType(EFFECT_TYPE_FIELD)
	eforce:SetProperty(EFFECT_FLAG_PLAYER_TARGET | EFFECT_FLAG_CANNOT_DISABLE | EFFECT_FLAG_UNCOPYABLE)
	eforce:SetCode(EFFECT_FORCE_SPSUMMON_POSITION)
	eforce:SetTargetRange(1, 1)
	eforce:SetTarget(function(e, tc)
		return tc == e:GetHandler()
	end)
	eforce:SetValue(POS_FACEUP_ATTACK)
	Duel.RegisterEffect(eforce, 0)
end

-- Ascension helpers (En Sabah Nur <-> Eson / SHIP)
function ROES.PrepareNur(c, tp)
	if c and c:IsFaceup() and c:IsCode(ID_EN_SABAH_NUR) then
		c:RegisterFlagEffect(ROES.FLAG_NUR_PREPARED, RESET_EVENT | RESETS_STANDARD | RESET_PHASE | PHASE_END, EFFECT_FLAG_CLIENT_HINT, 1, 0, aux.Stringid(ID_EN_SABAH_NUR, 6))
	end
end

function ROES.IsNurPrepared(c)
	return c and c:IsLocation(LOCATION_MZONE) and c:IsFaceup() and c:IsCode(ID_EN_SABAH_NUR) and c:GetFlagEffect(ROES.FLAG_NUR_PREPARED) > 0
end

function ROES.HasPreparedNurWithShip(tp)
	return ROES.ControlsFaceup(tp, ID_SHIP)
		and Duel.IsExistingMatchingCard(ROES.IsNurPrepared, tp, LOCATION_MZONE, 0, 1, nil)
end

function ROES.AscendFilter(c, e, tp)
	return c:IsCode(ID_APOCALYPSE) and c:IsCanBeSpecialSummoned(e, 0, tp, true, false, POS_FACEUP_ATTACK)
end

function ROES.CanResolveAscension(p, e)
	if not ROES.ControlsFaceup(p, ID_SHIP) then
		return false
	end
	if Duel.GetLocationCount(p, LOCATION_MZONE) <= 0 then
		return false
	end
	return Duel.IsExistingMatchingCard(ROES.AscendFilter, p, LOCATION_HAND, 0, 1, nil, e, p)
end

function ROES.ResolveAscensions(asc_players, e)
	local turnp = Duel.GetTurnPlayer()
	for _, p in ipairs({ turnp, 1 - turnp }) do
		if asc_players[p] and ROES.CanResolveAscension(p, e) then
			if Duel.SelectYesNo(p, aux.Stringid(ID_EN_SABAH_NUR, 5)) then
				Duel.Hint(HINT_SELECTMSG, p, HINTMSG_SPSUMMON)
				local sg = Duel.SelectMatchingCard(p, ROES.AscendFilter, p, LOCATION_HAND, 0, 1, 1, nil, e, p)
				if #sg > 0 and Duel.SpecialSummon(sg, 0, p, p, true, false, POS_FACEUP_ATTACK) > 0 then
					ROES.RecordApocalypseSummoned(p)
				end
			end
		end
	end
end

return ROES
