-- SHIP (ROES-EN004)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
s._rep_saved=s._rep_saved or {}

function s.initial_effect(c)
	-- Activate (first time in Duel by player requires Sealing 1 face-up non-Nur monster)
	local e1=Effect.CreateEffect(c)
	e1:SetDescription(aux.Stringid(id,0))
	e1:SetCategory(CATEGORY_TOEXTRA)
	e1:SetType(EFFECT_TYPE_ACTIVATE)
	e1:SetCode(EVENT_FREE_CHAIN)
	e1:SetCost(s.actcost)
	e1:SetOperation(s.actop)
	c:RegisterEffect(e1)
	-- Soft OPT: add 1 "Apocalypse" from your Deck to your hand
	local e2=Effect.CreateEffect(c)
	e2:SetDescription(aux.Stringid(id,1))
	e2:SetCategory(CATEGORY_TOHAND+CATEGORY_SEARCH)
	e2:SetType(EFFECT_TYPE_IGNITION)
	e2:SetRange(LOCATION_FZONE)
	e2:SetCountLimit(1)
	e2:SetTarget(s.thtg)
	e2:SetOperation(s.thop)
	c:RegisterEffect(e2)
	-- Evolution (shared 1/turn intervention budget with Eson's judgment): Destroy or Seal
	local e3=Effect.CreateEffect(c)
	e3:SetDescription(aux.Stringid(id,2))
	e3:SetCategory(CATEGORY_DESTROY+CATEGORY_REMOVE+CATEGORY_SPECIAL_SUMMON)
	e3:SetType(EFFECT_TYPE_IGNITION)
	e3:SetRange(LOCATION_FZONE)
	e3:SetCondition(s.evocon)
	e3:SetCost(s.evocost)
	e3:SetTarget(s.evotg)
	e3:SetOperation(s.evoop)
	c:RegisterEffect(e3)
	-- Destruction replacement when 2+ qualifying Mantles and/or bearers would be destroyed by an effect
	local e4=Effect.CreateEffect(c)
	e4:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e4:SetCode(EFFECT_DESTROY_REPLACE)
	e4:SetRange(LOCATION_FZONE)
	e4:SetTarget(s.reptg)
	e4:SetValue(s.repval)
	e4:SetOperation(s.repop)
	c:RegisterEffect(e4)
end

function s.cost_seal_filter(c,tp)
	if not c:IsFaceup() or c:IsCode(ID_EN_SABAH_NUR) then
		return false
	end
	if c:IsCode(ID_APOCALYPSE) and ROES.HasFaceupEsonInExtra() then
		return false
	end
	return c:IsAbleToRemoveAsCost(POS_FACEDOWN)
end

function s.actcost(e,tp,eg,ep,ev,re,r,rp,chk)
	local paid=Duel.GetFlagEffect(tp,ROES.FLAG_SHIP_PAID)>0
	if chk==0 then
		if paid then return true end
		return Duel.IsExistingMatchingCard(s.cost_seal_filter,tp,LOCATION_MZONE,0,1,nil,tp)
	end
	if not paid then
		Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)
		local g=Duel.SelectMatchingCard(tp,s.cost_seal_filter,tp,LOCATION_MZONE,0,1,1,nil,tp)
		if #g>0 then
			local sealed=ROES.Seal(g,REASON_COST,e,tp,{sealing_ship=true})
			if #sealed>0 then
				Duel.RegisterFlagEffect(tp,ROES.FLAG_SHIP_PAID,0,0,1)
			end
		end
	end
end

function s.eson_place_filter(c)
	if not c:IsCode(ID_ESON_THE_SEARCHER) then return false end
	if c:IsLocation(LOCATION_REMOVED) and c:IsFacedown() then return false end
	return true
end

function s.actop(e,tp,eg,ep,ev,re,r,rp)
	if ROES.HasFaceupEsonInExtra() then return end
	local g=Duel.GetMatchingGroup(s.eson_place_filter,tp,LOCATION_DECK|LOCATION_GRAVE|LOCATION_REMOVED,0,nil)
	if #g>0 and Duel.SelectYesNo(tp,aux.Stringid(id,0)) then
		Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_TODECK)
		local sg=g:Select(tp,1,1,nil)
		ROES.PlaceTranscendentExtra(sg,REASON_EFFECT)
	end
end

function s.thfilter(c)
	return c:IsCode(ID_APOCALYPSE) and c:IsAbleToHand()
end

function s.thtg(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then return Duel.IsExistingMatchingCard(s.thfilter,tp,LOCATION_DECK,0,1,nil) end
	Duel.SetOperationInfo(0,CATEGORY_TOHAND,nil,1,tp,LOCATION_DECK)
end

function s.thop(e,tp,eg,ep,ev,re,r,rp)
	Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)
	local g=Duel.SelectMatchingCard(tp,s.thfilter,tp,LOCATION_DECK,0,1,1,nil)
	if #g>0 then
		Duel.SendtoHand(g,nil,REASON_EFFECT)
		Duel.ConfirmCards(1-tp,g)
	end
end

function s.orig_atk(c)
	return math.max(0,c:GetTextAttack())
end

function s.sp_higher_filter(sc,mc,e,tp)
	if sc:IsLocation(LOCATION_REMOVED) and sc:IsFacedown() then return false end
	return s.orig_atk(sc)>s.orig_atk(mc) and sc:IsCanBeSpecialSummoned(e,0,tp,false,false)
end

function s.dest_filter(mc,e,tp)
	return mc:IsFaceup() and mc:IsDestructable(e)
		and Duel.GetMZoneCount(tp,mc)>0
		and Duel.IsExistingMatchingCard(s.sp_higher_filter,tp,LOCATION_HAND,0,1,nil,mc,e,tp)
end

function s.seal_filter(mc,e,tp,must_nur)
	if not mc:IsFaceup() or not mc:IsAbleToRemove(tp,POS_FACEDOWN) then return false end
	if must_nur and not ROES.IsNurPrepared(mc) then return false end
	if mc:IsCode(ID_APOCALYPSE) and ROES.HasFaceupEsonInExtra() then return false end
	return Duel.GetMZoneCount(tp,mc)>0
		and Duel.IsExistingMatchingCard(s.sp_higher_filter,tp,LOCATION_GRAVE|LOCATION_REMOVED,0,1,nil,mc,e,tp)
end

function s.evocon(e,tp,eg,ep,ev,re,r,rp)
	if not ROES.CanUseIntervention(tp) then return false end
	return ROES.ControlsFaceup(tp,ID_APOCALYPSE) or ROES.HasPreparedNurWithShip(tp)
end

function s.evocost(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then return true end
	ROES.MarkInterventionUsed(tp)
end

function s.evotg(e,tp,eg,ep,ev,re,r,rp,chk)
	local has_apoc=ROES.ControlsFaceup(tp,ID_APOCALYPSE)
	local must_nur=not has_apoc
	local can_des=has_apoc and Duel.IsExistingMatchingCard(s.dest_filter,tp,LOCATION_MZONE,0,1,nil,e,tp)
	local can_seal=(has_apoc or ROES.HasPreparedNurWithShip(tp))
		and Duel.IsExistingMatchingCard(s.seal_filter,tp,LOCATION_MZONE,0,1,nil,e,tp,must_nur)
	if chk==0 then
		return can_des or can_seal
	end
	local op
	if can_des and can_seal then
		op=Duel.SelectOption(tp,aux.Stringid(id,3),aux.Stringid(id,4))
	elseif can_des then
		op=0
	else
		op=1
	end
	e:SetLabel(op+(must_nur and 2 or 0))
	if op==0 then
		Duel.SetOperationInfo(0,CATEGORY_DESTROY,nil,1,tp,LOCATION_MZONE)
		Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,1,tp,LOCATION_HAND)
	else
		Duel.SetOperationInfo(0,CATEGORY_REMOVE,nil,1,tp,LOCATION_MZONE)
		Duel.SetOperationInfo(0,CATEGORY_SPECIAL_SUMMON,nil,1,tp,LOCATION_GRAVE|LOCATION_REMOVED)
	end
end

function s.evoop(e,tp,eg,ep,ev,re,r,rp)
	local packed=e:GetLabel()
	local op=packed%2
	local must_nur=(packed>=2)
	if op==0 then
		if not ROES.ControlsFaceup(tp,ID_APOCALYPSE) then return end
		local g=Duel.GetMatchingGroup(s.dest_filter,tp,LOCATION_MZONE,0,nil,e,tp)
		if #g==0 then return end
		Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_DESTROY)
		local tc=g:Select(tp,1,1,nil):GetFirst()
		if Duel.Destroy(tc,REASON_EFFECT)>0 and Duel.GetLocationCount(tp,LOCATION_MZONE)>0 then
			local sg=Duel.GetMatchingGroup(s.sp_higher_filter,tp,LOCATION_HAND,0,nil,tc,e,tp)
			if #sg>0 then
				Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)
				local sc=sg:Select(tp,1,1,nil)
				Duel.SpecialSummon(sc,0,tp,tp,false,false,POS_FACEUP)
			end
		end
	else
		local g=Duel.GetMatchingGroup(s.seal_filter,tp,LOCATION_MZONE,0,nil,e,tp,must_nur)
		if #g==0 then return end
		Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)
		local tc=g:Select(tp,1,1,nil):GetFirst()
		local nur_prep=ROES.IsNurPrepared(tc)
		local sealed=ROES.Seal(tc,REASON_EFFECT,e,tp,{sealing_ship=true})
		if #sealed>0 then
			local s_tc=sealed:GetFirst()
			if Duel.GetLocationCount(tp,LOCATION_MZONE)>0 then
				local sg=Duel.GetMatchingGroup(s.sp_higher_filter,tp,LOCATION_GRAVE|LOCATION_REMOVED,0,nil,s_tc,e,tp)
				if #sg>0 then
					Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_SPSUMMON)
					local sc=sg:Select(tp,1,1,nil)
					Duel.SpecialSummon(sc,0,tp,tp,false,false,POS_FACEUP)
				end
			end
			if nur_prep then
				ROES.ResolveAscensions({[tp]=true},e)
			end
		end
	end
end

function s.rep_qualify(tc,e,tp)
	if tc==e:GetHandler() or not tc:IsControler(tp) or not tc:IsOnField() or tc:IsFacedown() or tc:IsReason(REASON_REPLACE) then
		return false
	end
	if not (ROES.IsApocalypticMantle(tc) or (tc:IsLocation(LOCATION_MZONE) and ROES.HasOtherMantle(tc,nil))) then
		return false
	end
	return not tc:IsImmuneToEffect(e)
end

function s.reptg(e,tp,eg,ep,ev,re,r,rp,chk)
	local h=e:GetHandler()
	if chk==0 then
		s._rep_saved[h]=nil
		return (r&REASON_EFFECT)~=0 and eg:FilterCount(s.rep_qualify,nil,e,tp)>=2
	end
	local qg=eg:Filter(s.rep_qualify,nil,e,tp)
	if #qg<2 then return false end
	Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_DESTROY)
	local stay=qg:Select(tp,1,1,nil):GetFirst()
	local saved={}
	for tc in aux.Next(qg) do
		if tc~=stay then
			saved[tc]=true
		end
	end
	s._rep_saved[h]=saved
	return true
end

function s.repval(e,c)
	local saved=s._rep_saved[e:GetHandler()]
	return saved~=nil and saved[c]==true
end

function s.repop(e,tp,eg,ep,ev,re,r,rp)
	-- Replacement cancels destruction of the non-chosen cards; the 1 chosen card remains in eg.
end
