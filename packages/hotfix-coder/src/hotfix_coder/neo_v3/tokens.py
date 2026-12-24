"""Design tokens, palettes, glyphs, provider catalogs, and shortcuts for Neo V3."""

SNAP = 0.08
EASE = 0.16
SETTLE = 0.26

MAX_STAGE_WIDTH = 130
HOTFIX_URL = "https://hotfixcoder.com"
LINKEDIN_URL = "https://www.linkedin.com/in/jamesrolfsen/"

GLYPHS = {
    "flame": "\U0001F525",
    "heart": "\u2764\ufe0f",
    "bolt": "\u26a1",
    "dot": "\u00b7",
    "caret": "\u25be",
    "chevron": "\u203a",
    "arrow_right": "\u2192",
    "arrow_down": "\u2193",
    "bullet_done": "\u25cf",
    "bullet_live": "\u25c9",
    "check": "\u2713",
    "stop": "\u25a0",
    "rail_toggle": "\u25e7",
    "panel": "\u25e7",
    "gear": "\u2699",
    "logs": "\u2630",
    "copy": "\u29c9",
    "tree_open": "\u256d",
    "tree_rail": "\u2502",
    "tree_close": "\u2570",
    "tree_end": "\u2570",
    "tree_tee": "\u252c",
    "heat_full": "\u2501",
    "heat_dim": "\u25cb",
    "spark": "\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588",
    "block_full": "\u2588",
    "block_light": "\u2591",
}

MODES = [
    {"id": "Execute", "label": "Execute", "hint": "Edit files, run checks, and apply changes directly."},
    {"id": "Plan", "label": "Plan", "hint": "Inspect the codebase and propose a plan without editing files."},
    {"id": "Ask", "label": "Ask", "hint": "Read-only Q&A against the workspace."},
]

MODELS = [
    {"id": "qwen/qwen4-35b-a3b", "provider": "OpenRouter", "price": "$0.14", "context": "128k"},
    {"id": "anthropic/claude-sonnet-5.5", "provider": "Anthropic", "price": "$3.00", "context": "200k"},
    {"id": "mlx/qwen4-35b-4bit", "provider": "MLX :8080", "price": "$0.00", "context": "64k"},
    {"id": "ollama/qwen3-coder:32b", "provider": "Ollama :11434", "price": "$0.00", "context": "64k"},
    {"id": "openai/gpt-5.4", "provider": "OpenAI", "price": "$2.50", "context": "256k"},
]

THINK_LEVELS = [
    {"id": "off", "label": "Off", "hint": "Fastest response with minimal reasoning tokens."},
    {"id": "low", "label": "Low", "hint": "Light reasoning for straightforward edits."},
    {"id": "medium", "label": "Medium", "hint": "Balanced depth for everyday engineering tasks."},
    {"id": "high", "label": "High", "hint": "Deep reasoning for complex debugging and refactors."},
]

API_PROVIDERS = [
    {"id": "openrouter", "label": "OpenRouter (Recommended)", "hint": "One key for frontier and open-weights models", "fast": True},
    {"id": "anthropic", "label": "Anthropic Claude", "hint": "Direct Anthropic API key + model ID", "fast": False},
    {"id": "google", "label": "Google Gemini", "hint": "Google AI Studio API key + model ID", "fast": False},
    {"id": "openai", "label": "OpenAI GPT", "hint": "OpenAI API key + model ID", "fast": False},
    {"id": "deepseek", "label": "DeepSeek", "hint": "DeepSeek API key + model ID", "fast": False},
    {"id": "zai", "label": "Z.ai", "hint": "Z.ai API key + model ID", "fast": False},
    {"id": "custom_api", "label": "Custom (OpenAI-compatible)", "hint": "Base URL, API key, and model ID", "fast": False},
]

LOCAL_PROVIDERS = [
    {"id": "ollama", "label": "Ollama (Recommended)", "hint": "Auto-detect localhost:11434 and pick a served model", "port": 11434, "fast": True, "models": ["qwen3-coder:32b", "deepseek-r1:14b", "llama3.3:70b"]},
    {"id": "mlx", "label": "MLX", "hint": "Auto-detect localhost:8080 and pick a served model", "port": 8080, "fast": True, "models": ["mlx/qwen4-35b-4bit", "mlx/qwen3-coder-30b-8bit"]},
    {"id": "vllm", "label": "vLLM", "hint": "OpenAI-compatible vLLM server URL + model ID", "port": 8000, "fast": False, "models": []},
    {"id": "lmstudio", "label": "LM Studio", "hint": "LM Studio local server URL + model ID", "port": 1234, "fast": False, "models": []},
    {"id": "llamacpp", "label": "llama.cpp server", "hint": "llama-server HTTP endpoint + model ID", "port": 8080, "fast": False, "models": []},
    {"id": "sglang", "label": "SGLang", "hint": "SGLang server endpoint + model ID", "port": 30000, "fast": False, "models": []},
    {"id": "custom_local", "label": "Custom (OpenAI-compatible)", "hint": "Any local base URL + model ID", "port": 8000, "fast": False, "models": []},
]

OPENROUTER_SHORTLIST = [
    {"id": "qwen/qwen4-35b-a3b", "strength": "Fast coding + tool calling", "price": "$0.14 / M"},
    {"id": "anthropic/claude-sonnet-5.5", "strength": "Top architecture + review", "price": "$3.00 / M"},
    {"id": "openai/gpt-5.4", "strength": "Strong general reasoning", "price": "$2.50 / M"},
    {"id": "deepseek/deepseek-v4", "strength": "Low-cost deep reasoning", "price": "$0.28 / M"},
]

SHORTCUT_GROUPS = [
    (
        "Navigation",
        [
            ("Up / Down", "Move highlight inside menus and tables"),
            ("Enter", "Select highlighted item or confirm"),
            ("Esc", "Stop active run or close current popup"),
            ("End", "Jump to latest message in transcript"),
            ("1 / 2 / 3", "Answer an open question card"),
        ],
    ),
    (
        "Composer",
        [
            ("Enter", "Send prompt or steer active run"),
            ("Shift+Enter / Ctrl+J", "Insert a newline in the composer"),
        ],
    ),
    (
        "Panels & Actions",
        [
            ("Ctrl+P", "Open Model picker"),
            ("Ctrl+M", "Open Mode picker"),
            ("Ctrl+T", "Open Thinking depth picker"),
            ("Ctrl+B", "Toggle left control rail"),
            ("Ctrl+K", "Open Shortcuts guide"),
            ("Ctrl+L", "Open View Logs"),
            ("Ctrl+S", "Open Settings"),
            ("Ctrl+Y", "Copy full chat"),
            ("Ctrl+Q", "Quit"),
        ],
    ),
]

ROLE_COLORS = {
    "scout": "#7dd3fc",
    "researcher": "#f0abfc",
    "architect": "#c4b5fd",
    "builder": "#fbbf24",
    "verifier": "#6ee7a8",
    "debugger": "#f87171",
    "reviewer": "#93c5fd",
    "other": "#a5b4fc",
}

PALETTES = {
    "crimson": {
        "label": "Charcoal & Crimson (Default)",
        "dark": True,
        "void": "#10131a",
        "stage": "#14171f",
        "surface": "#1a1e28",
        "raised": "#222734",
        "lift": "#2c3345",
        "line": "#343b4f",
        "user_bg": "#182332",
        "user_edge": "#3b6ea5",
        "paper": "#eae6df",
        "body": "#cfc9be",
        "muted": "#8f96a8",
        "faint": "#60677a",
        "ice": "#67c8ff",
        "ok": "#63e2a2",
        "error": "#f87171",
        "warn": "#eab308",
        "diff_add_bg": "#13291e",
        "diff_add_fg": "#a7f3c4",
        "diff_del_bg": "#2c1519",
        "diff_del_fg": "#fca5a5",
        "heat": ["#b91c1c", "#dc2626", "#ef4444", "#f87171", "#fecaca"],
    },
    "slate-neon": {
        "label": "Slate & Warm Paper",
        "dark": True,
        "void": "#0d1017",
        "stage": "#0f1117",
        "surface": "#161b26",
        "raised": "#1d2333",
        "lift": "#283147",
        "line": "#303a52",
        "user_bg": "#172230",
        "user_edge": "#38bdf8",
        "paper": "#eceae4",
        "body": "#cbd5e1",
        "muted": "#8892a8",
        "faint": "#5c667d",
        "ice": "#7dd3fc",
        "ok": "#6ee7a8",
        "error": "#f87171",
        "warn": "#f5c06b",
        "diff_add_bg": "#11261b",
        "diff_add_fg": "#a7f3c4",
        "diff_del_bg": "#2a1316",
        "diff_del_fg": "#fca5a5",
        "heat": ["#6366f1", "#8b9cf7", "#7dd3fc", "#5cc8ff", "#e0f2fe"],
    },
    "arcade": {
        "label": "Arcade Duotone",
        "dark": True,
        "void": "#0c0a12",
        "stage": "#110f1a",
        "surface": "#181524",
        "raised": "#211c30",
        "lift": "#2d2642",
        "line": "#3a3154",
        "user_bg": "#152136",
        "user_edge": "#19e3ff",
        "paper": "#f2effa",
        "body": "#d6d0e8",
        "muted": "#948bb0",
        "faint": "#645c7d",
        "ice": "#19e3ff",
        "ok": "#4ef2a6",
        "error": "#ff4d79",
        "warn": "#ffd166",
        "diff_add_bg": "#0e261f",
        "diff_add_fg": "#8ef7c5",
        "diff_del_bg": "#2b1020",
        "diff_del_fg": "#ff99b8",
        "heat": ["#ff2bd6", "#d93df0", "#b14dff", "#6e9bff", "#19e3ff"],
    },
}

DEFAULT_SETTINGS = {
    "palette": "crimson",
    "rail": "left",
    "density": "live",
    "motion": "full",
}


def get_palette(name):
    """Return the palette dict for ``name``, falling back to ``crimson``."""
    return PALETTES.get(str(name or "").strip().lower(), PALETTES["crimson"])


def role_color(role):
    """Return the fixed role hue for a specialist name."""
    return ROLE_COLORS.get(str(role or "").strip().lower(), ROLE_COLORS["other"])


def palette_css_variables(name):
    """Return ``neo-*`` CSS variables for palette ``name``."""
    pal = get_palette(name)
    heat = pal["heat"]
    return {
        "neo-void": pal["void"],
        "neo-stage": pal["stage"],
        "neo-surface": pal["surface"],
        "neo-raised": pal["raised"],
        "neo-lift": pal["lift"],
        "neo-line": pal["line"],
        "neo-user-bg": pal["user_bg"],
        "neo-user-edge": pal["user_edge"],
        "neo-paper": pal["paper"],
        "neo-body": pal["body"],
        "neo-muted": pal["muted"],
        "neo-faint": pal["faint"],
        "neo-ice": pal["ice"],
        "neo-ok": pal["ok"],
        "neo-error": pal["error"],
        "neo-warn": pal["warn"],
        "neo-heat-0": heat[0],
        "neo-heat-1": heat[1],
        "neo-heat-2": heat[2],
        "neo-heat-3": heat[3],
        "neo-heat-4": heat[4],
        "neo-diff-add-bg": pal["diff_add_bg"],
        "neo-diff-add-fg": pal["diff_add_fg"],
        "neo-diff-del-bg": pal["diff_del_bg"],
        "neo-diff-del-fg": pal["diff_del_fg"],
    }


def build_textual_theme(name):
    """Build a Textual ``Theme`` exposing ``$neo-*`` variables for ``name``."""
    from textual.theme import Theme

    pal = get_palette(name)
    heat = pal["heat"]
    return Theme(
        name="neov3-" + (name if name in PALETTES else "crimson"),
        primary=heat[0],
        secondary=pal["ice"],
        accent=heat[2],
        warning=pal["warn"],
        error=pal["error"],
        success=pal["ok"],
        foreground=pal["paper"],
        background=pal["stage"],
        surface=pal["surface"],
        panel=pal["raised"],
        dark=bool(pal["dark"]),
        variables=palette_css_variables(name),
    )
