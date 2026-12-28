# 📱 Mobile Install Guide — Termux + proot-Debian + Gemini CLI

**Goal:** Unga Android phone-laye CSE Market MCP Server-a install panni,
Gemini CLI chat-la live CSE data + TradingView indicators use pandradhu.

**Time:** ~30–45 mins (first time, network speed-a poruthu)
**Need:** Android phone (arm64), internet, **2 GB free storage**, charging

> ⚠️ **Security:** API key-a yaarukittayum share pannadheenga, screenshot podadheenga.

---

## Phase 0 — Code-a Phone-ku Kondu Vanga (Clone)

Indha updated 3-layer version irukura branch:

```bash
git clone -b arena/91d8758f-cse-market-mcp-server https://github.com/haleemlearns/cse-market-mcp-server.git
```

> ℹ️ Main branch-la pazhaya version dhaan irukku. Mela irukura `-b` branch dhaan correct version.

---

## Phase 1 — Termux Install Pannunga

1. Google Play Store Termux **use pannadheenga** (outdated).
2. **F-Droid** lendhu illa **termux.dev**-la irundhu GitHub release lendhu install pannunga.
3. Termux open pannunga.

Basic setup (Termux terminal-la):
```bash
pkg update -y && pkg upgrade -y
pkg install -y proot-distro git termux-api
```

`termux-wake-lock` use panna **Termux:API companion app**-um F-Droid-la irundhu install pannunga (optional, battery kill prevent panna).

Android Settings → Apps → Termux → Battery → **Unrestricted** select pannunga.

---

## Phase 2 — proot-Debian Install (5–15 mins)

```bash
proot-distro install debian
```

Mudinjadhum Debian-kulla ponga:
```bash
proot-distro login debian
```

> Ipo neenga Debian-kulla irukeenga (prompt maari irukkum, idhu normal). **Ellame indha login-kulla dhaan** — Termux-ku thirumba poganum na `exit`.

Debian tools install:
```bash
apt-get update
apt-get install -y python3 python3-venv python3-pip git curl nodejs npm
```

Check pannunga:
```bash
python3 --version   # 3.11+ irukanum
node -v             # v20+ irukanum (Gemini CLI-ku thevai)
```
`node -v` v18-nu vandha troubleshooting section-a paarunga.

---

## Phase 3 — Project Clone + Install

Debian-kulla, `/root` home-la clone pannunga:
```bash
cd ~
git clone -b arena/91d8758f-cse-market-mcp-server https://github.com/haleemlearns/cse-market-mcp-server.git
cd cse-market-mcp-server
```

Python venv (must! — illana Debian system Python block pannidum):
```bash
python3 -m venv venv
source venv/bin/activate
```

Dependencies install (storage save panna `--no-cache-dir`):
```bash
pip install --no-cache-dir -r requirements.txt
pip install --no-cache-dir pytest
```

Verify pannunga:
```bash
which python    # /root/cse-market-mcp-server/venv/bin/python nu varanum
python -m pytest tests/ -q
# Expected: 44 passed ✅
```

---

## Phase 4 — Server-a Thaniya Test Pannunga

```bash
python src/cse_mcp/server.py
```

- **Terminal blank-a irundha = SUCCESS!** 🎉 Server stdio-la waiting. Adhu "hang" illa.
- Stop panna: `Ctrl + C` (Termux keyboard-la **Volume Down + C**)

Idhu work aanale, MCP server phone-la ready.

---

## Phase 5 — Gemini API Key + Gemini CLI

1. Browser-la **aistudio.google.com** → API Keys → **Create API key** → copy pannunga.
2. Debian-kulla key set pannunga:
```bash
echo 'export GEMINI_API_KEY="PASTE_YOUR_KEY_HERE"' >> ~/.bashrc
source ~/.bashrc
```
3. Gemini CLI install:
```bash
npm install -g @google/gemini-cli
gemini --version
```

---

## Phase 6 — Gemini CLI-ku Namma MCP-a Connect Pannunga

Settings file create pannunga (Debian-kulla):
```bash
mkdir -p ~/.gemini
cat > ~/.gemini/settings.json <<'EOF'
{
  "mcpServers": {
    "cse-market": {
      "command": "/root/cse-market-mcp-server/venv/bin/python",
      "args": ["/root/cse-market-mcp-server/src/cse_mcp/server.py"],
      "env": { "TV_MIN_GAP_SEC": "1.0" },
      "timeout": 120000
    }
  }
}
EOF
cat ~/.gemini/settings.json   # verify
```

> 🔑 Mukkiyam: `command` **venv python absolute path**-a dhaan irukanum. `python3` nu kudutha dependencies kedaikaadhu, server start aagaadhu.

---

## Phase 7 — First Chat Test 🎉

Repo folder-la irundhu Gemini start pannunga:
```bash
termux-wake-lock   # (Termux side-la, Debian login-ku munna idha run pannunga)
cd ~/cse-market-mcp-server
gemini
```

Folder trust ketta **Trust / Yes** select pannunga (illana MCP connect aagadhu).

Order-la indha prompts try pannunga:
```
1. Is the CSE market open right now?
2. What is the current price of LOLC.N0000?
3. Show RSI, MACD and EMA50 for LOLC.N0000. Tell me whether the source is tradingview_scanner or local_calculation.
4. Using source=local only, get technical indicators for JKH.N0000 on 1d and explain RSI in simple words for a beginner.
```

- Response-la `"source": "local_calculation"` + `fallback_reason` vandha = TradingView block aachu, **Layer 3 backup work aachu — idhu normal**, error illa.
- Tool call confirmation ketta allow pannunga (un trust=true podadheenga beginners-ku).

---

## Phase 8 — Daily Use Routine (Daily 1 Minute)

Ovvuru time-um indha order dhaan:
```bash
# 1. Termux open pannunga, wake-lock:
termux-wake-lock

# 2. Debian login:
proot-distro login debian

# 3. Debian-kulla:
cd ~/cse-market-mcp-server
source venv/bin/activate
gemini
```
Mudikkum bodhu: Gemini exit → `exit` (Debian veliya) → Termux:API irundha `termux-wake-unlock`.

---

## 🔧 Troubleshooting

| Error | Reason / Fix |
|---|---|
| `proot-distro: command not found` | Phase 1 `pkg install proot-distro` miss. Thirumba run pannunga. |
| `externally-managed-environment` (pip) | venv activate pannala. `source venv/bin/activate` → `which python` check. |
| `ModuleNotFoundError: mcp` | Gemini config-la system `python3` use panniteenga. venv absolute path use pannunga (Phase 6). |
| `gemini: command not found` | `npm install -g @google/gemini-cli` miss, illa npm path issue. Thirumba install, new shell open pannunga. |
| `node -v` = v18 | NodeSource v22 install: `curl -fsSL https://deb.nodesource.com/setup_22.x \| bash - && apt-get install -y nodejs` |
| Gemini MCP tools kaattala | Folder trust pannalanga. Gemini-la repo folder-la irundhu start panni Trust select pannunga. `cat ~/.gemini/settings.json` path correct-a nu check. |
| Server run panna blank terminal | **Normal!** stdio waiting. Ctrl+C (VolDown+C) stop. |
| `Cannot connect to cse.lk` | Internet/VPN issue. Data-ku internet mandatory. |
| Scanner 429 / slow | Normal — Layer 3 fallback varum. `TV_MIN_GAP_SEC` increase pannunga. |
| Storage full | `pip cache purge`, `apt-get clean`. Total ~1–2 GB varalam. |
| Phone screen off aanதும் session kill | Battery Unrestricted + `termux-wake-lock` (Phase 1/8). |

---

## 📌 Next Steps (Mobile-la Work Aana Apram)

1. **Botkeep hosting** — Phone off aanalum run aaga, HTTP mode add panni deploy (seenext phase).
2. **Announcements tools** — Stock yen move aachu reason theriya.
3. **Paper trade journal** — Kathukkuradhukku.

> ⚠️ Educational tool only — financial advice illa. Real money use panna munna paper trading-la practice pannunga.
