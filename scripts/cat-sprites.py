#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11", "numpy>=2", "scipy>=1.13"]
# ///
"""Generate the cat sprite atlas for the back-office footer: several actions that
chain into each other without a jump, in three flat tones so the coat can be
swapped at runtime.

Why this shape (sources in the git history of this file's PR):
  - Motion comes from an image-to-video model; every frame is then turned into
    pixels by code. Image models failed at motion in 42 DAYBUN experiments and in
    our own (pose-guided sheets matched the pose at IoU 0.5).
  - Scenario Labs: first(+last)-frame pinning, treadmill wording, flat key, loop
    found by seam / motion baseline; sprite-gen: gait room, size hold.
  - Everything hangs off three still POSES (stand, sit, lie). Every clip starts
    and ends on one of them, pinned as first / last frame, so a clip's end is the
    next clip's start, pixel for pixel: the first and last grid of each clip are
    replaced by the pose's own grid.
  - A gait's intro, loop and outro are cut from ONE clip (stand -> walk -> stand):
    intro = frames before the loop, outro starts one whole number of periods after
    the loop starts, so leaving the loop at its boundary continues the same pose.
  - Returns (stand up, get up) are the time-reverse of the way down.
  - Sit and lie poses are the last frame of the clip that gets there, so identity
    and scale are the video's own, not a second image generation.

Atlas: one row per action, one SVG mask per tone (dark / body / light). A page
paints each mask with a CSS colour, so any coat is a palette swap.

Usage:
    export OPENROUTER_API_KEY=<your OpenRouter API key>
    scripts/cat-sprites.py stand --n 3         # candidate stills
    scripts/cat-sprites.py stand --use 2       # pick one, build canvas + geometry
    scripts/cat-sprites.py clips               # waves of video jobs, cached
    scripts/cat-sprites.py build               # grids, atlas, previews (free)
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage

API = "https://openrouter.ai/api/v1"
KEY = (0, 255, 0)
SIDE = 640
STILL_MODEL = "google/gemini-3.1-flash-image"
VIDEO_MODEL = "bytedance/seedance-2.5"  # #1 Artificial Analysis image-to-video, Nov 2026
VIDEO_FPS = 24
ROWS, COLS = 34, 52  # one cell of the atlas, in sprite pixels
STAND_ROWS = 30  # the standing cat, tail included, is this many pixels tall
T_OUT = 232  # luminance at or above this is the white outline
COVER = 0.35  # a cell is on when this much of it is cat
TONES = ("dark", "body", "light")

# Ground speed each gait is played at, relative to the walk: a cat gallops a good
# deal faster than it walks, and the clips do not come out that way on their own.
GAIT_PACE = {"walk": 1.0, "run": 2.5}
TRANSITION_RATE = {"sit-down": 1.9, "stand-up": 1.9, "lie-down": 1.7, "get-up": 1.7, "turn": 1.3}
PAW_SPACING = 120  # video px: contacts farther apart than this are different paws, not one that moved

STILL_PROMPT = (
    "A single cat in exact side view facing right, standing in a neutral pose on all four legs: four "
    "paws planted flat on the ground, the legs straight and close together, head up, two clearly "
    "visible pointed triangular ears standing upright on top of the head, exactly one tail raised "
    "behind in a gentle curve with a rounded tip. Flat vector illustration in exactly three flat tones "
    "and nothing else: medium grey #8A8A8A for the body; dark grey #4A4A4A for tabby stripes across the "
    "back and tail, the inside of the ears, the tail tip and one small round eye; light grey #C4C4C4 "
    "for the muzzle, chest, belly and paws. No nose detail, no whiskers, no outline other than a clean "
    "pure white #FFFFFF border about 6 pixels wide around the whole cat. No gradients, no shading, no "
    "texture. The whole cat is visible with wide margins. CRITICAL BACKGROUND: flat chroma-key green "
    "exactly #00FF00, no gradient, no shadow, no ground line. No text."
)

COMMON = (
    " Static camera, no zoom, no pan, no cut. The cat stays on the same spot of the frame and keeps "
    "exactly its three flat grey tones, white outline and flat vector style, with no shading, no fur "
    "texture and no motion blur. Plain flat solid bright green background (#00FF00) everywhere: no "
    "ground, no shadow, no props, no text. Exact side view."
)

# name -> (first node, last node or None, seconds, prompt)
CLIPS: dict[str, tuple[str, str | None, int, str]] = {
    "walk": ("stand", "stand", 5, "The cat from the start image starts to walk in place, as if on a treadmill: it takes several big, clear, evenly paced strides with its four legs alternating and its tail swaying, then slows down and comes to a stop, standing still in exactly the same pose as at the start, facing right."),
    "run": ("stand", "stand", 5, "The cat from the start image starts to run: a quick, brief crouch of under half a second with the legs still visible and the tail kept up, a strong push-off from the hind legs, then a fast, bouncy gallop in place, as if on a treadmill, the four legs reaching far forward and back, the tail streaming behind as one continuous shape; several quick strides, then it brakes with its front paws planted, the hind legs coming under it, and stops, standing still in exactly the same pose as at the start, facing right."),
    "turn": ("stand", "stand-mirror", 4, "The cat from the start image turns around by walking a tight U-turn on the spot: it lifts and sets down each paw in small clear steps, the front legs stepping round first and the hind legs following, the head leading the turn, so that the body swings round step by step, never spinning or gliding on its paws. It ends standing still facing left in exactly the pose of the last frame."),
    "sit-down": ("stand", None, 4, "The cat from the start image sits down on the floor: the hind legs fold, the rump lowers to the ground, the front legs stay straight, the back becomes upright; it ends sitting upright and completely still, the tail curled around its feet, facing right."),
    "sit-idle": ("sit", "sit", 4, "The cat sits perfectly still and calm, breathing very gently: the chest rises and falls slightly, the tail tip twitches once, one ear flicks once; otherwise it does not move, and it ends in exactly the same pose as at the start."),
    "sit-lick": ("sit", "sit", 5, "The cat sits and licks its front paw: it lifts one front paw to its mouth and licks it several times with a small repeated movement of the head, then lowers the paw and sits still in exactly the same pose as at the start."),
    "lie-down": ("sit", None, 4, "The cat from the start image lies down on the floor: it lowers its chest and body to the ground, the front paws folded under it, the belly resting on the floor, the head held up, the tail curled along its body; it ends lying completely still, facing right."),
    "lie-idle": ("lie", "lie", 4, "The cat lies still on the floor, breathing slowly: the body rises and falls very slightly, the tail tip flicks once, one ear twitches once; otherwise it does not move, and it ends in exactly the same pose as at the start."),
}
NODE_FROM = {"sit": "sit-down", "lie": "lie-down"}  # pose = last frame of this clip

# action -> how it is cut. fps for one-shots and cycles; gaits take theirs from the loop.
ACTIONS = {
    "walk": dict(kind="gait", clip="walk", n=8),
    "run": dict(kind="gait", clip="run", n=8),
    "turn": dict(kind="oneshot", clip="turn", fps=12, seconds=1.2),
    "sit-down": dict(kind="oneshot", clip="sit-down", fps=10, seconds=1.4),
    "sit-idle": dict(kind="cycle", clip="sit-idle", n=12),
    "sit-lick": dict(kind="cycle", clip="sit-lick", n=30),
    "lie-down": dict(kind="oneshot", clip="lie-down", fps=10, seconds=1.4),
    "lie-idle": dict(kind="cycle", clip="lie-idle", n=12),
}

COATS = {
    "orange tabby": ("#8F4A12", "#D9822B", "#F3C48A"),
    "grey tabby": ("#4B5058", "#8A8F98", "#C9CDD3"),
    "black": ("#101012", "#2B2B30", "#55555E"),
    "cream": ("#B89A66", "#E8D3A9", "#F7ECD3"),
}


# ---------------------------------------------------------------- HTTP


def call(key: str, method: str, path: str, body: dict | None = None):
    req = urllib.request.Request(
        path if path.startswith("http") else API + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        raw = resp.read()
        return json.loads(raw) if resp.headers.get_content_type() == "application/json" else raw


def data_url(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- masks and geometry


def chroma(rgb: np.ndarray) -> np.ndarray:
    hsv = np.asarray(Image.fromarray(rgb).convert("HSV")).astype(float)
    hue = hsv[..., 0] * 360 / 255
    return (np.abs(hue - 120) <= 22) & (hsv[..., 1] >= 77) & (hsv[..., 2] >= 77)


def largest(mask: np.ndarray) -> np.ndarray:
    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    if n == 0:
        return mask
    sizes = ndimage.sum(mask, lab, range(1, n + 1))
    return lab == 1 + int(np.argmax(sizes))


def lum(rgb: np.ndarray) -> np.ndarray:
    a = rgb.astype(float)
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def normalize(img: Image.Image) -> Image.Image:
    """Exact key everywhere but the cat (fill + outline)."""
    a = np.asarray(img.convert("RGB")).copy()
    a[~largest(~chroma(a))] = KEY
    return Image.fromarray(a)


def fill_mask(rgb: np.ndarray) -> np.ndarray:
    """The cat's own tones, outline and key removed, largest piece."""
    return largest(~chroma(rgb) & (lum(rgb) < T_OUT))


def make_canvas(still: Image.Image) -> Image.Image:
    """Square canvas: cat 50 % of the width, feet at 80 %, room for the stride
    (0.15 of its height in front, 0.25 behind: sprite-gen GAIT_ROOM)."""
    a = np.asarray(still.convert("RGB"))
    ys, xs = np.nonzero(largest(~chroma(a)))
    cat = still.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    w = round(SIDE * 0.5)
    h = round(cat.height * w / cat.width)
    cat = cat.resize((w, h), Image.LANCZOS)
    canvas = Image.new("RGB", (SIDE, SIDE), KEY)
    x = round(0.25 * h + (SIDE - w - 0.4 * h) / 2)
    canvas.paste(cat, (x, round(SIDE * 0.8) - h))
    return normalize(canvas)


def mirror_about(img: Image.Image, cx: float) -> Image.Image:
    """Mirror about the vertical line x = cx, keeping the canvas size."""
    flipped = ImageOps.mirror(img)
    out = Image.new("RGB", img.size, KEY)
    out.paste(flipped, (round(2 * cx - img.width), 0))
    return out


def geometry(stand: Image.Image) -> dict:
    """Grid placement and tone thresholds, from the standing still."""
    a = np.asarray(stand)
    fill = fill_mask(a)
    ys, xs = np.nonzero(fill)
    cell = (ys.max() + 1 - ys.min()) / STAND_ROWS
    inner = ndimage.binary_erosion(fill, iterations=2)
    v = lum(a)[inner]
    centres = np.array([70.0, 138.0, 196.0])
    for _ in range(30):
        near = np.abs(v[:, None] - centres[None]).argmin(1)
        centres = np.array([v[near == i].mean() if (near == i).any() else centres[i] for i in range(3)])
    return dict(cx=float((xs.min() + xs.max() + 1) / 2), floor=float(ys.max() + 1), cell=float(cell),
                centres=[round(float(c), 1) for c in centres],
                bounds=[round(float((centres[0] + centres[1]) / 2), 1), round(float((centres[1] + centres[2]) / 2), 1)])


def box(g: dict) -> tuple[float, float, float, float]:
    half = COLS * g["cell"] / 2
    return (g["cx"] - half, g["floor"] - ROWS * g["cell"], g["cx"] + half, g["floor"])


def area(mask: np.ndarray, g: dict) -> np.ndarray:
    return np.asarray(Image.fromarray(mask.astype(np.float32), "F").resize((COLS, ROWS), Image.BOX, box=box(g)))


def classify(rgb: np.ndarray, g: dict) -> np.ndarray:
    """One frame -> (ROWS, COLS) int8: -1 empty, else tone index. Coverage comes
    from the whole cat; the tone vote from its eroded interior, so the white
    outline blended into the edge never reads as the light tone. A thin part
    (the tail) covers too little of each cell to pass COVER and breaks into
    dashes: a cell at a third of COVER is kept when it touches the cat."""
    fill = fill_mask(rgb)
    inner = ndimage.binary_erosion(fill, iterations=2)
    v = lum(rgb)
    b1, b2 = g["bounds"]
    cover = area(fill, g)
    votes = np.stack([area(inner & m, g) for m in (v < b1, (v >= b1) & (v < b2), v >= b2)])
    tone = np.where(votes.sum(0) > 0, votes.argmax(0), 1)
    on = cover >= COVER
    for _ in range(2):  # a gap of up to two weak cells in a row
        on |= (cover >= COVER / 3) & ndimage.binary_dilation(on, structure=np.ones((3, 3)))
    return np.where(on, tone, -1).astype(np.int8)


def drop_isolated(grid: np.ndarray) -> np.ndarray:
    on = grid >= 0
    pad = np.pad(on, 1)
    nb = sum(np.roll(np.roll(pad, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx)[1:-1, 1:-1]
    return np.where(on & (nb > 0), grid, -1).astype(np.int8)


def vote(stack: list[np.ndarray]) -> np.ndarray:
    """Majority over neighbouring frames: removes single-frame flicker."""
    st = np.stack(stack)
    on = (st >= 0).sum(0) >= (len(stack) // 2 + 1)
    counts = np.stack([(st == t).sum(0) for t in range(3)])
    return drop_isolated(np.where(on, counts.argmax(0), -1).astype(np.int8))


def diff(a: np.ndarray, b: np.ndarray) -> float:
    union = ((a >= 0) | (b >= 0)).sum()
    return float((a != b).sum() / max(1, union))


# ---------------------------------------------------------------- video


def read_frames(clip: Path) -> list[np.ndarray]:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), f"{tmp}/f_%04d.png"], check=True)
        files = sorted(Path(tmp).glob("f_*.png"), key=lambda p: int(re.search(r"(\d+)", p.stem).group(1)))
        return [np.asarray(Image.open(f).convert("RGB")) for f in files]


def submit(key: str, name: str, nodes: dict[str, Image.Image], seed: int) -> str:
    first, last, seconds, prompt = CLIPS[name]
    frames = [{"type": "image_url", "image_url": {"url": data_url(nodes[first])}, "frame_type": "first_frame"}]
    if last:
        frames.append({"type": "image_url", "image_url": {"url": data_url(nodes[last])}, "frame_type": "last_frame"})
    job = call(key, "POST", "/videos", {
        "model": VIDEO_MODEL, "prompt": prompt + COMMON, "duration": seconds, "size": f"{SIDE}x{SIDE}",
        "seed": seed, "generate_audio": False, "frame_images": frames,
    })
    return job["id"]


def collect(key: str, jobs: dict[str, str], dest: Path, limit: float = 480) -> dict[str, float]:
    """Poll every job until done or `limit` seconds pass; write the mp4s;
    return cost per clip. A job left past the limit is abandoned (a later run
    resubmits it with another seed); clips normally take about 150 s."""
    cost, pending, t0 = {}, dict(jobs), time.time()
    while pending and time.time() - t0 < limit:
        time.sleep(10)
        for name, jid in list(pending.items()):
            try:
                state = call(key, "GET", f"/videos/{jid}")
                if state["status"] == "completed":
                    (dest / f"{name}.mp4").write_bytes(call(key, "GET", f"/videos/{jid}/content?index=0"))
            except OSError as e:  # URLError, HTTPError, timeout: one bad poll must not lose the wave
                print(f"  {name}: poll failed ({e}), retrying", file=sys.stderr)
                continue
            if state["status"] == "completed":
                cost[name] = float((state.get("usage") or {}).get("cost") or 0)
                del pending[name]
                print(f"  {name}: done ${cost[name]:.3f}", flush=True)
            elif state["status"] in ("failed", "cancelled", "expired"):
                print(f"  {name}: {state['status']} {state.get('error')}", file=sys.stderr)
                del pending[name]
    for name, jid in pending.items():
        # Still billing upstream even though we stop waiting: charge the estimate.
        print(f"  {name}: still {jid} after {limit:.0f}s, abandoned", file=sys.stderr)
        cost[name] = 0.104 * CLIPS[name][2]
    return cost


# ---------------------------------------------------------------- cutting


def grids_of(frames: list[np.ndarray], g: dict) -> list[np.ndarray]:
    raw = [drop_isolated(classify(f, g)) for f in frames]
    n = len(raw)
    return [vote([raw[max(0, i - 1)], raw[i], raw[min(n - 1, i + 1)]]) for i in range(n)]


def find_gait(gr: list[np.ndarray]) -> dict:
    """Steady region of the clip, then the loop inside it: seam over the window's
    own motion, and the grid one whole number of periods later must match too, so
    the outro can start there."""
    n = len(gr)
    step = np.array([diff(gr[i], gr[i + 1]) for i in range(n - 1)])
    smooth = np.convolve(step, np.ones(5) / 5, mode="same")
    med = float(np.median(smooth[n // 4 : 3 * n // 4]))
    active = smooth > 0.5 * med
    best_run, run_start = (0, 0), None
    for i, v in enumerate(list(active) + [False]):
        if v and run_start is None:
            run_start = i
        if not v and run_start is not None:
            if i - run_start > best_run[1] - best_run[0]:
                best_run = (run_start, i)
            run_start = None
    a, b = best_run
    pmin, pmax = max(4, round(0.3 * VIDEO_FPS)), round(1.6 * VIDEO_FPS)
    per_p = {}
    for p in range(pmin, pmax + 1):
        for s in range(a, b - p + 1):
            k = (b - s) // p
            if k < 1:
                continue
            base = float(step[s : s + p].mean())
            if base <= 0.3 * med:
                continue
            score = max(diff(gr[s], gr[s + p]) / base, diff(gr[s], gr[s + k * p]) / base)
            if p not in per_p or score < per_p[p][0]:
                per_p[p] = (score, s, k)
    if not per_p:
        raise RuntimeError("no steady gait in the clip")
    best = min(v[0] for v in per_p.values())
    p = min(q for q, v in per_p.items() if v[0] <= best * 1.25)
    score, s, k = per_p[p]
    return dict(period=p, start=s, k=k, end=s + k * p, steady=[a, b], ratio=round(score, 3), seconds=round(p / VIDEO_FPS, 3))


def stance_speed(masks: list[np.ndarray], lo: int, hi: int, max_lag: int = 8) -> float:
    """Floor speed under the cat over frames lo..hi, in video px per video frame.

    The clips run in place, so the ground drifts backward under the cat at the
    speed the page must add. Only a paw on the floor shows that drift, and in a
    gallop both are airborne most frames: match contacts across up to `max_lag`
    frames instead of one, and take the median over every pair, so a lift-off
    between the two frames does not throw the estimate."""
    floor = int(np.median([np.nonzero(m.any(1))[0].max() for m in masks if m.any()]))
    contacts = []
    for m in masks:
        lab, n = ndimage.label(m[floor - 2 : floor + 1].any(0))
        contacts.append([float(np.nonzero(lab == j + 1)[0].mean()) for j in range(n) if (lab == j + 1).sum() >= 2])
    drift = []
    for i in range(lo, hi):
        for lag in range(1, max_lag + 1):
            if i + lag >= len(contacts):
                break
            for p in contacts[i]:
                if contacts[i + lag]:
                    q = min(contacts[i + lag], key=lambda c: abs(c - p))
                    if min(contacts[i], key=lambda c: abs(c - q)) != p:
                        continue  # q is nearer another contact: a different paw
                    if abs(p - q) > PAW_SPACING:
                        continue  # farther than one paw's reach: another paw, not this one
                    d = (p - q) / lag
                    if 2 <= d <= 60:  # slower is standing, faster is another paw
                        drift.append(d)
    return float(np.median(drift)) if len(drift) >= 3 else 0.0


def row_steps(grids: list[np.ndarray], loop_step: float, intro: bool) -> list[float]:
    """Sprite px the page moves the cat after each frame of a run-up or a
    braking row, read off the frames themselves so a planted paw stays put:
    a frame that leads into a stride travels the loop's step (the same
    sprites at the same cadence, so the same ground), a frame of the launch
    or the landing travels what its planted paw shows, a frame whose sprite
    does not change travels nothing. The stride region is the part next to
    the loop: from the first flight or full-stride pair on in a run-up, up to
    the last one in a braking."""

    def contacts(g: np.ndarray) -> list[float] | None:
        on = g >= 0
        if not on[-2:].any():
            return None  # airborne: nothing on the floor rows
        lab, n = ndimage.label(on[-2:].any(0))
        return [float(np.nonzero(lab == j + 1)[0].mean()) for j in range(n)]

    def travelled(a: np.ndarray, b: np.ndarray) -> float | None:
        """Floor px the body moved between two frames, from the paws planted in
        both (a planted paw drifts backward by what the body travels), None
        when none is."""
        if diff(a, b) < 0.04:
            return 0.0
        pa, pb = contacts(a), contacts(b)
        if not pa or not pb:
            return None
        ds = []
        for p in pa:
            q = min(pb, key=lambda c: abs(c - p))
            if min(pa, key=lambda c: abs(c - q)) != p:
                continue  # q is nearer another paw
            if 0 <= p - q <= 1.5 * loop_step:
                ds.append(p - q)
        return float(np.median(ds)) if ds else None

    d = [travelled(a, b) for a, b in zip(grids, grids[1:])] + [0.0]
    stride = [v is None or v >= 0.8 * loop_step for v in d[:-1]] + [False]
    if intro:
        k = next((i for i, s in enumerate(stride) if s), len(d))
        return [round(loop_step if i >= k else (v or 0.0), 2) for i, v in enumerate(d)]
    k = max((i for i, s in enumerate(stride) if s), default=-1)
    return [round(loop_step if i <= k else (v or 0.0), 2) for i, v in enumerate(d)]


def travel(speed: float, n: int, tick: float, cell: float) -> list[float]:
    """Sprite px to move after each of `n` frames sampled `tick` video frames
    apart, for a floor speed in video px per video frame."""
    return [round(max(0.0, speed) * tick / cell, 2)] * n


def cut_gait(gr: list[np.ndarray], n: int, stand: np.ndarray, masks: list[np.ndarray], cell: float) -> dict:
    lp = find_gait(gr)
    s, p, e = lp["start"], lp["period"], lp["end"]
    tick = p / n
    loop_idx = [round(s + i * tick) for i in range(n)]
    intro_idx, j = [], 1
    while s - j * tick >= 0:
        intro_idx.append(round(s - j * tick))
        j += 1
    intro_idx.reverse()
    outro_idx, j = [], 0
    while e + j * tick < len(gr) - 1 - tick / 2:
        outro_idx.append(round(e + j * tick))
        j += 1
    # The clip stands still before the gait starts and after it stops: keep
    # one still frame at each end, not a second of them. "Still" is judged
    # against the neighbouring frame, not the canonical stand: a clip's own
    # standing pose may differ from the still by more than the threshold.
    while len(intro_idx) > 1 and diff(gr[intro_idx[0]], gr[intro_idx[1]]) < 0.04:
        intro_idx.pop(0)
    while len(outro_idx) > 1 and diff(gr[outro_idx[-2]], gr[outro_idx[-1]]) < 0.04:
        outro_idx.pop()
    intro = [stand] + [gr[i] for i in intro_idx[1:]] if intro_idx else [stand]
    outro = [gr[i] for i in outro_idx[:-1]] + [stand] if outro_idx else [stand]
    # The loop's floor speed, from the paws planted over its own frames.
    loop_speed = stance_speed(masks, s, e)
    if loop_speed <= 0:
        # A loop with no measurable floor speed would ship a cat that treads in
        # place; that is a bad clip (or a bad floor line), not a slow cat.
        raise RuntimeError(f"no planted-paw drift found in the loop (frames {s}-{e}): regenerate the clip")
    # The loop is periodic and carries one speed. The ends are read off their
    # own rows: a frame leading into a stride travels the loop's step, the
    # launch and the landing travel what their planted paws show, a held pose
    # travels nothing (see row_steps). The last frame of a braking is the
    # stand: nothing moves after it.
    loop_steps = travel(loop_speed, n, tick, cell)
    steps = dict(
        intro=row_steps(intro, loop_steps[0], intro=True),
        loop=loop_steps,
        outro=row_steps(outro, loop_steps[0], intro=False)[:-1] + [0.0],
    )
    fps = round(VIDEO_FPS * n / p, 2)
    return dict(intro=intro, loop=[gr[i % len(gr)] for i in loop_idx], outro=outro, fps=fps, info=lp, steps=steps)


def cut_oneshot(gr: list[np.ndarray], fps: float, seconds: float, first: np.ndarray, last: np.ndarray) -> dict:
    """Motion window = from the last frame still at the start pose to the first
    frame already at the end pose, sampled to play in at most `seconds` at `fps`
    (video models act slowly; a footer cat should not)."""
    n = len(gr)
    lo = 0
    while lo < n - 2 and diff(gr[lo + 1], first) < 0.08:
        lo += 1
    hi = n - 1
    while hi > lo + 2 and diff(gr[hi - 1], last) < 0.08:
        hi -= 1
    count = int(np.clip(round(min((hi - lo) / VIDEO_FPS, seconds) * fps), 6, 30))
    idx = [round(lo + i * (hi - lo) / (count - 1)) for i in range(count)]
    frames = [gr[i] for i in idx]
    frames[0], frames[-1] = first, last
    return dict(frames=frames, fps=fps, info=dict(window=[lo, hi], seconds=round((hi - lo) / VIDEO_FPS, 2)))


def cut_cycle(gr: list[np.ndarray], n: int, node: np.ndarray, seconds: float) -> dict:
    idx = [round(i * (len(gr) - 1) / n) for i in range(n)]
    frames = [gr[i] for i in idx]
    frames[0] = node
    return dict(frames=frames, fps=round(n / seconds, 2), info=dict(seconds=seconds))


# ---------------------------------------------------------------- atlas


def runs(mask: np.ndarray):
    for y in range(mask.shape[0]):
        x = 0
        while x < mask.shape[1]:
            if mask[y, x]:
                x0 = x
                while x < mask.shape[1] and mask[y, x]:
                    x += 1
                yield x0, y, x - x0
            else:
                x += 1


# Empty border around each cell: without it, mask scaling bleeds a neighbour's
# edge pixels (the row above's feet) into the frame being shown.
GUTTER = 1
PITCH_X, PITCH_Y = COLS + 2 * GUTTER, ROWS + 2 * GUTTER


def write_atlas(rows: list[tuple[str, list[np.ndarray]]], out: Path) -> tuple[int, int]:
    width, height = max(len(f) for _, f in rows) * PITCH_X, len(rows) * PITCH_Y
    for t, name in enumerate(TONES):
        d = []
        for r, (_, frames) in enumerate(rows):
            for c, g in enumerate(frames):
                ox, oy = c * PITCH_X + GUTTER, r * PITCH_Y + GUTTER
                d += [f"M{ox + x} {oy + y}h{w}v1h-{w}z" for x, y, w in runs(g == t)]
        (out / f"atlas-{name}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'shape-rendering="crispEdges"><path fill="#fff" d="{"".join(d)}"/></svg>\n')
    return width, height


def render(frames: list[np.ndarray], coat: tuple[str, str, str], scale: int = 4) -> list[Image.Image]:
    pal = [tuple(int(c[i : i + 2], 16) for i in (1, 3, 5)) + (255,) for c in coat]
    out = []
    for g in frames:
        rgba = np.zeros((ROWS, COLS, 4), np.uint8)
        for t in range(3):
            rgba[g == t] = pal[t]
        out.append(Image.fromarray(rgba, "RGBA").resize((COLS * scale, ROWS * scale), Image.NEAREST))
    return out


def preview(rows: list[tuple[str, list[np.ndarray]]], out: Path) -> None:
    coat = COATS["orange tabby"]
    scale = 3
    width = max(len(f) for _, f in rows) * COLS * scale
    sheet = Image.new("RGBA", (width, len(rows) * ROWS * scale), (245, 245, 245, 255))
    for r, (_, frames) in enumerate(rows):
        for c, im in enumerate(render(frames, coat, scale)):
            sheet.alpha_composite(im, (c * COLS * scale, r * ROWS * scale))
    sheet.convert("RGB").save(out)


# ---------------------------------------------------------------- commands


def need_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        sys.exit('OPENROUTER_API_KEY is not set: export OPENROUTER_API_KEY=<your OpenRouter API key>')
    return key


def cmd_stand(args) -> None:
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if args.use is not None:
        still = Image.open(out / f"stand-cand-{args.use}.png").convert("RGB")
        canvas = make_canvas(normalize(still))
        canvas.save(out / "stand.png")
        g = geometry(canvas)
        (out / "geometry.json").write_text(json.dumps(g, indent=2))
        print(f"stand.png + geometry.json: {g}")
        return
    key = need_key()
    spent = 0.0
    for i in range(args.n):
        res = call(key, "POST", "/images", {"model": STILL_MODEL, "prompt": STILL_PROMPT, "n": 1, "aspect_ratio": "1:1", "resolution": "1K"})
        Image.open(io.BytesIO(base64.b64decode(res["data"][0]["b64_json"]))).convert("RGB").save(out / f"stand-cand-{i}.png")
        spent += float((res.get("usage") or {}).get("cost") or 0)
    print(f"{args.n} candidates in {out}; ${spent:.3f}")


def load_nodes(out: Path) -> dict[str, Image.Image]:
    nodes = {}
    if (out / "stand.png").exists():
        nodes["stand"] = Image.open(out / "stand.png").convert("RGB")
        g = json.loads((out / "geometry.json").read_text())
        nodes["stand-mirror"] = mirror_about(nodes["stand"], g["cx"])
    for node in NODE_FROM:
        if (out / f"{node}.png").exists():
            nodes[node] = Image.open(out / f"{node}.png").convert("RGB")
    return nodes


def cmd_clips(args) -> None:
    out, clips = args.out, args.out / "clips"
    clips.mkdir(exist_ok=True)
    for name in args.redo or []:
        (clips / f"{name}.mp4").unlink(missing_ok=True)
        # A pose cut from this clip, and every clip that starts on it, is stale.
        for node, src in NODE_FROM.items():
            if src == name:
                (out / f"{node}.png").unlink(missing_ok=True)
                for dep, (first, _last, _s, _p) in CLIPS.items():
                    if first == node:
                        (clips / f"{dep}.mp4").unlink(missing_ok=True)
    key, spent = need_key(), 0.0
    only = set(args.only) if args.only else set(CLIPS)
    tries: dict[str, int] = {}
    while True:
        nodes = load_nodes(out)
        for node, src in NODE_FROM.items():
            if node not in nodes and (clips / f"{src}.mp4").exists():
                last = normalize(Image.fromarray(read_frames(clips / f"{src}.mp4")[-1]))
                last.save(out / f"{node}.png")
                nodes[node] = last
                print(f"pose {node}: last frame of {src}")
        ready = [n for n in CLIPS if n in only and not (clips / f"{n}.mp4").exists() and tries.get(n, 0) < 2
                 and CLIPS[n][0] in nodes and (CLIPS[n][1] in nodes or CLIPS[n][1] is None)]
        if not ready:
            break
        est = sum(0.104 * CLIPS[n][2] for n in ready)
        if spent + est > args.budget:
            sys.exit(f"stopping: wave of {ready} would exceed the ${args.budget} budget (spent ${spent:.2f})")
        print(f"wave: {ready} (~${est:.2f})", flush=True)
        jobs = {}
        for n in ready:
            tries[n] = tries.get(n, 0) + 1
            jobs[n] = submit(key, n, nodes, args.seed + list(CLIPS).index(n) + 50 * (tries[n] - 1))
        spent += sum(collect(key, jobs, clips).values())
    left = [n for n in CLIPS if n in only and not (clips / f"{n}.mp4").exists()]
    print(f"spent ${spent:.3f}; missing: {left or 'none'}")


def build_rows(out: Path, meta: dict | None = None) -> list[tuple[str, list[np.ndarray]]]:
    """Cut every clip into its atlas rows; fill `meta` with each row's graph data."""
    meta = {} if meta is None else meta
    pace: dict[str, float] = {}  # gait -> ground speed settled on, sprite px/s
    g = json.loads((out / "geometry.json").read_text())
    for node, src in NODE_FROM.items():
        clip = out / "clips" / f"{src}.mp4"
        if not (out / f"{node}.png").exists() and clip.exists():
            normalize(Image.fromarray(read_frames(clip)[-1])).save(out / f"{node}.png")
    nodes = load_nodes(out)
    canon = {k: classify(np.asarray(v), g) for k, v in nodes.items() if k != "stand-mirror"}
    canon = {k: drop_isolated(v) for k, v in canon.items()}
    canon["stand-mirror"] = np.fliplr(canon["stand"]).copy()
    rows: list[tuple[str, list[np.ndarray]]] = []

    def head(g: np.ndarray, faces_right: bool = True) -> list[int]:
        """Where a name tag hangs: the top of the head, [x, y] in sprite px. The
        head is the highest point of the front half of the body; the back half
        is where a raised tail would win instead. The turn is the one clip
        whose facing changes mid-way, so it says which way each frame faces."""
        ys, xs = np.nonzero(g >= 0)
        if not len(ys):
            return [COLS // 2, 0]
        mid = (xs.min() + xs.max()) / 2
        front = xs >= mid if faces_right else xs <= mid
        top = int(ys[front].min())
        row = xs[front & (ys == top)]
        return [int(round((row.min() + row.max()) / 2)), top]

    def add(name, frames, fps, loop, src, dst):
        rows.append((name, frames))
        # A clip that ends in the mirrored pose faces right for its first half
        # and left for its second; every other clip faces right throughout.
        turns = dst == "stand-mirror"
        heads = [head(f, not (turns and i >= len(frames) / 2)) for i, f in enumerate(frames)]
        meta[name] = dict(row=len(rows) - 1, frames=len(frames), fps=fps, loop=loop, **{"from": src, "to": dst},
                          head=heads)

    for name, spec in ACTIONS.items():
        clip = out / "clips" / f"{spec['clip']}.mp4"
        if not clip.exists():
            print(f"skip {name}: no clip", file=sys.stderr)
            continue
        frames = read_frames(clip)
        gr = grids_of(frames, g)
        first, last = CLIPS[spec["clip"]][:2]
        last = last or next(node for node, src in NODE_FROM.items() if src == spec["clip"])
        if spec["kind"] == "gait":
            masks = [largest(~chroma(f)) for f in frames]
            c = cut_gait(gr, spec["n"], canon["stand"], masks, g["cell"])
            # steps: sprite px the page moves the cat after each frame, so planted paws stay put
            parts = {}
            for part, loop, src, dst in (("intro", False, "stand", f"{name}-loop"),
                                         ("loop", True, f"{name}-loop", f"{name}-loop"),
                                         ("outro", False, f"{name}-loop", "stand")):
                key = f"{name}-{part}"
                add(key, c[part], c["fps"], loop, src, dst)
                meta[key]["steps"] = c["steps"][part]
                parts[key] = meta[key]
            # A clip does not run faster than it walks by itself: the loop is
            # played at the rate that gives the gait its pace, the run GAIT_PACE
            # times the walk's. The ends play at the same rate: their steps are
            # read off their own paws (row_steps), so the ground they cover is
            # right at any cadence, and a change of cadence at the join is what
            # reads as a cat running in place before it stops.
            loop_m = parts[f"{name}-loop"]
            own = sum(loop_m["steps"]) * loop_m["fps"] / loop_m["frames"]
            if spec["clip"] != "walk" and "walk" not in pace:
                raise RuntimeError(f"{name}: the walk clip sets the pace and must be cut first")
            goal = GAIT_PACE.get(spec["clip"], 1.0) * pace.get("walk", own)
            for k in parts:
                parts[k]["rate"] = round(goal / own, 3)
            pace[spec["clip"]] = goal
            meta[f"{name}-loop"]["gait"] = c["info"]
        elif spec["kind"] == "oneshot":
            c = cut_oneshot(gr, spec["fps"], spec["seconds"], canon[first], canon[last])
            add(name, c["frames"], c["fps"], False, first, last)
            meta[name]["cut"] = c["info"]
            back = {"sit-down": "stand-up", "lie-down": "get-up"}.get(name)
            if back:
                add(back, list(reversed(c["frames"])), c["fps"], False, last, first)
            # Changing pose is the one thing a cat does dozens of times an hour
            # in the strip, and the clip spends most of its frames easing in and
            # out. Played briskly it still reads as a cat sitting down, and a
            # decision change costs half as much time.
            for k in filter(None, (name, back)):
                meta[k]["rate"] = TRANSITION_RATE.get(k, 1.0)
        else:
            c = cut_cycle(gr, spec["n"], canon[first], CLIPS[spec["clip"]][2])
            add(name, c["frames"], c["fps"], True, first, first)
    # A cat that stops to think stays on its feet: one still frame of the stand,
    # so resting does not always cost a sit-down and a stand-up.
    add("stand-idle", [canon["stand"]], 1, True, "stand", "stand")
    return rows


def cmd_build(args) -> None:
    out, meta = args.out, {}
    rows = build_rows(out, meta)
    width, height = write_atlas(rows, out)
    preview(rows, out / "atlas-preview.png")
    atlas = dict(
        cols=COLS, rows=ROWS, pitch_x=PITCH_X, pitch_y=PITCH_Y, gutter=GUTTER,
        width=width, height=height, tones=list(TONES),
        coats={k: dict(zip(TONES, v)) for k, v in COATS.items()}, actions=meta)
    (out / "atlas.json").write_text(json.dumps(atlas, indent=2))
    print(f"atlas {width}x{height} sprite px, {len(rows)} rows -> {out}")
    for name, m in meta.items():
        print(f"  {name:14s} {m['frames']:2d} frames @ {m['fps']:5.2f} fps  {m['from']} -> {m['to']}")


REVIEW_MODEL = "anthropic/claude-fable-5.2"  # #1 multimodal, noometry.com/best/multimodal, Nov 2026
MOTION_MODEL = "google/gemini-4-argon"  # best-ranked model on that list that takes video input
MOTION_SYSTEM = (
    "You review a short pixel-art animation of a cat, played exactly as a website footer plays it, "
    "against a plain background with a grey floor line. Watch the motion itself. Be strict: paws "
    "that slide along the floor without lifting, a body that glides or spins on the spot, a pose that "
    "pops, a limb that teleports, a stride that does not match how far the cat travels, or motion a "
    "real cat could not make, is a defect. Answer with JSON only."
)
REVIEW_SYSTEM = (
    "You review pixel-art sprite animations of a cat for a website footer. The cat is seen in side "
    "view. Each image shows numbered frames left to right, in playback order, all aligned on the same "
    "floor line and the same horizontal anchor. Judge only what is visible. Be strict: a viewer sees "
    "these at 4x scale, so a pop, a missing limb, a frame that slides, a body part that teleports, or a "
    "pose that is not physically possible for a cat is a defect. Answer with JSON only."
)
REVIEW_SCHEMA = (
    '{"verdict": "ok" | "minor" | "broken", "reads_as": "<what a viewer would think this shows, one '
    'sentence>", "defects": [{"frames": "<e.g. 3-4>", "issue": "<what is wrong>"}], "fix": "<the single '
    'most useful change, or empty>"}'
)


def strip(frames: list[np.ndarray], coat, labels: list[str], scale: int = 5, gap: int = 6) -> Image.Image:
    """Frames side by side on a shared floor line, each with its label above."""
    from PIL import ImageDraw
    cw, ch, top = COLS * scale, ROWS * scale, 18
    sheet = Image.new("RGB", (len(frames) * (cw + gap), ch + top + 4), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    for i, im in enumerate(render(frames, coat, scale)):
        x = i * (cw + gap)
        sheet.paste(im, (x, top), im)
        draw.text((x + 4, 2), labels[i], fill=(90, 90, 90))
        draw.line((x, top + ch, x + cw, top + ch), fill=(200, 200, 200))
    return sheet


def cmd_review(args) -> None:
    """Ask a vision model to judge every animation, every loop seam and every join."""
    key, out = need_key(), args.out
    acts: dict = {}
    rows = build_rows(out, acts)  # the live cut, so frames and metadata agree
    coat = COATS["orange tabby"]
    frames = dict(rows)
    node = lambda n: "stand" if n == "stand-mirror" else n
    rdir = out / "review"
    rdir.mkdir(exist_ok=True)
    items = []
    keep = lambda n: not args.only or any(n == o or n.endswith(f"-{o}") or f"-{o}-" in n or n.startswith(f"{o}-") for o in args.only)
    for name, m in acts.items():
        if not keep(name):
            continue
        fr = frames[name]
        what = (f'Animation "{name}" ({m["frames"]} frames at {m["fps"]} fps, '
                f'{"loops" if m["loop"] else "plays once"}), from pose "{m["from"]}" to pose "{m["to"]}".')
        if name == "turn":
            what += (" It must read as the cat turning around in place to face the other way. After the "
                     "last frame the page mirrors the sprite, so the last frame must already face left.")
        if m["loop"] and len(fr) >= 4:
            tail, head = fr[-3:], fr[:3]
            labels = [f"{len(fr) - len(tail) + i + 1}" for i in range(len(tail))] + [f"{i + 1}" for i in range(len(head))]
            items.append((f"seam-{name}", strip(tail + head, coat, labels),
                          f'Loop seam of "{name}": its last {len(tail)} frames then its first {len(head)}, as played when it repeats. Is the wrap seamless?'))
        items.append((f"anim-{name}", strip(fr, coat, [str(i + 1) for i in range(len(fr))]), what))
    for a, ma in acts.items():
        for b, mb in acts.items():
            if a == b or mb["from"] != node(ma["to"]) or not (keep(a) or keep(b)):
                continue
            tail, head = frames[a][-3:], frames[b][:3]
            if ma["to"] == "stand-mirror":  # the page mirrors what follows a turn
                head = [np.fliplr(f) for f in head]
            na = len(frames[a])
            labels = [f"{a} {na - len(tail) + i + 1}" for i in range(len(tail))] + [f"{b} {i + 1}" for i in range(len(head))]
            items.append((f"join-{a}--{b}", strip(tail + head, coat, labels),
                          f'Transition: the last {len(tail)} frames of "{a}" then the first {len(head)} of "{b}", played in a row. '
                          f"Is the cut between frame {len(tail)} and frame {len(tail) + 1} continuous (same pose, same position, same "
                          "facing), with no pop or jump?"))

    def parse(r: dict) -> dict:
        txt = r["choices"][0]["message"]["content"] or ""
        res = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
        if not isinstance(res.get("verdict"), str) or not isinstance(res.get("reads_as"), str):
            raise ValueError(f"reply misses verdict / reads_as: {txt[:200]}")
        res.setdefault("defects", [])
        res["cost"] = float((r.get("usage") or {}).get("cost") or 0)
        return res

    def ask(item):
        name, im, what = item
        im.save(rdir / f"{name}.png")
        body = {"model": REVIEW_MODEL, "max_tokens": 4000, "messages": [
            {"role": "system", "content": REVIEW_SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": what + "\nReply with JSON of this shape: " + REVIEW_SCHEMA},
                {"type": "image_url", "image_url": {"url": data_url(im)}}]}]}
        return name, retry(lambda: parse(call(key, "POST", "/chat/completions", body)))

    def watch(item):
        name, clip, what = item
        body = {"model": MOTION_MODEL, "max_tokens": 4000, "messages": [
            {"role": "system", "content": MOTION_SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": what + "\nReply with JSON of this shape: " + REVIEW_SCHEMA.replace(
                    '"<e.g. 3-4>"', '"<seconds, e.g. 0.4-0.8>"')},
                {"type": "video_url", "video_url": {
                    "url": "data:video/mp4;base64," + base64.b64encode(clip.read_bytes()).decode()}}]}]}
        return name, retry(lambda: parse(call(key, "POST", "/chat/completions", body)))

    motion = []
    for name, m in acts.items():
        if not keep(name):
            continue
        clip = rdir / f"motion-{name}.mp4"
        playback(frames[name], m, coat, clip)
        what = (f'Animation "{name}", from pose "{m["from"]}" to pose "{m["to"]}"'
                f'{", looped three times" if m["loop"] else ", played once between two short holds"}.')
        if name == "turn":
            what += " It must read as the cat turning round to face the other way by stepping, not spinning."
        motion.append((f"motion-{name}", clip, what))
    # The transitions are what breaks: a part alone can read fine while the
    # chain stand -> run-up -> loop -> braking -> stand slides or treads in
    # place at a join. Play every gait as the page does, each part at its own
    # rate and steps, and have the join judged in motion.
    for gait in {n.rsplit("-", 1)[0] for n in acts if n.endswith("-loop") and keep(n)}:
        parts = [f"{gait}-intro", f"{gait}-loop", f"{gait}-loop", f"{gait}-loop", f"{gait}-outro"]
        if not all(p in acts for p in parts):
            continue
        clip = rdir / f"motion-gait-{gait}.mp4"
        chain(frames, acts, parts, coat, clip)
        motion.append((f"motion-gait-{gait}", clip,
                       f'The whole "{gait}" gait as the page plays it: a standing hold, the start ("{gait}-intro"), '
                       f'the loop three times, the stop ("{gait}-outro"), a standing hold. Judge the two transitions '
                       f"above all: at the start and at the stop, do the paws stay planted on the floor line while the "
                       f"body gathers or settles, with no slide and no treading in place? Does the distance the cat "
                       f"travels match its strides throughout, with no speed-up or slow-down at a join?"))


    with ThreadPoolExecutor(8) as pool:
        results = dict(pool.map(ask, items)) | dict(pool.map(watch, motion))
    (rdir / "review.json").write_text(json.dumps(results, indent=2))
    order = {"broken": 0, "error": 1, "minor": 2, "ok": 3}
    for name, r in sorted(results.items(), key=lambda kv: (order.get(kv[1]["verdict"], 9), kv[0])):
        print(f"{r['verdict']:7s} {name:32s} {r['reads_as']}")
        for d in r.get("defects", []):
            print(f"          [{d.get('frames')}] {d.get('issue')}")
        if r.get("fix"):
            print(f"          fix: {r['fix']}")
    print(f"{len(results)} reviews, ${sum(r['cost'] for r in results.values()):.3f} -> {rdir}")


def retry(fn, tries: int = 2) -> dict:
    """One failed review must not lose the others; a second attempt covers truncated replies."""
    err = None
    for _ in range(tries):
        try:
            return fn()
        except Exception as e:
            err = e
    return {"verdict": "error", "reads_as": "", "defects": [], "fix": str(err), "cost": 0}


def playback(frames: list[np.ndarray], m: dict, coat, dest: Path, scale: int = 4) -> None:
    """The animation as the page plays it: at its fps, moving `steps[i]` sprite px
    after frame i, a loop three times, a one-shot between half-second holds."""
    steps = m.get("steps") or [0.0] * len(frames)
    hold = round(m["fps"] / 2)
    if m["loop"]:
        seq, moves = frames * 3, steps * 3
    else:
        seq = [frames[0]] * hold + frames + [frames[-1]] * hold
        moves = [0.0] * hold + steps + [0.0] * hold
    xs = np.concatenate([[0.0], np.cumsum(moves)[:-1]]) * scale
    cw, ch = COLS * scale, ROWS * scale
    width = cw + int(xs[-1]) + 40
    floor = 20 + ch - scale  # the sprites' feet stand on their bottom row but one
    with tempfile.TemporaryDirectory() as tmp:
        for i, im in enumerate(render(seq, coat, scale)):
            canvas = Image.new("RGB", (width + width % 2, ch + 40), (250, 250, 250))
            canvas.paste(Image.new("RGB", (canvas.width, 1), (190, 190, 190)), (0, floor))
            canvas.paste(im, (20 + round(xs[i]), 20), im)
            canvas.save(f"{tmp}/f_{i:04d}.png")
        # The page plays a row at fps x rate; the reviewer must see the same thing.
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-framerate", str(m["fps"] * m.get("rate", 1.0)), "-i", f"{tmp}/f_%04d.png",
                        "-r", "30", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(dest)], check=True)


def chain(frames: dict, acts: dict, parts: list[str], coat, dest: Path, scale: int = 4) -> None:
    """Several rows in a row, as the page chains them: each frame lasts its own
    part's period (1 / (fps x rate)) and moves that part's step, between two
    half-second holds of the first and last frames."""
    seq: list[tuple[np.ndarray, float, float]] = []  # frame, seconds, sprite px moved after it
    first, last = frames[parts[0]][0], frames[parts[-1]][-1]
    seq.append((first, 0.5, 0.0))
    for p in parts:
        m = acts[p]
        period = 1 / (m["fps"] * m.get("rate", 1.0))
        steps = m.get("steps") or [0.0] * m["frames"]
        seq += [(f, period, s) for f, s in zip(frames[p], steps)]
    seq.append((last, 0.5, 0.0))
    xs = np.concatenate([[0.0], np.cumsum([s for _, _, s in seq])[:-1]]) * scale
    cw, ch = COLS * scale, ROWS * scale
    width = cw + int(xs[-1]) + 40
    floor = 20 + ch - scale
    with tempfile.TemporaryDirectory() as tmp:
        lines = []
        for i, im in enumerate(render([f for f, _, _ in seq], coat, scale)):
            canvas = Image.new("RGB", (width + width % 2, ch + 40), (250, 250, 250))
            canvas.paste(Image.new("RGB", (canvas.width, 1), (190, 190, 190)), (0, floor))
            canvas.paste(im, (20 + round(xs[i]), 20), im)
            canvas.save(f"{tmp}/f_{i:04d}.png")
            lines += [f"file 'f_{i:04d}.png'", f"duration {seq[i][1]:.4f}"]
        lines.append(f"file 'f_{len(seq) - 1:04d}.png'")  # concat demuxer: the last duration needs a trailing entry
        Path(f"{tmp}/list.txt").write_text("\n".join(lines) + "\n")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", f"{tmp}/list.txt",
                        "-r", "30", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(dest)], check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=Path(".work"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stand")
    s.add_argument("--n", type=int, default=3)
    s.add_argument("--use", type=int)
    c = sub.add_parser("clips")
    c.add_argument("--only", nargs="+")
    c.add_argument("--redo", nargs="+")
    c.add_argument("--budget", type=float, default=15.0)
    c.add_argument("--seed", type=int, default=int(time.time()) % 100000,
                   help="base seed; defaults to the clock so a redo never repeats the clip it replaces")
    sub.add_parser("build")
    r = sub.add_parser("review")
    r.add_argument("--only", nargs="+", help="action names; judges them and the joins that touch them")
    args = ap.parse_args()
    {"stand": cmd_stand, "clips": cmd_clips, "build": cmd_build, "review": cmd_review}[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
