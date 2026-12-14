-- Apocalyptic Mantle of Death (ROES-EN009)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
s._rep_saved=s._rep_saved or {}
s._pending_killer=s._pending_killer or {}
s._active_killer=s._active_killer or {}

function s.initial_effect(c)
	ROES.RegisterMantle(c)
	-- Monsters destroyed by battle with the equipped monster are sealed instead of being sent to the GY
	local erep=Effect.CreateEffect(c)
	erep:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	erep:SetCode(EFFECT_SEND_REPLACE)
	erep:SetRange(LOCATION_SZONE)
	erep:SetTarget(s.reptg)
	erep:SetValue(s.repval)
	c:RegisterEffect(erep)
	-- Track killer if the equipped monster is destroyed by battle
	local eb=Effect.CreateEffect(c)
	eb:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	eb:SetCode(EVENT_BATTLED)
	eb:SetRange(LOCATION_SZONE)
	eb:SetOperation(s.battledop)
	c:RegisterEffect(eb)
	-- If this card is destroyed because the equipped monster is destroyed by battle: schedule delayed Seal
	local eret=Effect.CreateEffect(c)
	eret:SetDescription(aux.Stringid(id,1))
	eret:SetCategory(CATEGORY_REMOVE)
	eret:SetType(EFFECT_TYPE_SINGLE+EFFECT_TYPE_TRIGGER_F)
	eret:SetProperty(EFFECT_FLAG_DAMAGE_STEP)
	eret:SetCode(EVENT_DESTROYED)
	eret:SetCondition(s.retcon)
	eret:SetOperation(s.retop)
	c:RegisterEffect(eret)
end

function s.repfilter(tc,e)
	local eq=e:GetHandler():GetEquipTarget()
	if not eq then return false end
	return tc~=eq
		and tc:IsLocation(LOCATION_MZONE)
		and tc:GetDestination()==LOCATION_GRAVE
		and tc:IsReason(REASON_BATTLE)
		and tc:GetReasonCard()==eq
		and not tc:IsReason(REASON_REPLACE)
		and tc:IsAbleToRemove(e:GetHandlerPlayer(),POS_FACEDOWN)
end

function s.reptg(e,tp,eg,ep,ev,re,r,rp,chk)
	local h=e:GetHandler()
	if chk==0 then
		s._rep_saved[h]=nil
		return eg:IsExists(s.repfilter,1,nil,e)
	end
	local g=eg:Filter(s.repfilter,nil,e)
	if #g==0 then return false end
	local saved={}
	for tc in aux.Next(g) do
		saved[tc]=true
	end
	s._rep_saved[h]=saved
	ROES.Seal(g,REASON_BATTLE|REASON_REDIRECT,e,tp)
	return true
end

function s.repval(e,c)
	local saved=s._rep_saved[e:GetHandler()]
	return saved~=nil and saved[c]==true
end

function s.battledop(e,tp,eg,ep,ev,re,r,rp)
	local h=e:GetHandler()
	local eq=h:GetEquipTarget()
	if eq and eq:IsStatus(STATUS_BATTLE_DESTROYED) then
		local killer=eq:GetBattleTarget()
		if killer and killer:IsLocation(LOCATION_MZONE) and killer:IsFaceup() then
			s._pending_killer[h]=killer
			return
		end
	end
	s._pending_killer[h]=nil
end

function s.retcon(e,tp,eg,ep,ev,re,r,rp)
	local h=e:GetHandler()
	local killer=s._pending_killer[h]
	s._pending_killer[h]=nil
	if not h:IsReason(REASON_LOST_TARGET) or not killer then
		return false
	end
	s._active_killer[h]=killer
	return true
end

function s.retop(e,tp,eg,ep,ev,re,r,rp)
	local h=e:GetHandler()
	local killer=s._active_killer[h]
	s._active_killer[h]=nil
	if not killer or not killer:IsLocation(LOCATION_MZONE) or killer:IsFacedown() then
		return
	end
	-- Doomed flag persists across control changes, resets on leave-field or flip face-down
	killer:ResetFlagEffect(ROES.FLAG_DEATH_DOOMED)
	killer:RegisterFlagEffect(ROES.FLAG_DEATH_DOOMED,RESET_EVENT|RESETS_STANDARD,0,1)

	local opp=1-tp
	local target_turn=(Duel.GetTurnPlayer()==opp) and Duel.GetTurnCount() or (Duel.GetTurnCount()+1)
	local recorded_atk=killer:GetAttack()
	local snap_taken=false
	local e_snap,e_end

	local function cleanup()
		if killer:GetFlagEffect(ROES.FLAG_DEATH_DOOMED)>0 then
			killer:ResetFlagEffect(ROES.FLAG_DEATH_DOOMED)
		end
		if e_snap then e_snap:Reset() end
		if e_end then e_end:Reset() end
	end

	-- Snapshot ATK at the end of the original Damage Step (including War +300, excluding expired Damage-Step modifiers)
	e_snap=Effect.CreateEffect(h)
	e_snap:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e_snap:SetCode(EVENT_ADJUST)
	e_snap:SetOperation(function()
		if killer:GetFlagEffect(ROES.FLAG_DEATH_DOOMED)==0 or not killer:IsLocation(LOCATION_MZONE) or killer:IsFacedown() then
			cleanup()
			return
		end
		local ph=Duel.GetCurrentPhase()
		if not snap_taken and ph~=PHASE_DAMAGE and ph~=PHASE_DAMAGE_CAL then
			recorded_atk=killer:GetAttack()
			snap_taken=true
		end
		if Duel.GetTurnCount()>target_turn then
			cleanup()
		end
	end)
	Duel.RegisterEffect(e_snap,tp)

	e_end=Effect.CreateEffect(h)
	e_end:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	e_end:SetCode(EVENT_PHASE+PHASE_END)
	e_end:SetCountLimit(1)
	e_end:SetCondition(function()
		return Duel.GetTurnCount()==target_turn and Duel.GetTurnPlayer()==opp
	end)
	e_end:SetOperation(function(ev_e)
		if not snap_taken then
			recorded_atk=killer:GetAttack()
			snap_taken=true
		end
		local ok=killer:GetFlagEffect(ROES.FLAG_DEATH_DOOMED)>0
			and killer:IsLocation(LOCATION_MZONE)
			and killer:IsFaceup()
			and killer:GetAttack()<=recorded_atk
			and not killer:IsImmuneToEffect(ev_e)
			and killer:IsAbleToRemove(tp,POS_FACEDOWN)
		cleanup()
		if ok then
			ROES.Seal(killer,REASON_EFFECT,ev_e,tp)
		end
	end)
	Duel.RegisterEffect(e_end,tp)
end
