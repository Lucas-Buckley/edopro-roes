#ifndef MATCH_TRUST_UI_H
#define MATCH_TRUST_UI_H

#include <string>
#include <vector>
#include "text_types.h"

namespace irr {
struct SEvent;
}

namespace ygo {

struct TrustPromptRequest {
	std::string opponent_name;
	std::string creator_id;
	std::string pack_id;
	std::string pack_key;
	std::string pack_name;
	std::string source_url;
	std::string match_id;
	int card_count{0};
	std::string tofu_status;
};

class MatchTrustUI {
public:
	static constexpr const char* PACK_SYNC_PREFIX = "[EDOPRO_PACK_SYNC:";
	static constexpr const char* STUDIO_CAP_MSG = "[EDOPRO_STUDIO_CAP:v1]";

	// Duel-room session lifecycle
	static void BeginMatchSession();
	static std::string GetActiveMatchId();
	static bool HasActiveMatchTempPacks();
	static void RequestMatchCleanup();
	static void CleanupMatchSession();

	// Room / peer capability tracking & Option 5A ready safeguard
	static void SetRoomIsLanOrDirect(bool is_lan_or_direct);
	static bool IsRoomLanOrDirect();
	static bool IsOpponentStudioCapable();
	static void ResetOpponentCapability();
	static bool CheckCustomDeckReadyAllowed(std::string& out_block_reason, bool& out_is_lan_override_possible);

	// Outbound / inbound pack sync messages
	static std::vector<std::string> BuildOutboundSyncMessages();
	static bool TryInterceptChatMessage(const std::string& sender_utf8, const std::string& msg_utf8, bool is_from_opponent = true);
	static void EnqueueIncomingPackSync(const std::string& sender_utf8, const std::string& json_payload);

	// Replay snapshot lifecycle (called on main thread)
	static bool LoadReplayCustomCards(const epro::path_string& replay_path);
	static void CleanupReplayCustomCards();

	// Main-loop polling & Irrlicht modal dialog (called on main thread)
	static void Tick();
	static void OnResize();
	static bool ShowPrompt(const TrustPromptRequest& req);
	static bool IsPromptVisible();
	static bool HandleEvent(const irr::SEvent& event);

	// Clean teardown
	static void Shutdown();
};

} // namespace ygo

#endif // MATCH_TRUST_UI_H
