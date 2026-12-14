-- Apocalyptic Mantle of War (ROES-EN006)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
function s.initial_effect(c)
	ROES.RegisterMantle(c)
	-- Equipped monster destroys an opponent's monster by battle: can make another attack on a monster in a row
	local ecatk=Effect.CreateEffect(c)
	ecatk:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	ecatk:SetCode(EVENT_BATTLE_DESTROYING)
	ecatk:SetRange(LOCATION_SZONE)
	ecatk:SetCondition(s.catkcon)
	ecatk:SetOperation(s.catkop)
	c:RegisterEffect(ecatk)
	-- Opponent can only target for attacks the equipped monster or other monsters you control blocking it
	local elock=Effect.CreateEffect(c)
	elock:SetType(EFFECT_TYPE_FIELD)
	elock:SetCode(EFFECT_CANNOT_SELECT_BATTLE_TARGET)
	elock:SetRange(LOCATION_SZONE)
	elock:SetTargetRange(0,LOCATION_MZONE)
	elock:SetCondition(function(e) return e:GetHandler():GetEquipTarget()~=nil end)
	elock:SetValue(s.atlimit)
	c:RegisterEffect(elock)
	-- Ignore those blocking monsters' attack-target restrictions so equipped monster stays attackable
	local eimm=Effect.CreateEffect(c)
	eimm:SetType(EFFECT_TYPE_FIELD)
	eimm:SetCode(EFFECT_IMMUNE_EFFECT)
	eimm:SetRange(LOCATION_SZONE)
	eimm:SetTargetRange(0,LOCATION_MZONE)
	eimm:SetCondition(function(e) return e:GetHandler():GetEquipTarget()~=nil end)
	eimm:SetValue(s.immval)
	c:RegisterEffect(eimm)
	-- Each time a monster destroys another monster by battle, it gains 300 ATK (non-stacking across all copies)
	local eatk=Effect.CreateEffect(c)
	eatk:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	eatk:SetCode(EVENT_BATTLE_DESTROYING)
	eatk:SetRange(LOCATION_SZONE)
	eatk:SetCondition(function(e) return ROES.IsPrimaryNonStackingCopy(e:GetHandler()) end)
	eatk:SetOperation(s.batkop)
	c:RegisterEffect(eatk)
end

function s.catkcon(e,tp,eg,ep,ev,re,r,rp)
	local eq=e:GetHandler():GetEquipTarget()
	if not eq or not eg:IsContains(eq) or Duel.GetAttacker()~=eq or not eq:IsRelateToBattle() or not eq:CanChainAttack(0,true) then
		return false
	end
	local bc=eq:GetBattleTarget()
	return bc~=nil and bc:IsPreviousControler(1-tp)
		and Duel.IsExistingMatchingCard(nil,tp,0,LOCATION_MZONE,1,nil)
end

function s.catkop(e,tp,eg,ep,ev,re,r,rp)
	local h=e:GetHandler()
	local eq=h:GetEquipTarget()
	if not eq or not eq:IsRelateToBattle() then return end
	Duel.ChainAttack()
	local e1=Effect.CreateEffect(h)
	e1:SetType(EFFECT_TYPE_SINGLE)
	e1:SetCode(EFFECT_CANNOT_DIRECT_ATTACK)
	e1:SetProperty(EFFECT_FLAG_CANNOT_DISABLE)
	e1:SetReset(RESET_EVENT|RESETS_STANDARD|RESET_PHASE|PHASE_BATTLE|PHASE_DAMAGE_CAL)
	eq:RegisterEffect(e1)
end

function s.effect_blocks_eq(peff,eq,opp_mon)
	if not peff then return false end
	local code=peff:GetCode()
	if code==EFFECT_CANNOT_SELECT_BATTLE_TARGET then
		local v=peff:GetValue()
		if type(v)=="function" then
			return v(peff,eq,opp_mon)==true
		end
		return v==1 or v==true
	elseif code==EFFECT_CANNOT_BE_BATTLE_TARGET then
		local v=peff:GetValue()
		if type(v)=="function" then
			return v(peff,opp_mon)==true
		end
		return v==1 or v==true
	end
	return false
end

function s.monster_blocks_eq(m,eq,tp,e_self)
	if not m or m==eq or not m:IsFaceup() or not m:IsControler(tp) or not m:IsLocation(LOCATION_MZONE) then
		return false
	end
	if ROES._war_checking then
		return false
	end
	ROES._war_checking=true
	local opp_g=Duel.GetMatchingGroup(Card.IsFaceup,tp,0,LOCATION_MZONE,nil)
	local opp_mon=opp_g:GetFirst()
	local blocked=false
	if opp_mon then
		for _,peff in ipairs({opp_mon:IsHasEffect(EFFECT_CANNOT_SELECT_BATTLE_TARGET)}) do
			if peff~=e_self and peff:GetHandler()==m and s.effect_blocks_eq(peff,eq,opp_mon) then
				blocked=true
				break
			end
		end
	end
	if not blocked then
		for _,peff in ipairs({eq:IsHasEffect(EFFECT_CANNOT_BE_BATTLE_TARGET)}) do
			if peff~=e_self and peff:GetHandler()==m and s.effect_blocks_eq(peff,eq,opp_mon or eq) then
				blocked=true
				break
			end
		end
	end
	ROES._war_checking=false
	return blocked
end

function s.atlimit(e,c)
	local h=e:GetHandler()
	local eq=h:GetEquipTarget()
	if not eq or c==eq then return false end
	if s.monster_blocks_eq(c,eq,e:GetHandlerPlayer(),e) then
		return false
	end
	return true
end

function s.immval(e,te)
	if ROES._war_checking then
		return false
	end
	local h=e:GetHandler()
	local eq=h:GetEquipTarget()
	if not eq or not te then return false end
	local code=te:GetCode()
	if code~=EFFECT_CANNOT_SELECT_BATTLE_TARGET and code~=EFFECT_CANNOT_BE_BATTLE_TARGET then
		return false
	end
	local th=te:GetHandler()
	local tp=e:GetHandlerPlayer()
	if not th or th==eq or not th:IsLocation(LOCATION_MZONE) or not th:IsControler(tp) then
		return false
	end
	ROES._war_checking=true
	local opp_g=Duel.GetMatchingGroup(Card.IsFaceup,tp,0,LOCATION_MZONE,nil)
	local opp_mon=opp_g:GetFirst()
	local res=s.effect_blocks_eq(te,eq,opp_mon or eq)
	ROES._war_checking=false
	return res
end

function s.batkop(e,tp,eg,ep,ev,re,r,rp)
	local h=e:GetHandler()
	for tc in aux.Next(eg) do
		if tc:IsLocation(LOCATION_MZONE) and tc:IsFaceup() and tc:GetBattleTarget()~=nil then
			local e1=Effect.CreateEffect(h)
			e1:SetType(EFFECT_TYPE_SINGLE)
			e1:SetCode(EFFECT_UPDATE_ATTACK)
			e1:SetValue(300)
			e1:SetReset(RESET_EVENT|RESETS_STANDARD)
			tc:RegisterEffect(e1)
		end
	end
end
