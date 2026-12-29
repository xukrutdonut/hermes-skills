# Ollama Cloud Usage API + Conky Dashboard

## The /api/usage Endpoint

Ollama Cloud exposes an undocumented endpoint at `https://ollama.com/api/usage`
that returns the same data shown on https://ollama.com/settings (Keys, Billing,
Profile, Cloud usage). It requires the same Bearer token used for inference.

### Request

```bash
curl -s -H "Authorization: Bearer <prefix>.<suffix>" \
  "https://ollama.com/api/usage"
```

### Response Structure

```json
{
  "activity": {
    "cost": "40.00000",
    "period": {
      "type": "last_4_weeks",
      "starting_at": "2026-09-07T00:00:00Z",
      "ending_at": "2026-09-29T16:42:48Z"
    },
    "models": [
      {"name": "glm-5.2", "request_count": 2744, "cost": "39.96337"},
      {"name": "gemma4:31b", "request_count": 10, "cost": "0.03663"}
    ]
  },
  "limits": {
    "session": {
      "usage": 0.625,
      "models": [{"name": "glm-5.2", "request_count": 826}]
    },
    "weekly": {
      "usage": 0.386,
      "models": [
        {"name": "glm-5.2", "request_count": 2999},
        {"name": "nemotron-3-nano:30b", "request_count": 2}
      ]
    }
  }
}
```

### Key Fields

- `limits.session.usage` — float 0.0–1.0 (multiply by 100 for percentage)
- `limits.session.models[].request_count` — requests in current session
- `limits.weekly.usage` — float 0.0–1.0
- `limits.weekly.models[].request_count` — requests in current week
- `activity.cost` — total cost as string (4 weeks)
- `activity.models[].cost` — per-model cost as string

### Other Endpoints Tested (Sep 2026)

- `/api/usage` — 200 OK (works)
- `/api/billing` — 404 "path not found"
- `/api/account` — 404 "path not found"
- `/api/me` — 404

## Getting the API Key

The key lives in `~/.hermes/.env`:

```
OLLAMA_API_KEY=6b5b2e4fbf184f4a9d0474d0c98b3170.r3bmJVGr7rBbqMBxVCS3sjgq
OLLAMA_BASE_URL=https://ollama.com/v1
```

Read it programmatically:

```python
def get_api_key():
    with open('/home/arkantu/.hermes/.env') as f:
        for line in f:
            line = line.strip()
            if line.startswith('OLLAMA_API_KEY='):
                return line.split('=', 1)[1].strip()
    return os.environ.get('OLLAMA_API_KEY', '')
```

## Conky Dashboard Architecture

The Ollama Cloud conky dashboard on localhost (.100) has two components:

### 1. Daemon: fetch_ollama_cloud_stats.py

Location: `~/.config/conky/fetch_ollama_cloud_stats.py`
Output: `/tmp/ollama_cloud_stats.json` (atomic write every 60s)

The daemon does two things:
- **Service health**: local Ollama /api/tags, /api/ps, TCP reachability to
  ollama.com:443, 1-token inference latency test, health score 0-100
- **Account usage**: calls `https://ollama.com/api/usage` with Bearer token,
  extracts session/weekly usage %, per-model request counts, total cost

Run as a background process:
```bash
pkill -f fetch_ollama_cloud_stats.py
python3 ~/.config/conky/fetch_ollama_cloud_stats.py &
```

### 2. Renderer: ollama_pie_gen.py

Location: `~/.config/conky/ollama_pie_gen.py`
Output: `/tmp/ollama_pie.png` (called by conky every 10s via `${execi 10 ...}`)

Renders a 350x230 PNG with PIL/Pillow containing:
- Two donut charts: SESSION usage % and WEEKLY usage %
- Per-model request counts (weekly)
- Total cost ($)
- Compact health status indicator (OK/DEGR/DOWN)
- Cloud models available
- Timestamp + data age

### Conky Config

Location: `~/.config/conky/conky_ollama.conf`

```lua
conky.text = [[
${execi 10 python3 /home/arkantu/.config/conky/ollama_pie_gen.py}${image /tmp/ollama_pie.png -p 0,25 -s 350x230 -n}
]];
```

### Usage Color Coding

| Percentage | Color  | Meaning        |
|-----------|--------|----------------|
| < 50%     | Green  | Healthy        |
| 50-75%    | Yellow | Moderate       |
| 75-90%    | Orange | High           |
| > 90%     | Red    | Critical/limit |

### All Conky Configs

The conky setup at `~/.config/conky/` includes dashboards for:
- Ollama Cloud (this file)
- LM Studio (`conky_lmstudio.conf`, `fetch_lmstudio_stats.py`)
- Docker containers (`conky_containers.conf`, `fetch_containers_stats.py`)
- Hailo NPU (`conky_rpi*.conf`, `fetch_hailo_stats.sh`)
- Khazad-dum GPU/disk (`conky_khazaddum.conf`)
- RPi nodes (`conky_rpi1-4.conf`, `fetch_rpi_stats.sh`)

Start/stop scripts: `start_all_conky.sh`, `stop_conky.sh`
Logs: `~/.local/share/conky/conky_*.log`
Autostart: `~/.config/autostart/conky.desktop`

### Debugging the Dashboard

```bash
# Check daemon is running
pgrep -f fetch_ollama_cloud_stats.py

# Check JSON output
cat /tmp/ollama_cloud_stats.json | python3 -m json.tool

# Manually generate the PNG
python3 ~/.config/conky/ollama_pie_gen.py

# Verify PNG is not blank
python3 -c "from PIL import Image; img=Image.open('/tmp/ollama_pie.png'); px=list(img.getdata()); nz=sum(1 for p in px if p[3]>0); print(f'{nz}/{len(px)} non-transparent')"

# Test usage API directly
curl -s -H "Authorization: Bearer $(grep OLLAMA_API_KEY ~/.hermes/.env | cut -d= -f2)" \
  "https://ollama.com/api/usage" | python3 -m json.tool
```