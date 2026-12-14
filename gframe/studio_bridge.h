#ifndef STUDIO_BRIDGE_H
#define STUDIO_BRIDGE_H

#include <atomic>
#include <cstdint>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#ifndef _WIN32
#include <sys/types.h>
#endif

namespace ygo {

struct StartupSyncResult {
	bool ok{false};
	bool ran{false};
	int packs_updated{0};
	int art_updated_count{0};
	int art_failed_count{0};
	bool art_substantive_alert{false};
	std::string art_change_note;
	std::string error_message;
	std::vector<uint32_t> updated_pic_codes;
};

class StudioBridge {
public:
	StudioBridge() = default;
	~StudioBridge();

	StudioBridge(const StudioBridge&) = delete;
	StudioBridge& operator=(const StudioBridge&) = delete;

	static std::string FindStudioRoot();
	static std::string FindPythonExecutable();

	void RunStartupSyncAsync(const std::string& profile_dir = ".");
	void WaitForStartupSync();
	StartupSyncResult GetStartupSyncResult() const;
	bool ConsumeStartupSyncResult(StartupSyncResult& out);

	bool EnsureStudioServerRunning(int& out_port, std::string& out_url, std::string& out_token, const std::string& profile_dir = ".");
	void StopStudioServer();
	bool IsStudioServerRunning() const;

	bool SubscribePack(const std::string& source, const std::string& match_id_if_promote = "", std::string* out_message = nullptr, const std::string& profile_dir = ".");
	bool StageMatchTempPack(const std::string& source, const std::string& match_id, bool allow_untrusted, std::string& out_error_json, const std::string& profile_dir = ".");
	bool PurgeMatchTemp(const std::string& match_id = "", const std::string& profile_dir = ".");
	bool ArchiveMatchReplay(const std::string& match_id, const std::string& replay_path, const std::string& profile_dir = ".");
	bool ExtractReplayCards(const std::string& replay_path, std::vector<std::string>& out_cdbs, std::vector<std::string>& out_strings, std::vector<std::string>& out_scripts, std::vector<std::string>& out_pics, const std::string& profile_dir = ".");

	bool IsVanillaLanOverrideAllowed(const std::string& profile_dir = ".") const;
	std::string RunStudioCommandJson(const std::vector<std::string>& args, const std::string& profile_dir = ".", int timeout_ms = 5000);

	std::atomic<bool> sync_complete{false};

private:
	struct CommandOutput {
		int exit_code{-1};
		std::string stdout_text;
		std::string stderr_text;
		std::string spawn_error;
	};

	static std::string ResolvePythonPathParent(const std::string& studio_root);
	static std::string ResolveBridgeLibraryPath(const std::string& studio_root);
	static CommandOutput RunStudioCli(const std::vector<std::string>& args, const std::string& profile_dir, int timeout_ms = 120000);
	bool IsServerProcessAliveLocked() const;
	void CleanupServerLocked();

	mutable std::mutex sync_mutex_;
	std::thread sync_thread_;
	std::atomic<bool> sync_in_progress_{false};
	StartupSyncResult sync_result_;

	mutable std::mutex server_mutex_;
	std::thread server_drain_thread_;
	int server_port_{0};
	std::string server_url_;
	std::string server_token_;
#ifdef _WIN32
	void* server_process_handle_{nullptr};
	void* server_stdout_handle_{nullptr};
	unsigned long server_pid_{0};
#else
	pid_t server_pid_{-1};
	int server_stdout_fd_{-1};
#endif
};

extern StudioBridge* gStudioBridge;

} // namespace ygo

#endif // STUDIO_BRIDGE_H
