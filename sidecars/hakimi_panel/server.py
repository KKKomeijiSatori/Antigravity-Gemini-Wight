#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Antigravity Native Sidecar Server for Gemini Hakimi Token & Rate-Limit Widget
(反重力哈基米记账内置 Sidecar 面板服务)
"""

import os
import re
import csv
import io
import hashlib
import ssl
import sys
import socket
import threading
import urllib.request
import json
import time
import glob
import ctypes
import signal
import sqlite3
import urllib.parse
import subprocess
from datetime import datetime, timezone, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SIDE_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.abspath(os.path.join(SIDE_DIR, "..", ".."))
ASSETS_DIR = os.path.join(PLUGIN_DIR, "assets")
CONFIG_PATH = os.path.join(PLUGIN_DIR, "config", "config.json")
LEDGER_DB_PATH = os.path.join(PLUGIN_DIR, "config", "ledger_cache.db")
PID_FILE = os.path.join(PLUGIN_DIR, "config", "pet.pid")
PRICING_PATH = os.path.join(PLUGIN_DIR, "src", "Pricing.json")
QUOTES_PATH = os.path.join(ASSETS_DIR, "quotes.json")
WIDGET_PS1 = os.path.join(PLUGIN_DIR, "src", "HakimiWidget.ps1")
_DOWNLOADS_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
EXPORTS_DIR = _DOWNLOADS_DIR if os.path.isdir(_DOWNLOADS_DIR) else os.path.join(PLUGIN_DIR, "exports")

MODEL_COLOR_MAP = {
    "gemini-4-neon": "#22d3ee",
    "gemini-4-carbon": "#a855f7",
    "gemini-4-hydrogen": "#34d399",
    "gemini-4-argon": "#818cf8",
    "gemini-3.8-flash": "#38bdf8",
    "claude-opus-5-5": "#f59e0b",
    "claude-sonnet-5-5": "#f472b6",
}

AGY_DIR = os.environ.get("ANTIGRAVITY_APP_DATA_DIR") or os.path.expanduser(r"~\.gemini\antigravity")
BRAIN_DIR = os.path.join(AGY_DIR, "brain")
DB_SUMMARIES = os.path.join(AGY_DIR, "conversation_summaries.db")
PRELOAD_JS_SDK = os.path.join(AGY_DIR, "lib", "node_modules", "sidecar_sdk", "preload.js")

TRANSCRIPT_CACHE = {}
DESKTOP_PET_PROC = None


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def get_config():
    default_cfg = {
        "position_x": None,
        "position_y": None,
        "scale": 1.0,
        "opacity": 1.0,
        "sound_enabled": True,
        "sound_volume": 0.8,
        "cache_sound_enabled": False,
        "speech_bubble_enabled": True,
        "topmost": True,
        "click_through": False,
        "follow_antigravity": True,
        "hide_with_antigravity": True,
        "auto_launch_desktop_pet": False,
        "quota_view_mode": "5h",
        "active_model": "gemini-4-hydrogen",
        "active_plan": "free",
        "antigravity_brain_path": BRAIN_DIR
    }
    cfg = load_json(CONFIG_PATH, default_cfg)
    for k, v in default_cfg.items():
        if k not in cfg:
            cfg[k] = v
    if cfg.get("quota_view_mode") not in ("5h", "weekly"):
        cfg["quota_view_mode"] = "5h"
    return cfg



CONV_MODEL_CACHE = {}
_LAST_PBTXT_MODEL = None
_LAST_STEP_MODEL_SIG = None

_MODEL_MATCH_RULES = (
    ("gemini-4-neon", ("MODEL_PLACEHOLDER_M532", "MODEL_PLACEHOLDER_M533", "MODEL_PLACEHOLDER_M534", "MODEL_PLACEHOLDER_M535", "MODEL_PLACEHOLDER_M537", "gemini-pro-orchestrator-neon", "gemini-4-neon", "neon")),
    ("gemini-4-argon", ("MODEL_PLACEHOLDER_M417", "MODEL_PLACEHOLDER_M418", "MODEL_PLACEHOLDER_M419", "MODEL_PLACEHOLDER_M681", "MODEL_PLACEHOLDER_M668", "gemini-pro-orchestrator-argon", "gemini-pro-orchestrator-g1-pro", "gemini-4-argon", "argon")),
    ("gemini-4-carbon", ("MODEL_PLACEHOLDER_M427", "MODEL_PLACEHOLDER_M437", "MODEL_PLACEHOLDER_M438", "MODEL_PLACEHOLDER_M667", "MODEL_PLACEHOLDER_M670", "gemini-pro-orchestrator", "orchestrator", "gemini-4-carbon", "carbon")),
    ("gemini-4-hydrogen", ("MODEL_PLACEHOLDER_M525", "MODEL_PLACEHOLDER_M526", "MODEL_PLACEHOLDER_M527", "MODEL_PLACEHOLDER_M528", "MODEL_PLACEHOLDER_M669", "gemini-flash-worker-agy", "gemini-flash-worker", "flash-worker", "gemini-4-hydrogen", "hydrogen")),
    ("claude-opus-5-5", ("MODEL_PLACEHOLDER_M400", "MODEL_PLACEHOLDER_M401", "MODEL_PLACEHOLDER_M402", "MODEL_PLACEHOLDER_M26", "claude-opus", "opus")),
    ("claude-sonnet-5-5", ("MODEL_PLACEHOLDER_M403", "MODEL_PLACEHOLDER_M404", "MODEL_PLACEHOLDER_M405", "claude-sonnet", "sonnet")),
    ("gemini-3.8-flash", ("MODEL_PLACEHOLDER_M318", "MODEL_PLACEHOLDER_M319", "MODEL_PLACEHOLDER_M320", "MODEL_PLACEHOLDER_M322", "gemini-3.8-flash-tiered", "gemini-3.8-flash-n", "gemini-3.8-flash", "flash")),
)

_INVOKED_MODEL_ID_RE = re.compile(r"((?:gemini|claude|gpt)-[a-z0-9.\-]+)", re.I)
_MODEL_ENUM_RE = re.compile(r"model_enum[^\w]*(MODEL_[A-Z0-9_]+)")
_LAST_STEP_IDX_RE = re.compile(r"last_step_index[^\d]*(\d+)")
_RAW_PAIR_RE = re.compile(
    r"((?:gemini|claude|gpt)-[a-z0-9.\-]+)[\s\S]{1,260}?model_enum[^\w]*(MODEL_[A-Z0-9_]+)|model_enum[^\w]*(MODEL_[A-Z0-9_]+)",
    re.I,
)


def map_raw_model_key(raw_text, placeholder=""):
    """Map placeholder tokens, model IDs, or labels to canonical pricing model keys."""
    combined = f"{raw_text} {placeholder}".lower()
    for mkey, tokens in _MODEL_MATCH_RULES:
        for tok in tokens:
            if tok.lower() in combined:
                return mkey
    return None


def _decode_packed_step_indices(blob):
    """Decode protobuf field 2 (wire type 2) packed varint step indices from gen_metadata.data."""
    if not blob or blob[0] != 0x12:
        return []
    pos = 1
    length = 0
    shift = 0
    while pos < len(blob):
        b = blob[pos]
        pos += 1
        length |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    end = min(len(blob), pos + length)
    indices = []
    while pos < end:
        val = 0
        shift = 0
        while pos < end:
            b = blob[pos]
            pos += 1
            val |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        indices.append(val)
    return indices


def _fallback_read_tail_model(db_path):
    """Read raw tail bytes of conversation DB when sqlite3 read-only query fails."""
    try:
        st_size = os.path.getsize(db_path)
        with open(db_path, "rb") as f:
            f.seek(max(0, st_size - 262144))
            tail = f.read().decode("latin-1", errors="ignore")
        matches = list(_RAW_PAIR_RE.finditer(tail))
        for m in reversed(matches):
            raw_id = (m.group(1) or "").lower()
            enum_str = m.group(2) or m.group(3) or ""
            mkey = map_raw_model_key(raw_id, enum_str)
            if mkey:
                return mkey, (raw_id or enum_str or mkey), enum_str
    except Exception:
        pass
    return None, "", ""


def get_conv_step_models(conv_id, fallback_model=None):
    """Extract per-step actual invoked model IDs from conversations/<conv_id>.db with incremental caching."""
    if fallback_model is None:
        fallback_model = detect_antigravity_active_model()
    empty_res = {
        "mtime": 0.0,
        "size": 0,
        "last_idx": -1,
        "step_map": {},
        "latest_model": fallback_model,
        "latest_invoked_id": fallback_model,
        "latest_enum": "",
    }
    if not conv_id:
        return empty_res

    db_path = os.path.join(AGY_DIR, "conversations", f"{conv_id}.db")
    if not os.path.exists(db_path):
        return empty_res

    try:
        st = os.stat(db_path)
    except OSError:
        return empty_res

    cached = CONV_MODEL_CACHE.get(conv_id)
    if cached and cached.get("mtime") == st.st_mtime and cached.get("size") == st.st_size:
        return cached

    if cached:
        step_map = dict(cached.get("step_map", {}))
        last_idx = int(cached.get("last_idx", -1))
        latest_model = cached.get("latest_model") or fallback_model
        latest_invoked_id = cached.get("latest_invoked_id") or latest_model
        latest_enum = cached.get("latest_enum") or ""
    else:
        step_map = {}
        last_idx = -1
        latest_model = fallback_model
        latest_invoked_id = fallback_model
        latest_enum = ""

    sqlite_ok = False
    try:
        uri_path = urllib.request.pathname2url(os.path.abspath(db_path))
        conn = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True, timeout=1.0)
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT idx, substr(data, 1, 64), substr(data, -700) FROM gen_metadata WHERE idx > ? ORDER BY idx ASC",
            (last_idx,),
        ).fetchall()
        conn.close()
        sqlite_ok = True

        for row_idx, head_bytes, tail_bytes in rows:
            if row_idx > last_idx:
                last_idx = int(row_idx)
            tail = (tail_bytes or b"").decode("latin-1", errors="ignore")
            m_ids = _INVOKED_MODEL_ID_RE.findall(tail)
            raw_id = m_ids[-1].lower() if m_ids else ""
            m_enum = _MODEL_ENUM_RE.search(tail)
            enum_str = m_enum.group(1) if m_enum else ""
            mkey = map_raw_model_key(raw_id, enum_str)
            if not mkey:
                continue
            invoked_id = raw_id or enum_str or mkey
            steps = _decode_packed_step_indices(head_bytes or b"")
            m_ls = _LAST_STEP_IDX_RE.search(tail)
            if steps:
                if m_ls:
                    ls_idx = int(m_ls.group(1))
                    max_s = max(steps)
                    if max_s > ls_idx and (max_s - ls_idx) <= 64:
                        cover_range = range(ls_idx + 1, max_s + 1)
                    else:
                        cover_range = steps
                else:
                    cover_range = steps
            elif m_ls:
                ls_idx = int(m_ls.group(1))
                cover_range = (ls_idx + 1, ls_idx + 2)
            else:
                cover_range = ()

            info_tuple = (mkey, invoked_id, enum_str)
            for s_idx in cover_range:
                step_map[int(s_idx)] = info_tuple
            latest_model = mkey
            latest_invoked_id = invoked_id
            latest_enum = enum_str
    except Exception:
        sqlite_ok = False

    if not sqlite_ok:
        fb_key, fb_invoked, fb_enum = _fallback_read_tail_model(db_path)
        if fb_key:
            latest_model = fb_key
            latest_invoked_id = fb_invoked
            latest_enum = fb_enum

    res = {
        "mtime": st.st_mtime,
        "size": st.st_size,
        "last_idx": last_idx,
        "step_map": step_map,
        "latest_model": latest_model,
        "latest_invoked_id": latest_invoked_id,
        "latest_enum": latest_enum,
    }
    CONV_MODEL_CACHE[conv_id] = res
    return res


def get_conv_model(conv_id):
    if not conv_id:
        return detect_antigravity_active_model()
    cm = get_conv_step_models(conv_id)
    return cm.get("latest_model") or detect_antigravity_active_model()


def detect_antigravity_active_model():
    pbtxt = os.path.join(AGY_DIR, "antigravity_state.pbtxt")
    if os.path.exists(pbtxt):
        try:
            with open(pbtxt, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            m = re.search(r'last_selected_agent_model:\s*(\S+)', content)
            if m:
                val = m.group(1).strip('"\' ')
                mkey = map_raw_model_key(val)
                if mkey:
                    return mkey
        except Exception:
            pass
    return "gemini-4-hydrogen"


def get_pricing():
    default_pricing = {
        "usd_to_cny": 7.25,
        "default_model": "gemini-4-hydrogen",
        "context_window": 1048576,
        "models": {
            "gemini-4-neon": {
                "display_name": "Gemini 4 Neon",
                "short_name": "4 Neon",
                "vendor": "Gemini",
                "badge": "NEW",
                "quota_pool": "gemini",
                "pool_label": "Gemini 共享池",
                "context_window": 1048576,
                "tiers": [{"hit": 0.15, "miss": 3.0, "out": 15.0}]
            },
            "gemini-4-carbon": {
                "display_name": "Gemini 4 Carbon",
                "short_name": "4 Carbon",
                "vendor": "Gemini",
                "badge": "NEW",
                "quota_pool": "gemini",
                "pool_label": "Gemini 共享池",
                "context_window": 1048576,
                "tiers": [{"hit": 0.15, "miss": 3.0, "out": 15.0}]
            },
            "gemini-4-hydrogen": {
                "display_name": "Gemini 4 Hydrogen",
                "short_name": "4 Hydrogen",
                "vendor": "Gemini",
                "badge": "NEW",
                "quota_pool": "gemini",
                "pool_label": "Gemini 共享池",
                "context_window": 1048576,
                "tiers": [{"hit": 0.075, "miss": 0.75, "out": 3.75}]
            },
            "gemini-4-argon": {
                "display_name": "Gemini 4 Argon",
                "short_name": "4 Argon",
                "vendor": "Gemini",
                "badge": "LEGACY",
                "quota_pool": "gemini",
                "pool_label": "Gemini 共享池",
                "context_window": 1048576,
                "tiers": [{"hit": 0.1, "miss": 2.0, "out": 10.0}]
            },
            "gemini-3.8-flash": {
                "display_name": "Gemini 3.8 Flash",
                "short_name": "3.8 Flash",
                "vendor": "Gemini",
                "badge": "LEGACY",
                "quota_pool": "gemini",
                "pool_label": "Gemini 共享池",
                "context_window": 1048576,
                "tiers": [{"hit": 0.075, "miss": 0.75, "out": 3.75}]
            },
            "claude-opus-5-5": {
                "display_name": "Claude Opus 5.5",
                "short_name": "Opus 5.5",
                "vendor": "Claude",
                "badge": "CLAUDE",
                "quota_pool": "claude",
                "pool_label": "Claude 独立池",
                "context_window": 200000,
                "tiers": [{"hit": 0.2, "miss": 4.0, "out": 20.0}]
            },
            "claude-sonnet-5-5": {
                "display_name": "Claude Sonnet 5.5",
                "short_name": "Sonnet 5.5",
                "vendor": "Claude",
                "badge": "CLAUDE",
                "quota_pool": "claude",
                "pool_label": "Claude 独立池",
                "context_window": 200000,
                "tiers": [{"hit": 0.1, "miss": 2.0, "out": 10.0}]
            }
        },
        "limits": {
            "free": {"rpm": 15, "tpm": 1000000, "rpd": 1500},
            "tier1": {"rpm": 1000, "tpm": 4000000, "rpd": 10000}
        }
    }
    return load_json(PRICING_PATH, default_pricing)


def calculate_cost(inp, cache, out, model_key, pricing):
    models = pricing.get("models", {})
    if model_key not in models:
        model_key = pricing.get("default_model", "gemini-2.5-flash")
    m = models.get(model_key, {})
    rate = float(pricing.get("usd_to_cny", 7.25))
    tiers = m.get("tiers", [{"hit": 0.075, "miss": 0.75, "out": 3.75}])

    total_in = inp + cache
    selected = tiers[0]
    for t in tiers:
        max_in = t.get("maxIn")
        if max_in is None or total_in <= max_in:
            selected = t
            break
        selected = t

    miss_price = float(selected.get("miss", 0.75))
    hit_price = float(selected.get("hit", 0.075))
    out_price = float(selected.get("out", 3.75))

    cost_usd = (inp / 1e6) * miss_price + (cache / 1e6) * hit_price + (out / 1e6) * out_price
    no_cache_usd = ((inp + cache) / 1e6) * miss_price + (out / 1e6) * out_price
    savings_usd = max(0.0, no_cache_usd - cost_usd)

    return {
        "cost_usd": round(cost_usd, 5),
        "cost_cny": round(cost_usd * rate, 4),
        "savings_usd": round(savings_usd, 5),
        "savings_cny": round(savings_usd * rate, 4),
        "raw_cost_usd": cost_usd,
        "raw_savings_usd": savings_usd,
    }


def parse_iso_ts(ts_str):
    if not ts_str:
        return 0.0
    try:
        s = ts_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt.timestamp()
    except Exception:
        return 0.0


def parse_transcript_file(filepath):
    try:
        st = os.stat(filepath)
    except OSError:
        return None

    cached = TRANSCRIPT_CACHE.get(filepath)
    if cached and cached["mtime"] == st.st_mtime and cached["size"] == st.st_size:
        return cached

    parts = os.path.normpath(filepath).split(os.sep)
    conv_id = ""
    if "brain" in parts:
        idx = parts.index("brain")
        if idx + 1 < len(parts):
            conv_id = parts[idx + 1]

    steps = []
    last_user_query = ""
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                if '"USER_INPUT"' in line or '"input_tokens"' in line:
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if d.get("type") == "USER_INPUT":
                        c = (d.get("content") or "").strip()
                        if "<USER_REQUEST>" in c and "</USER_REQUEST>" in c:
                            c = c.split("<USER_REQUEST>", 1)[1].split("</USER_REQUEST>", 1)[0].strip()
                        if c:
                            last_user_query = c[:80]
                    elif d.get("input_tokens") is not None:
                        inp = int(d.get("input_tokens") or 0)
                        cache = int(d.get("cache_read_tokens") or 0)
                        out = int(d.get("output_tokens") or 0)
                        tot = inp + cache + out
                        hit_rate = round((cache / (inp + cache)) * 100, 1) if (inp + cache) > 0 else 0.0
                        created_at = d.get("created_at") or ""
                        ts = parse_iso_ts(created_at)
                        think_len = len(str(d.get("thinking") or ""))
                        raw_model = str(d.get("model") or "").strip()
                        steps.append({
                            "step_index": d.get("step_index", len(steps)),
                            "raw_model": raw_model,
                            "input_tokens": inp,
                            "cache_read_tokens": cache,
                            "output_tokens": out,
                            "total_tokens": tot,
                            "cache_hit_rate": hit_rate,
                            "created_at": created_at,
                            "ts": ts,
                            "thinking_len": think_len,
                            "query": last_user_query
                        })
    except Exception:
        pass

    entry = {
        "mtime": st.st_mtime,
        "size": st.st_size,
        "conv_id": conv_id,
        "steps": steps
    }
    TRANSCRIPT_CACHE[filepath] = entry
    return entry


def get_conversation_title(conv_id):
    if not conv_id or not os.path.exists(DB_SUMMARIES):
        return conv_id[:8] if conv_id else "当前会话"
    try:
        conn = sqlite3.connect(f"file:{DB_SUMMARIES}?mode=ro", uri=True, timeout=1.5)
        cur = conn.cursor()
        cur.execute("SELECT title FROM conversation_summaries WHERE conversation_id = ?", (conv_id,))
        row = cur.fetchone()
        conn.close()
        if row and row[0]:
            return row[0]
    except Exception:
        pass
    return conv_id[:8]


def _is_pid_alive(pid):
    if pid <= 0:
        return False
    try:
        SYNCHRONIZE = 0x00100000
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        STILL_ACTIVE = 259
        exit_code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(exit_code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok and exit_code.value == STILL_ACTIVE)
    except Exception:
        return False


def is_desktop_pet_running():
    global DESKTOP_PET_PROC
    if DESKTOP_PET_PROC is not None:
        if DESKTOP_PET_PROC.poll() is None:
            return True
        DESKTOP_PET_PROC = None
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r", encoding="ascii", errors="ignore") as f:
                pid = int(f.read().strip())
            if _is_pid_alive(pid):
                return True
        except Exception:
            pass
    return False


_LS_CACHE = {
    "scheme": "",
    "port": 0,
    "csrf": "",
    "last_sync": 0.0,
    "last_probe_ts": 0.0,
    "fail_streak": 0,
    "refreshing": False,
    "quotas": {},
    "plan_name": "",
}
_LS_LOCK = threading.Lock()
_SSL_UNVERIFIED = ssl._create_unverified_context()
_DIRECT_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DIRECT_HTTPS_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    urllib.request.HTTPSHandler(context=_SSL_UNVERIFIED),
)

_SHARED_POOL_PARTNERS = (
    ("gemini-4-neon", "gemini-4-carbon"),
    ("gemini-4-neon", "gemini-4-hydrogen"),
    ("gemini-4-neon", "gemini-4-argon"),
    ("gemini-4-neon", "gemini-3.8-flash"),
    ("gemini-4-hydrogen", "gemini-4-carbon"),
    ("gemini-4-hydrogen", "gemini-4-argon"),
    ("gemini-4-hydrogen", "gemini-3.8-flash"),
    ("claude-opus-5-5", "claude-sonnet-5-5"),
)


def _format_countdown(secs_left):
    if secs_left <= 0:
        return "已就绪"
    total_mins = int(secs_left // 60)
    hours = total_mins // 60
    mins = total_mins % 60
    if hours >= 24:
        days = hours // 24
        rem_h = hours % 24
        return f"{days}d{rem_h}h"
    if hours > 0:
        return f"{hours}h{mins:02d}m"
    return f"{max(1, mins)}m"


def _is_loopback_port_open(port, timeout=0.08):
    if not port or int(port) <= 0:
        return False
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _parse_env_ls_target():
    addr = (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    csrf = (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if not addr or not csrf:
        return None
    pref_scheme = ""
    if addr.startswith("https://"):
        pref_scheme = "https"
        addr = addr[len("https://"):]
    elif addr.startswith("http://"):
        pref_scheme = "http"
        addr = addr[len("http://"):]
    addr = addr.split("/", 1)[0]
    m = re.search(r":(\d+)$", addr)
    if not m:
        return None
    try:
        port = int(m.group(1))
    except ValueError:
        return None
    if port <= 0:
        return None
    return (0, port, csrf, pref_scheme)


def _call_ls_rpc(port, csrf, scheme, rpc_name, timeout=0.4):
    url = f"{scheme}://127.0.0.1:{port}/exa.language_server_pb.LanguageServerService/{rpc_name}"
    req = urllib.request.Request(
        url,
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-codeium-csrf-token": csrf,
        },
        method="POST",
    )
    opener = _DIRECT_HTTPS_OPENER if scheme == "https" else _DIRECT_HTTP_OPENER
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _probe_ls_get_user_status(port, csrf, preferred_scheme=""):
    if not _is_loopback_port_open(port, timeout=0.08):
        return None, None, ""
    schemes = [preferred_scheme] if preferred_scheme in ("https", "http") else []
    for s in ("https", "http"):
        if s not in schemes:
            schemes.append(s)
    for scheme in schemes:
        try:
            data = _call_ls_rpc(port, csrf, scheme, "GetUserStatus", timeout=0.4)
            configs = data.get("userStatus", {}).get("cascadeModelConfigData", {}).get("clientModelConfigs", [])
            if configs:
                summary_data = None
                try:
                    summary_data = _call_ls_rpc(port, csrf, scheme, "RetrieveUserQuotaSummary", timeout=0.4)
                except Exception:
                    summary_data = None
                return data, summary_data, scheme
        except Exception:
            continue
    return None, None, ""


def _discover_ls_candidates():
    found = []
    try:
        ps_cmd = (
            "Get-CimInstance Win32_Process -Filter \"Name LIKE 'language_server%'\" | ForEach-Object { "
            "$p = $_.ProcessId; $c = $_.CommandLine; "
            "if ($c -match '--csrf_token[=\\s]+([a-fA-F0-9\\-]+)') { "
            "$t = $Matches[1]; "
            "Get-NetTCPConnection -OwningProcess $p -State Listen -ErrorAction SilentlyContinue | Sort-Object LocalPort | ForEach-Object { "
            "Write-Output \"$p|$($_.LocalPort)|$t\" } } }"
        )
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            timeout=2.5,
            creationflags=0x08000000,
        ).decode("utf-8", errors="ignore")
        for line in out.splitlines():
            parts = line.strip().split("|")
            if len(parts) == 3:
                try:
                    found.append((int(parts[0]), int(parts[1]), parts[2].strip()))
                except ValueError:
                    pass
    except Exception:
        pass
    return found


def _parse_reset_meta(rtime, now_utc, is_weekly_hint=None):
    is_weekly = bool(is_weekly_hint) if is_weekly_hint is not None else False
    reset_str = "实时同步"
    countdown = ""
    if rtime:
        try:
            rdt = datetime.fromisoformat(rtime.replace("Z", "+00:00"))
            secs_left = (rdt - now_utc).total_seconds()
            hours_left = secs_left / 3600.0
            if is_weekly_hint is None:
                is_weekly = (hours_left > 24.0)
            local_dt = rdt.astimezone()
            countdown = _format_countdown(secs_left)
            if secs_left <= 0:
                reset_str = "已就绪 · 随时重置"
            elif is_weekly:
                reset_str = f"重置 {local_dt.strftime('%m-%d %H:%M')} ({countdown})"
            else:
                reset_str = f"重置 {local_dt.strftime('%H:%M:%S')} ({countdown})"
        except Exception:
            pass
    return is_weekly, reset_str, countdown


def _parse_quota_summary_groups(summary_data, now_utc):
    pool_summary = {}
    if not isinstance(summary_data, dict):
        return pool_summary
    groups = summary_data.get("response", {}).get("groups", [])
    if not isinstance(groups, list):
        return pool_summary

    for g in groups:
        if not isinstance(g, dict):
            continue
        g_name = str(g.get("displayName") or "")
        g_desc = str(g.get("description") or "")
        buckets = g.get("buckets") or []
        bucket_ids = " ".join(str(b.get("bucketId") or "") for b in buckets if isinstance(b, dict))
        sig_text = f"{g_name} {g_desc} {bucket_ids}".lower()
        pool_key = None
        if "gemini" in sig_text:
            pool_key = "gemini"
        elif "claude" in sig_text or "3p" in sig_text or "gpt" in sig_text:
            pool_key = "claude"
        if not pool_key:
            continue

        parsed_windows = {}
        for b in buckets:
            if not isinstance(b, dict):
                continue
            win = str(b.get("window") or "").strip().lower()
            bid = str(b.get("bucketId") or "").strip().lower()
            if win == "weekly" or bid.endswith("-weekly"):
                w_key = "weekly"
            elif win == "5h" or bid.endswith("-5h"):
                w_key = "5h"
            else:
                continue
            frac = float(b["remainingFraction"]) if "remainingFraction" in b else (0.0 if "resetTime" in b else 1.0)
            pct = max(0, min(100, int(round(frac * 100.0))))
            rtime = str(b.get("resetTime") or "")
            _, reset_str, countdown = _parse_reset_meta(rtime, now_utc, is_weekly_hint=(w_key == "weekly"))
            parsed_windows[w_key] = {
                "pct": pct,
                "reset": reset_str,
                "countdown": countdown,
            }
        if parsed_windows:
            pool_summary[pool_key] = parsed_windows
    return pool_summary


def _parse_model_quota_entry(cfg_item, now_utc):
    disabled = bool(cfg_item.get("disabled"))
    tag_title = str(cfg_item.get("tagTitle") or "")
    tag_desc = str(cfg_item.get("tagDescription") or "")
    qinfo = cfg_item.get("quotaInfo") or {}
    if disabled and not qinfo:
        return {
            "disabled": True,
            "is_weekly": False,
            "pct": 0,
            "window_label": tag_title or "Unavailable",
            "reset": "暂不可用 · 需 Ultra",
            "countdown": "--",
            "tag_desc": tag_desc,
            "five_hour_pct": 0,
            "five_hour_reset": "暂不可用 · 需 Ultra",
            "five_hour_countdown": "--",
            "has_live_5h": False,
            "weekly_pct": 0,
            "weekly_reset": "需 Ultra 订阅",
            "weekly_countdown": "--",
            "has_live_weekly": False,
        }

    frac = float(qinfo["remainingFraction"]) if "remainingFraction" in qinfo else (0.0 if "resetTime" in qinfo else 1.0)
    pct = max(0, min(100, int(round(frac * 100.0))))
    rtime = str(qinfo.get("resetTime") or "")
    is_weekly, reset_str, countdown = _parse_reset_meta(rtime, now_utc, is_weekly_hint=None)

    return {
        "disabled": disabled,
        "is_weekly": is_weekly,
        "pct": pct,
        "window_label": "总额度 (周限)" if is_weekly else "5h 周期池",
        "reset": reset_str,
        "countdown": countdown,
        "tag_desc": tag_desc,
        "five_hour_pct": pct,
        "five_hour_reset": reset_str if not is_weekly else "实时同步",
        "five_hour_countdown": countdown if not is_weekly else "",
        "has_live_5h": not is_weekly,
        "weekly_pct": pct,
        "weekly_reset": reset_str if is_weekly else "实时同步",
        "weekly_countdown": countdown if is_weekly else "",
        "has_live_weekly": is_weekly,
    }


def _apply_pool_summary_to_entry(entry, pool_windows):
    if not entry or entry.get("disabled") or not pool_windows:
        return entry
    updated = dict(entry)
    w5 = pool_windows.get("5h")
    wk = pool_windows.get("weekly")
    if w5:
        updated["five_hour_pct"] = w5["pct"]
        updated["five_hour_reset"] = w5["reset"]
        updated["five_hour_countdown"] = w5["countdown"]
        updated["has_live_5h"] = True
        if not updated.get("is_weekly"):
            updated["pct"] = w5["pct"]
            updated["reset"] = w5["reset"]
            updated["countdown"] = w5["countdown"]
    if wk:
        updated["weekly_pct"] = wk["pct"]
        updated["weekly_reset"] = wk["reset"]
        updated["weekly_countdown"] = wk["countdown"]
        updated["has_live_weekly"] = True
        if updated.get("is_weekly"):
            updated["pct"] = wk["pct"]
            updated["reset"] = wk["reset"]
            updated["countdown"] = wk["countdown"]
    return updated


def _refresh_live_quotas_sync():
    bridge_path = os.path.join(PLUGIN_DIR, "config", "ls_bridge.json")
    initial_targets = []

    env_target = _parse_env_ls_target()
    if env_target:
        initial_targets.append(env_target)

    with _LS_LOCK:
        c_port = _LS_CACHE["port"]
        c_csrf = _LS_CACHE["csrf"]
        c_scheme = _LS_CACHE["scheme"]
    if c_port > 0 and c_csrf:
        if not any(x[1] == c_port and x[2] == c_csrf for x in initial_targets):
            initial_targets.append((0, c_port, c_csrf, c_scheme))

    if os.path.exists(bridge_path):
        b = load_json(bridge_path, {})
        if b.get("port") and b.get("csrf"):
            b_pid = int(b.get("pid") or 0)
            if b_pid <= 0 or _is_pid_alive(b_pid):
                b_item = (b_pid, int(b["port"]), str(b["csrf"]), str(b.get("scheme") or ""))
                if not any(x[1] == b_item[1] and x[2] == b_item[2] for x in initial_targets):
                    initial_targets.append(b_item)

    data = None
    summary_data = None
    hit_pid, hit_port, hit_csrf, hit_scheme = 0, 0, "", ""

    for pid, port, csrf, pref_scheme in initial_targets:
        data, summary_data, hit_scheme = _probe_ls_get_user_status(port, csrf, pref_scheme)
        if data:
            hit_pid, hit_port, hit_csrf = pid, port, csrf
            if env_target and port == env_target[1]:
                save_json(bridge_path, {"scheme": hit_scheme, "port": hit_port, "csrf": hit_csrf, "pid": hit_pid})
            break

    if not data:
        with _LS_LOCK:
            _LS_CACHE["port"] = 0
            _LS_CACHE["csrf"] = ""
            _LS_CACHE["scheme"] = ""
        for pid, port, csrf in _discover_ls_candidates():
            data, summary_data, hit_scheme = _probe_ls_get_user_status(port, csrf)
            if data:
                hit_pid, hit_port, hit_csrf = pid, port, csrf
                save_json(bridge_path, {"scheme": hit_scheme, "port": hit_port, "csrf": hit_csrf, "pid": hit_pid})
                break

    if not data:
        with _LS_LOCK:
            _LS_CACHE["fail_streak"] = min(10, int(_LS_CACHE.get("fail_streak", 0)) + 1)
            _LS_CACHE["last_probe_ts"] = time.time()
            _LS_CACHE["refreshing"] = False
            return dict(_LS_CACHE["quotas"])

    user_status = data.get("userStatus", {})
    plan_info = user_status.get("planStatus", {}).get("planInfo", {})
    configs = user_status.get("cascadeModelConfigData", {}).get("clientModelConfigs", [])
    quotas = {}
    now_utc = datetime.now(timezone.utc)
    pool_summary = _parse_quota_summary_groups(summary_data, now_utc)
    pricing_models = get_pricing().get("models", {})

    for c in configs:
        label = str(c.get("label") or "")
        mid = str(c.get("modelId") or "")
        ph = str((c.get("modelOrAlias") or {}).get("model") or "")
        mkey = map_raw_model_key(f"{label} {mid}", ph)
        if not mkey:
            continue
        parsed = _parse_model_quota_entry(c, now_utc)
        p_name = str(pricing_models.get(mkey, {}).get("quota_pool") or ("claude" if mkey.startswith("claude") else "gemini"))
        if p_name in pool_summary:
            parsed = _apply_pool_summary_to_entry(parsed, pool_summary[p_name])
        if mkey not in quotas or (not parsed["disabled"] and ("high" in mid.lower() or quotas[mkey]["disabled"])):
            quotas[mkey] = parsed

    for a, b in _SHARED_POOL_PARTNERS:
        if a in quotas and b not in quotas and not quotas[a]["disabled"]:
            quotas[b] = dict(quotas[a])
        elif b in quotas and a not in quotas and not quotas[b]["disabled"]:
            quotas[a] = dict(quotas[b])

    with _LS_LOCK:
        _LS_CACHE["scheme"] = hit_scheme
        _LS_CACHE["port"] = hit_port
        _LS_CACHE["csrf"] = hit_csrf
        if plan_info.get("planName"):
            _LS_CACHE["plan_name"] = str(plan_info["planName"])
        if quotas:
            _LS_CACHE["quotas"] = quotas
            _LS_CACHE["last_sync"] = time.time()
            _LS_CACHE["fail_streak"] = 0
        else:
            _LS_CACHE["fail_streak"] = min(10, int(_LS_CACHE.get("fail_streak", 0)) + 1)
        _LS_CACHE["last_probe_ts"] = time.time()
        _LS_CACHE["refreshing"] = False
        return dict(_LS_CACHE["quotas"])


def _bg_refresh_quotas_worker():
    try:
        _refresh_live_quotas_sync()
    except Exception:
        with _LS_LOCK:
            _LS_CACHE["last_probe_ts"] = time.time()
            _LS_CACHE["refreshing"] = False


def fetch_live_antigravity_quotas():
    now = time.time()
    with _LS_LOCK:
        has_quotas = bool(_LS_CACHE["quotas"])
        if has_quotas and (now - _LS_CACHE["last_sync"] < 8.0):
            return dict(_LS_CACHE["quotas"])
        fail_streak = int(_LS_CACHE.get("fail_streak", 0))
        cooldown = 8.0 if has_quotas else min(60.0, max(15.0, 15.0 * max(1, fail_streak)))
        if (now - _LS_CACHE.get("last_probe_ts", 0.0)) < cooldown:
            return dict(_LS_CACHE["quotas"])
        if _LS_CACHE.get("refreshing"):
            return dict(_LS_CACHE["quotas"])
        # On the very first probe when ANTIGRAVITY_LS_ADDRESS env is present, do one quick (<400ms) sync read;
        # otherwise refresh in background so /api/stats never blocks the desktop pet!
        first_env_try = (not has_quotas and fail_streak == 0 and _parse_env_ls_target() is not None)
        _LS_CACHE["last_probe_ts"] = now
        if not first_env_try:
            _LS_CACHE["refreshing"] = True
            threading.Thread(target=_bg_refresh_quotas_worker, daemon=True).start()
            return dict(_LS_CACHE["quotas"])

    return _refresh_live_quotas_sync()


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("lpReserved", ctypes.c_wchar_p),
        ("lpDesktop", ctypes.c_wchar_p),
        ("lpTitle", ctypes.c_wchar_p),
        ("dwX", ctypes.c_ulong),
        ("dwY", ctypes.c_ulong),
        ("dwXSize", ctypes.c_ulong),
        ("dwYSize", ctypes.c_ulong),
        ("dwXCountChars", ctypes.c_ulong),
        ("dwYCountChars", ctypes.c_ulong),
        ("dwFillAttribute", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("wShowWindow", ctypes.c_ushort),
        ("cbReserved2", ctypes.c_ushort),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", ctypes.c_void_p),
        ("hStdOutput", ctypes.c_void_p),
        ("hStdError", ctypes.c_void_p),
    ]

class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", ctypes.c_void_p),
        ("hThread", ctypes.c_void_p),
        ("dwProcessId", ctypes.c_ulong),
        ("dwThreadId", ctypes.c_ulong),
    ]


def start_desktop_pet():
    global DESKTOP_PET_PROC
    if is_desktop_pet_running():
        return True
    if not os.path.exists(WIDGET_PS1):
        return False
    try:
        # Always target interactive user desktop WinSta0\Default so the pet is visible even when Sidecar runs in exebox!
        si = _STARTUPINFOW()
        si.cb = ctypes.sizeof(_STARTUPINFOW)
        si.lpDesktop = "WinSta0\\Default"
        si.dwFlags = 0x00000001  # STARTF_USESHOWWINDOW
        si.wShowWindow = 0       # SW_HIDE console window
        pi = _PROCESS_INFORMATION()
        cmd = f'powershell.exe -STA -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{WIDGET_PS1}"'
        cmd_buf = ctypes.create_unicode_buffer(cmd)
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        CREATE_NO_WINDOW = 0x08000000
        ok = ctypes.windll.kernel32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            False,
            CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
            None,
            PLUGIN_DIR,
            ctypes.byref(si),
            ctypes.byref(pi)
        )
        if ok:
            try:
                with open(PID_FILE, "w", encoding="ascii") as f:
                    f.write(str(pi.dwProcessId))
            except Exception:
                pass
            ctypes.windll.kernel32.CloseHandle(pi.hThread)
            ctypes.windll.kernel32.CloseHandle(pi.hProcess)
            return True
    except Exception:
        pass
    try:
        flags = 0x00000200
        DESKTOP_PET_PROC = subprocess.Popen(
            ["powershell.exe", "-STA", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", WIDGET_PS1],
            cwd=PLUGIN_DIR,
            creationflags=flags,
            close_fds=True
        )
        return True
    except Exception:
        return False



USER_MANUALLY_STOPPED = False


def _is_antigravity_process(pid):
    try:
        hProc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if hProc:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.wintypes.DWORD(512)
            ctypes.windll.kernel32.QueryFullProcessImageNameW(hProc, 0, buf, ctypes.byref(size))
            ctypes.windll.kernel32.CloseHandle(hProc)
            name = os.path.basename(buf.value).lower()
            return "antigravity" in name
    except Exception:
        pass
    return False


def has_antigravity_window():
    hdesk = None
    try:
        hdesk = ctypes.windll.user32.OpenDesktopW("Default", 0, False, 0x10000000)
        if not hdesk:
            hdesk = ctypes.windll.user32.OpenInputDesktop(0, False, 0x10000000)
        if not hdesk:
            return False

        found = [False]
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)

        def cb(hwnd, _):
            try:
                if not ctypes.windll.user32.IsWindow(hwnd):
                    return True

                cls_buf = ctypes.create_unicode_buffer(128)
                ctypes.windll.user32.GetClassNameW(hwnd, cls_buf, 128)
                if cls_buf.value != "Chrome_WidgetWin_1":
                    return True

                length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True

                buf = ctypes.create_unicode_buffer(min(length + 1, 256))
                ctypes.windll.user32.GetWindowTextW(hwnd, buf, len(buf))
                title = buf.value
                if "Gemini Hakimi" in title:
                    return True

                rect = (ctypes.c_int * 4)()
                ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
                w = rect[2] - rect[0]
                h = rect[3] - rect[1]
                is_vis = bool(ctypes.windll.user32.IsWindowVisible(hwnd))
                is_ico = bool(ctypes.windll.user32.IsIconic(hwnd))
                if not ((is_vis and w >= 400 and h >= 300) or is_ico or rect[0] <= -10000):
                    return True

                pid = ctypes.wintypes.DWORD()
                ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value > 0 and _is_antigravity_process(pid.value):
                    found[0] = True
                    return False
            except Exception:
                pass
            return True

        ctypes.windll.user32.EnumDesktopWindows(hdesk, WNDENUMPROC(cb), 0)
        return found[0]
    except Exception:
        return False
    finally:
        if hdesk:
            try:
                ctypes.windll.user32.CloseDesktop(hdesk)
            except Exception:
                pass


def _companion_watcher_loop():
    r"""Background companion watcher that manages automatic desktop pet life-cycle."""
    global USER_MANUALLY_STOPPED
    while True:
        try:
            time.sleep(1.5)
            has_host = has_antigravity_window()
            if not has_host:
                # Host closed -> Reset manual stop so it auto-launches on next Antigravity start!
                USER_MANUALLY_STOPPED = False
            else:
                cfg = get_config()
                # If either auto-launch or companion follow is enabled
                if cfg.get("auto_launch_desktop_pet") or cfg.get("hide_with_antigravity"):
                    if not is_desktop_pet_running() and not USER_MANUALLY_STOPPED:
                        print("[HakimiCompanion] Antigravity window active, auto-launching desktop pet on WinSta0\\Default...", flush=True)
                        start_desktop_pet()
        except Exception:
            pass

def stop_desktop_pet():
    global DESKTOP_PET_PROC
    if DESKTOP_PET_PROC is not None:
        try:
            DESKTOP_PET_PROC.terminate()
        except Exception:
            pass
        DESKTOP_PET_PROC = None
    if os.path.exists(PID_FILE):
        try:
            with open(PID_FILE, "r", encoding="ascii", errors="ignore") as f:
                pid = int(f.read().strip())
            if _is_pid_alive(pid):
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        try:
            os.remove(PID_FILE)
        except Exception:
            pass
    return False


def _resolve_active_model(cfg, models_dict, latest_conv_model=None, latest_step_sig=None):
    global _LAST_PBTXT_MODEL, _LAST_STEP_MODEL_SIG
    detected_model = detect_antigravity_active_model()
    active_model = cfg.get("active_model")
    target_detected = latest_conv_model if (latest_conv_model and latest_conv_model in models_dict) else detected_model

    step_changed = bool(latest_step_sig and latest_step_sig != _LAST_STEP_MODEL_SIG)
    pbtxt_changed = bool(detected_model and detected_model in models_dict and detected_model != _LAST_PBTXT_MODEL)

    if step_changed or pbtxt_changed:
        if latest_step_sig:
            _LAST_STEP_MODEL_SIG = latest_step_sig
        if detected_model and detected_model in models_dict:
            _LAST_PBTXT_MODEL = detected_model
        if target_detected and target_detected in models_dict and active_model != target_detected:
            active_model = target_detected
            cfg["active_model"] = active_model
            save_json(CONFIG_PATH, cfg)
    if not active_model or active_model not in models_dict:
        active_model = target_detected if target_detected in models_dict else "gemini-4-hydrogen"
    return active_model, (target_detected if target_detected in models_dict else detected_model)


_STATS_LOCK = threading.Lock()
_STATS_CACHE = {}


def collect_stats(requested_conv_id=None, force_refresh=False):
    cache_key = requested_conv_id or ""
    with _STATS_LOCK:
        cached = _STATS_CACHE.get(cache_key)
        if not force_refresh and cached and (time.time() - cached["ts"] < 1.5):
            return cached["data"]
        result = _collect_stats_uncached(requested_conv_id)
        _STATS_CACHE[cache_key] = {"ts": time.time(), "data": result}
        return result


def _collect_stats_uncached(requested_conv_id=None):
    cfg = get_config()
    pricing = get_pricing()
    models_dict = pricing.get("models", {})
    rate = float(pricing.get("usd_to_cny", 7.25))
    pbtxt_detected = detect_antigravity_active_model()

    pattern = os.path.join(BRAIN_DIR, "*", ".system_generated", "logs", "transcript.jsonl")
    files = glob.glob(pattern)
    files.sort(key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0, reverse=True)

    now_utc = datetime.now(timezone.utc)
    today_utc_str = now_utc.strftime("%Y-%m-%d")
    today_local_str = datetime.now().strftime("%Y-%m-%d")
    now_ts = time.time()

    active_entry = None
    if requested_conv_id and requested_conv_id not in ("", "current", "null", "undefined"):
        target_path = os.path.join(BRAIN_DIR, requested_conv_id, ".system_generated", "logs", "transcript.jsonl")
        if os.path.exists(target_path):
            active_entry = parse_transcript_file(target_path)

    if active_entry is None and files:
        active_entry = parse_transcript_file(files[0])

    s_conv_id = active_entry["conv_id"] if active_entry else ""
    s_steps = active_entry["steps"] if active_entry else []
    active_cm = get_conv_step_models(s_conv_id, pbtxt_detected) if s_conv_id else {
        "step_map": {}, "latest_model": pbtxt_detected, "latest_invoked_id": pbtxt_detected, "latest_enum": ""
    }

    last_step_idx = s_steps[-1]["step_index"] if s_steps else 0
    last_step_raw = s_steps[-1].get("raw_model", "") if s_steps else ""
    last_step_raw_mapped = map_raw_model_key(last_step_raw) if last_step_raw else None
    last_step_info = active_cm["step_map"].get(last_step_idx) if s_steps else None
    last_step_model = last_step_raw_mapped or (last_step_info[0] if last_step_info else active_cm.get("latest_model")) or pbtxt_detected
    last_step_invoked_id = last_step_raw or (last_step_info[1] if last_step_info else active_cm.get("latest_invoked_id")) or last_step_model
    latest_step_sig = (s_conv_id, last_step_idx, last_step_model) if s_conv_id and s_steps else None

    active_model, detected_model = _resolve_active_model(
        cfg,
        models_dict,
        latest_conv_model=last_step_model,
        latest_step_sig=latest_step_sig,
    )
    active_plan = cfg.get("active_plan", "free")
    fallback_info = {"display_name": active_model, "context_window": 1048576, "tiers": [{"hit": 0.075, "miss": 0.75, "out": 3.75}]}
    model_info = models_dict.get(active_model, fallback_info)
    ctx_window = int(model_info.get("context_window") or pricing.get("context_window") or 1048576)
    limits_cfg = pricing.get("limits", {}).get(active_plan, {"rpm": 15, "tpm": 1000000, "rpd": 1500})

    t_turns = 0
    t_inp = 0
    t_cache = 0
    t_out = 0
    today_cost_usd = 0.0
    today_savings_usd = 0.0
    rpm_count = 0
    tpm_tokens = 0

    featured_models = [
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-4-hydrogen",
        "gemini-4-argon",
        "gemini-3.8-flash",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
    ]
    pool_buckets = {}
    for mk in featured_models:
        pname = models_dict.get(mk, {}).get("quota_pool", mk)
        if pname not in pool_buckets:
            pool_buckets[pname] = {"t5": 0, "tok5": 0, "t7": 0, "tok7": 0, "oldest_5h": None, "oldest_7d": None}

    for fp in files:
        try:
            mtime = os.path.getmtime(fp)
        except OSError:
            continue
        if now_ts - mtime > 7 * 86400:
            break
        entry = parse_transcript_file(fp)
        if not entry:
            continue
        cid = entry.get("conv_id") or ""
        cm = active_cm if (cid and cid == s_conv_id) else get_conv_step_models(cid, detected_model)
        step_map = cm.get("step_map", {})
        conv_fb_model = cm.get("latest_model") or detected_model or active_model
        if conv_fb_model not in models_dict:
            conv_fb_model = active_model
        for s in entry["steps"]:
            s_raw = s.get("raw_model") or ""
            s_raw_mapped = map_raw_model_key(s_raw) if s_raw else None
            s_info = step_map.get(s["step_index"])
            s_model = s_raw_mapped or (s_info[0] if s_info else conv_fb_model) or active_model
            if s_model not in models_dict:
                s_model = active_model
            c_str = s["created_at"][:10]
            if c_str in (today_utc_str, today_local_str):
                t_turns += 1
                t_inp += s["input_tokens"]
                t_cache += s["cache_read_tokens"]
                t_out += s["output_tokens"]
                sc_step = calculate_cost(s["input_tokens"], s["cache_read_tokens"], s["output_tokens"], s_model, pricing)
                today_cost_usd += sc_step["raw_cost_usd"]
                today_savings_usd += sc_step["raw_savings_usd"]
            ts = s["ts"]
            if ts > 0:
                age = now_ts - ts
                if age <= 60.0:
                    rpm_count += 1
                    tpm_tokens += s["total_tokens"]
                if age <= 7 * 86400:
                    pname = models_dict.get(s_model, {}).get("quota_pool", s_model)
                    pb = pool_buckets.get(pname)
                    if pb is not None:
                        eff_tok = s["input_tokens"] + s["output_tokens"] + int(s["cache_read_tokens"] * 0.08)
                        if pb["oldest_7d"] is None or ts < pb["oldest_7d"]:
                            pb["oldest_7d"] = ts
                        pb["t7"] += 1
                        pb["tok7"] += eff_tok
                        if age <= 5 * 3600:
                            if pb["oldest_5h"] is None or ts < pb["oldest_5h"]:
                                pb["oldest_5h"] = ts
                            pb["t5"] += 1
                            pb["tok5"] += eff_tok

    today_cost = {
        "cost_usd": round(today_cost_usd, 5),
        "cost_cny": round(today_cost_usd * rate, 4),
        "savings_usd": round(today_savings_usd, 5),
        "savings_cny": round(today_savings_usd * rate, 4),
    }
    today_hit_rate = round((t_cache / (t_inp + t_cache)) * 100, 1) if (t_inp + t_cache) > 0 else 0.0

    s_inp = sum(x["input_tokens"] for x in s_steps)
    s_cache = sum(x["cache_read_tokens"] for x in s_steps)
    s_out = sum(x["output_tokens"] for x in s_steps)
    s_tot = s_inp + s_cache + s_out

    s_step_map = active_cm.get("step_map", {})
    s_fb_model = active_cm.get("latest_model") or active_model
    if s_fb_model not in models_dict:
        s_fb_model = active_model
    s_fb_invoked = active_cm.get("latest_invoked_id") or s_fb_model

    s_cost_usd = 0.0
    s_savings_usd = 0.0
    for x in s_steps:
        x_raw = x.get("raw_model") or ""
        x_raw_mapped = map_raw_model_key(x_raw) if x_raw else None
        x_info = s_step_map.get(x["step_index"])
        x_model = x_raw_mapped or (x_info[0] if x_info else s_fb_model) or active_model
        if x_model not in models_dict:
            x_model = active_model
        xc = calculate_cost(x["input_tokens"], x["cache_read_tokens"], x["output_tokens"], x_model, pricing)
        s_cost_usd += xc["raw_cost_usd"]
        s_savings_usd += xc["raw_savings_usd"]

    s_cost = {
        "cost_usd": round(s_cost_usd, 5),
        "cost_cny": round(s_cost_usd * rate, 4),
        "savings_usd": round(s_savings_usd, 5),
        "savings_cny": round(s_savings_usd * rate, 4),
    }
    s_hit_rate = round((s_cache / (s_inp + s_cache)) * 100, 1) if (s_inp + s_cache) > 0 else 0.0

    if s_steps:
        last_s = s_steps[-1]
        ls_raw = last_s.get("raw_model") or ""
        ls_raw_mapped = map_raw_model_key(ls_raw) if ls_raw else None
        ls_info = s_step_map.get(last_s["step_index"])
        ls_model = ls_raw_mapped or (ls_info[0] if ls_info else s_fb_model) or active_model
        if ls_model not in models_dict:
            ls_model = active_model
        ls_invoked_id = ls_raw or (ls_info[1] if ls_info else s_fb_invoked) or ls_model
        ls_short = models_dict.get(ls_model, {}).get("short_name", ls_model)
        lt_cost = calculate_cost(last_s["input_tokens"], last_s["cache_read_tokens"], last_s["output_tokens"], ls_model, pricing)
        last_turn = {
            "step_index": last_s["step_index"],
            "model": ls_model,
            "model_short": ls_short,
            "invoked_model_id": ls_invoked_id,
            "input_tokens": last_s["input_tokens"],
            "cache_read_tokens": last_s["cache_read_tokens"],
            "output_tokens": last_s["output_tokens"],
            "total_tokens": last_s["total_tokens"],
            "cache_hit_rate": last_s["cache_hit_rate"],
            "cost_usd": lt_cost["cost_usd"],
            "cost_cny": lt_cost["cost_cny"],
            "savings_usd": lt_cost["savings_usd"],
            "savings_cny": lt_cost["savings_cny"],
            "created_at": last_s["created_at"]
        }
        cur_ctx = last_s["total_tokens"]
    else:
        ls_model = active_model
        ls_invoked_id = last_step_invoked_id or active_model
        last_turn = {
            "step_index": 0,
            "model": ls_model,
            "model_short": models_dict.get(ls_model, {}).get("short_name", ls_model),
            "invoked_model_id": ls_invoked_id,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "cache_hit_rate": 0.0,
            "cost_usd": 0.0,
            "cost_cny": 0.0,
            "savings_usd": 0.0,
            "savings_cny": 0.0,
            "created_at": ""
        }
        cur_ctx = 0

    ctx_pct = round((cur_ctx / ctx_window) * 100, 1) if ctx_window > 0 else 0.0

    recent_turns = []
    for idx, st_item in enumerate(s_steps[-12:]):
        turn_num = max(1, len(s_steps) - len(s_steps[-12:]) + idx + 1)
        st_raw = st_item.get("raw_model") or ""
        st_raw_mapped = map_raw_model_key(st_raw) if st_raw else None
        st_info = s_step_map.get(st_item["step_index"])
        st_model = st_raw_mapped or (st_info[0] if st_info else s_fb_model) or active_model
        if st_model not in models_dict:
            st_model = active_model
        st_invoked_id = st_raw or (st_info[1] if st_info else s_fb_invoked) or st_model
        st_short = models_dict.get(st_model, {}).get("short_name", st_model)
        c_item = calculate_cost(st_item["input_tokens"], st_item["cache_read_tokens"], st_item["output_tokens"], st_model, pricing)
        recent_turns.append({
            "turn": turn_num,
            "step_index": st_item["step_index"],
            "model": st_model,
            "model_short": st_short,
            "invoked_model_id": st_invoked_id,
            "input_tokens": st_item["input_tokens"],
            "cache_read_tokens": st_item["cache_read_tokens"],
            "output_tokens": st_item["output_tokens"],
            "total_tokens": st_item["total_tokens"],
            "cache_hit_rate": st_item["cache_hit_rate"],
            "cost_cny": c_item["cost_cny"],
            "savings_cny": c_item["savings_cny"],
            "query": st_item.get("query") or ""
        })
    recent_turns.reverse()

    tomorrow_utc = (now_utc + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    diff_sec = max(0, int((tomorrow_utc - now_utc).total_seconds()))
    rem_h = diff_sec // 3600
    rem_m = (diff_sec % 3600) // 60
    rem_s = diff_sec % 60
    reset_countdown = f"{rem_h:02d}:{rem_m:02d}:{rem_s:02d}"

    models_list = [
        {"id": k, "name": v.get("display_name", k), "note": v.get("note", "")}
        for k, v in pricing.get("models", {}).items()
    ]

    mult = float(limits_cfg.get("quota_multiplier", 5.0 if active_plan == "tier1" else 1.0))
    quota_view_mode = "weekly" if cfg.get("quota_view_mode") == "weekly" else "5h"

    live_quotas = fetch_live_antigravity_quotas()
    model_quotas = []
    active_mq = None

    for mk in featured_models:
        minfo = pricing.get("models", {}).get(mk)
        if not minfo:
            continue
        quota_pool = str(minfo.get("quota_pool") or mk)
        pool_label = str(minfo.get("pool_label") or "独立池")
        pb = pool_buckets.get(quota_pool, {"t5": 0, "tok5": 0, "t7": 0, "tok7": 0, "oldest_5h": None, "oldest_7d": None})

        l5_t = max(1, int(round(int(minfo.get("quota_5h_turns", 1200)) * mult)))
        l5_tok = max(1, int(round(int(minfo.get("quota_5h_tokens", 45000000)) * mult)))
        l7_t = max(1, int(round(int(minfo.get("quota_weekly_turns", 7000)) * mult)))
        l7_tok = max(1, int(round(int(minfo.get("quota_weekly_tokens", 280000000)) * mult)))

        u5 = min(100, max(0, int(round(max((pb["t5"] / l5_t) * 100.0, (pb["tok5"] / l5_tok) * 100.0)))))
        u7 = min(100, max(0, int(round(max((pb["t7"] / l7_t) * 100.0, (pb["tok7"] / l7_tok) * 100.0)))))
        rem5 = max(0, 100 - u5)
        rem7 = max(0, 100 - u7)

        r5_dt = datetime.fromtimestamp((pb["oldest_5h"] + 5 * 3600) if pb["oldest_5h"] else (now_ts + 5 * 3600))
        r7_dt = datetime.fromtimestamp((pb["oldest_7d"] + 7 * 86400) if pb["oldest_7d"] else (now_ts + 7 * 86400))
        r5_str = "本地估算 " + r5_dt.strftime("%H:%M")
        r7_str = "本地估算 " + r7_dt.strftime("%m-%d %H:%M")

        disabled = False
        is_weekly = (quota_view_mode == "weekly")
        pct = rem7 if is_weekly else rem5
        reset_str = r7_str if is_weekly else r5_str
        window_label = "本地估算周额" if is_weekly else "本地估算 5h"

        if mk in live_quotas:
            lq = live_quotas[mk]
            disabled = bool(lq.get("disabled"))
            lq_is_weekly = bool(lq.get("is_weekly"))
            lq_pct = int(lq.get("pct", 100))
            lq_reset = str(lq.get("reset", "实时同步"))
            if disabled:
                rem5 = 0
                rem7 = 0
                r5_str = lq_reset
                r7_str = "需 Ultra 订阅"
                pct = 0
                reset_str = lq_reset
                window_label = str(lq.get("window_label", "Unavailable"))
            else:
                has_live_5h = bool(lq.get("has_live_5h"))
                has_live_wk = bool(lq.get("has_live_weekly"))
                if has_live_5h:
                    rem5 = int(lq.get("five_hour_pct", lq_pct))
                    r5_str = str(lq.get("five_hour_reset", lq_reset))
                elif not lq_is_weekly:
                    rem5 = lq_pct
                    r5_str = lq_reset
                if has_live_wk:
                    rem7 = int(lq.get("weekly_pct", lq_pct))
                    r7_str = str(lq.get("weekly_reset", lq_reset))
                elif lq_is_weekly:
                    rem7 = lq_pct
                    r7_str = lq_reset

                if quota_view_mode == "weekly":
                    is_weekly = True
                    pct = rem7
                    reset_str = r7_str
                    window_label = "总额度 (周限)" if (has_live_wk or lq_is_weekly) else "本地估算周额"
                else:
                    is_weekly = False
                    pct = rem5
                    reset_str = r5_str
                    window_label = "5h 周期池" if (has_live_5h or not lq_is_weekly) else "本地估算 5h"
        elif disabled:
            rem5 = 0
            rem7 = 0
            r5_str = reset_str
            r7_str = "需 Ultra 订阅"

        mq_item = {
            "id": mk,
            "name": minfo.get("display_name", mk),
            "short_name": minfo.get("short_name", mk),
            "vendor": minfo.get("vendor", "Gemini"),
            "badge": minfo.get("badge", "PRO"),
            "quota_pool": quota_pool,
            "pool_label": pool_label,
            "window_label": window_label,
            "is_weekly": is_weekly,
            "disabled": disabled,
            "remaining_pct": pct,
            "reset_display": reset_str,
            "is_active": (mk == active_model),
            "five_hour_remaining_pct": rem5,
            "five_hour_used_turns": pb["t5"],
            "five_hour_limit_turns": l5_t,
            "five_hour_reset": r5_str,
            "weekly_remaining_pct": rem7,
            "weekly_used_turns": pb["t7"],
            "weekly_limit_turns": l7_t,
            "weekly_reset": r7_str,
        }
        model_quotas.append(mq_item)
        if mk == active_model:
            active_mq = mq_item

    if active_mq is None and model_quotas:
        active_mq = model_quotas[0]

    active_pool = active_mq["quota_pool"] if active_mq else "gemini"
    companion_target = "gemini-4-neon" if active_pool == "claude" else "claude-sonnet-5-5"
    companion_mq = next((x for x in model_quotas if x["id"] == companion_target and not x["disabled"]), None)
    if companion_mq is None:
        companion_mq = next((x for x in model_quotas if x["quota_pool"] != active_pool and not x["disabled"]), active_mq)

    active_disabled = bool(active_mq["disabled"]) if active_mq else False
    active_5h = {
        "remaining_pct": active_mq["five_hour_remaining_pct"] if active_mq else 100,
        "used_turns": active_mq["five_hour_used_turns"] if active_mq else 0,
        "limit_turns": active_mq["five_hour_limit_turns"] if active_mq else 1500,
        "reset_display": active_mq["five_hour_reset"] if active_mq else "实时同步",
        "row_label": "未解锁" if active_disabled else "5H 额度",
        "pool_label": active_mq["pool_label"] if active_mq else "Gemini 共享池",
        "window_label": "5h 周期池",
        "disabled": active_disabled,
    }
    active_7d = {
        "remaining_pct": active_mq["weekly_remaining_pct"] if active_mq else 100,
        "used_turns": active_mq["weekly_used_turns"] if active_mq else 0,
        "limit_turns": active_mq["weekly_limit_turns"] if active_mq else 9000,
        "reset_display": active_mq["weekly_reset"] if active_mq else "实时同步",
        "short_label": "未解锁" if active_disabled else "总额度",
        "pool_label": active_mq["pool_label"] if active_mq else "Gemini 共享池",
        "window_label": "总额度 (周限)",
        "disabled": active_disabled,
    }
    comp_pool = companion_mq["quota_pool"] if companion_mq else ("gemini" if active_pool == "claude" else "claude")
    comp_short_label = "Claude 池" if comp_pool == "claude" else "Gemini 池"
    comp_obj = {
        "remaining_pct": companion_mq["remaining_pct"] if companion_mq else 100,
        "used_turns": companion_mq["weekly_used_turns"] if companion_mq else 0,
        "limit_turns": companion_mq["weekly_limit_turns"] if companion_mq else 9000,
        "reset_display": companion_mq["reset_display"] if companion_mq else "实时同步",
        "short_label": comp_short_label,
        "pool_label": companion_mq["pool_label"] if companion_mq else "Claude 独立池",
    }

    return {
        "five_hour": active_5h,
        "weekly": active_7d,
        "companion_pool": comp_obj,
        "live_plan_name": _LS_CACHE.get("plan_name", ""),
        "model_quotas": model_quotas,
        "ok": True,
        "config": {
            "active_model": active_model,
            "active_model_name": model_info.get("display_name", active_model),
            "invoked_model_id": last_step_invoked_id or active_model,
            "active_plan": active_plan,
            "quota_view_mode": quota_view_mode,
            "sound_enabled": bool(cfg.get("sound_enabled", True)),
            "cache_sound_enabled": bool(cfg.get("cache_sound_enabled", False)),
            "speech_bubble_enabled": bool(cfg.get("speech_bubble_enabled", True)),
            "auto_launch_desktop_pet": bool(cfg.get("auto_launch_desktop_pet", False)),
            "follow_antigravity": bool(cfg.get("follow_antigravity", True)),
            "hide_with_antigravity": bool(cfg.get("hide_with_antigravity", True))
        },
        "models": models_list,
        "desktop_pet_running": is_desktop_pet_running(),
        "last_turn": last_turn,
        "session": {
            "conv_id": s_conv_id,
            "title": get_conversation_title(s_conv_id),
            "turns": len(s_steps),
            "input_tokens": s_inp,
            "cache_read_tokens": s_cache,
            "output_tokens": s_out,
            "total_tokens": s_tot,
            "cache_hit_rate": s_hit_rate,
            "current_context": cur_ctx,
            "context_pct": ctx_pct,
            "cost_usd": s_cost["cost_usd"],
            "cost_cny": s_cost["cost_cny"],
            "savings_usd": s_cost["savings_usd"],
            "savings_cny": s_cost["savings_cny"],
            "recent_turns": recent_turns
        },
        "today": {
            "turns": t_turns,
            "input_tokens": t_inp,
            "cache_read_tokens": t_cache,
            "output_tokens": t_out,
            "total_tokens": t_inp + t_cache + t_out,
            "cache_hit_rate": today_hit_rate,
            "cost_usd": today_cost["cost_usd"],
            "cost_cny": today_cost["cost_cny"],
            "savings_usd": today_cost["savings_usd"],
            "savings_cny": today_cost["savings_cny"]
        },
        "rate_limits": {
            "current_rpm": rpm_count,
            "max_rpm": int(limits_cfg.get("rpm", 15)),
            "current_tpm": tpm_tokens,
            "max_tpm": int(limits_cfg.get("tpm", 1000000)),
            "current_tps": round(tpm_tokens / 60.0, 1),
            "max_tps": round(int(limits_cfg.get("tpm", 1000000)) / 60.0, 1),
            "current_rpd": t_turns,
            "max_rpd": int(limits_cfg.get("rpd", 1500)),
            "context_window": ctx_window,
            "reset_countdown": reset_countdown
        }
    }


_LEDGER_LOCK = threading.Lock()
_LEDGER_LAST_SYNC = 0.0
_TIMELINE_CACHE = {}


def _pricing_signature(pricing):
    payload = json.dumps(pricing.get("models", {}), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def init_ledger_db(conn):
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ledger_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS file_index (
            conv_id TEXT PRIMARY KEY,
            filepath TEXT,
            mtime REAL,
            size INTEGER,
            step_count INTEGER,
            updated_at REAL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS usage_steps (
            conv_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            ts REAL NOT NULL,
            created_at TEXT,
            date_local TEXT NOT NULL,
            hour_local TEXT NOT NULL,
            model TEXT NOT NULL,
            raw_model TEXT,
            input_tokens INTEGER NOT NULL,
            cache_read_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            total_tokens INTEGER NOT NULL,
            cost_usd REAL NOT NULL,
            savings_usd REAL NOT NULL,
            query TEXT,
            PRIMARY KEY (conv_id, step_index)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_steps(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_date ON usage_steps(date_local)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_model_ts ON usage_steps(model, ts)")
    conn.commit()


def sync_ledger_db(force=False):
    global _LEDGER_LAST_SYNC
    with _LEDGER_LOCK:
        now = time.time()
        if not force and _LEDGER_LAST_SYNC > 0 and (now - _LEDGER_LAST_SYNC < 3.0):
            return False

        os.makedirs(os.path.dirname(LEDGER_DB_PATH), exist_ok=True)
        pricing = get_pricing()
        models_dict = pricing.get("models", {})
        default_model = pricing.get("default_model", "gemini-4-hydrogen")
        if default_model not in models_dict and models_dict:
            default_model = next(iter(models_dict))
        pricing_sig = _pricing_signature(pricing)

        pattern = os.path.join(BRAIN_DIR, "*", ".system_generated", "logs", "transcript.jsonl")
        files = glob.glob(pattern)

        conn = sqlite3.connect(LEDGER_DB_PATH, timeout=15.0)
        try:
            init_ledger_db(conn)
            cur = conn.cursor()

            indexed = {}
            for cid, mt, sz in cur.execute("SELECT conv_id, mtime, size FROM file_index"):
                indexed[cid] = (float(mt or 0.0), int(sz or 0))

            changed = False
            step_rows = []
            index_rows = []

            for fp in files:
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                parts = os.path.normpath(fp).split(os.sep)
                cid = ""
                if "brain" in parts:
                    b_idx = parts.index("brain")
                    if b_idx + 1 < len(parts):
                        cid = parts[b_idx + 1]
                if not cid:
                    continue

                prev_meta = indexed.get(cid)
                if prev_meta and abs(prev_meta[0] - st.st_mtime) < 1e-6 and prev_meta[1] == st.st_size:
                    continue

                entry = parse_transcript_file(fp)
                if entry is None:
                    continue
                steps = entry.get("steps") or []

                cm_loaded = None
                step_map = {}
                conv_fb = default_model

                for s in steps:
                    raw_m = (s.get("raw_model") or "").strip()
                    mapped_raw = map_raw_model_key(raw_m) if raw_m else None
                    if mapped_raw and mapped_raw in models_dict:
                        s_model = mapped_raw
                    else:
                        if cm_loaded is None:
                            cm_loaded = get_conv_step_models(cid, default_model)
                            step_map = cm_loaded.get("step_map", {})
                            conv_fb = cm_loaded.get("latest_model") or default_model
                            if conv_fb not in models_dict:
                                conv_fb = default_model
                        s_info = step_map.get(s["step_index"])
                        s_model = (s_info[0] if s_info else conv_fb) or default_model
                        if s_model not in models_dict:
                            s_model = default_model

                    inp = int(s.get("input_tokens") or 0)
                    cache = int(s.get("cache_read_tokens") or 0)
                    out = int(s.get("output_tokens") or 0)
                    tot = inp + cache + out
                    ts = float(s.get("ts") or 0.0)
                    if ts <= 0.0:
                        ts = float(st.st_mtime)
                    dt_local = datetime.fromtimestamp(ts)
                    date_local = dt_local.strftime("%Y-%m-%d")
                    hour_local = dt_local.strftime("%Y-%m-%d %H:00")
                    cost_info = calculate_cost(inp, cache, out, s_model, pricing)

                    step_rows.append((
                        cid,
                        int(s.get("step_index", 0)),
                        ts,
                        s.get("created_at") or "",
                        date_local,
                        hour_local,
                        s_model,
                        raw_m,
                        inp,
                        cache,
                        out,
                        tot,
                        float(cost_info["raw_cost_usd"]),
                        float(cost_info["raw_savings_usd"]),
                        s.get("query") or "",
                    ))

                index_rows.append((cid, fp, float(st.st_mtime), int(st.st_size), len(steps), now))
                changed = True

            if step_rows:
                cur.executemany(
                    """
                    INSERT OR REPLACE INTO usage_steps (
                        conv_id, step_index, ts, created_at, date_local, hour_local,
                        model, raw_model, input_tokens, cache_read_tokens, output_tokens,
                        total_tokens, cost_usd, savings_usd, query
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    step_rows,
                )
            if index_rows:
                cur.executemany(
                    """
                    INSERT OR REPLACE INTO file_index (
                        conv_id, filepath, mtime, size, step_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    index_rows,
                )

            meta_row = cur.execute("SELECT value FROM ledger_meta WHERE key = 'pricing_sig'").fetchone()
            old_sig = meta_row[0] if meta_row else None
            if old_sig != pricing_sig:
                recalc_rows = []
                for r_cid, r_idx, r_model, r_inp, r_cache, r_out in cur.execute(
                    "SELECT conv_id, step_index, model, input_tokens, cache_read_tokens, output_tokens FROM usage_steps"
                ):
                    c_info = calculate_cost(r_inp, r_cache, r_out, r_model, pricing)
                    recalc_rows.append((float(c_info["raw_cost_usd"]), float(c_info["raw_savings_usd"]), r_cid, r_idx))
                if recalc_rows:
                    cur.executemany(
                        "UPDATE usage_steps SET cost_usd = ?, savings_usd = ? WHERE conv_id = ? AND step_index = ?",
                        recalc_rows,
                    )
                cur.execute(
                    "INSERT OR REPLACE INTO ledger_meta (key, value) VALUES ('pricing_sig', ?)",
                    (pricing_sig,),
                )
                changed = True

            conn.commit()
            if changed:
                _TIMELINE_CACHE.clear()
            _LEDGER_LAST_SYNC = time.time()
            return changed
        finally:
            conn.close()


def _parse_custom_dt(val_str, is_end=False):
    s = (val_str or "").strip()
    if not s:
        return None
    s = s.replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s, fmt)
            if fmt == "%Y-%m-%d":
                return dt.replace(hour=23, minute=59, second=59, microsecond=0) if is_end else dt.replace(hour=0, minute=0, second=0, microsecond=0)
            if fmt == "%Y-%m-%d %H:%M":
                return dt.replace(second=59, microsecond=0) if is_end else dt.replace(second=0, microsecond=0)
            return dt.replace(microsecond=0)
        except ValueError:
            continue
    return None


def _compute_time_window(range_key, granularity, now_dt, min_ts=None, max_ts=None, start_str="", end_str=""):
    rk = (range_key or "7d").lower()
    if rk not in ("24h", "today", "7d", "30d", "all", "custom"):
        rk = "7d"

    end_dt = now_dt
    if rk == "24h":
        start_dt = (now_dt - timedelta(hours=23)).replace(minute=0, second=0, microsecond=0)
        auto_gran = "hour"
    elif rk == "today":
        start_dt = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        auto_gran = "hour"
    elif rk == "7d":
        start_dt = (now_dt - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        auto_gran = "day"
    elif rk == "30d":
        start_dt = (now_dt - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        auto_gran = "day"
    elif rk == "custom":
        parsed_start = _parse_custom_dt(start_str, is_end=False)
        parsed_end = _parse_custom_dt(end_str, is_end=True)
        if parsed_start is not None and parsed_end is not None and parsed_start > parsed_end:
            parsed_start = _parse_custom_dt(end_str, is_end=False)
            parsed_end = _parse_custom_dt(start_str, is_end=True)
        start_dt = parsed_start if parsed_start is not None else (now_dt - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = parsed_end if parsed_end is not None else now_dt
        if start_dt > end_dt:
            start_dt, end_dt = end_dt, start_dt
        span_hours = max(0.0, (end_dt - start_dt).total_seconds() / 3600.0)
        if span_hours <= 48.0:
            auto_gran = "hour"
        elif span_hours <= 90.0 * 24.0:
            auto_gran = "day"
        else:
            auto_gran = "week"
    else:
        if min_ts is not None and min_ts > 0:
            start_dt = datetime.fromtimestamp(min_ts).replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            start_dt = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        span_days = max(0.0, (now_dt - start_dt).total_seconds() / 86400.0)
        auto_gran = "week" if span_days > 90.0 else "day"

    end_ts = end_dt.timestamp()
    g = (granularity or "auto").lower()
    resolved_g = g if g in ("hour", "day", "week") else auto_gran
    return rk, resolved_g, start_dt, end_dt, end_ts


def _make_empty_bucket(key, label):
    return {
        "key": key,
        "label": label,
        "turns": 0,
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "cost_cny": 0.0,
        "savings_usd": 0.0,
        "savings_cny": 0.0,
        "cache_hit_rate": 0.0,
        "by_model": {},
    }


def query_timeline(range_key="7d", granularity="auto", model_filter="all", force_refresh=False, start_str="", end_str=""):
    sync_ledger_db(force=force_refresh)

    rk_norm = (range_key or "7d").lower()
    g_norm = (granularity or "auto").lower()
    mf_norm = (model_filter or "all").strip() or "all"
    start_norm = (start_str or "").strip()
    end_norm = (end_str or "").strip()
    cache_key = (rk_norm, g_norm, mf_norm, start_norm, end_norm)

    cached = _TIMELINE_CACHE.get(cache_key)
    if not force_refresh and cached and (time.time() - cached["ts"] < 3.0):
        return cached["data"]

    pricing = get_pricing()
    models_dict = pricing.get("models", {})
    rate = float(pricing.get("usd_to_cny", 7.25))
    now_dt = datetime.now()

    conn = sqlite3.connect(LEDGER_DB_PATH, timeout=10.0)
    try:
        cur = conn.cursor()

        # 1. All-time totals across entire ledger
        at_row = cur.execute(
            """
            SELECT
                COUNT(*),
                COUNT(DISTINCT conv_id),
                COALESCE(SUM(input_tokens), 0),
                COALESCE(SUM(cache_read_tokens), 0),
                COALESCE(SUM(output_tokens), 0),
                COALESCE(SUM(total_tokens), 0),
                COALESCE(SUM(cost_usd), 0.0),
                COALESCE(SUM(savings_usd), 0.0),
                MIN(ts),
                MAX(ts),
                MIN(date_local),
                MAX(date_local)
            FROM usage_steps
            """
        ).fetchone()

        at_turns = int(at_row[0] or 0)
        at_convs = int(at_row[1] or 0)
        at_inp = int(at_row[2] or 0)
        at_cache = int(at_row[3] or 0)
        at_out = int(at_row[4] or 0)
        at_tot = int(at_row[5] or 0)
        at_cost_usd = float(at_row[6] or 0.0)
        at_sav_usd = float(at_row[7] or 0.0)
        min_ts = at_row[8]
        max_ts = at_row[9]
        first_date = at_row[10] or ""
        last_date = at_row[11] or ""
        at_hit_rate = round((at_cache / (at_inp + at_cache)) * 100.0, 1) if (at_inp + at_cache) > 0 else 0.0

        all_time = {
            "turns": at_turns,
            "conversations": at_convs,
            "input_tokens": at_inp,
            "cache_read_tokens": at_cache,
            "output_tokens": at_out,
            "total_tokens": at_tot,
            "cache_hit_rate": at_hit_rate,
            "cost_usd": round(at_cost_usd, 5),
            "cost_cny": round(at_cost_usd * rate, 4),
            "savings_usd": round(at_sav_usd, 5),
            "savings_cny": round(at_sav_usd * rate, 4),
            "first_date": first_date,
            "last_date": last_date,
        }

        # 2. Time window & zero-filled buckets
        rk, resolved_g, start_dt, win_end_dt, end_ts = _compute_time_window(
            rk_norm, g_norm, now_dt, min_ts=min_ts, max_ts=max_ts, start_str=start_norm, end_str=end_norm
        )
        start_ts = start_dt.timestamp()
        if resolved_g == "hour" and ((win_end_dt - start_dt).total_seconds() / 3600.0) > 360.0:
            resolved_g = "day"

        buckets_map = {}
        bucket_order = []
        if resolved_g == "hour":
            cur_dt = start_dt.replace(minute=0, second=0, microsecond=0)
            end_dt = win_end_dt.replace(minute=0, second=0, microsecond=0)
            while cur_dt <= end_dt:
                k = cur_dt.strftime("%Y-%m-%d %H:00")
                lbl = cur_dt.strftime("%H:00")
                buckets_map[k] = _make_empty_bucket(k, lbl)
                bucket_order.append(k)
                cur_dt += timedelta(hours=1)
        elif resolved_g == "week":
            cur_dt = (start_dt - timedelta(days=start_dt.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = (win_end_dt - timedelta(days=win_end_dt.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
            while cur_dt <= end_dt:
                k = cur_dt.strftime("%Y-%m-%d")
                lbl = cur_dt.strftime("%m-%d")
                buckets_map[k] = _make_empty_bucket(k, lbl)
                bucket_order.append(k)
                cur_dt += timedelta(days=7)
        else:
            cur_dt = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = win_end_dt.replace(hour=0, minute=0, second=0, microsecond=0)
            while cur_dt <= end_dt:
                k = cur_dt.strftime("%Y-%m-%d")
                lbl = cur_dt.strftime("%m-%d")
                buckets_map[k] = _make_empty_bucket(k, lbl)
                bucket_order.append(k)
                cur_dt += timedelta(days=1)

        # 3. Filtered query for range & model
        sql_end_ts = end_ts if rk == "custom" else (end_ts + 60.0)
        where_clauses = ["ts >= ?", "ts <= ?"]
        params = [start_ts, sql_end_ts]
        if mf_norm != "all":
            where_clauses.append("model = ?")
            params.append(mf_norm)
        where_sql = " AND ".join(where_clauses)

        conv_row = cur.execute(f"SELECT COUNT(DISTINCT conv_id) FROM usage_steps WHERE {where_sql}", params).fetchone()
        sum_convs = int(conv_row[0] or 0) if conv_row else 0

        sum_turns = 0
        sum_inp = 0
        sum_cache = 0
        sum_out = 0
        sum_tot = 0
        sum_cost_usd = 0.0
        sum_sav_usd = 0.0
        model_agg = {}

        if resolved_g == "hour":
            rows = cur.execute(
                f"""
                SELECT hour_local, model, COUNT(*),
                       COALESCE(SUM(input_tokens), 0),
                       COALESCE(SUM(cache_read_tokens), 0),
                       COALESCE(SUM(output_tokens), 0),
                       COALESCE(SUM(total_tokens), 0),
                       COALESCE(SUM(cost_usd), 0.0),
                       COALESCE(SUM(savings_usd), 0.0)
                FROM usage_steps
                WHERE {where_sql}
                GROUP BY hour_local, model
                """,
                params,
            ).fetchall()
        elif resolved_g == "day":
            rows = cur.execute(
                f"""
                SELECT date_local, model, COUNT(*),
                       COALESCE(SUM(input_tokens), 0),
                       COALESCE(SUM(cache_read_tokens), 0),
                       COALESCE(SUM(output_tokens), 0),
                       COALESCE(SUM(total_tokens), 0),
                       COALESCE(SUM(cost_usd), 0.0),
                       COALESCE(SUM(savings_usd), 0.0)
                FROM usage_steps
                WHERE {where_sql}
                GROUP BY date_local, model
                """,
                params,
            ).fetchall()
        else:
            raw_days = cur.execute(
                f"""
                SELECT date_local, model, COUNT(*),
                       COALESCE(SUM(input_tokens), 0),
                       COALESCE(SUM(cache_read_tokens), 0),
                       COALESCE(SUM(output_tokens), 0),
                       COALESCE(SUM(total_tokens), 0),
                       COALESCE(SUM(cost_usd), 0.0),
                       COALESCE(SUM(savings_usd), 0.0)
                FROM usage_steps
                WHERE {where_sql}
                GROUP BY date_local, model
                """,
                params,
            ).fetchall()
            week_rollup = {}
            for d_str, m_id, cnt, r_i, r_c, r_o, r_t, r_cu, r_su in raw_days:
                try:
                    dt_d = datetime.strptime(d_str, "%Y-%m-%d")
                    wk_key = (dt_d - timedelta(days=dt_d.weekday())).strftime("%Y-%m-%d")
                except Exception:
                    wk_key = d_str
                rk_pair = (wk_key, m_id)
                acc = week_rollup.get(rk_pair)
                if acc is None:
                    week_rollup[rk_pair] = [wk_key, m_id, cnt, r_i, r_c, r_o, r_t, r_cu, r_su]
                else:
                    acc[2] += cnt
                    acc[3] += r_i
                    acc[4] += r_c
                    acc[5] += r_o
                    acc[6] += r_t
                    acc[7] += r_cu
                    acc[8] += r_su
            rows = list(week_rollup.values())

        for b_key, m_id, cnt, r_i, r_c, r_o, r_t, r_cu, r_su in rows:
            cnt = int(cnt or 0)
            r_i = int(r_i or 0)
            r_c = int(r_c or 0)
            r_o = int(r_o or 0)
            r_t = int(r_t or 0)
            r_cu = float(r_cu or 0.0)
            r_su = float(r_su or 0.0)

            sum_turns += cnt
            sum_inp += r_i
            sum_cache += r_c
            sum_out += r_o
            sum_tot += r_t
            sum_cost_usd += r_cu
            sum_sav_usd += r_su

            ma = model_agg.get(m_id)
            if ma is None:
                ma = {
                    "turns": 0, "input_tokens": 0, "cache_read_tokens": 0,
                    "output_tokens": 0, "total_tokens": 0, "cost_usd": 0.0, "savings_usd": 0.0
                }
                model_agg[m_id] = ma
            ma["turns"] += cnt
            ma["input_tokens"] += r_i
            ma["cache_read_tokens"] += r_c
            ma["output_tokens"] += r_o
            ma["total_tokens"] += r_t
            ma["cost_usd"] += r_cu
            ma["savings_usd"] += r_su

            if b_key not in buckets_map:
                lbl = b_key[11:16] if len(b_key) >= 16 else b_key[5:10]
                buckets_map[b_key] = _make_empty_bucket(b_key, lbl)
                bucket_order.append(b_key)
                bucket_order.sort()

            b = buckets_map[b_key]
            b["turns"] += cnt
            b["input_tokens"] += r_i
            b["cache_read_tokens"] += r_c
            b["output_tokens"] += r_o
            b["total_tokens"] += r_t
            b["cost_usd"] += r_cu
            b["savings_usd"] += r_su

            bm = b["by_model"].get(m_id)
            if bm is None:
                bm = {"turns": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
                b["by_model"][m_id] = bm
            bm["turns"] += cnt
            bm["input_tokens"] += r_i
            bm["cache_read_tokens"] += r_c
            bm["output_tokens"] += r_o
            bm["total_tokens"] += r_t
            bm["cost_usd"] += r_cu

        buckets = []
        for k in bucket_order:
            b = buckets_map[k]
            b_in_tot = b["input_tokens"] + b["cache_read_tokens"]
            b["cache_hit_rate"] = round((b["cache_read_tokens"] / b_in_tot) * 100.0, 1) if b_in_tot > 0 else 0.0
            b_cu = b["cost_usd"]
            b_su = b["savings_usd"]
            b["cost_usd"] = round(b_cu, 5)
            b["cost_cny"] = round(b_cu * rate, 4)
            b["savings_usd"] = round(b_su, 5)
            b["savings_cny"] = round(b_su * rate, 4)
            for bm in b["by_model"].values():
                bm_cu = bm["cost_usd"]
                bm["cost_usd"] = round(bm_cu, 5)
                bm["cost_cny"] = round(bm_cu * rate, 4)
            buckets.append(b)

        sum_hit_rate = round((sum_cache / (sum_inp + sum_cache)) * 100.0, 1) if (sum_inp + sum_cache) > 0 else 0.0
        summary = {
            "turns": sum_turns,
            "conversations": sum_convs,
            "input_tokens": sum_inp,
            "cache_read_tokens": sum_cache,
            "output_tokens": sum_out,
            "total_tokens": sum_tot,
            "cache_hit_rate": sum_hit_rate,
            "cost_usd": round(sum_cost_usd, 5),
            "cost_cny": round(sum_cost_usd * rate, 4),
            "savings_usd": round(sum_sav_usd, 5),
            "savings_cny": round(sum_sav_usd * rate, 4),
        }

        models_breakdown = []
        for m_id, ma in model_agg.items():
            minfo = models_dict.get(m_id, {})
            m_in_tot = ma["input_tokens"] + ma["cache_read_tokens"]
            m_hit = round((ma["cache_read_tokens"] / m_in_tot) * 100.0, 1) if m_in_tot > 0 else 0.0
            m_cu = ma["cost_usd"]
            m_su = ma["savings_usd"]
            tok_share = round((ma["total_tokens"] / sum_tot) * 100.0, 1) if sum_tot > 0 else 0.0
            cost_share = round((m_cu / sum_cost_usd) * 100.0, 1) if sum_cost_usd > 0 else 0.0
            models_breakdown.append({
                "model": m_id,
                "name": minfo.get("display_name", m_id),
                "short_name": minfo.get("short_name", m_id),
                "color": MODEL_COLOR_MAP.get(m_id, "#94a3b8"),
                "turns": ma["turns"],
                "input_tokens": ma["input_tokens"],
                "cache_read_tokens": ma["cache_read_tokens"],
                "output_tokens": ma["output_tokens"],
                "total_tokens": ma["total_tokens"],
                "token_share_pct": tok_share,
                "cost_share_pct": cost_share,
                "cache_hit_rate": m_hit,
                "cost_usd": round(m_cu, 5),
                "cost_cny": round(m_cu * rate, 4),
                "savings_usd": round(m_su, 5),
                "savings_cny": round(m_su * rate, 4),
            })
        models_breakdown.sort(key=lambda x: (-x["cost_usd"], -x["total_tokens"]))

        db_models = [r[0] for r in cur.execute("SELECT DISTINCT model FROM usage_steps").fetchall() if r[0]]
        seen_models = set()
        available_models = []
        for mk, mv in models_dict.items():
            seen_models.add(mk)
            available_models.append({
                "id": mk,
                "name": mv.get("display_name", mk),
                "short_name": mv.get("short_name", mk),
                "color": MODEL_COLOR_MAP.get(mk, "#94a3b8"),
            })
        for extra_m in sorted(db_models):
            if extra_m not in seen_models:
                available_models.append({
                    "id": extra_m,
                    "name": extra_m,
                    "short_name": extra_m,
                    "color": MODEL_COLOR_MAP.get(extra_m, "#94a3b8"),
                })

        result = {
            "ok": True,
            "range": rk,
            "granularity": resolved_g,
            "model_filter": mf_norm,
            "start_time": start_dt.strftime("%Y-%m-%d %H:%M"),
            "end_time": win_end_dt.strftime("%Y-%m-%d %H:%M"),
            "rate": rate,
            "all_time": all_time,
            "summary": summary,
            "buckets": buckets,
            "models_breakdown": models_breakdown,
            "available_models": available_models,
            "last_sync": _LEDGER_LAST_SYNC,
        }
        _TIMELINE_CACHE[cache_key] = {"ts": time.time(), "data": result}
        return result
    finally:
        conn.close()


def build_export_csv(range_key="all", model_filter="all", start_str="", end_str=""):
    sync_ledger_db(force=False)
    pricing = get_pricing()
    models_dict = pricing.get("models", {})
    rate = float(pricing.get("usd_to_cny", 7.25))
    now_dt = datetime.now()

    rk = (range_key or "all").lower()
    if rk not in ("24h", "today", "7d", "30d", "all", "custom"):
        rk = "all"
    mf = (model_filter or "all").strip() or "all"
    start_norm = (start_str or "").strip()
    end_norm = (end_str or "").strip()

    custom_start_dt = None
    custom_end_dt = None
    conn = sqlite3.connect(LEDGER_DB_PATH, timeout=10.0)
    try:
        cur = conn.cursor()
        where_clauses = []
        params = []
        if rk != "all":
            _, _, start_dt, end_dt, end_ts = _compute_time_window(
                rk, "auto", now_dt, start_str=start_norm, end_str=end_norm
            )
            custom_start_dt = start_dt
            custom_end_dt = end_dt
            sql_end_ts = end_ts if rk == "custom" else (end_ts + 60.0)
            where_clauses.append("ts >= ?")
            params.append(start_dt.timestamp())
            where_clauses.append("ts <= ?")
            params.append(sql_end_ts)
        if mf != "all":
            where_clauses.append("model = ?")
            params.append(mf)

        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
        rows = cur.execute(
            f"""
            SELECT ts, date_local, conv_id, model, raw_model,
                   input_tokens, cache_read_tokens, output_tokens, total_tokens,
                   cost_usd, savings_usd, query
            FROM usage_steps
            {where_sql}
            ORDER BY ts DESC, step_index DESC
            """,
            params,
        ).fetchall()
    finally:
        conn.close()

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([
        "时间", "日期", "会话ID", "模型", "原始模型ID",
        "新增输入Token", "缓存读取Token", "输出Token", "总Token",
        "缓存命中率(%)", "花费(USD)", "花费(CNY)", "缓存省钱(USD)", "缓存省钱(CNY)", "提问摘要"
    ])
    for ts_val, d_loc, cid, m_id, raw_m, inp, cache, out, tot, cu, su, q in rows:
        dt_str = datetime.fromtimestamp(float(ts_val or 0.0)).strftime("%Y-%m-%d %H:%M:%S") if ts_val else d_loc
        m_name = models_dict.get(m_id, {}).get("display_name", m_id)
        in_tot = int(inp or 0) + int(cache or 0)
        hit = round((int(cache or 0) / in_tot) * 100.0, 1) if in_tot > 0 else 0.0
        cu_f = float(cu or 0.0)
        su_f = float(su or 0.0)
        writer.writerow([
            dt_str,
            d_loc,
            cid,
            m_name,
            raw_m or m_id,
            int(inp or 0),
            int(cache or 0),
            int(out or 0),
            int(tot or 0),
            hit,
            f"{cu_f:.6f}",
            f"{cu_f * rate:.4f}",
            f"{su_f:.6f}",
            f"{su_f * rate:.4f}",
            (q or "").replace("\r", " ").replace("\n", " "),
        ])

    safe_mf = re.sub(r"[^a-zA-Z0-9._-]+", "_", mf)
    if rk == "custom" and custom_start_dt is not None and custom_end_dt is not None:
        range_tag = f"custom_{custom_start_dt.strftime('%Y%m%d')}_{custom_end_dt.strftime('%Y%m%d')}"
    else:
        range_tag = rk
    filename = f"hakimi_ledger_{range_tag}_{safe_mf}_{now_dt.strftime('%Y%m%d_%H%M%S')}.csv"
    return filename, buf.getvalue(), len(rows)


MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml"
}


class HakimiSidecarHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Sidecar-Token")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/ui.html"):
            ui_file = os.path.join(SIDE_DIR, "ui.html")
            if os.path.exists(ui_file):
                with open(ui_file, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self._send_cors()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(content)
                return

        if path == "/preload.js":
            content = b"// Sidecar preload bridge\n"
            if os.path.exists(PRELOAD_JS_SDK):
                try:
                    with open(PRELOAD_JS_SDK, "rb") as f:
                        content = f.read()
                except Exception:
                    pass
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.end_headers()
            self.wfile.write(content)
            return

        if path == "/health":
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", "plugin": "gemini-hakimi-widget"}).encode("utf-8"))
            return

        if path == "/api/quotes":
            quotes = load_json(QUOTES_PATH, {})
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(quotes, ensure_ascii=False).encode("utf-8"))
            return

        if path == "/api/stats":
            params = urllib.parse.parse_qs(parsed.query)
            cid = params.get("conversationId", [None])[0]
            data = collect_stats(cid)
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
            return

        if path == "/api/timeline":
            params = urllib.parse.parse_qs(parsed.query)
            rk = params.get("range", ["7d"])[0]
            gran = params.get("granularity", ["auto"])[0]
            mf = params.get("model", ["all"])[0]
            s_str = params.get("start", [""])[0]
            e_str = params.get("end", [""])[0]
            ref_raw = (params.get("refresh", ["0"])[0] or "0").lower()
            force_ref = ref_raw in ("1", "true", "yes")
            data = query_timeline(
                range_key=rk, granularity=gran, model_filter=mf,
                force_refresh=force_ref, start_str=s_str, end_str=e_str
            )
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
            return

        if path == "/api/export.csv":
            params = urllib.parse.parse_qs(parsed.query)
            rk = params.get("range", ["all"])[0]
            mf = params.get("model", ["all"])[0]
            s_str = params.get("start", [""])[0]
            e_str = params.get("end", [""])[0]
            filename, csv_text, _ = build_export_csv(range_key=rk, model_filter=mf, start_str=s_str, end_str=e_str)
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(csv_text.encode("utf-8"))
            return

        if path.startswith("/assets/"):
            rel = path[len("/assets/"):].lstrip("/\\")
            full_path = os.path.abspath(os.path.join(ASSETS_DIR, rel))
            if full_path.startswith(os.path.abspath(ASSETS_DIR)) and os.path.isfile(full_path):
                ext = os.path.splitext(full_path)[1].lower()
                ctype = MIME_MAP.get(ext, "application/octet-stream")
                with open(full_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self._send_cors()
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return

        self.send_response(404)
        self._send_cors()
        self.end_headers()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else "{}"
        try:
            payload = json.loads(body) if body.strip() else {}
        except Exception:
            payload = {}

        if path == "/api/config":
            cfg = get_config()
            for k in ("active_model", "active_plan", "quota_view_mode", "sound_enabled", "cache_sound_enabled", "speech_bubble_enabled", "auto_launch_desktop_pet", "follow_antigravity", "hide_with_antigravity"):
                if k in payload:
                    if k == "quota_view_mode":
                        cfg[k] = "weekly" if payload[k] == "weekly" else "5h"
                    else:
                        cfg[k] = payload[k]
            save_json(CONFIG_PATH, cfg)
            with _STATS_LOCK:
                _STATS_CACHE.clear()
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(collect_stats(payload.get("conversationId"), force_refresh=True), ensure_ascii=False).encode("utf-8"))
            return

        if path == "/api/desktop-pet":
            global USER_MANUALLY_STOPPED
            action = payload.get("action", "toggle")
            running = is_desktop_pet_running()
            if action == "manual_exit" or action == "stop" or (action == "toggle" and running):
                USER_MANUALLY_STOPPED = True
                now_running = stop_desktop_pet()
            else:
                USER_MANUALLY_STOPPED = False
                now_running = start_desktop_pet()
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({"ok": True, "desktop_pet_running": now_running}).encode("utf-8"))
            return

        if path == "/api/export-csv":
            rk = payload.get("range", "all")
            mf = payload.get("model", "all")
            s_str = payload.get("start", "")
            e_str = payload.get("end", "")
            filename, csv_text, row_count = build_export_csv(range_key=rk, model_filter=mf, start_str=s_str, end_str=e_str)
            export_dir = EXPORTS_DIR if os.path.isdir(EXPORTS_DIR) else os.path.join(PLUGIN_DIR, "exports")
            os.makedirs(export_dir, exist_ok=True)
            saved_path = os.path.join(export_dir, filename)
            try:
                with open(saved_path, "w", encoding="utf-8", newline="") as f:
                    f.write(csv_text)
            except Exception:
                fallback_dir = os.path.join(PLUGIN_DIR, "exports")
                os.makedirs(fallback_dir, exist_ok=True)
                saved_path = os.path.join(fallback_dir, filename)
                with open(saved_path, "w", encoding="utf-8", newline="") as f:
                    f.write(csv_text)
            self.send_response(200)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps({
                "ok": True,
                "filename": filename,
                "saved_path": saved_path,
                "rows": row_count,
                "csv_text": csv_text,
            }, ensure_ascii=False).encode("utf-8"))
            return

        self.send_response(404)
        self._send_cors()
        self.end_headers()


def write_server_info(port):
    token = (
        os.environ.get("ANTIGRAVITY_SIDECAR_UI_TOKEN")
        or os.environ.get("ANTIGRAVITY_SIDECAR_AUTH_TOKEN")
        or os.environ.get("ANTIGRAVITY_SIDECAR_WEB_TOKEN")
    )
    info = {
        "host": "127.0.0.1",
        "port": port,
        "token": token,
        "pid": os.getpid()
    }
    candidates = [
        os.path.join(AGY_DIR, "sidecar_data", "gemini-hakimi-widget", "hakimi_panel", "data", "server_info.json"),
        os.path.join(AGY_DIR, "sidecar_data", "hakimi_panel", "data", "server_info.json")
    ]
    env_dir = os.environ.get("ANTIGRAVITY_EXECUTABLE_DATA_DIR")
    if env_dir:
        candidates.insert(0, os.path.join(env_dir, "server_info.json"))
    for p in candidates:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(info, f, indent=2)
        except Exception:
            pass


class HakimiHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    port_env = os.environ.get("ANTIGRAVITY_SIDECAR_WEB_PORT") or os.environ.get("PORT")
    port = int(port_env) if port_env else 39282

    cfg = get_config()
    if cfg.get("auto_launch_desktop_pet"):
        start_desktop_pet()

    # Start companion auto-revive watcher loop
    threading.Thread(target=_companion_watcher_loop, daemon=True).start()
    # Warm up SQLite incremental ledger cache in background
    threading.Thread(target=lambda: sync_ledger_db(force=True), daemon=True).start()

    server = HakimiHTTPServer(("127.0.0.1", port), HakimiSidecarHandler)
    write_server_info(port)
    if port != 54716:
        try:
            compat_srv = HakimiHTTPServer(("127.0.0.1", 54716), HakimiSidecarHandler)
            threading.Thread(target=compat_srv.serve_forever, daemon=True).start()
            print("[HakimiSidecar] Also bound compatibility port 54716", flush=True)
        except Exception:
            pass
    print(f"[HakimiSidecar] Ready on http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
