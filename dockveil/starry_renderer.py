from __future__ import annotations

import ctypes
from pathlib import Path

import numpy as np
import OpenGL.GL as gl
from PIL import Image

VERTEX_SHADER = """
#version 330 core
layout (location = 0) in vec2 aPos;
layout (location = 1) in vec2 aUV;
out vec2 vUV;
void main() {
    vUV = aUV;
    gl_Position = vec4(aPos, 0.0, 1.0);
}
"""

FRAGMENT_SHADER = """
#version 330 core
in vec2 vUV;
out vec4 FragColor;

uniform sampler2D uMainTex;
uniform sampler2D uCrescentTex;
uniform sampler2D uStarsTex;
uniform sampler2D uFgTex;
uniform int uUse4Layer;

uniform float uTime;
uniform vec2 uMouse;        // normalized [-1..1] for depth parallax
uniform vec2 uCursorUV;     // cursor UV [0..1] in OpenGL bottom-left space
uniform float uCursorGlow;  // 0..1 smooth hover presence
uniform vec3 uRipple;       // (click_u, click_v, age_seconds), age < 0 = inactive
uniform float uPaintFlow;   // 0..1
uniform float uParallax;    // 0..1
uniform float uStarlight;   // 0..1
uniform int uPaletteId;     // 0..4

vec3 applyPalette(vec3 col, int pid) {
    if (pid == 0) return col;
    if (pid == 1) {
        return vec3(col.r * 0.94 + col.b * 0.06, col.g * 0.86 + col.b * 0.08, col.b * 1.15);
    }
    if (pid == 2) {
        return vec3(col.r * 0.96, col.g * 1.14 + col.b * 0.04, col.b * 0.92);
    }
    if (pid == 3) {
        return vec3(col.r * 1.16 + col.b * 0.14, col.g * 0.78, col.b * 1.18);
    }
    return vec3(col.r * 1.18 + col.g * 0.08, col.g * 1.02, col.b * 0.78);
}

vec4 sampleClamped(sampler2D tex, vec2 uv) {
    if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) return vec4(0.0);
    return texture(tex, uv);
}

vec4 overBlend(vec4 under, vec4 over) {
    float outA = over.a + under.a * (1.0 - over.a);
    if (outA < 1e-5) return vec4(0.0);
    vec3 outRGB = (over.rgb * over.a + under.rgb * under.a * (1.0 - over.a)) / outA;
    return vec4(outRGB, outA);
}

void main() {
    vec2 uv = vUV;
    float t = uTime;

    // Aspect-corrected vector from cursor for interactive paintbrush swirl & click ripple
    vec2 aspect = vec2(1.78, 1.0);
    vec2 dCur = (uv - uCursorUV) * aspect;
    float rCur = length(dCur);

    // Interactive Van Gogh Paintbrush Vortex gently stirring oil paint around cursor!
    vec2 cursorSwirl = vec2(0.0);
    if (uCursorGlow > 0.01 && rCur < 0.18) {
        float wSwirl = exp(-rCur * rCur / 0.0085) * uCursorGlow * uPaintFlow;
        vec2 tang = vec2(-dCur.y, dCur.x) / (rCur + 0.012);
        cursorSwirl = tang * (0.0034 * wSwirl);
    }

    // Interactive Click Shockwave Ripple across brushstrokes!
    vec2 rippleDisp = vec2(0.0);
    float rippleLight = 0.0;
    if (uRipple.z >= 0.0 && uRipple.z < 0.85) {
        vec2 dRip = (uv - uRipple.xy) * aspect;
        float rRip = length(dRip);
        float front = uRipple.z * 0.46;
        float fade = (1.0 - uRipple.z / 0.85);
        fade *= fade;
        float ring = exp(-pow((rRip - front) / 0.026, 2.0)) * fade;
        vec2 dir = dRip / (rRip + 0.005);
        rippleDisp = dir * (sin((rRip - front) * 95.0) * 0.0038 * ring);
        rippleLight = ring * 0.24;
    }

    // Dual-harmonic liquid oil-paint curl displacement
    vec2 flowRaw = vec2(
        sin(uv.y * 17.0 + t * 1.15) * cos(uv.x * 10.5 - t * 0.82)
        + 0.35 * sin(uv.x * 29.0 + uv.y * 23.0 + t * 1.9),
        cos(uv.x * 15.0 + t * 0.92) * sin(uv.y * 11.0 + t * 0.70)
        + 0.35 * cos(uv.y * 27.0 - uv.x * 21.0 + t * 1.7)
    ) * (0.0021 * uPaintFlow) + cursorSwirl + rippleDisp;

    vec2 pCrescent = uMouse * vec2(0.0078, -0.0068) * uParallax;
    vec2 pSky      = uMouse * vec2(0.0042, -0.0036) * uParallax;
    vec2 pStars    = uMouse * vec2(0.0086, -0.0076) * uParallax;
    vec2 pFg       = uMouse * vec2(0.0112, -0.0092) * uParallax;

    vec2 uvMainBase = uv + pSky;
    vec4 mainPeek = sampleClamped(uMainTex, uvMainBase);
    float interiorMask = smoothstep(0.35, 0.96, mainPeek.a);
    vec4 colMain = sampleClamped(uMainTex, uvMainBase + flowRaw * interiorMask);
    colMain.a = mainPeek.a;

    if (uPaintFlow > 0.01 && colMain.a > 0.05) {
        float tealMask = clamp((colMain.g + colMain.b) * 0.7 - colMain.r * 0.9, 0.0, 1.0);
        float sheen = 0.5 + 0.5 * sin(uv.x * 22.0 - t * 1.9 + sin(uv.y * 14.0) * 2.1);
        colMain.rgb += vec3(0.02, 0.075, 0.085) * tealMask * sheen * uPaintFlow;
    }

    vec4 acc = colMain;

    if (uUse4Layer == 1) {
        vec4 colStars = sampleClamped(uStarsTex, uv + pStars);
        if (uStarlight > 0.01 && colStars.a > 0.01) {
            float pulse = 0.90 + 0.20 * sin(t * 2.4 + uv.x * 16.0 + uv.y * 12.0);
            colStars.rgb *= mix(1.0, pulse, uStarlight);
        }
        acc = overBlend(acc, colStars);
        vec4 colFg = sampleClamped(uFgTex, uv + pFg);
        acc = overBlend(acc, colFg);
    } else {
        if (uStarlight > 0.01 && acc.a > 0.05) {
            float goldness = smoothstep(0.48, 0.90, acc.r)
                           * smoothstep(0.40, 0.84, acc.g)
                           * (1.0 - smoothstep(0.58, 0.92, acc.b));
            float leftSky = 1.0 - smoothstep(0.46, 0.57, uv.x);
            float pulse = 0.5 + 0.5 * sin(t * 2.6 + uv.x * 24.0 - uv.y * 14.0);
            acc.rgb += vec3(0.22, 0.17, 0.07) * goldness * leftSky * pulse * uStarlight;
        }
    }

    vec2 uvCrBase = uv + pCrescent;
    vec4 crPeek = sampleClamped(uCrescentTex, uvCrBase);
    float crInt = smoothstep(0.35, 0.95, crPeek.a);
    vec4 colCr = sampleClamped(uCrescentTex, uvCrBase + flowRaw * 0.78 * crInt);
    colCr.a = crPeek.a;
    if (uPaintFlow > 0.01 && colCr.a > 0.05) {
        float crSheen = 0.5 + 0.5 * sin(uv.y * 18.0 - t * 1.6);
        colCr.rgb += vec3(0.02, 0.065, 0.075) * crSheen * uPaintFlow;
    }

    acc = overBlend(acc, colCr);

    // Subtle warm starlight torch glow & click ripple highlight on painted canvas
    if (acc.a > 0.05) {
        if (uCursorGlow > 0.01 && rCur < 0.22) {
            float torch = exp(-rCur * rCur / 0.011) * uCursorGlow;
            acc.rgb += vec3(0.075, 0.070, 0.035) * torch;
        }
        if (rippleLight > 0.001) {
            acc.rgb += vec3(0.95, 0.82, 0.42) * rippleLight;
        }
    }

    acc.rgb = clamp(applyPalette(acc.rgb, uPaletteId), 0.0, 1.0);
    FragColor = vec4(acc.rgb * acc.a, acc.a);
}
"""

PALETTES: list[tuple[str, str, str, tuple[int, int, int]]] = [
    ("starry_classic", "星夜 · 原典", "普鲁士蓝与暖金星辉", (246, 206, 94)),
    ("rhone_midnight", "罗讷河 · 深蓝", "冷冽午夜蓝与月白微光", (152, 214, 255)),
    ("aurora_emerald", "极光 · 翠影", "翡翠青波与璀璨星芒", (102, 240, 206)),
    ("twilight_violet", "暮色 · 紫星", "紫晶深空与玫瑰金星光", (236, 166, 255)),
    ("golden_wheat", "金秋 · 麦浪", "暖琥珀暮空与流金笔触", (255, 194, 96)),
]

PALETTE_INDEX = {k: i for i, (k, _, _, _) in enumerate(PALETTES)}


def _compile_shader(src: str, kind: int) -> int:
    sh = gl.glCreateShader(kind)
    gl.glShaderSource(sh, src)
    gl.glCompileShader(sh)
    if not gl.glGetShaderiv(sh, gl.GL_COMPILE_STATUS):
        err = gl.glGetShaderInfoLog(sh).decode("utf-8", errors="replace")
        raise RuntimeError(f"GLSL compile failed: {err}")
    return sh


def upload_rgba_texture(path: Path, flip_y: bool = True) -> int:
    img = Image.open(path).convert("RGBA")
    w, h = img.size
    data = img.tobytes("raw", "RGBA", 0, -1 if flip_y else 1)
    tex = int(gl.glGenTextures(1))
    gl.glBindTexture(gl.GL_TEXTURE_2D, tex)
    gl.glTexParameteri(
        gl.GL_TEXTURE_2D,
        gl.GL_TEXTURE_MIN_FILTER,
        gl.GL_LINEAR_MIPMAP_LINEAR if not flip_y else gl.GL_LINEAR,
    )
    gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
    gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
    gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)
    gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RGBA8, w, h, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, data)
    if not flip_y:
        gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
    gl.glBindTexture(gl.GL_TEXTURE_2D, 0)
    return tex


def _create_empty_texture() -> int:
    tex = int(gl.glGenTextures(1))
    gl.glBindTexture(gl.GL_TEXTURE_2D, tex)
    gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RGBA8, 1, 1, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, bytes(4))
    gl.glBindTexture(gl.GL_TEXTURE_2D, 0)
    return tex


class StarryBackdropRenderer:
    """High-FPS OpenGL 3.30 living Van Gogh Starry Night shader compositor."""

    def __init__(
        self,
        main_path: Path,
        crescent_path: Path,
        stars_path: Path | None = None,
        fg_path: Path | None = None,
    ) -> None:
        vs = _compile_shader(VERTEX_SHADER, gl.GL_VERTEX_SHADER)
        fs = _compile_shader(FRAGMENT_SHADER, gl.GL_FRAGMENT_SHADER)
        self.program = gl.glCreateProgram()
        gl.glAttachShader(self.program, vs)
        gl.glAttachShader(self.program, fs)
        gl.glLinkProgram(self.program)
        if not gl.glGetProgramiv(self.program, gl.GL_LINK_STATUS):
            err = gl.glGetProgramInfoLog(self.program).decode("utf-8", errors="replace")
            raise RuntimeError(f"GLSL link failed: {err}")
        gl.glDeleteShader(vs)
        gl.glDeleteShader(fs)

        verts = np.array(
            [
                -1.0, -1.0, 0.0, 0.0,
                 1.0, -1.0, 1.0, 0.0,
                 1.0,  1.0, 1.0, 1.0,
                -1.0, -1.0, 0.0, 0.0,
                 1.0,  1.0, 1.0, 1.0,
                -1.0,  1.0, 0.0, 1.0,
            ],
            dtype=np.float32,
        )
        self.vao = int(gl.glGenVertexArrays(1))
        self.vbo = int(gl.glGenBuffers(1))
        gl.glBindVertexArray(self.vao)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.vbo)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, verts.nbytes, verts, gl.GL_STATIC_DRAW)
        stride = 16
        gl.glEnableVertexAttribArray(0)
        gl.glVertexAttribPointer(0, 2, gl.GL_FLOAT, gl.GL_FALSE, stride, ctypes.c_void_p(0))
        gl.glEnableVertexAttribArray(1)
        gl.glVertexAttribPointer(1, 2, gl.GL_FLOAT, gl.GL_FALSE, stride, ctypes.c_void_p(8))
        gl.glBindVertexArray(0)

        self.tex_main = upload_rgba_texture(main_path, flip_y=True)
        self.tex_crescent = upload_rgba_texture(crescent_path, flip_y=True)
        self.use_4layer = 1 if (stars_path and fg_path and stars_path.exists() and fg_path.exists()) else 0
        self.tex_stars = upload_rgba_texture(stars_path, flip_y=True) if self.use_4layer else _create_empty_texture()
        self.tex_fg = upload_rgba_texture(fg_path, flip_y=True) if self.use_4layer else _create_empty_texture()

        self._u_time = gl.glGetUniformLocation(self.program, "uTime")
        self._u_mouse = gl.glGetUniformLocation(self.program, "uMouse")
        self._u_cursor_uv = gl.glGetUniformLocation(self.program, "uCursorUV")
        self._u_cursor_glow = gl.glGetUniformLocation(self.program, "uCursorGlow")
        self._u_ripple = gl.glGetUniformLocation(self.program, "uRipple")
        self._u_flow = gl.glGetUniformLocation(self.program, "uPaintFlow")
        self._u_parallax = gl.glGetUniformLocation(self.program, "uParallax")
        self._u_starlight = gl.glGetUniformLocation(self.program, "uStarlight")
        self._u_palette = gl.glGetUniformLocation(self.program, "uPaletteId")

        gl.glUseProgram(self.program)
        gl.glUniform1i(gl.glGetUniformLocation(self.program, "uMainTex"), 0)
        gl.glUniform1i(gl.glGetUniformLocation(self.program, "uCrescentTex"), 1)
        gl.glUniform1i(gl.glGetUniformLocation(self.program, "uStarsTex"), 2)
        gl.glUniform1i(gl.glGetUniformLocation(self.program, "uFgTex"), 3)
        gl.glUniform1i(gl.glGetUniformLocation(self.program, "uUse4Layer"), self.use_4layer)
        gl.glUseProgram(0)

    def render(
        self,
        t_now: float,
        mouse_norm: tuple[float, float],
        cursor_uv: tuple[float, float],
        cursor_glow: float,
        ripple: tuple[float, float, float],
        paint_flow: bool,
        parallax: bool,
        starlight: bool,
        palette_key: str,
    ) -> None:
        gl.glDisable(gl.GL_DEPTH_TEST)
        gl.glDisable(gl.GL_SCISSOR_TEST)
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)

        gl.glUseProgram(self.program)
        gl.glUniform1f(self._u_time, float(t_now))
        gl.glUniform2f(self._u_mouse, float(mouse_norm[0]), float(mouse_norm[1]))
        gl.glUniform2f(self._u_cursor_uv, float(cursor_uv[0]), float(cursor_uv[1]))
        gl.glUniform1f(self._u_cursor_glow, float(cursor_glow))
        gl.glUniform3f(self._u_ripple, float(ripple[0]), float(ripple[1]), float(ripple[2]))
        gl.glUniform1f(self._u_flow, 1.0 if paint_flow else 0.0)
        gl.glUniform1f(self._u_parallax, 1.0 if parallax else 0.0)
        gl.glUniform1f(self._u_starlight, 1.0 if starlight else 0.0)
        gl.glUniform1i(self._u_palette, PALETTE_INDEX.get(palette_key, 0))

        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.tex_main)
        gl.glActiveTexture(gl.GL_TEXTURE1)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.tex_crescent)
        if self.use_4layer:
            gl.glActiveTexture(gl.GL_TEXTURE2)
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.tex_stars)
            gl.glActiveTexture(gl.GL_TEXTURE3)
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.tex_fg)

        gl.glBindVertexArray(self.vao)
        gl.glDrawArrays(gl.GL_TRIANGLES, 0, 6)
        gl.glBindVertexArray(0)
        gl.glUseProgram(0)

    def destroy(self) -> None:
        try:
            gl.glDeleteTextures([self.tex_main, self.tex_crescent, self.tex_stars, self.tex_fg])
            gl.glDeleteBuffers(1, [self.vbo])
            gl.glDeleteVertexArrays(1, [self.vao])
            gl.glDeleteProgram(self.program)
        except Exception:
            pass
