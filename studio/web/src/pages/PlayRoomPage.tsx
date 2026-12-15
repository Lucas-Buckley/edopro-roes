import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Check,
  CheckCircle2,
  Cloud,
  Copy,
  Globe,
  Laptop,
  Lock,
  Network,
  Play,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Square,
  UserCheck,
  Wifi,
} from "lucide-react";
import {
  studioApi,
  type DecodedRoomPayload,
  type EndpointsDiscovery,
  type P2PJoinTunnelStatus,
  type RoomRequiredPack,
  type RoomStatusResponse,
  type StudioStatus,
} from "../api/client";
import type { ToastKind } from "../components/ToastBanner";

export interface PlayRoomPageProps {
  status: StudioStatus | null;
  onRefreshStatus: () => Promise<void>;
  onRoomActiveChange: (active: boolean) => void;
  notify: (kind: ToastKind, title: string, message?: string) => void;
}

interface JoinTransportGuidance {
  tone: "emerald" | "cyan" | "amber";
  title: string;
  detail: string;
  hostSideSummary: string;
}

function getJoinTransportGuidance(
  transportHint: string | undefined,
  host: string,
  port: number,
  env: { tailscaleAvailable: boolean; cloudflaredAvailable: boolean }
): JoinTransportGuidance {
  const hint = (transportHint || "direct").toLowerCase();
  if (hint === "p2p_iroh") {
    return {
      tone: "emerald",
      title: "Built-in Encrypted P2P — zero extra setup required",
      detail:
        "Automatic hole punching + encrypted relay fallback. Studio opens a local 127.0.0.1 proxy automatically when you click Sync & Prepare to Join.",
      hostSideSummary: "Zero setup (built-in encrypted P2P + automatic relay fallback)",
    };
  }
  if (hint === "upnp" || hint === "nat-pmp") {
    return {
      tone: "emerald",
      title: "No extra network setup required to join",
      detail:
        "Standard outbound internet works — you do not need UPnP, port forwarding, or Tailscale.",
      hostSideSummary: "No extra network setup (normal internet works)",
    };
  }
  if (hint === "tailscale") {
    return {
      tone: env.tailscaleAvailable ? "cyan" : "amber",
      title: env.tailscaleAvailable
        ? "Tailscale required (detected on your device)"
        : "Tailscale required to join this room",
      detail: env.tailscaleAvailable
        ? "Ensure your Tailscale client is signed into the host's Tailnet (or shared node) before joining."
        : "Both players must be on the same Tailscale Tailnet. Tailscale was not detected locally on this device.",
      hostSideSummary: "Must be connected to your Tailscale Tailnet",
    };
  }
  if (hint === "cloudflared") {
    return {
      tone: env.cloudflaredAvailable ? "cyan" : "amber",
      title: env.cloudflaredAvailable
        ? "Cloudflare TCP client required (cloudflared detected)"
        : "Cloudflare TCP client (cloudflared) required",
      detail: `EDOPro uses raw TCP: run \`cloudflared access tcp --hostname ${host} --url 127.0.0.1:${port}\`, then connect EDOPro to 127.0.0.1:${port}.`,
      hostSideSummary: `Need \`cloudflared access tcp\` for raw TCP (tunnel: ${host})`,
    };
  }
  if (hint === "lan") {
    return {
      tone: "amber",
      title: "Same local network (LAN) required",
      detail:
        "You must be on the same local Wi-Fi / router (or LAN VPN) as the host.",
      hostSideSummary: "Must be on the same local Wi-Fi / LAN",
    };
  }
  if (hint === "loopback") {
    return {
      tone: "amber",
      title: "Same machine only (localhost)",
      detail: "127.0.0.1 is only reachable from the host's own computer.",
      hostSideSummary: "This machine only (127.0.0.1)",
    };
  }
  return {
    tone: "cyan",
    title: "Direct host connection",
    detail:
      "Requires standard outbound internet access (no UPnP or port forwarding on your side) if the host is public, or shared LAN/VPN if private.",
    hostSideSummary: "Direct access to the listed host & port",
  };
}

export function PlayRoomPage({
  status,
  onRefreshStatus,
  onRoomActiveChange,
  notify,
}: PlayRoomPageProps) {
  // Host room state
  const [roomStatus, setRoomStatus] = useState<RoomStatusResponse | null>(null);
  const [discovery, setDiscovery] = useState<EndpointsDiscovery | null>(null);
  const [probingNetwork, setProbingNetwork] = useState(false);

  const [roomName, setRoomName] = useState("EDOPro Custom Room");
  const [roomPassword, setRoomPassword] = useState("");
  const [portInput, setPortInput] = useState("7911");
  const [hostCreatorId, setHostCreatorId] = useState("");
  const [hostDisplayName, setHostDisplayName] = useState("");
  const [tryUpnp, setTryUpnp] = useState(true);
  const [useQuickTunnel, setUseQuickTunnel] = useState(false);
  const [useP2PTunnel, setUseP2PTunnel] = useState<boolean>(true);
  const [p2pPrefTouched, setP2pPrefTouched] = useState(false);
  const [selectedPackKeys, setSelectedPackKeys] = useState<string[] | null>(
    null
  );
  const [startingRoom, setStartingRoom] = useState(false);
  const [stoppingRoom, setStoppingRoom] = useState(false);
  const [copiedRoomCode, setCopiedRoomCode] = useState(false);

  // Join room state
  const [joinCodeInput, setJoinCodeInput] = useState("");
  const [decoding, setDecoding] = useState(false);
  const [decodedRoom, setDecodedRoom] = useState<DecodedRoomPayload | null>(
    null
  );
  const [syncingJoinPacks, setSyncingJoinPacks] = useState(false);
  const [joinReady, setJoinReady] = useState(false);
  const [joinTunnel, setJoinTunnel] = useState<P2PJoinTunnelStatus | null>(null);
  const [stoppingJoinTunnel, setStoppingJoinTunnel] = useState(false);
  const [trustingHost, setTrustingHost] = useState(false);
  const [copiedHostAddr, setCopiedHostAddr] = useState(false);

  const subscribedPacks = useMemo(() => {
    const subs = status?.subscriptions || {};
    return Object.entries(subs)
      .map(([key, sub]) => ({ ...sub, pack_key: sub.pack_key || key }))
      .sort((a, b) => a.pack_key.localeCompare(b.pack_key));
  }, [status]);

  // Initialize selected packs to all subscribed packs once loaded
  useEffect(() => {
    if (selectedPackKeys === null && subscribedPacks.length > 0) {
      setSelectedPackKeys(subscribedPacks.map((p) => p.pack_key));
    }
  }, [subscribedPacks, selectedPackKeys]);

  const loadRoomAndDiscovery = useCallback(
    async (probePort = 7911) => {
      setProbingNetwork(true);
      try {
        const [rStatus, endpoints] = await Promise.all([
          studioApi.getRoomStatus(),
          studioApi.getRoomEndpoints(probePort, tryUpnp),
        ]);
        setRoomStatus(rStatus);
        onRoomActiveChange(Boolean(rStatus.active));
        setDiscovery(endpoints);
        setJoinTunnel(rStatus.join_tunnel || null);
        if (!p2pPrefTouched && endpoints.p2p_tunnel) {
          setUseP2PTunnel(
            Boolean(endpoints.p2p_tunnel.available && endpoints.p2p_tunnel.mode !== "off")
          );
        }
      } catch (err) {
        notify(
          "warning",
          "Could not probe room endpoints",
          err instanceof Error ? err.message : "Network check failed"
        );
      } finally {
        setProbingNetwork(false);
      }
    },
    [onRoomActiveChange, notify, tryUpnp]
  );

  useEffect(() => {
    loadRoomAndDiscovery(7911);
    // Run initial probe once on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const togglePackSelection = (packKey: string) => {
    const current = selectedPackKeys ?? subscribedPacks.map((p) => p.pack_key);
    if (current.includes(packKey)) {
      setSelectedPackKeys(current.filter((k) => k !== packKey));
    } else {
      setSelectedPackKeys([...current, packKey]);
    }
  };

  const handleStartHosting = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsedPort = Number.parseInt(portInput, 10);
    if (!Number.isFinite(parsedPort) || parsedPort < 1 || parsedPort > 65535) {
      notify("warning", "Invalid port", "Port must be between 1 and 65535.");
      return;
    }

    const activeKeys =
      selectedPackKeys ?? subscribedPacks.map((p) => p.pack_key);
    const requiredPacks: RoomRequiredPack[] = subscribedPacks
      .filter((p) => activeKeys.includes(p.pack_key))
      .map((p) => ({
        pack_key: p.pack_key,
        source_url: p.source_url || p.source || "",
        compat_sha256: p.compat_sha256 || "",
        public_key: p.public_key || "",
      }));

    setStartingRoom(true);
    try {
      const res = await studioApi.hostRoom({
        port: parsedPort,
        room_name: roomName.trim() || "EDOPro Custom Room",
        room_password: roomPassword,
        host_creator_id: hostCreatorId.trim(),
        host_display_name: hostDisplayName.trim(),
        required_packs: requiredPacks,
        try_upnp: tryUpnp,
        use_quick_tunnel: useQuickTunnel,
        use_p2p_tunnel: p2pPrefTouched ? useP2PTunnel : null,
      });
      setRoomStatus(res);
      onRoomActiveChange(Boolean(res.active));
      notify(
        "success",
        "Room is live!",
        "Copy the EDOPRO-ROOM invite code and share it with your friends."
      );
    } catch (err) {
      notify(
        "error",
        "Could not start room",
        err instanceof Error ? err.message : "Failed to host room"
      );
    } finally {
      setStartingRoom(false);
    }
  };

  const handleStopHosting = async () => {
    setStoppingRoom(true);
    try {
      await studioApi.stopRoom();
      onRoomActiveChange(false);
      await loadRoomAndDiscovery(Number.parseInt(portInput, 10) || 7911);
      notify("info", "Room stopped", "UPnP port mapping and tunnels closed.");
    } catch (err) {
      notify(
        "error",
        "Stop failed",
        err instanceof Error ? err.message : "Unable to stop room"
      );
    } finally {
      setStoppingRoom(false);
    }
  };

  const handleCopyRoomCode = async () => {
    if (!roomStatus?.room_code) return;
    try {
      await navigator.clipboard.writeText(roomStatus.room_code);
      setCopiedRoomCode(true);
      setTimeout(() => setCopiedRoomCode(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  const decodeCode = async (raw: string) => {
    const trimmed = raw.trim();
    if (!trimmed) {
      notify("warning", "Paste a room invite code first");
      return;
    }
    setDecoding(true);
    setJoinReady(false);
    try {
      const res = await studioApi.decodeRoomCode(trimmed);
      setDecodedRoom(res.room);
    } catch (err) {
      setDecodedRoom(null);
      notify(
        "error",
        "Invalid room code",
        err instanceof Error ? err.message : "Could not decode EDOPRO-ROOM code"
      );
    } finally {
      setDecoding(false);
    }
  };

  const handleJoinCodeChange = (val: string) => {
    setJoinCodeInput(val);
    if (!val.trim()) {
      setDecodedRoom(null);
      setJoinReady(false);
    }
  };

  const handleJoinCodePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const pasted = e.clipboardData.getData("text");
    if (pasted.trim().startsWith("EDOPRO-ROOM-") && pasted.trim().length > 24) {
      void decodeCode(pasted);
    }
  };

  const handleTrustHost = async () => {
    if (!decodedRoom?.host_creator_id) return;
    setTrustingHost(true);
    try {
      await studioApi.addTrusted({
        creator_id: decodedRoom.host_creator_id,
        display_name: decodedRoom.host_display_name || decodedRoom.host_creator_id,
        note: `Trusted from room "${decodedRoom.room_name || "Custom Room"}"`,
      });
      await onRefreshStatus();
      notify(
        "success",
        `Trusted host ${decodedRoom.host_creator_id}`,
        "Match-temp cards from this creator will load cleanly."
      );
    } catch (err) {
      notify(
        "error",
        "Could not trust host",
        err instanceof Error ? err.message : "Failed to trust creator"
      );
    } finally {
      setTrustingHost(false);
    }
  };

  const evaluatedJoinPacks = useMemo(() => {
    if (!decodedRoom) return [];
    const subs = status?.subscriptions || {};
    const pins = status?.tofu_pins || {};

    return decodedRoom.required_packs.map((rp) => {
      const installed = subs[rp.pack_key];
      const pinnedKey = pins[rp.pack_key];
      let syncState: "ready" | "outdated" | "missing" = "missing";
      if (installed) {
        syncState =
          !rp.compat_sha256 || installed.compat_sha256 === rp.compat_sha256
            ? "ready"
            : "outdated";
      }

      let tofuBadge: "pinned" | "key_present" | "unsigned" | "key_mismatch" =
        "unsigned";
      if (rp.public_key) {
        if (pinnedKey && pinnedKey !== rp.public_key) {
          tofuBadge = "key_mismatch";
        } else if (pinnedKey && pinnedKey === rp.public_key) {
          tofuBadge = "pinned";
        } else {
          tofuBadge = "key_present";
        }
      }

      return {
        ...rp,
        syncState,
        tofuBadge,
      };
    });
  }, [decodedRoom, status]);

  const handleSyncAndPrepareJoin = async () => {
    if (!decodedRoom) return;
    const needed = evaluatedJoinPacks.filter((p) => p.syncState !== "ready");

    setSyncingJoinPacks(true);
    try {
      if (needed.length > 0) {
        for (const pack of needed) {
          const src = pack.source_url || pack.pack_key;
          const [cid, pid] = pack.pack_key.includes("/")
            ? pack.pack_key.split("/", 2)
            : [undefined, undefined];
          await studioApi.subscribePack({
            source: src,
            creator_id: cid,
            pack_id: pid,
          });
        }
        await onRefreshStatus();
      }

      let activeTunnel: P2PJoinTunnelStatus | null = null;
      if (decodedRoom.p2p_ticket) {
        activeTunnel = await studioApi.startRoomJoinTunnel({
          ticket: decodedRoom.p2p_ticket,
        });
        setJoinTunnel(activeTunnel);
      }

      setJoinReady(true);
      const targetAddr = activeTunnel?.listen
        ? activeTunnel.listen
        : `${decodedRoom.host}:${decodedRoom.port}`;
      notify(
        "success",
        needed.length === 0
          ? activeTunnel?.listen
            ? "Encrypted P2P tunnel connected!"
            : "All required packs are already synced!"
          : `Synced ${needed.length} required pack${needed.length === 1 ? "" : "s"}`,
        `Connect to ${targetAddr} in EDOPro.`
      );
    } catch (err) {
      notify(
        "error",
        "Prepare to join failed",
        err instanceof Error
          ? err.message
          : "Could not sync packs or start P2P tunnel"
      );
    } finally {
      setSyncingJoinPacks(false);
    }
  };

  const handleStopJoinTunnel = async () => {
    setStoppingJoinTunnel(true);
    try {
      await studioApi.stopRoomJoinTunnel();
      setJoinTunnel(null);
      setJoinReady(false);
      notify("info", "P2P join tunnel disconnected");
    } catch (err) {
      notify(
        "error",
        "Could not stop P2P tunnel",
        err instanceof Error ? err.message : "Failed to disconnect P2P tunnel"
      );
    } finally {
      setStoppingJoinTunnel(false);
    }
  };

  const handleCopyHostAddress = async () => {
    if (!decodedRoom) return;
    const addr =
      joinTunnel?.active && joinTunnel.listen
        ? joinTunnel.listen
        : `${decodedRoom.host}:${decodedRoom.port}`;
    try {
      await navigator.clipboard.writeText(addr);
      setCopiedHostAddr(true);
      setTimeout(() => setCopiedHostAddr(false), 1800);
    } catch {
      notify("warning", "Clipboard unavailable");
    }
  };

  const hostIsTrusted = Boolean(
    decodedRoom?.host_creator_id &&
      status?.trusted_creators?.[decodedRoom.host_creator_id]
  );

  const p2pAvailable = Boolean(discovery?.p2p_tunnel?.available);
  const p2pEnabled = Boolean(p2pAvailable && discovery?.p2p_tunnel?.mode !== "off");
  const cloudflaredAvailable = Boolean(discovery?.cloudflared?.available);
  const upnpMapped = Boolean(discovery?.upnp?.ok);
  const tailscaleAvailable = Boolean(discovery?.tailscale?.available);
  const activeKeys = selectedPackKeys ?? subscribedPacks.map((p) => p.pack_key);

  const liveHostJoinGuidance = roomStatus?.primary_endpoint
    ? getJoinTransportGuidance(
        roomStatus.primary_endpoint.transport_hint,
        roomStatus.primary_endpoint.host,
        roomStatus.primary_endpoint.port,
        { tailscaleAvailable, cloudflaredAvailable }
      )
    : null;
  const decodedJoinGuidance = decodedRoom
    ? getJoinTransportGuidance(
        decodedRoom.transport_hint,
        decodedRoom.host,
        decodedRoom.port,
        { tailscaleAvailable, cloudflaredAvailable }
      )
    : null;

  return (
    <div>
      <header className="page-header">
        <div>
          <h1 className="page-title">
            <Radio size={22} color="var(--accent-emerald)" />
            <span>Play &amp; Host Room</span>
          </h1>
          <p className="page-subtitle">
            Host a zero-upkeep room with automatic UPnP, Tailscale, or
            Cloudflare Tunnel discovery, or paste a friend&apos;s{" "}
            <span className="mono">EDOPRO-ROOM-</span> invite code to verify and
            sync packs in one click.
          </p>
        </div>
      </header>

      <div className="grid-2" style={{ alignItems: "start" }}>
        {/* Host Room Wizard */}
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <Wifi size={16} color="var(--accent-amber)" />
              <span>Host Room for Friends</span>
            </h2>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={probingNetwork}
              onClick={() =>
                loadRoomAndDiscovery(Number.parseInt(portInput, 10) || 7911)
              }
            >
              <RefreshCw size={13} className={probingNetwork ? "spin" : ""} />
              <span>Re-probe Network</span>
            </button>
          </div>

          {/* Live Network Reachability Status */}
          <div
            style={{
              background: "var(--bg-input)",
              border: "1px solid var(--border-subtle)",
              borderRadius: "var(--radius-md)",
              padding: 12,
              marginBottom: 14,
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                marginBottom: 8,
              }}
            >
              <span className="field-label" style={{ color: "var(--text-primary)" }}>
                Reachability Discovery
              </span>
              {discovery?.status_badge ? (
                <span
                  className={`badge ${
                    p2pEnabled || upnpMapped || tailscaleAvailable
                      ? "badge-emerald"
                      : "badge-amber"
                  }`}
                >
                  {discovery.status_badge}
                </span>
              ) : null}
            </div>

            <div className="pack-meta-row" style={{ marginBottom: 8 }}>
              <span
                className={`badge ${
                  roomStatus?.p2p_tunnel?.active || p2pEnabled
                    ? "badge-emerald"
                    : p2pAvailable
                    ? "badge-cyan"
                    : ""
                }`}
                title={discovery?.p2p_tunnel?.relay_summary || "Built-in encrypted P2P TCP tunnel"}
              >
                <ShieldCheck size={12} />
                <span>
                  {roomStatus?.p2p_tunnel?.active
                    ? "Built-in P2P: Active"
                    : p2pEnabled
                    ? "Built-in P2P: Ready"
                    : p2pAvailable
                    ? "Built-in P2P: Off"
                    : "Built-in P2P: Unavailable"}
                </span>
              </span>

              <span
                className={`badge ${upnpMapped ? "badge-emerald" : ""}`}
                title={discovery?.upnp?.error || "UPnP / NAT-PMP port mapping"}
              >
                <Globe size={12} />
                <span>
                  {upnpMapped
                    ? `UPnP: ${discovery?.upnp?.external_ip || "Mapped"}`
                    : "UPnP: Unavailable"}
                </span>
              </span>

              <span
                className={`badge ${tailscaleAvailable ? "badge-cyan" : ""}`}
              >
                <Network size={12} />
                <span>
                  {tailscaleAvailable
                    ? `Tailscale: ${discovery?.tailscale?.ip}`
                    : "Tailscale: Offline"}
                </span>
              </span>

              <span
                className={`badge ${
                  roomStatus?.tunnel_url
                    ? "badge-emerald"
                    : cloudflaredAvailable
                    ? "badge-cyan"
                    : ""
                }`}
              >
                <Cloud size={12} />
                <span>
                  {roomStatus?.tunnel_url
                    ? "Quick Tunnel: Active"
                    : cloudflaredAvailable
                    ? "Cloudflare Tunnel: Ready"
                    : "Cloudflare Tunnel: Not Installed"}
                </span>
              </span>

              {discovery?.lan_ip ? (
                <span className="badge">
                  <Laptop size={12} />
                  <span>LAN: {discovery.lan_ip}</span>
                </span>
              ) : null}
            </div>

            {discovery?.guidance?.length ? (
              <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                {discovery.guidance[0]}
              </div>
            ) : null}
          </div>

          {/* Active Hosted Room Banner */}
          {roomStatus?.active && roomStatus.room_code ? (
            <div
              style={{
                background: "rgba(16, 185, 129, 0.08)",
                border: "1px solid var(--accent-emerald-border)",
                borderRadius: "var(--radius-md)",
                padding: 14,
                marginBottom: 16,
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 10,
                  marginBottom: 10,
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <span className="badge badge-emerald">LIVE ROOM</span>
                  <strong style={{ fontSize: 14 }}>
                    {roomStatus.room_info?.room_name || "EDOPro Custom Room"}
                  </strong>
                </div>
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={handleStopHosting}
                  disabled={stoppingRoom}
                >
                  <Square size={12} />
                  <span>{stoppingRoom ? "Stopping..." : "Stop Hosting"}</span>
                </button>
              </div>

              <div className="field-group" style={{ marginBottom: 10 }}>
                <span className="field-label">Shareable Room Invite Code</span>
                <div className="code-box">
                  <span style={{ fontSize: 11.5 }}>{roomStatus.room_code}</span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={handleCopyRoomCode}
                  >
                    {copiedRoomCode ? <Check size={13} /> : <Copy size={13} />}
                    <span>{copiedRoomCode ? "Copied!" : "Copy Code"}</span>
                  </button>
                </div>
              </div>

              <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                Primary endpoint:{" "}
                <span className="mono" style={{ color: "var(--text-primary)" }}>
                  {roomStatus.primary_endpoint?.host}:
                  {roomStatus.primary_endpoint?.port}
                </span>{" "}
                ({roomStatus.primary_endpoint?.label}) •{" "}
                {roomStatus.required_packs.length} required pack(s)
              </div>
              {roomStatus.p2p_tunnel?.active ? (
                <div
                  style={{
                    fontSize: 12,
                    color: "var(--accent-emerald)",
                    marginTop: 4,
                  }}
                >
                  Built-in Encrypted P2P active{" "}
                  <span style={{ color: "var(--text-secondary)" }}>
                    ({roomStatus.p2p_tunnel.custom_relays?.length
                      ? `custom relays: ${roomStatus.p2p_tunnel.custom_relays.join(", ")}`
                      : "default multi-region relay fallback"})
                  </span>
                </div>
              ) : null}
              {liveHostJoinGuidance ? (
                <div
                  style={{
                    fontSize: 12,
                    color: "var(--text-secondary)",
                    marginTop: 4,
                  }}
                >
                  Friends joining need:{" "}
                  <strong style={{ color: "var(--text-primary)" }}>
                    {liveHostJoinGuidance.hostSideSummary}
                  </strong>
                </div>
              ) : null}
            </div>
          ) : null}

          {/* Host Configuration Form */}
          <form onSubmit={handleStartHosting}>
            <div className="grid-2" style={{ gap: 10 }}>
              <div className="field-group">
                <label className="field-label" htmlFor="host-room-name">
                  Room Name
                </label>
                <input
                  id="host-room-name"
                  type="text"
                  className="input"
                  value={roomName}
                  onChange={(e) => setRoomName(e.target.value)}
                  placeholder="Friday Night Custom Duels"
                />
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="host-room-port">
                  Room Port
                </label>
                <input
                  id="host-room-port"
                  type="number"
                  min={1}
                  max={65535}
                  className="input mono"
                  value={portInput}
                  onChange={(e) => setPortInput(e.target.value)}
                />
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="host-room-password">
                  Room Password (optional)
                </label>
                <input
                  id="host-room-password"
                  type="text"
                  className="input"
                  value={roomPassword}
                  onChange={(e) => setRoomPassword(e.target.value)}
                  placeholder="Leave blank for open room"
                />
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="host-display-name">
                  Your Display Name (optional)
                </label>
                <input
                  id="host-display-name"
                  type="text"
                  className="input"
                  value={hostDisplayName}
                  onChange={(e) => setHostDisplayName(e.target.value)}
                  placeholder="e.g. Lucas"
                />
              </div>
            </div>

            <div className="field-group" style={{ marginTop: 10 }}>
              <label className="field-label" htmlFor="host-creator-id">
                Your Creator ID (optional, lets friends trust you in 1 click)
              </label>
              <input
                id="host-creator-id"
                type="text"
                className="input"
                value={hostCreatorId}
                onChange={(e) => setHostCreatorId(e.target.value)}
                placeholder="e.g. lucas-buckley"
              />
            </div>

            <div style={{ marginTop: 14 }}>
              <div className="field-label" style={{ marginBottom: 6 }}>
                Required Custom Packs ({activeKeys.length} selected)
              </div>
              {subscribedPacks.length === 0 ? (
                <div
                  style={{
                    fontSize: 12,
                    color: "var(--text-muted)",
                    padding: "8px 10px",
                    border: "1px dashed var(--border-subtle)",
                    borderRadius: "var(--radius-sm)",
                  }}
                >
                  No subscribed custom packs yet — room will be hosted with
                  vanilla EDOPro cards only.
                </div>
              ) : (
                <div className="list-stack" style={{ maxHeight: 165, overflowY: "auto" }}>
                  {subscribedPacks.map((p) => (
                    <label
                      key={p.pack_key}
                      className="list-row checkbox-row"
                      style={{ padding: "7px 10px" }}
                    >
                      <input
                        type="checkbox"
                        checked={activeKeys.includes(p.pack_key)}
                        onChange={() => togglePackSelection(p.pack_key)}
                      />
                      <span style={{ flex: 1, fontSize: 13 }}>
                        <strong>{p.display_name || p.pack_id}</strong>{" "}
                        <span className="mono" style={{ fontSize: 11.5, color: "var(--accent-cyan)" }}>
                          ({p.pack_key})
                        </span>
                      </span>
                      <span className="badge mono">
                        {p.passcodes?.length ?? 0} cards
                      </span>
                    </label>
                  ))}
                </div>
              )}
            </div>

            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: 16,
                marginTop: 14,
                paddingTop: 12,
                borderTop: "1px solid var(--border-subtle)",
              }}
            >
              <label
                className="checkbox-row"
                style={{
                  fontSize: 12.5,
                  opacity: p2pAvailable ? 1 : 0.6,
                }}
                title={
                  p2pAvailable
                    ? "Embed a zero-setup encrypted P2P tunnel ticket in the room code"
                    : discovery?.p2p_tunnel?.reason || "Bundled edopro-tunnel binary unavailable"
                }
              >
                <input
                  type="checkbox"
                  checked={useP2PTunnel}
                  disabled={Boolean(discovery && !p2pAvailable)}
                  onChange={(e) => {
                    setP2pPrefTouched(true);
                    setUseP2PTunnel(e.target.checked);
                  }}
                />
                <span>Use Built-in P2P Tunnel (Zero-setup)</span>
              </label>

              <label className="checkbox-row" style={{ fontSize: 12.5 }}>
                <input
                  type="checkbox"
                  checked={tryUpnp}
                  onChange={(e) => setTryUpnp(e.target.checked)}
                />
                <span>Auto-map router port via UPnP / NAT-PMP</span>
              </label>

              <label
                className="checkbox-row"
                style={{
                  fontSize: 12.5,
                  opacity: cloudflaredAvailable ? 1 : 0.6,
                }}
                title={
                  cloudflaredAvailable
                    ? "Creates a temporary *.trycloudflare.com TCP tunnel"
                    : "Install cloudflared CLI to enable Quick Tunnels"
                }
              >
                <input
                  type="checkbox"
                  checked={useQuickTunnel}
                  disabled={!cloudflaredAvailable}
                  onChange={(e) => setUseQuickTunnel(e.target.checked)}
                />
                <span>Start Cloudflare Quick Tunnel</span>
              </label>
            </div>

            <div style={{ marginTop: 14, display: "flex", justifyContent: "flex-end" }}>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={startingRoom}
              >
                <Play size={14} />
                <span>
                  {startingRoom
                    ? "Starting Room..."
                    : roomStatus?.active
                    ? "Restart & Update Invite Code"
                    : "Host Room & Generate Invite"}
                </span>
              </button>
            </div>
          </form>
        </section>

        {/* Join by Room Code */}
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title">
              <ShieldCheck size={16} color="var(--accent-cyan)" />
              <span>Join by Room Code</span>
            </h2>
          </div>

          <p style={{ margin: "0 0 10px", fontSize: 12.5, color: "var(--text-secondary)" }}>
            Paste your friend&apos;s <span className="mono">EDOPRO-ROOM-</span>{" "}
            invite code to inspect their endpoint, trust status, and required
            custom packs before syncing.
          </p>

          <div
            style={{
              background: "var(--bg-input)",
              border: "1px solid var(--border-subtle)",
              borderRadius: "var(--radius-md)",
              padding: "10px 12px",
              marginBottom: 14,
              fontSize: 12,
              color: "var(--text-secondary)",
            }}
          >
            <div
              className="field-label"
              style={{ color: "var(--text-primary)", marginBottom: 4 }}
            >
              Joining Network Requirements
            </div>
            <div style={{ marginBottom: 4 }}>
              Joining is simpler than hosting — you{" "}
              <strong style={{ color: "var(--text-primary)" }}>
                never need UPnP or router port forwarding
              </strong>
              . Requirements depend only on how the host exposes their room:
            </div>
            <ul style={{ margin: 0, paddingLeft: 16, lineHeight: 1.55 }}>
              <li>
                <strong>Built-in P2P (Default):</strong> Zero extra setup — Studio
                automatically opens a local encrypted bridge (
                <span className="mono">127.0.0.1</span>).
              </li>
              <li>
                <strong>UPnP / Public Host:</strong> Normal outbound internet
                only (no extra setup).
              </li>
              <li>
                <strong>Tailscale:</strong> Must be signed into the host&apos;s
                Tailscale Tailnet.
              </li>
              <li>
                <strong>LAN:</strong> Must be on the same local Wi-Fi / LAN.
              </li>
              <li>
                <strong>Cloudflare Tunnel:</strong> Requires{" "}
                <span className="mono">cloudflared access tcp</span> for raw
                EDOPro TCP.
              </li>
            </ul>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              void decodeCode(joinCodeInput);
            }}
          >
            <div className="field-group">
              <label className="field-label" htmlFor="join-room-code-input">
                Friend&apos;s Room Invite Code
              </label>
              <textarea
                id="join-room-code-input"
                className="textarea mono"
                style={{ fontSize: 12, minHeight: 74 }}
                value={joinCodeInput}
                onChange={(e) => handleJoinCodeChange(e.target.value)}
                onPaste={handleJoinCodePaste}
                placeholder="Paste EDOPRO-ROOM-... invite code here"
              />
            </div>
            <div style={{ marginTop: 10, display: "flex", justifyContent: "flex-end" }}>
              <button
                type="submit"
                className="btn btn-cyan btn-sm"
                disabled={decoding}
              >
                <RefreshCw size={13} className={decoding ? "spin" : ""} />
                <span>{decoding ? "Decoding..." : "Inspect Room Code"}</span>
              </button>
            </div>
          </form>

          {decodedRoom ? (
            <div
              style={{
                marginTop: 16,
                paddingTop: 16,
                borderTop: "1px solid var(--border-subtle)",
                display: "flex",
                flexDirection: "column",
                gap: 12,
              }}
            >
              <div
                style={{
                  background: "var(--bg-elevated)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-md)",
                  padding: 13,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    marginBottom: 8,
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 15 }}>
                      {decodedRoom.room_name || "EDOPro Custom Room"}
                    </div>
                    <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      Host:{" "}
                      <strong>
                        {decodedRoom.host_display_name ||
                          decodedRoom.host_creator_id ||
                          "Unknown Host"}
                      </strong>
                      {decodedRoom.host_creator_id ? (
                        <span className="mono" style={{ color: "var(--accent-cyan)" }}>
                          {" "}
                          ({decodedRoom.host_creator_id})
                        </span>
                      ) : null}
                    </div>
                  </div>

                  <div className="pack-meta-row">
                    <span className="badge badge-cyan mono">
                      {decodedRoom.transport_hint || "direct"}
                    </span>
                    {decodedRoom.room_password ? (
                      <span className="badge badge-amber">
                        <Lock size={11} />
                        <span>Password</span>
                      </span>
                    ) : null}
                  </div>
                </div>

                <div className="code-box" style={{ marginBottom: 10 }}>
                  <span>
                    {joinTunnel?.active && joinTunnel.listen
                      ? joinTunnel.listen
                      : `${decodedRoom.host}:${decodedRoom.port}`}
                  </span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={handleCopyHostAddress}
                  >
                    {copiedHostAddr ? <Check size={12} /> : <Copy size={12} />}
                    <span>
                      {copiedHostAddr
                        ? "Copied"
                        : joinTunnel?.active
                        ? "Copy Local Bridge"
                        : "Copy Address"}
                    </span>
                  </button>
                </div>
                {joinTunnel?.active && joinTunnel.listen ? (
                  <div
                    style={{
                      fontSize: 11.5,
                      color: "var(--accent-emerald)",
                      marginBottom: 8,
                    }}
                  >
                    Encrypted P2P bridge active at{" "}
                    <span className="mono">{joinTunnel.listen}</span> (LAN direct
                    fallback: {decodedRoom.host}:{decodedRoom.port})
                  </div>
                ) : null}

                {decodedJoinGuidance ? (
                  <div
                    className={`callout callout-${decodedJoinGuidance.tone}`}
                    style={{ marginBottom: decodedRoom.host_creator_id ? 10 : 0 }}
                  >
                    <Network size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                    <div style={{ fontSize: 12 }}>
                      <div>
                        <strong>{decodedJoinGuidance.title}</strong>
                      </div>
                      <div style={{ marginTop: 2 }}>
                        {decodedJoinGuidance.detail}
                      </div>
                    </div>
                  </div>
                ) : null}

                {decodedRoom.host_creator_id ? (
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: 10,
                    }}
                  >
                    {hostIsTrusted ? (
                      <span className="badge badge-emerald">
                        <ShieldCheck size={12} />
                        <span>Trusted Opponent</span>
                      </span>
                    ) : (
                      <span className="badge badge-amber">
                        <ShieldAlert size={12} />
                        <span>Not in Trusted Opponents</span>
                      </span>
                    )}
                    {!hostIsTrusted ? (
                      <button
                        type="button"
                        className="btn btn-sm btn-cyan"
                        disabled={trustingHost}
                        onClick={handleTrustHost}
                      >
                        <UserCheck size={13} />
                        <span>
                          {trustingHost ? "Trusting..." : "Trust Host"}
                        </span>
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>

              {/* Required Packs Table */}
              <div>
                <div className="field-label" style={{ marginBottom: 6 }}>
                  Host&apos;s Required Custom Packs (
                  {evaluatedJoinPacks.length})
                </div>
                {evaluatedJoinPacks.length === 0 ? (
                  <div className="callout callout-emerald">
                    <CheckCircle2 size={15} style={{ flexShrink: 0 }} />
                    <span>
                      No custom packs required for this room—ready to join
                      immediately!
                    </span>
                  </div>
                ) : (
                  <div style={{ overflowX: "auto" }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Pack</th>
                          <th>Signature</th>
                          <th>Local Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {evaluatedJoinPacks.map((rp) => (
                          <tr key={rp.pack_key}>
                            <td>
                              <div className="mono" style={{ color: "var(--accent-cyan)", fontSize: 12 }}>
                                {rp.pack_key}
                              </div>
                              {rp.source_url ? (
                                <div
                                  style={{
                                    fontSize: 11,
                                    color: "var(--text-muted)",
                                    maxWidth: 230,
                                    overflow: "hidden",
                                    textOverflow: "ellipsis",
                                    whiteSpace: "nowrap",
                                  }}
                                  title={rp.source_url}
                                >
                                  {rp.source_url}
                                </div>
                              ) : null}
                            </td>
                            <td>
                              {rp.tofuBadge === "pinned" ? (
                                <span className="badge badge-emerald">
                                  <ShieldCheck size={11} />
                                  <span>Pinned</span>
                                </span>
                              ) : rp.tofuBadge === "key_present" ? (
                                <span className="badge badge-cyan">
                                  <ShieldCheck size={11} />
                                  <span>Signed</span>
                                </span>
                              ) : rp.tofuBadge === "key_mismatch" ? (
                                <span className="badge badge-rose">
                                  <ShieldAlert size={11} />
                                  <span>Key Changed!</span>
                                </span>
                              ) : (
                                <span className="badge badge-amber">
                                  <span>Unsigned</span>
                                </span>
                              )}
                            </td>
                            <td>
                              {rp.syncState === "ready" ? (
                                <span className="badge badge-emerald">
                                  <CheckCircle2 size={11} />
                                  <span>Matched</span>
                                </span>
                              ) : rp.syncState === "outdated" ? (
                                <span className="badge badge-amber">
                                  <span>Update Needed</span>
                                </span>
                              ) : (
                                <span className="badge badge-rose">
                                  <span>Not Installed</span>
                                </span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={syncingJoinPacks}
                  onClick={handleSyncAndPrepareJoin}
                >
                  <RefreshCw
                    size={15}
                    className={syncingJoinPacks ? "spin" : ""}
                  />
                  <span>
                    {syncingJoinPacks
                      ? decodedRoom.p2p_ticket
                        ? "Syncing & Connecting P2P Tunnel..."
                        : "Syncing Required Packs..."
                      : decodedRoom.p2p_ticket
                      ? "Sync, Connect P2P & Prepare"
                      : "Sync & Prepare to Join"}
                  </span>
                </button>

                {joinTunnel?.active ? (
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={stoppingJoinTunnel}
                    onClick={handleStopJoinTunnel}
                  >
                    <Square size={12} />
                    <span>
                      {stoppingJoinTunnel ? "Disconnecting..." : "Disconnect P2P Tunnel"}
                    </span>
                  </button>
                ) : null}
              </div>

              {joinReady ? (
                <div className="callout callout-emerald">
                  <CheckCircle2 size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                  <div>
                    <strong>Ready to Duel!</strong> Launch EDOPro and join{" "}
                    <span className="mono">
                      {joinTunnel?.active && joinTunnel.listen
                        ? joinTunnel.listen
                        : `${decodedRoom.host}:${decodedRoom.port}`}
                    </span>
                    {decodedRoom.room_password ? (
                      <>
                        {" "}
                        with password{" "}
                        <span className="mono">{decodedRoom.room_password}</span>
                      </>
                    ) : null}
                    .
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
}
