from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


@dataclass
class DockVeilConfig:
    # --- Core Auto-Hide Engine ---
    enabled: bool = True
    # "always" | "smart_dodge" | "manual"
    hide_mode: str = "always"
    # "curtain" | "fade" | "hybrid" | "instant"
    anim_style: str = "hybrid"
    # "cubic_out" | "expo_out" | "spring" | "linear"
    anim_easing: str = "expo_out"
    anim_duration_ms: int = 180

    # Trigger & Delays
    trigger_zone_px: int = 6
    hover_grace_px: int = 14
    show_delay_ms: int = 60
    hide_delay_ms: int = 420

    # Smart Behaviors
    expand_work_area: bool = True
    # "overlay" (直接覆盖出现，不挤压窗口) | "dodge" (自动避让出现，隐藏后恢复原尺寸)
    reveal_mode: str = "overlay"
    smart_dodge_maximized: bool = True
    smart_dodge_overlap: bool = True
    protect_shell_popups: bool = True
    reveal_on_win_key: bool = True
    fullscreen_guard: bool = True
    per_monitor_independent: bool = True

    # Global Hotkey (toggle pin/reveal)
    hotkey_enabled: bool = True
    hotkey_ctrl: bool = True
    hotkey_alt: bool = True
    hotkey_shift: bool = False
    hotkey_vk: int = 0x54  # 'T' -> Ctrl+Alt+T

    # --- Visual & Material Effects on Taskbar & App Icons ---
    # "native" | "clear" | "liquid_glass" | "acrylic" | "starry" | "solid"
    material_mode: str = "native"
    material_color: list[float] = field(default_factory=lambda: [0.05, 0.14, 0.28, 0.62])
    liquid_refraction: float = 1.05  # 0.35 .. 1.60 Snell meniscus refraction & dispersion
    liquid_frost: float = 0.12       # 0.00 (pure water crystal) .. 1.00 (frosted ice lens)
    taskbar_opacity: float = 1.0  # 0.25 .. 1.0

    # App Icon Style Sync & Dynamic Hover Brightness
    sync_icons_style: bool = True
    capsule_rim_glow: bool = False
    icon_idle_dim: bool = False
    icon_idle_opacity: float = 0.58  # 0.25 .. 0.95 when mouse is away

    # Custom Taskbar Dimensions (works in both Normal & Capsule modes!)
    taskbar_thickness_pct: float = 1.0  # 0.60 .. 1.00 (height on top/bottom, width on left/right)
    taskbar_length_pct: float = 1.0     # 0.40 .. 1.00 (span along the docked screen edge)

    # Floating Pill / Rounded Region (with real XAML ContentBridge layout reflow!)
    floating_rounded: bool = False
    corner_radius: int = 18
    length_inset_px: int = 24
    edge_gap_px: int = 4

    # --- Edge Peek Glow Overlay ---
    edge_glow_enabled: bool = True
    edge_glow_follow_cursor: bool = True
    edge_glow_thickness: int = 3
    edge_glow_length_pct: float = 0.28  # 0.05 .. 1.0
    edge_glow_idle_alpha: float = 0.35
    edge_glow_hover_alpha: float = 0.92
    edge_glow_color: list[float] = field(default_factory=lambda: [0.30, 0.79, 0.94, 1.0])
    edge_glow_follow_theme: bool = True

    # --- GUI & Starry Night Art Preferences ---
    # "starry_classic" | "rhone_midnight" | "aurora_emerald" | "twilight_violet" | "golden_wheat"
    painting_palette: str = "starry_classic"
    fx_starlight: bool = True
    fx_paint_flow: bool = True
    fx_parallax: bool = True
    fx_shooting_stars: bool = True
    fx_stardust: bool = True
    fx_constellations: bool = True
    fx_frame_graph: bool = True
    fx_cursor_trail: bool = True
    fx_click_ripple: bool = True

    # Legacy alias kept for backwards compatibility
    theme: str = "obsidian"
    accent_override_enabled: bool = False
    accent_override_color: list[float] = field(default_factory=lambda: [0.96, 0.78, 0.34, 1.0])
    gui_always_on_top: bool = False
    close_to_tray: bool = True
    start_minimized: bool = False
    tray_notify_on_hide: bool = True
    adaptive_eco_fps: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DockVeilConfig":
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "DockVeilConfig":
        if not path.exists():
            cfg = cls()
            try:
                cfg.save(path)
            except OSError:
                pass
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return cls.from_dict(raw)
        except Exception:
            pass
        return cls()


PRESETS: dict[str, dict[str, Any]] = {
    "zen": {
        "name": "沉浸专注",
        "subtitle": "始终隐藏 · 幕帘滑出 · 边缘微光",
        "values": {
            "enabled": True,
            "hide_mode": "always",
            "anim_style": "hybrid",
            "anim_easing": "expo_out",
            "anim_duration_ms": 180,
            "trigger_zone_px": 6,
            "show_delay_ms": 60,
            "hide_delay_ms": 420,
            "expand_work_area": True,
            "reveal_mode": "overlay",
            "fullscreen_guard": True,
            "taskbar_thickness_pct": 1.0,
            "taskbar_length_pct": 1.0,
            "floating_rounded": False,
            "capsule_rim_glow": False,
            "edge_glow_enabled": True,
            "edge_glow_thickness": 3,
            "edge_glow_length_pct": 0.26,
            "material_mode": "native",
            "taskbar_opacity": 1.0,
        },
    },
    "liquid": {
        "name": "液态玻璃",
        "subtitle": "水滴弯月面折射 · 微棱镜色散 · 晨晖柳絮",
        "values": {
            "enabled": True,
            "hide_mode": "always",
            "anim_style": "hybrid",
            "anim_easing": "expo_out",
            "anim_duration_ms": 200,
            "trigger_zone_px": 6,
            "show_delay_ms": 45,
            "hide_delay_ms": 420,
            "expand_work_area": True,
            "reveal_mode": "overlay",
            "fullscreen_guard": True,
            "taskbar_thickness_pct": 1.0,
            "taskbar_length_pct": 1.0,
            "floating_rounded": True,
            "corner_radius": 22,
            "length_inset_px": 24,
            "edge_gap_px": 4,
            "material_mode": "liquid_glass",
            "liquid_refraction": 1.05,
            "liquid_frost": 0.12,
            "taskbar_opacity": 1.0,
            "sync_icons_style": False,
            "capsule_rim_glow": False,
            "edge_glow_enabled": True,
            "edge_glow_thickness": 3,
            "edge_glow_length_pct": 0.34,
        },
    },
    "smart": {
        "name": "智能避让",
        "subtitle": "空闲常驻 · 窗口遮挡自动隐藏",
        "values": {
            "enabled": True,
            "hide_mode": "smart_dodge",
            "anim_style": "fade",
            "anim_easing": "cubic_out",
            "anim_duration_ms": 160,
            "trigger_zone_px": 8,
            "show_delay_ms": 40,
            "hide_delay_ms": 380,
            "expand_work_area": True,
            "reveal_mode": "dodge",
            "smart_dodge_maximized": True,
            "smart_dodge_overlap": True,
            "fullscreen_guard": True,
            "taskbar_thickness_pct": 1.0,
            "taskbar_length_pct": 1.0,
            "floating_rounded": False,
            "capsule_rim_glow": False,
            "edge_glow_enabled": True,
            "edge_glow_thickness": 2,
            "edge_glow_length_pct": 0.22,
            "material_mode": "acrylic",
            "material_color": [0.06, 0.08, 0.14, 0.68],
            "taskbar_opacity": 0.96,
        },
    },
    "snappy": {
        "name": "极客瞬显",
        "subtitle": "零延迟响应 · 极速收起 · 全屏保护",
        "values": {
            "enabled": True,
            "hide_mode": "always",
            "anim_style": "instant",
            "anim_easing": "linear",
            "anim_duration_ms": 60,
            "trigger_zone_px": 5,
            "show_delay_ms": 0,
            "hide_delay_ms": 220,
            "expand_work_area": True,
            "reveal_mode": "overlay",
            "fullscreen_guard": True,
            "taskbar_thickness_pct": 1.0,
            "taskbar_length_pct": 1.0,
            "floating_rounded": False,
            "capsule_rim_glow": False,
            "edge_glow_enabled": False,
            "material_mode": "native",
            "taskbar_opacity": 1.0,
        },
    },
    "float_glass": {
        "name": "悬浮琉璃",
        "subtitle": "星夜油画胶囊 · 收缩重排 · 渐进呼吸金边",
        "values": {
            "enabled": True,
            "hide_mode": "always",
            "anim_style": "hybrid",
            "anim_easing": "spring",
            "anim_duration_ms": 240,
            "trigger_zone_px": 8,
            "show_delay_ms": 50,
            "hide_delay_ms": 500,
            "expand_work_area": True,
            "reveal_mode": "overlay",
            "taskbar_thickness_pct": 1.0,
            "taskbar_length_pct": 1.0,
            "floating_rounded": True,
            "corner_radius": 20,
            "length_inset_px": 32,
            "edge_gap_px": 4,
            "material_mode": "starry",
            "material_color": [0.05, 0.16, 0.30, 0.58],
            "taskbar_opacity": 0.92,
            "sync_icons_style": True,
            "capsule_rim_glow": True,
            "edge_glow_enabled": True,
            "edge_glow_thickness": 3,
            "edge_glow_length_pct": 0.34,
        },
    },
}


def apply_preset(cfg: DockVeilConfig, preset_key: str) -> None:
    preset = PRESETS.get(preset_key)
    if not preset:
        return
    for k, v in preset["values"].items():
        if hasattr(cfg, k):
            setattr(cfg, k, list(v) if isinstance(v, list) else v)
