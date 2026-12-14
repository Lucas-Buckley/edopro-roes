-- Apocalyptic Mantle of Pestilence (ROES-EN008)
Duel.LoadScript("roes_mantle.lua")
local s,id=GetID()
s._live_plague=s._live_plague or {}

local FLAG_PESTILENCE_EP=99049008

function s.sync_live_plague()
	local g=Duel.GetMatchingGroup(Card.IsFaceup,0,LOCATION_MZONE,LOCATION_MZONE,nil)
	for tc in aux.Next(g) do
		local cnt=tc:GetCounter(COUNTER_PLAGUE)
		if cnt>0 then
			s._live_plague[tc]=cnt
		else
			s._live_plague[tc]=nil
		end
	end
end

function s.prune_off_field()
	s.sync_live_plague()
	for tc,_ in pairs(s._live_plague) do
		if not (tc:IsLocation(LOCATION_MZONE) and tc:IsFaceup()) then
			s._live_plague[tc]=nil
		end
	end
end

function s.ensure_duel_watcher(c)
	if s._watcher_registered then return end
	s._watcher_registered=true
	local ew_adj=Effect.CreateEffect(c)
	ew_adj:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	ew_adj:SetCode(EVENT_ADJUST)
	ew_adj:SetOperation(function() s.prune_off_field() end)
	Duel.RegisterEffect(ew_adj,0)

	local ew_add=Effect.CreateEffect(c)
	ew_add:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	ew_add:SetCode(EVENT_ADD_COUNTER+COUNTER_PLAGUE)
	ew_add:SetOperation(function() s.sync_live_plague() end)
	Duel.RegisterEffect(ew_add,0)

	local ew_leave=Effect.CreateEffect(c)
	ew_leave:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	ew_leave:SetCode(EVENT_LEAVE_FIELD)
	ew_leave:SetOperation(function(ev_e,ev_tp,eg)
		for tc in aux.Next(eg) do
			if not tc:IsReason(REASON_MATERIAL) and not tc:IsLocation(LOCATION_OVERLAY) then
				s._live_plague[tc]=nil
			end
		end
	end)
	Duel.RegisterEffect(ew_leave,0)
end

function s.initial_effect(c)
	ROES.RegisterMantle(c)
	s.ensure_duel_watcher(c)
	-- Equipped monster gains Quick Effect (OPT): target 1 face-up monster opponent controls; place 1 Plague Counter
	local eq_q=Effect.CreateEffect(c)
	eq_q:SetDescription(aux.Stringid(id,1))
	eq_q:SetCategory(CATEGORY_COUNTER)
	eq_q:SetType(EFFECT_TYPE_QUICK_O)
	eq_q:SetCode(EVENT_FREE_CHAIN)
	eq_q:SetProperty(EFFECT_FLAG_CARD_TARGET)
	eq_q:SetRange(LOCATION_MZONE)
	eq_q:SetCountLimit(1)
	eq_q:SetTarget(s.cttg)
	eq_q:SetOperation(s.ctop)
	local egrant=Effect.CreateEffect(c)
	egrant:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_GRANT)
	egrant:SetRange(LOCATION_SZONE)
	egrant:SetTargetRange(LOCATION_MZONE,0)
	egrant:SetTarget(function(e,tc) return tc==e:GetHandler():GetEquipTarget() end)
	egrant:SetLabelObject(eq_q)
	c:RegisterEffect(egrant)

	-- Immediate transmission on monster effect activation on field (no Chain Link, non-stacking)
	local ech=Effect.CreateEffect(c)
	ech:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	ech:SetCode(EVENT_CHAINING)
	ech:SetRange(LOCATION_SZONE)
	ech:SetOperation(s.chainop)
	c:RegisterEffect(ech)

	-- Material counter inheritance on Summon (non-stacking)
	local einh1=Effect.CreateEffect(c)
	einh1:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_CONTINUOUS)
	einh1:SetCode(EVENT_SUMMON_SUCCESS)
	einh1:SetRange(LOCATION_SZONE)
	einh1:SetOperation(s.inhop)
	c:RegisterEffect(einh1)
	local einh2=einh1:Clone()
	einh2:SetCode(EVENT_SPSUMMON_SUCCESS)
	c:RegisterEffect(einh2)
	local einh3=einh1:Clone()
	einh3:SetCode(EVENT_FLIP_SUMMON_SUCCESS)
	c:RegisterEffect(einh3)

	-- Once per End Phase (non-stacking): Destroy all monsters with 5 or more Plague Counters
	local edes=Effect.CreateEffect(c)
	edes:SetDescription(aux.Stringid(id,2))
	edes:SetCategory(CATEGORY_DESTROY)
	edes:SetType(EFFECT_TYPE_FIELD+EFFECT_TYPE_TRIGGER_F)
	edes:SetCode(EVENT_PHASE+PHASE_END)
	edes:SetRange(LOCATION_SZONE)
	edes:SetCondition(s.descon)
	edes:SetCost(s.descost)
	edes:SetOperation(s.desop)
	c:RegisterEffect(edes)
end

function s.ctfilter(c)
	return c:IsFaceup() and c:IsCanAddCounter(COUNTER_PLAGUE,1)
end

function s.cttg(e,tp,eg,ep,ev,re,r,rp,chk,chkc)
	if chkc then return chkc:IsControler(1-tp) and chkc:IsLocation(LOCATION_MZONE) and s.ctfilter(chkc) end
	if chk==0 then return Duel.IsExistingTarget(s.ctfilter,tp,0,LOCATION_MZONE,1,nil) end
	Duel.Hint(HINT_SELECTMSG,tp,HINTMSG_COUNTER)
	local g=Duel.SelectTarget(tp,s.ctfilter,tp,0,LOCATION_MZONE,1,1,nil)
	Duel.SetOperationInfo(0,CATEGORY_COUNTER,g,1,0,COUNTER_PLAGUE)
end

function s.ctop(e,tp,eg,ep,ev,re,r,rp)
	local tc=Duel.GetFirstTarget()
	if tc and tc:IsRelateToEffect(e) and tc:IsFaceup() and tc:IsCanAddCounter(COUNTER_PLAGUE,1) then
		tc:AddCounter(COUNTER_PLAGUE,1)
		s.sync_live_plague()
	end
end

function s.collect_infected_targets(rc)
	local g=Group.CreateGroup()
	g:AddCard(rc)
	local ctrl=rc:GetControler()
	local seq=rc:GetSequence()
	-- Same-controller horizontal MMZ neighbors
	if seq<=4 then
		local mmzs=Duel.GetMatchingGroup(Card.IsFaceup,ctrl,LOCATION_MZONE,0,rc)
		for tc in aux.Next(mmzs) do
			local ts=tc:GetSequence()
			if ts<=4 and math.abs(ts-seq)==1 then
				g:AddCard(tc)
			end
		end
	end
	-- Same-controller corresponding EMZ <-> MMZ via column geometry (no diagonals / no cross-field)
	local col=rc:GetColumnGroup()
	for tc in aux.Next(col) do
		if tc~=rc and tc:IsControler(ctrl) and tc:IsLocation(LOCATION_MZONE) and tc:IsFaceup() then
			g:AddCard(tc)
		end
	end
	return g
end

function s.chainop(e,tp,eg,ep,ev,re,r,rp)
	if not ROES.IsPrimaryNonStackingCopy(e:GetHandler()) then return end
	if not re or not re:IsActiveType(TYPE_MONSTER) then return end
	local rc=re:GetHandler()
	local loc=Duel.GetChainInfo(ev,CHAININFO_TRIGGERING_LOCATION)
	if (loc&LOCATION_MZONE)==0 then return end
	if not rc or not rc:IsLocation(LOCATION_MZONE) or rc:IsFacedown() then return end
	if rc:GetCounter(COUNTER_PLAGUE)<=0 then return end
	local targets=s.collect_infected_targets(rc)
	for tc in aux.Next(targets) do
		if tc:IsCanAddCounter(COUNTER_PLAGUE,1) then
			tc:AddCounter(COUNTER_PLAGUE,1)
		end
	end
	s.sync_live_plague()
end

function s.inhop(e,tp,eg,ep,ev,re,r,rp)
	if not ROES.IsPrimaryNonStackingCopy(e:GetHandler()) then return end
	for sc in aux.Next(eg) do
		if sc:IsLocation(LOCATION_MZONE) and sc:IsFaceup() then
			local mg=sc:GetMaterial()
			if mg and #mg>0 then
				local total=0
				for mc in aux.Next(mg) do
					local prev=s._live_plague[mc]
					if prev and prev>0 then
						total=total+prev
						s._live_plague[mc]=nil
					end
				end
				if total>0 and sc:IsCanAddCounter(COUNTER_PLAGUE,total) then
					sc:AddCounter(COUNTER_PLAGUE,total)
				end
			end
		end
	end
	s.sync_live_plague()
end

function s.des5filter(c)
	return c:IsFaceup() and c:GetCounter(COUNTER_PLAGUE)>=5
end

function s.descon(e,tp,eg,ep,ev,re,r,rp)
	return ROES.IsPrimaryNonStackingCopy(e:GetHandler())
		and Duel.GetFlagEffect(0,FLAG_PESTILENCE_EP)==0
		and Duel.IsExistingMatchingCard(s.des5filter,0,LOCATION_MZONE,LOCATION_MZONE,1,nil)
end

function s.descost(e,tp,eg,ep,ev,re,r,rp,chk)
	if chk==0 then return true end
	Duel.RegisterFlagEffect(0,FLAG_PESTILENCE_EP,RESET_PHASE|PHASE_END,0,1)
end

function s.desop(e,tp,eg,ep,ev,re,r,rp)
	local g=Duel.GetMatchingGroup(s.des5filter,0,LOCATION_MZONE,LOCATION_MZONE,nil)
	if #g>0 then
		Duel.Destroy(g,REASON_EFFECT)
	end
end
