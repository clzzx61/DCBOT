"""模型端点诊断：DNS → TCP → TLS → 鉴权 → 模型列表 → 实际对话。

用法：
    .venv\\Scripts\\python scripts\\check_llm.py
"""

from __future__ import annotations

import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import httpx

from dcbot.utils import detect_proxy

ROOT = Path(__file__).resolve().parent.parent


def load_cfg() -> dict:
    cfg: dict[str, str] = {}
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                cfg[k.strip()] = v.strip()
    return cfg


def main() -> int:
    cfg = load_cfg()
    base = (cfg.get("LLM_BASE_URL") or "").rstrip("/")
    key = cfg.get("LLM_API_KEY") or ""
    model = cfg.get("LLM_MODEL") or ""

    if not base:
        print("❌ .env 里没有 LLM_BASE_URL")
        return 1

    print("=" * 66)
    print("模型端点诊断")
    print("=" * 66)
    print(f"  BASE_URL : {base}")
    print(f"  模型     : {model}")
    print(f"  API_KEY  : {'已填，长度 ' + str(len(key)) if key else '（空）'}")
    proxy = detect_proxy()
    print(f"  代理     : {proxy or '无（直连）'}")
    print()

    parts = urlsplit(base)
    host = parts.hostname or ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    ok = True

    # 1) DNS
    print("[1] DNS 解析")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        addrs = sorted({i[4][0] for i in infos})
        print(f"    ✅ {host} -> {', '.join(addrs[:4])}")
    except socket.gaierror as exc:
        print(f"    ❌ 解析失败：{exc}")
        print(f"       {host} 这个域名不存在或没有 A/AAAA 记录。")
        print("       → 检查 BASE_URL 是否写错，或该服务是否已经下线。")
        return 1

    # 2) TCP
    print("[2] TCP 连接")
    try:
        with socket.create_connection((host, port), timeout=10):
            print(f"    ✅ {host}:{port} 可达")
    except OSError as exc:
        print(f"    ❌ 连不上：{exc}")
        ok = False

    # 3) TLS + 鉴权
    print("[3] HTTPS 与鉴权（GET /models）")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        t = time.time()
        with httpx.Client(timeout=25, trust_env=False, proxy=proxy or None) as cli:
            r = cli.get(f"{base}/models", headers=headers)
        print(f"    HTTP {r.status_code}  ({time.time() - t:.1f}s)")
        if r.status_code == 200:
            ids = [m.get("id") for m in (r.json().get("data") or [])][:20]
            print(f"    ✅ 鉴权通过，可用模型：{', '.join(ids) if ids else '（返回空列表）'}")
            if model and ids and model not in ids:
                print(f"    ⚠ 你的 LLM_MODEL={model} 不在这个列表里")
        elif r.status_code == 401:
            print("    ❌ 401 鉴权失败 → API Key 无效或已过期")
            print(f"    body: {r.text[:200]}")
            ok = False
        else:
            print(f"    ⚠ body: {r.text[:300]}")
            ok = False
    except Exception as exc:                              # noqa: BLE001
        print(f"    ❌ {type(exc).__name__}: {exc}")
        if "SSL" in type(exc).__name__ or "SSL" in str(exc):
            print("       TLS 握手失败：可能是代理拦截、证书问题，或服务端不是 HTTPS。")
        ok = False

    # 4) 实际对话
    if ok:
        print("[4] 实际对话（POST /chat/completions）")
        try:
            t = time.time()
            with httpx.Client(timeout=60, trust_env=False, proxy=proxy or None) as cli:
                r = cli.post(
                    f"{base}/chat/completions",
                    headers={**headers, "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": "回复两个字：可用"}],
                        "max_tokens": 20,
                    },
                )
            if r.status_code == 200:
                data = r.json()
                text = (data["choices"][0]["message"].get("content") or "").strip()
                print(f"    ✅ {time.time() - t:.1f}s  返回：{text!r}")
            else:
                print(f"    ❌ HTTP {r.status_code}: {r.text[:300]}")
                ok = False
        except Exception as exc:                          # noqa: BLE001
            print(f"    ❌ {type(exc).__name__}: {exc}")
            ok = False

    print()
    print("=" * 66)
    print("结论：" + ("端点可用" if ok else "端点不可用，需要换服务商或修配置"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
