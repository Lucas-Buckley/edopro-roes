-- En Sabah Nur (ROES-EN001)
Duel.LoadScript("roes_lib.lua")
local s,id=GetID()
function s.initial_effect(c)
	-- Can only be in Attack Position (cannot be Normal Set, Special Summoned in Defense, flipped face-down, or switched)
	ROES.RegisterAttackPositionOnly(c)
	-- Quick Effect: if either Extra Deck has face-up "Eson the Searcher", prepare this card for Ascension this turn
	local eq=Effect.CreateEffect(c)
	eq:SetDescription(aux.Stringid(id,0))
	eq:SetType(EFFECT_TYPE_QUICK_O)
	eq:SetCode(EVENT_FREE_CHAIN)
	eq:SetRange(LOCATION_MZONE)
	eq:SetHintTiming(0,TIMINGS_CHECK_MONSTER+TIMING_MAIN_END)
	eq:SetCountLimit(1,id)
	eq:SetCondition(s.prepcon)
	eq:SetOperation(s.prepop)
	c:RegisterEffect(eq)
	-- Normal or Special Summon trigger: add 1 "Apocalypse" from Deck and/or 1 "SHIP" from Deck, GY or face-up banishment
	local es1=Effect.CreateEffect(c)
	es1:SetDescription(aux.Stringid(id,1))
	es1:SetCategory(CATEGORY_TOHAND+CATEGORY_SEARCH)
	es1:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_O)
	es1:SetProperty(EFFECT_FLAG_DELAY)
	es1:SetCode(EVENT_SUMMON_SUCCESS)
	es1:SetCountLimit(1,{id,1})
	es1:SetTarget(s.thtg)
	es1:SetOperation(s.thop)
	c:RegisterEffect(es1)
	local es2=es1:Clone()
	es2:SetCode(EVENT_SPSUMMON_SUCCESS)
	c:RegisterEffect(es2)
end

function s.prepcon(e,tp,eg,ep,ev,re,r,rp)
	return ROES.HasFaceupEsonInExtra()
end

function s.prepop(e,tp,eg,ep,ev,re,r,rp)
	local c=e:GetHandler()
	if c:IsRelateToEffect(e) and c:IsFaceup() then
		ROES.PrepareNur(c,tp)
	end
end

function s.apocfilter(c)
	return c:IsCode(ID_APOCALYPSE) and c:IsAbleToHand()
end

function s.shipfilter(c)
	if not c:IsCode(ID_SHIP) or not c:IsAbleToHand() then
		return false
	end
	if c:IsLocation(LOCATION_REMOVED) and c:IsFacedown() then
		return false
	end
	return true
end

function s.thtg(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then
		return Duel.IsExistingMatchingCard(s.apocfilter,tp,LOCATION_DECK,0,1,nil)
			or Duel.IsExistingMatchingCard(s.shipfilter,tp,LOCATION_DECK|LOCATION_GRAVE|LOCATION_REMOVED,0,1,nil)
	end
	Duel.SetPossibleOperationInfo(0,CATEGORY_TOHAND,nil,1,tp,LOCATION_DECK|LOCATION_GRAVE|LOCATION_REMOVED)
end

function s.thop(e,tp,eg,ep,ev,re,r,rp)
	local ag=Duel.GetMatchingGroup(s.apocfilter,tp,LOCATION_DECK,0,nil)
	local sg=Duel.GetMatchingGroup(aux.NecroValleyFilter(s.shipfilter),tp,LOCATION_DECK|LOCATION_GRAVE|LOCATION_REMOVED,0,nil)
	if #ag==0 and #sg==0 then return end
	local pick_apoc,pick_ship=false,false
	if #ag>0 and #sg>0 then
		local op=Duel.SelectOption(tp,aux.Stringid(id,2),aux.Stringid(id,3),aux.Stringid(id,4))
		pick_apoc=(op==0 or op==1)
		pick_ship=(op==0 or op==2)
	elseif #ag>0 then
		pick_apoc=true
	else
		pick_ship=true
	end
	local res=Group.CreateGroup()
	if pick_apoc then
		Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)
		res:Merge(ag:Select(tp,1,1,nil))
	end
	if pick_ship then
		Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)
		res:Merge(sg:Select(tp,1,1,nil))
	end
	if #res>0 then
		Duel.SendtoHand(res,nil,REASON_EFFECT)
		Duel.ConfirmCards(1-tp,res)
	end
end
