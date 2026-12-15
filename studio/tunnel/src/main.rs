use std::env;
use std::io::{self, Write};
use std::net::SocketAddr;
use std::str::FromStr;
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use iroh::endpoint::presets;
use iroh::{Endpoint, EndpointAddr, RelayConfig, RelayMap, RelayMode, RelayUrl, TransportAddr};
use serde::{Deserialize, Serialize};
use tokio::io::AsyncWriteExt;
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::Mutex;

const DEFAULT_ALPN: &str = "edopro-tunnel/1";
const TICKET_PREFIX: &str = "edpt1_";
const STREAM_MAGIC_OPEN: u8 = 0x01;

#[derive(Debug, Clone, Serialize, Deserialize)]
struct TunnelTicket {
    v: u8,
    addr: EndpointAddr,
    #[serde(default = "default_alpn_string")]
    alpn: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    custom_relays: Vec<String>,
}

fn default_alpn_string() -> String {
    DEFAULT_ALPN.to_string()
}

#[derive(Debug, Serialize)]
struct ProbeOutput {
    ok: bool,
    backend: &'static str,
    version: &'static str,
    platforms: [&'static str; 3],
}

#[derive(Debug, Serialize)]
struct HostReadyOutput {
    status: &'static str,
    ticket: String,
    endpoint_id: String,
    relays: Vec<String>,
    direct_addrs: Vec<String>,
    custom_relays: Vec<String>,
}

#[derive(Debug, Serialize)]
struct JoinReadyOutput {
    status: &'static str,
    listen: String,
    host: String,
    port: u16,
    remote_endpoint_id: String,
    relays: Vec<String>,
}

fn print_json_line<T: Serialize>(value: &T) -> Result<()> {
    let serialized = serde_json::to_string(value)?;
    let mut stdout = io::stdout().lock();
    writeln!(stdout, "{serialized}")?;
    stdout.flush()?;
    Ok(())
}

fn parse_env_relay_urls() -> Vec<String> {
    env::var("EDOPRO_TUNNEL_RELAY_URLS")
        .unwrap_or_default()
        .split([',', '\n', ';', ' '])
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToOwned::to_owned)
        .collect()
}

fn parse_relay_map(urls: &[String]) -> Result<(RelayMap, Vec<String>)> {
    let mut configs = Vec::new();
    let mut normalized = Vec::new();
    for raw in urls {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            continue;
        }
        let relay_url = RelayUrl::from_str(trimmed)
            .with_context(|| format!("Invalid P2P relay URL: {trimmed}"))?;
        normalized.push(relay_url.to_string());
        configs.push(RelayConfig::from(relay_url));
    }
    if configs.is_empty() {
        bail!("No valid P2P relay URLs were supplied");
    }
    Ok((RelayMap::from_iter(configs), normalized))
}

async fn build_endpoint(
    alpn: Option<&str>,
    relay_urls: &[String],
    no_default_relay: bool,
) -> Result<(Endpoint, Vec<String>)> {
    let mut builder = if no_default_relay {
        Endpoint::builder(presets::Minimal).relay_mode(RelayMode::Disabled)
    } else if !relay_urls.is_empty() {
        let (relay_map, _normalized) = parse_relay_map(relay_urls)?;
        Endpoint::builder(presets::N0).relay_mode(RelayMode::Custom(relay_map))
    } else {
        Endpoint::builder(presets::N0)
    };

    if let Some(proto) = alpn {
        builder = builder.alpns(vec![proto.as_bytes().to_vec()]);
    }

    let endpoint = builder.bind().await.context("Failed to bind iroh P2P endpoint")?;
    let active_relays: Vec<String> = if no_default_relay {
        Vec::new()
    } else if !relay_urls.is_empty() {
        parse_relay_map(relay_urls)?.1
    } else {
        vec!["default (n0 public multi-region relays)".to_string()]
    };
    Ok((endpoint, active_relays))
}

fn encode_ticket(ticket: &TunnelTicket) -> Result<String> {
    let json = serde_json::to_vec(ticket)?;
    Ok(format!("{TICKET_PREFIX}{}", URL_SAFE_NO_PAD.encode(json)))
}

fn decode_ticket(raw: &str) -> Result<TunnelTicket> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        bail!("P2P tunnel ticket is empty");
    }
    let payload = trimmed.strip_prefix(TICKET_PREFIX).unwrap_or(trimmed);
    let bytes = URL_SAFE_NO_PAD
        .decode(payload)
        .or_else(|_| base64::engine::general_purpose::STANDARD.decode(payload))
        .context("Invalid base64 encoding in P2P tunnel ticket")?;
    let ticket: TunnelTicket =
        serde_json::from_slice(&bytes).context("Invalid JSON payload in P2P tunnel ticket")?;
    if ticket.v != 1 {
        bail!("Unsupported P2P tunnel ticket version: {}", ticket.v);
    }
    Ok(ticket)
}

fn extract_addr_details(addr: &EndpointAddr) -> (Vec<String>, Vec<String>) {
    let mut relays = Vec::new();
    let mut direct_addrs = Vec::new();
    for transport in &addr.addrs {
        match transport {
            TransportAddr::Relay(url) => relays.push(url.to_string()),
            TransportAddr::Ip(sock) => direct_addrs.push(sock.to_string()),
            _ => {}
        }
    }
    (relays, direct_addrs)
}

async fn relay_tcp_and_quic(
    mut tcp: TcpStream,
    mut quic_send: iroh::endpoint::SendStream,
    mut quic_recv: iroh::endpoint::RecvStream,
) -> Result<()> {
    let _ = tcp.set_nodelay(true);
    let (mut tcp_read, mut tcp_write) = tcp.split();

    let up = async {
        tokio::io::copy(&mut tcp_read, &mut quic_send).await?;
        let _ = quic_send.finish();
        Ok::<(), io::Error>(())
    };
    let down = async {
        tokio::io::copy(&mut quic_recv, &mut tcp_write).await?;
        let _ = tcp_write.shutdown().await;
        Ok::<(), io::Error>(())
    };

    tokio::try_join!(up, down)?;
    Ok(())
}

async fn handle_host_stream(
    target_addr: Arc<String>,
    send: iroh::endpoint::SendStream,
    mut recv: iroh::endpoint::RecvStream,
) {
    let mut magic = [0u8; 1];
    if recv.read_exact(&mut magic).await.is_err() || magic[0] != STREAM_MAGIC_OPEN {
        return;
    }
    let tcp = match TcpStream::connect(target_addr.as_str()).await {
        Ok(stream) => stream,
        Err(err) => {
            eprintln!("edopro-tunnel host failed to connect to target {target_addr}: {err}");
            return;
        }
    };
    if let Err(err) = relay_tcp_and_quic(tcp, send, recv).await {
        let msg = err.to_string();
        if !msg.contains("closed") && !msg.contains("reset") {
            eprintln!("edopro-tunnel host stream ended: {msg}");
        }
    }
}

async fn handle_host_connection(incoming: iroh::endpoint::Incoming, target_addr: Arc<String>) {
    let conn = match incoming.await {
        Ok(c) => c,
        Err(err) => {
            eprintln!("edopro-tunnel incoming connection error: {err}");
            return;
        }
    };
    loop {
        match conn.accept_bi().await {
            Ok((send, recv)) => {
                let target = Arc::clone(&target_addr);
                tokio::spawn(handle_host_stream(target, send, recv));
            }
            Err(_) => break,
        }
    }
}

async fn wait_for_shutdown_signal() {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{SignalKind, signal};
        let mut sigterm = signal(SignalKind::terminate()).ok();
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {},
            _ = async {
                if let Some(ref mut s) = sigterm {
                    s.recv().await;
                } else {
                    std::future::pending::<()>().await;
                }
            } => {},
        }
    }
    #[cfg(not(unix))]
    {
        let _ = tokio::signal::ctrl_c().await;
    }
}

async fn cmd_host(
    target: String,
    cli_relays: Vec<String>,
    no_default_relay: bool,
    online_timeout_ms: u64,
    alpn: String,
) -> Result<()> {
    let effective_relays = if cli_relays.is_empty() && !no_default_relay {
        parse_env_relay_urls()
    } else {
        cli_relays
    };

    let (_, custom_relay_list) = if !effective_relays.is_empty() && !no_default_relay {
        parse_relay_map(&effective_relays)?
    } else {
        // Still allow encoding custom_relays in ticket only when non-empty and not disabled
        (RelayMap::empty(), Vec::new())
    };

    let (endpoint, _) = build_endpoint(Some(&alpn), &effective_relays, no_default_relay).await?;

    if !no_default_relay {
        let _ = tokio::time::timeout(
            Duration::from_millis(online_timeout_ms),
            endpoint.online(),
        )
        .await;
    }

    // Wait briefly for direct address discovery if address list is completely empty.
    for _ in 0..10 {
        let addr = endpoint.addr();
        if !addr.addrs.is_empty() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(25)).await;
    }

    let addr = endpoint.addr();
    let (relays, direct_addrs) = extract_addr_details(&addr);
    let ticket_struct = TunnelTicket {
        v: 1,
        addr: addr.clone(),
        alpn: alpn.clone(),
        custom_relays: custom_relay_list.clone(),
    };
    let ticket = encode_ticket(&ticket_struct)?;

    print_json_line(&HostReadyOutput {
        status: "ready",
        ticket,
        endpoint_id: endpoint.id().to_string(),
        relays,
        direct_addrs,
        custom_relays: custom_relay_list,
    })?;

    let target_arc = Arc::new(target);
    let shutdown = wait_for_shutdown_signal();
    tokio::pin!(shutdown);

    loop {
        tokio::select! {
            _ = &mut shutdown => {
                break;
            }
            incoming = endpoint.accept() => {
                let Some(incoming) = incoming else {
                    break;
                };
                let target = Arc::clone(&target_arc);
                tokio::spawn(handle_host_connection(incoming, target));
            }
        }
    }

    endpoint.close().await;
    Ok(())
}

async fn connect_with_timeout(
    endpoint: &Endpoint,
    remote_addr: EndpointAddr,
    alpn: &str,
    timeout_ms: u64,
) -> Result<iroh::endpoint::Connection> {
    let conn = tokio::time::timeout(
        Duration::from_millis(timeout_ms),
        endpoint.connect(remote_addr, alpn.as_bytes()),
    )
    .await
    .map_err(|_| anyhow!("Timed out connecting to host P2P tunnel after {timeout_ms}ms"))?
    .context("Failed to connect to host P2P tunnel")?;
    Ok(conn)
}

async fn get_or_reconnect(
    endpoint: &Endpoint,
    shared_conn: &Arc<Mutex<Option<iroh::endpoint::Connection>>>,
    ticket: &TunnelTicket,
    timeout_ms: u64,
) -> Result<iroh::endpoint::Connection> {
    let mut guard = shared_conn.lock().await;
    if let Some(conn) = guard.as_ref()
        && conn.close_reason().is_none()
    {
        return Ok(conn.clone());
    }
    let fresh =
        connect_with_timeout(endpoint, ticket.addr.clone(), &ticket.alpn, timeout_ms).await?;
    *guard = Some(fresh.clone());
    Ok(fresh)
}

async fn handle_join_tcp(
    tcp: TcpStream,
    endpoint: Endpoint,
    shared_conn: Arc<Mutex<Option<iroh::endpoint::Connection>>>,
    ticket: Arc<TunnelTicket>,
    connect_timeout_ms: u64,
) {
    let conn = match get_or_reconnect(&endpoint, &shared_conn, &ticket, connect_timeout_ms).await {
        Ok(c) => c,
        Err(err) => {
            eprintln!("edopro-tunnel join connect failed: {err}");
            return;
        }
    };
    let (mut send, recv) = match conn.open_bi().await {
        Ok(pair) => pair,
        Err(_) => {
            // Reconnect once if stale connection dropped just before open_bi.
            {
                let mut guard = shared_conn.lock().await;
                *guard = None;
            }
            let fresh =
                match get_or_reconnect(&endpoint, &shared_conn, &ticket, connect_timeout_ms).await {
                    Ok(c) => c,
                    Err(err) => {
                        eprintln!("edopro-tunnel join reconnect failed: {err}");
                        return;
                    }
                };
            match fresh.open_bi().await {
                Ok(pair) => pair,
                Err(err) => {
                    eprintln!("edopro-tunnel join open_bi failed: {err}");
                    return;
                }
            }
        }
    };
    if send.write_all(&[STREAM_MAGIC_OPEN]).await.is_err() {
        return;
    }
    if let Err(err) = relay_tcp_and_quic(tcp, send, recv).await {
        let msg = err.to_string();
        if !msg.contains("closed") && !msg.contains("reset") {
            eprintln!("edopro-tunnel join stream ended: {msg}");
        }
    }
}

async fn cmd_join(
    raw_ticket: String,
    listen: String,
    cli_relays: Vec<String>,
    no_default_relay: bool,
    connect_timeout_ms: u64,
) -> Result<()> {
    let ticket = decode_ticket(&raw_ticket)?;

    // Precedence: --no-default-relay > explicit local relay override > ticket.custom_relays > default n0
    let effective_relays = if no_default_relay {
        Vec::new()
    } else if !cli_relays.is_empty() {
        cli_relays
    } else {
        let env_relays = parse_env_relay_urls();
        if !env_relays.is_empty() {
            env_relays
        } else {
            ticket.custom_relays.clone()
        }
    };

    let (endpoint, active_relays) =
        build_endpoint(None, &effective_relays, no_default_relay).await?;

    let initial_conn =
        connect_with_timeout(&endpoint, ticket.addr.clone(), &ticket.alpn, connect_timeout_ms)
            .await?;

    let listener = TcpListener::bind(&listen)
        .await
        .with_context(|| format!("Failed to bind local TCP listener at {listen}"))?;
    let local_addr: SocketAddr = listener.local_addr()?;

    let shared_conn = Arc::new(Mutex::new(Some(initial_conn)));
    let ticket_arc = Arc::new(ticket);

    print_json_line(&JoinReadyOutput {
        status: "ready",
        listen: local_addr.to_string(),
        host: local_addr.ip().to_string(),
        port: local_addr.port(),
        remote_endpoint_id: ticket_arc.addr.id.to_string(),
        relays: active_relays,
    })?;

    let shutdown = wait_for_shutdown_signal();
    tokio::pin!(shutdown);

    loop {
        tokio::select! {
            _ = &mut shutdown => {
                break;
            }
            accepted = listener.accept() => {
                let Ok((tcp, _)) = accepted else {
                    break;
                };
                let ep = endpoint.clone();
                let sc = Arc::clone(&shared_conn);
                let tk = Arc::clone(&ticket_arc);
                tokio::spawn(handle_join_tcp(tcp, ep, sc, tk, connect_timeout_ms));
            }
        }
    }

    if let Some(conn) = shared_conn.lock().await.take() {
        conn.close(0u8.into(), b"tunnel shutdown");
    }
    endpoint.close().await;
    Ok(())
}

fn parse_flag_value(args: &[String], i: &mut usize, flag: &str) -> Result<String> {
    *i += 1;
    args.get(*i)
        .cloned()
        .ok_or_else(|| anyhow!("Missing value for {flag}"))
}

fn print_usage() {
    eprintln!(
        "Usage:\n  edopro-tunnel probe\n  edopro-tunnel host --target <host:port> [--relay-url <url>] [--no-default-relay] [--online-timeout-ms <ms>]\n  edopro-tunnel join --ticket <ticket> [--listen <host:port>] [--relay-url <url>] [--no-default-relay] [--connect-timeout-ms <ms>]"
    );
}

#[tokio::main]
async fn main() -> Result<()> {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        print_usage();
        std::process::exit(2);
    }

    let sub = args[1].as_str();
    let mut i = 2usize;

    match sub {
        "probe" => {
            print_json_line(&ProbeOutput {
                ok: true,
                backend: "iroh",
                version: "1.7.0",
                platforms: ["darwin", "linux", "windows"],
            })?;
            Ok(())
        }
        "host" => {
            let mut target = String::from("127.0.0.1:7911");
            let mut relays = Vec::new();
            let mut no_default_relay = false;
            let mut online_timeout_ms: u64 = 5000;
            let mut alpn = DEFAULT_ALPN.to_string();

            while i < args.len() {
                match args[i].as_str() {
                    "--target" => target = parse_flag_value(&args, &mut i, "--target")?,
                    "--relay-url" => relays.push(parse_flag_value(&args, &mut i, "--relay-url")?),
                    "--no-default-relay" => no_default_relay = true,
                    "--online-timeout-ms" => {
                        online_timeout_ms =
                            parse_flag_value(&args, &mut i, "--online-timeout-ms")?.parse()?;
                    }
                    "--alpn" => alpn = parse_flag_value(&args, &mut i, "--alpn")?,
                    other => bail!("Unknown option for host: {other}"),
                }
                i += 1;
            }
            cmd_host(target, relays, no_default_relay, online_timeout_ms, alpn).await
        }
        "join" => {
            let mut ticket = String::new();
            let mut listen = String::from("127.0.0.1:0");
            let mut relays = Vec::new();
            let mut no_default_relay = false;
            let mut connect_timeout_ms: u64 = 15000;

            while i < args.len() {
                match args[i].as_str() {
                    "--ticket" => ticket = parse_flag_value(&args, &mut i, "--ticket")?,
                    "--listen" => listen = parse_flag_value(&args, &mut i, "--listen")?,
                    "--relay-url" => relays.push(parse_flag_value(&args, &mut i, "--relay-url")?),
                    "--no-default-relay" => no_default_relay = true,
                    "--connect-timeout-ms" => {
                        connect_timeout_ms =
                            parse_flag_value(&args, &mut i, "--connect-timeout-ms")?.parse()?;
                    }
                    other => bail!("Unknown option for join: {other}"),
                }
                i += 1;
            }
            if ticket.is_empty() {
                bail!("--ticket is required for join");
            }
            cmd_join(ticket, listen, relays, no_default_relay, connect_timeout_ms).await
        }
        "-h" | "--help" => {
            print_usage();
            Ok(())
        }
        other => {
            print_usage();
            bail!("Unknown subcommand: {other}");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    #[test]
    fn ticket_roundtrip_preserves_custom_relays() {
        let rng = iroh::SecretKey::from_bytes(&[7u8; 32]);
        let id = rng.public();
        let addr = EndpointAddr::from_parts(id, Vec::<TransportAddr>::new());
        let original = TunnelTicket {
            v: 1,
            addr,
            alpn: DEFAULT_ALPN.to_string(),
            custom_relays: vec!["https://relay.example.invalid/".to_string()],
        };
        let encoded = encode_ticket(&original).expect("encode");
        assert!(encoded.starts_with(TICKET_PREFIX));
        let decoded = decode_ticket(&encoded).expect("decode");
        assert_eq!(decoded.v, 1);
        assert_eq!(decoded.addr.id, id);
        assert_eq!(decoded.custom_relays, original.custom_relays);
    }

    #[tokio::test]
    async fn host_and_join_relay_tcp_echo_loopback() {
        // Bind a mock EDOPro room TCP echo server on 127.0.0.1:0.
        let echo_listener = TcpListener::bind("127.0.0.1:0").await.expect("bind echo");
        let echo_addr = echo_listener.local_addr().expect("echo addr");
        let echo_task = tokio::spawn(async move {
            while let Ok((mut sock, _)) = echo_listener.accept().await {
                tokio::spawn(async move {
                    let mut buf = [0u8; 2048];
                    loop {
                        let n = match sock.read(&mut buf).await {
                            Ok(0) | Err(_) => break,
                            Ok(n) => n,
                        };
                        if sock.write_all(&buf[..n]).await.is_err() {
                            break;
                        }
                    }
                });
            }
        });

        let (host_ep, _) = build_endpoint(Some(DEFAULT_ALPN), &[], true)
            .await
            .expect("host ep");
        for _ in 0..20 {
            if !host_ep.addr().addrs.is_empty() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(15)).await;
        }
        let host_addr = host_ep.addr();
        assert!(
            !host_addr.addrs.is_empty(),
            "loopback host endpoint should publish at least one direct IP address"
        );

        let host_ep_accept = host_ep.clone();
        let echo_target = Arc::new(echo_addr.to_string());
        let accept_task = tokio::spawn(async move {
            while let Some(incoming) = host_ep_accept.accept().await {
                let target = Arc::clone(&echo_target);
                tokio::spawn(handle_host_connection(incoming, target));
            }
        });

        let ticket = TunnelTicket {
            v: 1,
            addr: host_addr,
            alpn: DEFAULT_ALPN.to_string(),
            custom_relays: Vec::new(),
        };

        let (join_ep, _) = build_endpoint(None, &[], true).await.expect("join ep");
        let conn = connect_with_timeout(&join_ep, ticket.addr.clone(), &ticket.alpn, 5000)
            .await
            .expect("join connect");
        let shared_conn = Arc::new(Mutex::new(Some(conn)));
        let local_listener = TcpListener::bind("127.0.0.1:0").await.expect("bind join");
        let local_addr = local_listener.local_addr().expect("local addr");

        let join_ep_clone = join_ep.clone();
        let shared_clone = Arc::clone(&shared_conn);
        let ticket_arc = Arc::new(ticket);
        let join_task = tokio::spawn(async move {
            while let Ok((tcp, _)) = local_listener.accept().await {
                let ep = join_ep_clone.clone();
                let sc = Arc::clone(&shared_clone);
                let tk = Arc::clone(&ticket_arc);
                tokio::spawn(handle_join_tcp(tcp, ep, sc, tk, 5000));
            }
        });

        let mut client = TcpStream::connect(local_addr).await.expect("tcp connect");
        let payload = b"ROES_P2P_TUNNEL_PING_0123456789";
        client.write_all(payload).await.expect("write payload");
        let mut echoed = vec![0u8; payload.len()];
        client.read_exact(&mut echoed).await.expect("read echoed");
        assert_eq!(&echoed[..], payload);

        drop(client);
        join_task.abort();
        accept_task.abort();
        echo_task.abort();
        join_ep.close().await;
        host_ep.close().await;
    }
}
