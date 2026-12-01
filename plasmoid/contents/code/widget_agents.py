#!/usr/bin/env python3
import gzip
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
from urllib.request import ProxyHandler, Request, build_opener


PI_DASHBOARD_SESSIONS = "http://127.0.0.1:8040/api/sessions"


def agent_sources():
    path = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "ai-usage/agents.json"
    sources = json.loads(path.read_text()) if path.exists() else {"dashboard_origin": None, "include_vps": False}
    if (not isinstance(sources, dict) or set(sources) != {"dashboard_origin", "include_vps"}
            or type(sources["include_vps"]) is not bool
            or (sources["dashboard_origin"] is not None and not isinstance(sources["dashboard_origin"], str))
            or (sources["include_vps"] and not sources["dashboard_origin"])):
        raise ValueError("Invalid AI Usage agent-source configuration")
    return sources


def local_pi_identities(proc):
    directory = Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser() / "all-model/members"
    identities = {}
    boot = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
    for path in directory.glob("*.json"):
        try:
            member = json.loads(path.read_text())
            pid = member["pid"]
            if type(pid) is not int or not konsole_agent(pid, proc):
                continue
            started = int((proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19])
            if path.stat().st_mtime + 1 < boot + started / os.sysconf("SC_CLK_TCK"):
                continue
            identity = member["session"]
            if not isinstance(identity, str) or not identity:
                raise ValueError(f"Invalid Pi session identity for PID {pid}")
            if identity in identities and identities[identity] != pid:
                raise ValueError("Ambiguous local Pi session identity")
            if pid in identities.values() and identities.get(identity) != pid:
                raise ValueError(f"Ambiguous local Pi identities for PID {pid}")
            identities[identity] = pid
        except (FileNotFoundError, ProcessLookupError):
            continue
    return identities


def vps_counts():
    result = subprocess.run(["busctl", "--user", "--auto-start=no", "--json=short", "call",
        "org.communicationmanager.Manager", "/org/communicationmanager/Manager",
        "org.communicationmanager.Manager", "GetState"], capture_output=True, text=True, timeout=1, check=True)
    state = json.loads(json.loads(result.stdout)["data"][0])
    if state.get("remote_inventory_error"):
        raise ValueError("VPS inventory unavailable: " + str(state["remote_inventory_error"]))
    if "remote_inventory_error" not in state or not isinstance(state.get("agents"), list):
        raise ValueError("Invalid VPS inventory response")
    counts, seen = {"working": 0, "idle": 0}, set()
    for row in state["agents"]:
        if row.get("machine") != "vps":
            continue
        identity, provenance = row["id"], row.get("provenance", {})
        if (identity != "vps:" + row["session_id"] or identity in seen
                or any(provenance.get(key) != value for key, value in
                       {"provider": "pi", "kind": "interactive", "live": True,
                        "identity_verified": True, "tab_verified": True}.items())
                or row["state"] not in ("working", "idle", "waiting_for_you")):
            raise ValueError("Unverified or duplicate VPS agent")
        seen.add(identity)
        counts["working" if row["state"] == "working" else "idle"] += 1
    return counts


PI_SESSIONS_MAX_AGE = 4.5


def dashboard_sessions_gzip():
    # The widget and Click Analytics each poll every 5 s; one tunnel fetch of the roster serves both.
    cache = Path(os.environ["XDG_RUNTIME_DIR"]) / "ai-usage-pi-sessions.json.gz"
    try:
        if time.time() - cache.stat().st_mtime < PI_SESSIONS_MAX_AGE:
            return cache.read_bytes()
    except FileNotFoundError:
        pass
    request = Request(PI_DASHBOARD_SESSIONS, headers={"Accept-Encoding": "gzip"})
    with build_opener(ProxyHandler({})).open(request, timeout=3) as response:
        # The roster is ~2 MB uncompressed and is polled every 5 s over the VPS tunnel.
        if response.headers.get("Content-Encoding") != "gzip":
            raise ValueError("Pi dashboard sessions response is not gzip-encoded")
        body = response.read()
    temporary = cache.with_name(f"{cache.name}.{os.getpid()}.tmp")
    temporary.write_bytes(body)
    temporary.replace(cache)
    return body


def pi_sessions(proc=Path("/proc")):
    # The dashboard observes Pi lifecycle directly; an Intercom disconnect is not an idle agent.
    payload = json.loads(gzip.decompress(dashboard_sessions_gzip()))
    if not isinstance(payload, dict) or payload.get("success") is not True or not isinstance(payload.get("data"), list):
        raise ValueError("Invalid Pi dashboard sessions response")
    result = []
    origin = agent_sources()["dashboard_origin"]
    identities = local_pi_identities(proc) if origin is not None else {}
    for session in payload["data"]:
        if not isinstance(session, dict):
            raise ValueError("Invalid Pi dashboard session record")
        if session.get("originDeviceId") != origin:
            continue
        pid = identities.get(session.get("id")) if origin is not None else session.get("pid")
        if session.get("status") == "ended" or type(pid) is not int or not konsole_agent(pid, proc):
            continue
        if (proc / str(pid) / "comm").read_text().strip() != "pi":
            continue
        status = session["status"]
        if status not in ("active", "idle", "streaming"):
            raise ValueError(f"Unknown Pi dashboard status for PID {pid}: {status!r}")
        if session.get("dataUnavailable") is not False:
            raise ValueError(f"Pi dashboard live data unavailable for PID {pid}")
        compacting = session.get("compacting", False)
        if type(compacting) is not bool:
            raise ValueError(f"Invalid Pi compaction state for PID {pid}")
        question = session.get("currentTool") in ("ask_user", "ask_user_question")
        working = compacting or (status == "streaming" and not question)
        result.append({"pid": pid, "id": session["id"], "status": "working" if working else "idle"})
    return result


PROVIDERS = ("pi", "claude", "codex")
CODEX_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PermissionRequest", "Stop", "Interrupt", "SessionEnd")


def process_environment(process):
    return dict(entry.split("=", 1) for entry in (process / "environ").read_text().split("\0") if "=" in entry)


def codex_state_dir():
    return Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")).expanduser() / "ai-usage/agents/codex"


def konsole_agent(pid, proc=Path("/proc")):
    try:
        process = proc / str(pid)
        if process.stat().st_uid != os.getuid():
            return False
        provider = (process / "comm").read_text().strip()
        if provider not in PROVIDERS:
            return False
        stat = (process / "stat").read_text().rsplit(")", 1)[1].split()
        if int(stat[4]) == 0 or stat[0] in ("Z", "X"):
            return False
        if not os.readlink(process / "fd/0").startswith("/dev/pts/"):
            return False
        args = (process / "cmdline").read_bytes().split(b"\0")
        headless = (b"--print", b"-p", b"--mode", b"--no-input", b"--agent-id") if provider != "codex" else (b"exec", b"e", b"review", b"app-server", b"agents")
        if any(arg in headless for arg in args):
            return False
        env = (process / "environ").read_bytes().split(b"\0")
        if any(entry.startswith((b"PI_SUBAGENT_RUN_ID=", b"PI_SUBAGENT_CHILD_AGENT=", b"PI_SUBAGENT_PARENT_SESSION=")) for entry in env):
            return False
        seen = set()
        while pid > 1 and pid not in seen:
            seen.add(pid)
            process = proc / str(pid)
            command = (process / "comm").read_text().strip()
            if command == "konsole":
                return True
            # A terminal inherited from a parent agent does not make a worker a main agent.
            if len(seen) > 1 and command in PROVIDERS:
                return False
            pid = int((process / "stat").read_text().rsplit(")", 1)[1].split()[1])
        return False
    except (FileNotFoundError, ProcessLookupError):
        return False


def count_agents(sessions, proc=Path("/proc")):
    working = idle = 0
    seen = set()
    for session in sessions:
        pid = session["pid"]
        if pid in seen or not konsole_agent(pid, proc):
            continue
        if "procStart" in session and str(session["procStart"]) != (proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]:
            continue
        seen.add(pid)
        status = session.get("status", "").split(" · ", 1)[0]
        if status in ("idle", "waiting", "tool:ask_user", "tool:ask_user_question"):
            idle += 1
        elif status in ("thinking", "busy", "working", "shell") or status.startswith("tool:"):
            working += 1
        else:
            raise ValueError(f"Unknown agent status for {session['id']}: {status!r}")
    return {"working": working, "idle": idle}


def native_sessions(directory, provider, proc=Path("/proc")):
    result = []
    for path in directory.glob("*.json"):
        # Dead/headless presence files cannot poison counts with stale or malformed state.
        try:
            pid = int(path.stem)
            if not konsole_agent(pid, proc):
                continue
            session = json.loads(path.read_text())
        except (FileNotFoundError, ProcessLookupError):
            continue
        if session["pid"] != pid:
            raise ValueError(f"Presence PID mismatch in {path}")
        if provider == "claude" and session["kind"] != "interactive":
            continue
        if str(session["procStart"]) != (proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]:
            continue
        result.append({**session, "id": session["sessionId"]})
    return result


def local_snapshot(proc=Path("/proc")):
    try:
        candidates = {int(path.name): (path / "comm").read_text().strip()
                      for path in proc.glob("[0-9]*") if konsole_agent(int(path.name), proc)}
        sessions = pi_sessions(proc) if "pi" in candidates.values() else []
        if "claude" in candidates.values():
            home = Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
            sessions += native_sessions(home / "sessions", "claude", proc)
        if "codex" in candidates.values():
            sessions += native_sessions(codex_state_dir(), "codex", proc)
        live = [session for session in sessions if session["pid"] in candidates]
        errors = []
        for pid, provider in candidates.items():
            if not any(session["pid"] == pid for session in live):
                detail = {"codex": "approve the AI Usage hook in /hooks and restart the session",
                          "pi": f"live presence missing from Pi dashboard at {PI_DASHBOARD_SESSIONS}",
                          "claude": "live presence missing"}[provider]
                errors.append(f"{provider} PID {pid}: {detail}")
        counts = count_agents(live, proc)
        if errors: counts["error"] = "Agent counts incomplete: " + "; ".join(errors)
        return counts
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, IndexError) as exc:
        return {"error": f"Agent counts unavailable: {exc}"}


def snapshot(proc=Path("/proc")):
    try:
        sources = agent_sources()
    except (OSError, ValueError, TypeError) as exc:
        return {"error": f"Agent counts unavailable: {exc}"}
    counts = local_snapshot(proc)
    if not sources["include_vps"]:
        return counts
    errors = [counts["error"]] if counts.get("error") else []
    failures = list(errors) if "working" not in counts else []
    try:
        remote = vps_counts()
        local = {key: counts[key] for key in ("working", "idle")} if "working" in counts else None
        counts = {key: remote[key] + (local[key] if local is not None else 0) for key in ("working", "idle")}
        counts["source_counts"] = {"local": local, "vps": remote}
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        errors.append(f"VPS: {exc}")
        failures.append(f"VPS: {exc}")
    if failures:
        counts["source_errors"] = failures
    if errors:
        detail = "; ".join(error.removeprefix("Agent counts incomplete: ").removeprefix("Agent counts unavailable: ") for error in errors)
        counts["error"] = ("Agent counts incomplete: " if "working" in counts else "Agent counts unavailable: ") + detail
    return counts


def codex_hook(event, proc=Path("/proc"), pid=None):
    pid = os.getppid() if pid is None else pid
    while pid > 1:
        process = proc / str(pid)
        stat = (process / "stat").read_text().rsplit(")", 1)[1].split()
        if (process / "comm").read_text().strip() == "codex":
            break
        pid = int(stat[1])
    else:
        raise RuntimeError("Codex hook has no Codex ancestor")
    if not konsole_agent(pid, proc):
        return
    name = event["hook_event_name"]
    if name not in CODEX_EVENTS:
        raise ValueError(f"Unsupported Codex hook event: {name}")
    directory = codex_state_dir()
    path = directory / f"{pid}.json"
    if name == "SessionEnd":
        path.unlink(missing_ok=True)
        return
    question = name == "PreToolUse" and event.get("tool_name") in ("AskUserQuestion", "request_user_input")
    status = "idle" if question or name in ("SessionStart", "PermissionRequest", "Stop", "Interrupt") else "working"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    state = {"pid": pid, "procStart": stat[19], "sessionId": event["session_id"], "status": status, "event": name}
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(state))
    temporary.chmod(0o600)
    temporary.replace(path)


def install_codex_hooks():
    home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
    path = home / "hooks.json"
    config = json.loads(path.read_text()) if path.exists() else {}
    hooks = config.setdefault("hooks", {})
    command = "python3 " + shlex.quote(str(Path(__file__).resolve())) + " --codex-hook"
    changed = False
    for event in CODEX_EVENTS:
        groups = hooks.setdefault(event, [])
        if any(handler.get("command") == command for group in groups for handler in group["hooks"]):
            continue
        groups.append({"hooks": [{"type": "command", "command": command, "timeout": 3}]})
        changed = True
    if changed:
        home.mkdir(parents=True, exist_ok=True)
        if path.exists():
            backup = home / f"hooks.json.ai-usage-{time.time_ns()}.bak"
            backup.write_bytes(path.read_bytes())
            backup.chmod(0o600)
        temporary = path.with_suffix(".ai-usage.tmp")
        temporary.write_text(json.dumps(config, indent=2) + "\n")
        temporary.chmod(0o600)
        temporary.replace(path)
    print("AI Usage Codex hooks installed. Review and approve them in Codex /hooks, then restart existing Codex sessions.")


if __name__ == "__main__":
    if "--install-codex-hooks" in sys.argv:
        install_codex_hooks()
    elif "--codex-hook" in sys.argv:
        codex_hook(json.load(sys.stdin))
    else:
        result = snapshot()
        print(json.dumps(result, separators=(",", ":")))
        if "error" in result:
            print(result["error"], file=sys.stderr)
            sys.exit(1)
