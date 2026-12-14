-- Apocalypse (ROES-EN002)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
	c:EnableUnsummonable()
	-- Must be Special Summoned by its own effect or an effect added by "En Sabah Nur" (which ignores summoning conditions)
	local e0=Effect.CreateEffect(c)
	e0:SetType(EFFECT_TYPE_SINGLE)
	e0:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)
	e0:SetCode(EFFECT_SPSUMMON_CONDITION)
	e0:SetValue(s.splimit)
	c:RegisterEffect(e0)
	-- Record Special Summon history per player
	local e_rec=Effect.CreateEffect(c)
	e_rec:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_CONTINUOUS)
	e_rec:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)
	e_rec:SetCode(EVENT_SPSUMMON_SUCCESS)
	e_rec:SetOperation(function(e,tp,eg,ep,ev,re,r,rp)
		ROES.RecordApocalypseSummoned(e:GetHandler():GetSummonPlayer())
	end)
	c:RegisterEffect(e_rec)
	-- Unaffected by Spell/Trap effects (except those that Tribute it), and by effects of other monsters with <= ATK
	local e_imm=Effect.CreateEffect(c)
	e_imm:SetType(EFFECT_TYPE_SINGLE)
	e_imm:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
	e_imm:SetRange(LOCATION_MZONE)
	e_imm:SetCode(EFFECT_IMMUNE_EFFECT)
	e_imm:SetValue(s.efilter)
	c:RegisterEffect(e_imm)
	-- Cannot be used as material for a Summon
	for _,code in ipairs({
		EFFECT_CANNOT_BE_MATERIAL,
		EFFECT_CANNOT_BE_FUSION_MATERIAL,
		EFFECT_CANNOT_BE_SYNCHRO_MATERIAL,
		EFFECT_CANNOT_BE_XYZ_MATERIAL,
		EFFECT_CANNOT_BE_LINK_MATERIAL,
	}) do
		local em=Effect.CreateEffect(c)
		em:SetType(EFFECT_TYPE_SINGLE)
		em:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
		em:SetRange(LOCATION_MZONE)
		em:SetCode(code)
		em:SetValue(1)
		c:RegisterEffect(em)
	end
	-- Cannot be Tributed, except by card effects (and Spell/Trap Tribute actions)
	local erel=Effect.CreateEffect(c)
	erel:SetType(EFFECT_TYPE_FIELD)
	erel:SetProperty(EFFECT_FLAG_PLAYER_TARGET)
	erel:SetCode(EFFECT_CANNOT_RELEASE)
	erel:SetRange(LOCATION_MZONE)
	erel:SetTargetRange(1,1)
	erel:SetTarget(s.reltg)
	c:RegisterEffect(erel)
	-- Can only be in Attack Position (cannot be Normal Set, Special Summoned in Defense, flipped face-down, or switched)
	ROES.RegisterAttackPositionOnly(c)
	-- Gains 300 ATK for each "Apocalyptic" Mantle you control
	local eatk=Effect.CreateEffect(c)
	eatk:SetType(EFFECT_TYPE_SINGLE)
	eatk:SetProperty(EFFECT_FLAG_SINGLE_RANGE)
	eatk:SetRange(LOCATION_MZONE)
	eatk:SetCode(EFFECT_UPDATE_ATTACK)
	eatk:SetValue(s.atkval)
	c:RegisterEffect(eatk)
	-- Once per turn: add 1 "Apocalyptic" Mantle from your Deck or GY to your hand (this effect cannot be negated)
	local es=Effect.CreateEffect(c)
	es:SetDescription(aux.Stringid(id,0))
	es:SetCategory(CATEGORY_TOHAND+CATEGORY_SEARCH)
	es:SetType(EFFECT_TYPE_IGNITION)
	es:SetRange(LOCATION_MZONE)
	es:SetCountLimit(1)
	es:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_CANNOT_NEGATE)
	es:SetTarget(s.thtg)
	es:SetOperation(s.thop)
	c:RegisterEffect(es)
	-- Unnegatable continuous protection of Eson's effects and activations in either Extra Deck while face-up
	local einact=Effect.CreateEffect(c)
	einact:SetType(EFFECT_TYPE_FIELD)
	einact:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)
	einact:SetCode(EFFECT_CANNOT_INACTIVATE)
	einact:SetRange(LOCATION_MZONE)
	einact:SetCondition(function(e) return e:GetHandler():IsFaceup() end)
	einact:SetValue(s.eson_chainfilter)
	c:RegisterEffect(einact)
	local ediseff=einact:Clone()
	ediseff:SetCode(EFFECT_CANNOT_DISEFFECT)
	c:RegisterEffect(ediseff)
	local enodis=Effect.CreateEffect(c)
	enodis:SetType(EFFECT_TYPE_FIELD)
	enodis:SetProperty(EFFECT_FLAG_CANNOT_DISABLE+EFFECT_FLAG_UNCOPYABLE)
	enodis:SetCode(EFFECT_CANNOT_DISABLE)
	enodis:SetRange(LOCATION_MZONE)
	enodis:SetTargetRange(LOCATION_EXTRA,LOCATION_EXTRA)
	enodis:SetCondition(function(e) return e:GetHandler():IsFaceup() end)
	enodis:SetTarget(function(e,tc) return tc:IsFaceup() and tc:IsCode(ID_ESON_THE_SEARCHER) end)
	c:RegisterEffect(enodis)
	-- Undying (Standby Phase of the turn after next). This effect and its activation cannot be negated.
	ROES.RegisterUndying(c,2,true)
end

function s.splimit(e,se,sp,st)
	local c=e:GetHandler()
	return se~=nil and (se:GetHandler()==c or se:GetOwner()==c)
end

function s.reltg(e,tc,tp,r,re)
	if tc~=e:GetHandler() then return false end
	if (r&REASON_EFFECT)~=0 then return false end
	if (r&REASON_RULE)~=0 and re~=nil and re:IsActivated() and re:IsActiveType(TYPE_SPELL|TYPE_TRAP) then
		return false
	end
	return true
end

function s.mantlefilter(c)
	return c:IsFaceup() and ROES.IsApocalypticMantle(c)
end

function s.mantle_atk_bonus(c)
	return Duel.GetMatchingGroupCount(s.mantlefilter,c:GetControler(),LOCATION_ONFIELD,0,nil)*300
end

function s.atkval(e,c)
	return s.mantle_atk_bonus(c)
end

local ATK_MOD_CODES={
	[EFFECT_UPDATE_ATTACK]=true,
	[EFFECT_SET_ATTACK]=true,
	[EFFECT_SET_ATTACK_FINAL]=true,
	[EFFECT_SET_BASE_ATTACK]=true,
	[EFFECT_SWAP_AD]=true,
	[EFFECT_SWAP_BASE_AD]=true,
	[EFFECT_SWAP_ATTACK_FINAL]=true,
}

function s.get_source_monster_atk(tc,te)
	local ch=Duel.GetCurrentChain()
	if ch>0 and Duel.GetChainInfo(ch,CHAININFO_TRIGGERING_EFFECT)==te then
		local loc=Duel.GetChainInfo(ch,CHAININFO_TRIGGERING_LOCATION)
		if (loc&LOCATION_MZONE)~=0 then
			if tc:IsLocation(LOCATION_MZONE) and tc:IsFaceup() then
				return math.max(0,tc:GetAttack())
			elseif tc:IsPreviousLocation(LOCATION_MZONE) and (tc:GetPreviousPosition()&POS_FACEUP)~=0 then
				return math.max(0,tc:GetPreviousAttackOnField())
			else
				return math.max(0,Duel.GetChainInfo(ch,CHAININFO_TRIGGERING_ATTACK) or 0)
			end
		else
			return math.max(0,tc:GetTextAttack())
		end
	elseif te:IsActivated() then
		local act_loc=te:GetActivateLocation()
		if (act_loc&LOCATION_MZONE)~=0 then
			if tc:IsLocation(LOCATION_MZONE) and tc:IsFaceup() then
				return math.max(0,tc:GetAttack())
			elseif tc:IsPreviousLocation(LOCATION_MZONE) and (tc:GetPreviousPosition()&POS_FACEUP)~=0 then
				return math.max(0,tc:GetPreviousAttackOnField())
			else
				return math.max(0,tc:GetTextAttack())
			end
		else
			return math.max(0,tc:GetTextAttack())
		end
	else
		if tc:IsLocation(LOCATION_MZONE) and tc:IsFaceup() then
			return math.max(0,tc:GetAttack())
		else
			return math.max(0,tc:GetTextAttack())
		end
	end
end

function s.efilter(e,te)
	local c=e:GetHandler()
	if not te or te:GetOwner()==c then
		return false
	end
	if te:IsActiveType(TYPE_SPELL|TYPE_TRAP) then
		if te:IsHasCategory(CATEGORY_RELEASE) then
			return false
		end
		return true
	end
	if te:IsActiveType(TYPE_MONSTER) then
		local tc=te:GetHandler()
		if not tc or tc==c then
			return false
		end
		local depth=ROES._apoc_eval_depth or 0
		local tc_atk
		local my_atk
		if ATK_MOD_CODES[te:GetCode()] or depth>=4 then
			-- Inside card::get_attack(), ygopro-core sets temp.attack=batk before filtering ATK modifiers,
			-- so re-entering c:GetAttack() would read batk and miss +300 Mantle boosts.
			ROES._apoc_eval_depth=depth+1
			tc_atk=s.get_source_monster_atk(tc,te)
			ROES._apoc_eval_depth=depth
			my_atk=math.max(0,c:GetBaseAttack())+s.mantle_atk_bonus(c)
		else
			ROES._apoc_eval_depth=depth+1
			tc_atk=s.get_source_monster_atk(tc,te)
			local ok,cur_atk=pcall(Card.GetAttack,c)
			ROES._apoc_eval_depth=depth
			my_atk=ok and cur_atk or (math.max(0,c:GetBaseAttack())+s.mantle_atk_bonus(c))
		end
		return tc_atk<=my_atk
	end
	return false
end

function s.thfilter(c)
	return ROES.IsApocalypticMantle(c) and c:IsAbleToHand()
end

function s.thtg(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then
		return Duel.IsExistingMatchingCard(s.thfilter,tp,LOCATION_DECK|LOCATION_GRAVE,0,1,nil)
	end
	Duel.SetOperationInfo(0,CATEGORY_TOHAND,nil,1,tp,LOCATION_DECK|LOCATION_GRAVE)
end

function s.thop(e,tp,eg,ep,ev,re,r,rp)
	Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_ATOHAND)
	local g=Duel.SelectMatchingCard(tp,s.thfilter,tp,LOCATION_DECK|LOCATION_GRAVE,0,1,1,nil)
	if #g>0 then
		Duel.SendtoHand(g,nil,REASON_EFFECT)
		Duel.ConfirmCards(1-tp,g)
	end
end

function s.eson_chainfilter(e,ct)
	local te=Duel.GetChainInfo(ct,CHAININFO_TRIGGERING_EFFECT)
	local loc=Duel.GetChainInfo(ct,CHAININFO_TRIGGERING_LOCATION)
	return te~=nil and te:GetHandler()~=nil and te:GetHandler():IsCode(ID_ESON_THE_SEARCHER) and (loc&LOCATION_EXTRA)~=0
end
