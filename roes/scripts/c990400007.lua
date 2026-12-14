-- Apocalyptic Mantle of Famine (ROES-EN007)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
	ROES.RegisterMantle(c)
	-- Once per turn, during the End Phase: for each face-up monster the turn player controls,
	-- they can banish 1 card from their GY, otherwise that monster loses 500 ATK
	local etax=Effect.CreateEffect(c)
	etax:SetDescription(aux.Stringid(id,1))
	etax:SetCategory(CATEGORY_REMOVE+CATEGORY_ATKCHANGE)
	etax:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_F)
	etax:SetCode(EVENT_PHASE+PHASE_END)
	etax:SetRange(LOCATION_SZONE)
	etax:SetCountLimit(1)
	etax:SetCondition(s.taxcon)
	etax:SetOperation(s.taxop)
	c:RegisterEffect(etax)
	-- Neither player can attack directly with a monster if their opponent controls a monster with higher ATK
	local edir=Effect.CreateEffect(c)
	edir:SetType(EFFECT_TYPE_FIELD)
	edir:SetCode(EFFECT_CANNOT_DIRECT_ATTACK)
	edir:SetRange(LOCATION_SZONE)
	edir:SetTargetRange(LOCATION_MZONE,LOCATION_MZONE)
	edir:SetTarget(s.dirtg)
	c:RegisterEffect(edir)
end

function s.taxcon(e,tp,eg,ep,ev,re,r,rp)
	return Duel.IsExistingMatchingCard(Card.IsFaceup,Duel.GetTurnPlayer(),LOCATION_MZONE,0,1,nil)
end

function s.taxop(e,tp,eg,ep,ev,re,r,rp)
	local h=e:GetHandler()
	local turnp=Duel.GetTurnPlayer()
	local g=Duel.GetMatchingGroup(Card.IsFaceup,turnp,LOCATION_MZONE,0,nil)
	if #g==0 then return end
	for tc in aux.Next(g) do
		local gy=Duel.GetMatchingGroup(Card.IsAbleToRemove,turnp,LOCATION_GRAVE,0,nil)
		if #gy>0 and Duel.SelectYesNo(turnp,aux.Stringid(id,1)) then
			Duel.Hint(HINT_SELECTMSG,turnp,HINTMSG_REMOVE)
			local rg=gy:Select(turnp,1,1,nil)
			Duel.Remove(rg,POS_FACEUP,REASON_EFFECT)
		else
			local ea=Effect.CreateEffect(h)
			ea:SetType(EFFECT_TYPE_SINGLE)
			ea:SetCode(EFFECT_UPDATE_ATTACK)
			ea:SetValue(-500)
			ea:SetReset(RESET_EVENT|RESETS_STANDARD)
			tc:RegisterEffect(ea)
		end
	end
end

function s.dirtg(e,tc)
	if not tc or tc:IsFacedown() then return false end
	local p=tc:GetControler()
	local atk=tc:GetAttack()
	return Duel.IsExistingMatchingCard(function(oc)
		return oc:IsFaceup() and oc:GetAttack()>atk
	end,p,0,LOCATION_MZONE,1,nil)
end
