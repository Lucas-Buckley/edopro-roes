-- Eson the Searcher (ROES-EN003)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
	Pendulum.AddProcedure(c)
	ROES.RegisterTranscendent(c)
	ROES.RegisterEsonBanishRedirect(c)
	-- Pendulum Effect: place self face-up in Extra Deck, then optionally search 1 "SHIP"
	local ep=Effect.CreateEffect(c)
	ep:SetDescription(aux.Stringid(id,0))
	ep:SetCategory(CATEGORY_TOEXTRA+CATEGORY_TOHAND+CATEGORY_SEARCH)
	ep:SetType(EFFECT_TYPE_IGNITION)
	ep:SetRange(LOCATION_PZONE)
	ep:SetCountLimit(1)
	ep:SetCondition(s.pencon)
	ep:SetTarget(s.pentg)
	ep:SetOperation(s.penop)
	c:RegisterEffect(ep)
	-- Monster Effect 1: while either player controls "Apocalypse", monsters cannot be destroyed by battle with <= ATK
	local eb=Effect.CreateEffect(c)
	eb:SetType(EFFECT_TYPE_FIELD)
	eb:SetCode(EFFECT_INDESTRUCTABLE_BATTLE)
	eb:SetRange(LOCATION_EXTRA)
	eb:SetTargetRange(LOCATION_MZONE,LOCATION_MZONE)
	eb:SetCondition(s.indcon)
	eb:SetValue(s.indval)
	c:RegisterEffect(eb)
	-- Monster Effect 2: Judgment from face-up Extra Deck (either side, turn player activates)
	local ej=Effect.CreateEffect(c)
	ej:SetDescription(aux.Stringid(id,2))
	ej:SetCategory(CATEGORY_REMOVE+CATEGORY_SPECIAL_SUMMON)
	ej:SetType(EFFECT_TYPE_IGNITION)
	ej:SetProperty(EFFECT_FLAG_BOTH_SIDE)
	ej:SetRange(LOCATION_EXTRA)
	ej:SetCondition(s.judcon)
	ej:SetCost(s.judcost)
	ej:SetTarget(s.judtg)
	ej:SetOperation(s.judop)
	c:RegisterEffect(ej)
end

function s.pencon(e,tp,eg,ep,ev,re,r,rp)
	return not ROES.HasFaceupEsonInExtra()
end

function s.pentg(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then return not ROES.HasFaceupEsonInExtra() end
end

function s.ship_thfilter(c)
	return c:IsCode(ID_SHIP) and c:IsAbleToHand()
end

function s.penop(e,tp,eg,ep,ev,re,r,rp)
	if ROES.HasFaceupEsonInExtra() then return end
	local c=e:GetHandler()
	if c:IsRelateToEffect(e) and ROES.PlaceTranscendentExtra(c,REASON_EFFECT)>0 then
		local sg=Duel.GetMatchingGroup(s.ship_thfilter,tp,LOCATION_DECK,0,nil)
		if #sg>0 and Duel.SelectYesNo(tp,aux.Stringid(id,1)) then
			Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)
			local tg=sg:Select(tp,1,1,nil)
			Duel.SendtoHand(tg,nil,REASON_EFFECT)
			Duel.ConfirmCards(1-tp,tg)
		end
	end
end

function s.indcon(e)
	return e:GetHandler():IsFaceup() and (ROES.ControlsFaceup(0,ID_APOCALYPSE) or ROES.ControlsFaceup(1,ID_APOCALYPSE))
end

function s.indval(e,bc)
	local a=Duel.GetAttacker()
	local d=Duel.GetAttackTarget()
	if not a or not d then return false end
	if bc==a then
		return a:GetAttack()<=d:GetAttack()
	elseif bc==d then
		return d:GetAttack()<=a:GetAttack()
	end
	return false
end

function s.own_seal_filter(c,tp,must_nur)
	if must_nur then
		return ROES.IsNurPrepared(c) and c:IsAbleToRemove(tp,POS_FACEDOWN)
	end
	return c:IsFaceup() and c:IsAbleToRemove(tp,POS_FACEDOWN)
end

function s.opp_apoc_seal_filter(c,opp)
	if c:IsLocation(LOCATION_MZONE) then
		return c:IsFaceup() and (c:IsCode(ID_APOCALYPSE) or ROES.HasOtherMantle(c,nil)) and c:IsAbleToRemove(opp,POS_FACEDOWN)
	elseif c:IsLocation(LOCATION_HAND|LOCATION_GRAVE) then
		return ROES.IsApocalypticMantle(c) and c:IsAbleToRemove(opp,POS_FACEDOWN)
	end
	return false
end

function s.opp_seal_group(opp)
	if ROES.ControlsFaceup(opp,ID_APOCALYPSE) then
		return Duel.GetMatchingGroup(s.opp_apoc_seal_filter,opp,LOCATION_MZONE|LOCATION_HAND|LOCATION_GRAVE,0,nil,opp)
	end
	return Duel.GetMatchingGroup(Card.IsAbleToRemove,opp,LOCATION_MZONE,0,nil,opp,POS_FACEDOWN)
end

function s.judcon(e,tp,eg,ep,ev,re,r,rp)
	if not e:GetHandler():IsFaceup() or Duel.GetTurnPlayer()~=tp then
		return false
	end
	if not ROES.CanUseIntervention(tp) then
		return false
	end
	return ROES.ControlsFaceup(0,ID_APOCALYPSE) or ROES.ControlsFaceup(1,ID_APOCALYPSE) or ROES.HasPreparedNurWithShip(tp)
end

function s.judcost(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then return true end
	ROES.MarkInterventionUsed(tp)
end

function s.judtg(e,tp,eg,ep,ev,re,r,rp,chk)
	local has_apoc=ROES.ControlsFaceup(0,ID_APOCALYPSE) or ROES.ControlsFaceup(1,ID_APOCALYPSE)
	local must_nur=not has_apoc
	if chk==0 then
		if must_nur and not ROES.HasPreparedNurWithShip(tp) then
			return false
		end
		return Duel.IsExistingMatchingCard(s.own_seal_filter,tp,LOCATION_MZONE,0,1,nil,tp,must_nur)
			and #s.opp_seal_group(1-tp)>0
	end
	e:SetLabel(must_nur and 1 or 0)
	Duel.SetOperationInfo(0,CATEGORY_REMOVE,nil,2,PLAYER_ALL,LOCATION_MZONE)
end

function s.judop(e,tp,eg,ep,ev,re,r,rp)
	local must_nur=(e:GetLabel()==1)
	local own_g=Duel.GetMatchingGroup(s.own_seal_filter,tp,LOCATION_MZONE,0,nil,tp,must_nur)
	if #own_g==0 then return end
	Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_REMOVE)
	local sg1=own_g:Select(tp,1,1,nil)
	local c1=sg1:GetFirst()
	local asc_players={}
	local c1_nur=ROES.IsNurPrepared(c1)
	local sealed1=ROES.Seal(sg1,REASON_EFFECT,e,tp,{by_eson=true})
	if #sealed1>0 then
		if c1_nur then
			asc_players[tp]=true
		end
		local opp=1-tp
		local opp_g=s.opp_seal_group(opp)
		if #opp_g>0 then
			Duel.Hint(HINT_SELECTMSG,opp,HINTMSG_REMOVE)
			local sg2=opp_g:Select(opp,1,1,nil)
			local c2=sg2:GetFirst()
			local c2_nur=ROES.IsNurPrepared(c2)
			local sealed2=ROES.Seal(sg2,REASON_EFFECT,e,opp,{by_eson=true})
			if #sealed2>0 and c2_nur then
				asc_players[opp]=true
			end
		end
	end
	ROES.ResolveAscensions(asc_players,e)
end
