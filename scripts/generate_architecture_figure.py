"""Generate publication-grade LedgerGuard architecture & benchmark figure.

Design follows the `nature-figure-design` v0.1.0-stem editorial system:
- 85 / 10 / 5 Pure-White Editorial Restraint (Nordic Slate & Terracotta)
- Zero-Box / Anti-Flowchart Law: domain-native geometric primitives on pure #FFFFFF
- Crisp print typography, 0.50 pt open L-axes, entity color lock, 0-gap stealth arrows
- Outputs high-resolution PNG (for GitHub README) and editable SVG (vector source)
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import (
    Arc,
    Circle,
    Ellipse,
    FancyArrowPatch,
    PathPatch,
    Polygon,
    Rectangle,
    Wedge,
)
from matplotlib.path import Path as MplPath

# ---------------------------------------------------------------------------
# Locked Palette: Nordic Slate & Terracotta (85% white / 10% slate / 5% accent)
# ---------------------------------------------------------------------------
WHITE = "#FFFFFF"
DEEP_SLATE = "#243B53"
MID_SLATE = "#486581"
SOFT_SLATE = "#8FA3B5"
COOL_MIST = "#9FB3C8"
HATCH_GRAY = "#CBD5E1"
HAIRLINE = "#D9E2EC"
FAINT_WASH = "#F1F5F9"

TERRACOTTA = "#C85A3F"
SOFT_TERRA = "#E8B4A6"
TERRA_WASH = "#FDF3F0"

SAGE = "#5F8D8B"
DARK_SAGE = "#446E6C"
SOFT_SAGE = "#A8C6C4"
SAGE_WASH = "#F0F6F5"

INK = "#1F2933"
MUTED_INK = "#616E7C"

# Global print typography
plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
        "axes.unicode_minus": False,
        "svg.fonttype": "none",
        "pdf.fonttype": 42,
    }
)


def _stealth_arrow(
    ax: plt.Axes,
    p0: tuple[float, float],
    p1: tuple[float, float],
    color: str = MID_SLATE,
    lw: float = 0.85,
    rad: float = 0.0,
    ls: str = "-",
    mutation_scale: float = 7.5,
    zorder: int = 3,
) -> None:
    arr = FancyArrowPatch(
        p0,
        p1,
        arrowstyle="-|>",
        mutation_scale=mutation_scale,
        linewidth=lw,
        linestyle=ls,
        color=color,
        connectionstyle=f"arc3,rad={rad}",
        shrinkA=0,
        shrinkB=0,
        zorder=zorder,
    )
    ax.add_patch(arr)


def _orthogonal_arrow(
    ax: plt.Axes,
    pts: list[tuple[float, float]],
    color: str = SOFT_SLATE,
    lw: float = 0.72,
    ls: str = "-",
    arrow_end: bool = True,
    zorder: int = 2,
) -> None:
    if len(pts) < 2:
        return
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if arrow_end:
        ax.plot(xs[:-1], ys[:-1], color=color, lw=lw, ls=ls, solid_capstyle="round", solid_joinstyle="round", zorder=zorder)
        _stealth_arrow(ax, pts[-2], pts[-1], color=color, lw=lw, ls=ls, mutation_scale=7.0, zorder=zorder)
    else:
        ax.plot(xs, ys, color=color, lw=lw, ls=ls, solid_capstyle="round", solid_joinstyle="round", zorder=zorder)


def _draw_panel_tag(ax: plt.Axes, x: float, y: float, tag: str, title: str) -> None:
    ax.text(
        x,
        y,
        tag,
        fontsize=10.5,
        fontweight="bold",
        color=INK,
        va="baseline",
        ha="left",
    )
    ax.text(
        x + 0.022,
        y,
        title,
        fontsize=8.6,
        fontweight="bold",
        color=DEEP_SLATE,
        va="baseline",
        ha="left",
    )


def _draw_spa_glyph(ax: plt.Axes, cx: float, cy: float) -> None:
    """Minimal wireframe representing React 18 + TS SPA workbench."""
    w, h = 0.072, 0.082
    x0, y0 = cx - w / 2, cy - h / 2
    # Outer crisp hairline frame (no heavy card shadow)
    ax.add_patch(Rectangle((x0, y0), w, h, facecolor=WHITE, edgecolor=DEEP_SLATE, lw=0.9, zorder=4))
    # Left thin sidebar sliver
    ax.add_patch(Rectangle((x0, y0), w * 0.22, h, facecolor=DEEP_SLATE, edgecolor="none", zorder=5))
    # Mini KPI hairlines
    for i in range(3):
        kx = x0 + w * (0.28 + i * 0.22)
        ax.plot([kx, kx + w * 0.16], [y0 + h * 0.78, y0 + h * 0.78], color=SOFT_SLATE, lw=1.2, zorder=5)
        ax.plot([kx, kx + w * 0.11], [y0 + h * 0.68, y0 + h * 0.68], color=HATCH_GRAY, lw=0.8, zorder=5)
    # Mini dual trend curves inside workspace
    tx = np.linspace(x0 + w * 0.28, x0 + w * 0.92, 24)
    ty1 = y0 + h * (0.34 + 0.14 * np.sin((tx - x0) * 95) * np.exp(-((tx - cx - 0.01) ** 2) / 0.0005))
    ty2 = y0 + h * (0.24 + 0.09 * np.cos((tx - x0) * 70))
    ax.plot(tx, ty1, color=DEEP_SLATE, lw=0.95, zorder=5)
    ax.plot(tx, ty2, color=TERRACOTTA, lw=0.9, zorder=5)
    # Tiny status bars
    for i in range(3):
        yy = y0 + h * (0.14 - i * 0.00)
        if i == 0:
            ax.plot([x0 + w * 0.28, x0 + w * 0.56], [yy, yy], color=SAGE, lw=1.1, zorder=5)
            ax.plot([x0 + w * 0.62, x0 + w * 0.90], [yy, yy], color=HATCH_GRAY, lw=0.8, zorder=5)


def _draw_fanned_sheets(ax: plt.Axes, cx: float, cy: float) -> None:
    """Domain-native fanned sheet stack representing messy multi-format ERP exports."""
    specs = [
        (-0.013, 0.014, -7, FAINT_WASH, SOFT_SLATE),
        (-0.006, 0.006, -3, WHITE, MID_SLATE),
        (0.002, -0.003, 0, WHITE, DEEP_SLATE),
    ]
    sw, sh = 0.056, 0.068
    for dx, dy, angle, fc, ec in specs:
        rect = Rectangle(
            (cx - sw / 2 + dx, cy - sh / 2 + dy),
            sw,
            sh,
            facecolor=fc,
            edgecolor=ec,
            lw=0.8,
            zorder=4,
        )
        t = matplotlib.transforms.Affine2D().rotate_deg_around(cx + dx, cy + dy, angle) + ax.transData
        rect.set_transform(t)
        ax.add_patch(rect)
    # Subtle grid lines on front sheet
    fx, fy = cx - sw / 2 + 0.002, cy - sh / 2 - 0.003
    for r in range(4):
        yy = fy + sh * (0.22 + r * 0.16)
        color = TERRACOTTA if r == 2 else HATCH_GRAY
        lw = 0.95 if r == 2 else 0.65
        ax.plot([fx + 0.008, fx + sw - 0.008], [yy, yy], color=color, lw=lw, zorder=5)
    # Tiny merged header strip
    ax.add_patch(Rectangle((fx + 0.008, fy + sh * 0.80), sw - 0.016, 0.007, facecolor=DEEP_SLATE, edgecolor="none", zorder=5))


def _draw_sieve_funnel(ax: plt.Axes, cx: float, cy: float) -> None:
    """Geometric tapering sieve representing universal ingestion & cleaning normalization."""
    poly = Polygon(
        [
            (cx - 0.036, cy + 0.036),
            (cx + 0.036, cy + 0.036),
            (cx + 0.014, cy - 0.022),
            (cx + 0.014, cy - 0.040),
            (cx - 0.014, cy - 0.040),
            (cx - 0.014, cy - 0.022),
        ],
        closed=True,
        facecolor=FAINT_WASH,
        edgecolor=DEEP_SLATE,
        lw=0.85,
        zorder=4,
    )
    ax.add_patch(poly)
    # Horizontal sieve strata
    for yy, hw, col in [
        (cy + 0.020, 0.026, MID_SLATE),
        (cy + 0.004, 0.019, SOFT_SLATE),
        (cy - 0.012, 0.013, SAGE),
    ]:
        ax.plot([cx - hw, cx + hw], [yy, yy], color=col, lw=1.0, ls=(0, (2.2, 1.4)), zorder=5)
    # Normalized integer-cent row ticks dropping out
    for i, yy in enumerate([cy - 0.028, cy - 0.034]):
        ax.plot([cx - 0.008, cx + 0.008], [yy, yy], color=DEEP_SLATE if i == 0 else TERRACOTTA, lw=1.1, zorder=5)


def _draw_rules_glyph(ax: plt.Axes, cx: float, cy: float) -> None:
    """Upper core track: miniature log-IQR skewed distribution + Union-Find cluster."""
    # Mini skewed density curve (log-normal silhouette) floating cleanly on white
    xs = np.linspace(0, 1, 80)
    ys = np.exp(-((np.log(xs + 0.06) + 1.3) ** 2) / 0.55)
    ys = ys / ys.max()
    px = cx - 0.044 + xs * 0.088
    py = cy - 0.020 + ys * 0.056
    ax.fill_between(px, cy - 0.020, py, color=FAINT_WASH, alpha=0.95, zorder=3)
    ax.plot(px, py, color=DEEP_SLATE, lw=1.05, zorder=4)
    # Baseline
    ax.plot([cx - 0.044, cx + 0.044], [cy - 0.020, cy - 0.020], color=MID_SLATE, lw=0.65, zorder=4)
    # log_iqr threshold dashed line
    tx = cx + 0.028
    ax.plot([tx, tx], [cy - 0.020, cy + 0.034], color=TERRACOTTA, lw=0.9, ls=(0, (2.0, 1.6)), zorder=5)
    # Outlier dot above threshold
    ax.scatter([cx + 0.037], [cy - 0.011], s=22, color=TERRACOTTA, edgecolor=WHITE, linewidth=0.5, zorder=6)
    # Tiny Union-Find cluster nodes tucked top-left (clear of dashed threshold)
    nodes = [(cx - 0.008, cy + 0.026), (cx + 0.003, cy + 0.035), (cx + 0.014, cy + 0.025)]
    for i in range(len(nodes) - 1):
        ax.plot([nodes[i][0], nodes[i + 1][0]], [nodes[i][1], nodes[i + 1][1]], color=SAGE, lw=0.75, zorder=5)
    ax.scatter([n[0] for n in nodes], [n[1] for n in nodes], s=14, color=DEEP_SLATE, zorder=6)


def _draw_recon_glyph(ax: plt.Axes, cx: float, cy: float) -> None:
    """Lower core track: bipartite N:1 / 1:N subset-sum matching arcs."""
    left_y = [cy + 0.026, cy + 0.010, cy - 0.006, cy - 0.022]
    right_y = [cy + 0.022, cy + 0.002, cy - 0.020]
    lx, rx = cx - 0.034, cx + 0.034

    # Matching chords: N:1 bundle (top 2 -> 1), VAT 1:1 (mid -> mid), 1:1 fee/exact (bot -> bot)
    chords = [
        (left_y[0], right_y[0], SAGE, 1.05),
        (left_y[1], right_y[0], SAGE, 1.05),
        (left_y[2], right_y[1], TERRACOTTA, 1.1),
        (left_y[3], right_y[2], DEEP_SLATE, 0.95),
    ]
    for y1, y2, col, lw in chords:
        verts = [(lx, y1), (cx - 0.004, y1), (cx + 0.004, y2), (rx, y2)]
        path = MplPath(verts, [MplPath.MOVETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4])
        ax.add_patch(PathPatch(path, facecolor="none", edgecolor=col, lw=lw, zorder=4))

    ax.scatter([lx] * len(left_y), left_y, s=22, facecolor=WHITE, edgecolor=DEEP_SLATE, linewidth=0.9, zorder=5)
    ax.scatter([rx] * len(right_y), right_y, s=22, facecolor=SAGE, edgecolor=WHITE, linewidth=0.6, zorder=5)
    # Subtle tiny tags above node columns
    ax.text(lx, cy + 0.038, "Book", fontsize=5.8, color=MUTED_INK, ha="center", va="bottom")
    ax.text(rx, cy + 0.038, "Bank", fontsize=5.8, color=DARK_SAGE, ha="center", va="bottom")


def _draw_sqlite_cylinder(ax: plt.Axes, cx: float, cy: float) -> None:
    """Minimal stacked cylinder wireframe representing SQLite WAL integer-cent ledger."""
    rx, ry = 0.032, 0.011
    layers = [cy - 0.030, cy - 0.010, cy + 0.010, cy + 0.030]
    # Vertical side stems
    ax.plot([cx - rx, cx - rx], [layers[0], layers[-1]], color=DEEP_SLATE, lw=0.9, zorder=4)
    ax.plot([cx + rx, cx + rx], [layers[0], layers[-1]], color=DEEP_SLATE, lw=0.9, zorder=4)
    # Soft white fill body
    ax.add_patch(
        Rectangle((cx - rx, layers[0]), rx * 2, layers[-1] - layers[0], facecolor=FAINT_WASH, edgecolor="none", zorder=2)
    )
    # Lower arcs
    for yy in layers[:-1]:
        ax.add_patch(
            Arc((cx, yy), rx * 2, ry * 2, angle=0, theta1=180, theta2=360, color=MID_SLATE, lw=0.8, zorder=4)
        )
    # Top ellipse cap
    ax.add_patch(
        Ellipse((cx, layers[-1]), rx * 2, ry * 2, facecolor=WHITE, edgecolor=DEEP_SLATE, lw=0.95, zorder=5)
    )
    # Tiny WAL ring indicator inside top cap
    ax.add_patch(
        Ellipse((cx, layers[-1]), rx * 0.9, ry * 0.72, facecolor="none", edgecolor=SAGE, lw=0.75, zorder=6)
    )


def _draw_deliverables_glyph(ax: plt.Axes, cx: float, cy: float) -> None:
    """Upper output track: tabbed multi-format audit deliverable silhouettes."""
    for i, (dx, dy, ec, tab_col) in enumerate([
        (-0.014, 0.010, SOFT_SLATE, HATCH_GRAY),
        (0.000, 0.002, MID_SLATE, SAGE),
        (0.014, -0.006, DEEP_SLATE, DEEP_SLATE),
    ]):
        pw, ph = 0.036, 0.044
        x0, y0 = cx - pw / 2 + dx, cy - ph / 2 + dy
        ax.add_patch(Rectangle((x0, y0), pw, ph, facecolor=WHITE, edgecolor=ec, lw=0.78, zorder=3 + i))
        ax.add_patch(Rectangle((x0, y0 + ph), pw * 0.44, 0.007, facecolor=tab_col, edgecolor="none", zorder=3 + i))
        if i == 2:
            for r in range(3):
                yy = y0 + ph * (0.24 + r * 0.22)
                ax.plot([x0 + 0.006, x0 + pw - 0.006], [yy, yy], color=HATCH_GRAY, lw=0.75, zorder=6)


def _draw_guardrail_prism(ax: plt.Axes, cx: float, cy: float) -> None:
    """Lower output track (focal accent): 3-tier privacy mask + deterministic verifier shield."""
    # Outer subtle shield silhouette in Terracotta
    pts = [
        (cx, cy + 0.038),
        (cx + 0.031, cy + 0.025),
        (cx + 0.026, cy - 0.011),
        (cx, cy - 0.036),
        (cx - 0.026, cy - 0.011),
        (cx - 0.031, cy + 0.025),
    ]
    ax.add_patch(Polygon(pts, closed=True, facecolor=TERRA_WASH, edgecolor=TERRACOTTA, lw=1.05, zorder=4))
    # Inner deterministic checkmark
    ax.plot(
        [cx - 0.011, cx - 0.002, cx + 0.013],
        [cy + 0.001, cy - 0.009, cy + 0.011],
        color=TERRACOTTA,
        lw=1.7,
        solid_capstyle="round",
        solid_joinstyle="round",
        zorder=6,
    )
    # 3 subtle horizontal mask dots along upper shield
    for i, dx in enumerate([-0.010, 0.0, 0.010]):
        ax.scatter([cx + dx], [cy + 0.021], s=7.5, color=DEEP_SLATE if i != 1 else TERRACOTTA, zorder=5)


def build_figure(out_png: Path, out_svg: Path) -> None:
    fig = plt.figure(figsize=(10.2, 5.55), dpi=300, facecolor=WHITE)

    # Full-canvas coordinate axes for Panel a (zero-box architecture)
    ax_arch = fig.add_axes([0.025, 0.42, 0.95, 0.54])
    ax_arch.set_xlim(0, 1)
    ax_arch.set_ylim(0, 1)
    ax_arch.axis("off")
    ax_arch.set_facecolor(WHITE)

    _draw_panel_tag(ax_arch, 0.005, 0.945, "a", "Deterministic-first system architecture  (LedgerGuard v5.0)")

    # Subtle column phase labels floating cleanly near top (zero boxes!)
    phases = [
        (0.068, "CLIENT"),
        (0.205, "API & INPUTS"),
        (0.352, "NORMALIZE"),
        (0.518, "DETERMINISTIC CORE"),
        (0.688, "LEDGER"),
        (0.865, "DELIVERABLES & GUARD"),
    ]
    for px, plabel in phases:
        ax_arch.text(px, 0.900, plabel, fontsize=6.0, fontweight="bold", color=SOFT_SLATE, ha="center", va="center")
        ax_arch.plot([px - 0.045, px + 0.045], [0.868, 0.868], color=HAIRLINE, lw=0.6)

    # Stage coordinates (y centered cleanly inside [0.16, 0.78])
    y_mid = 0.50
    y_hi = 0.655
    y_lo = 0.345

    x_spa = 0.068
    x_in = 0.205
    x_sieve = 0.352
    x_core = 0.518
    x_db = 0.688
    x_out = 0.865

    # Draw domain-native geometric primitives
    _draw_spa_glyph(ax_arch, x_spa, y_mid)
    _draw_fanned_sheets(ax_arch, x_in, y_mid)
    _draw_sieve_funnel(ax_arch, x_sieve, y_mid)
    _draw_rules_glyph(ax_arch, x_core, y_hi)
    _draw_recon_glyph(ax_arch, x_core, y_lo)
    _draw_sqlite_cylinder(ax_arch, x_db, y_mid)
    _draw_deliverables_glyph(ax_arch, x_out, y_hi)
    _draw_guardrail_prism(ax_arch, x_out, y_lo)

    # Crisp borderless editorial captions under / beside primitives
    def _caption(x: float, y: float, title: str, sub: str, title_color: str = INK, ha: str = "center") -> None:
        ax_arch.text(x, y, title, fontsize=7.0, fontweight="bold", color=title_color, ha=ha, va="top")
        ax_arch.text(x, y - 0.048, sub, fontsize=5.8, color=MUTED_INK, ha=ha, va="top", linespacing=1.35)

    _caption(x_spa, y_mid - 0.095, "React 18 + TS", "5 views · paginated\nVite split chunks")
    _caption(x_in, y_mid - 0.095, "ERP & Bank Files", ".xlsx · .xls · .tsv · .csv\nFastAPI (6 routers)")
    _caption(x_sieve, y_mid - 0.095, "Universal Ingest", "unmerge · strip \\u200b\ndate & YTD check")
    _caption(x_core, y_hi - 0.072, "6 Anti-Fraud Rules", "Union-Find · log_iqr\nsplit & keyword guards")
    _caption(x_core, y_lo - 0.072, "5-Round Reconciler", "VAT 1–13% · fee ≤ ¥5\nN:1 & 1:N pruned DFS", title_color=DARK_SAGE)
    _caption(x_db, y_mid - 0.095, "SQLite WAL", "integer cents only\nsoft archive · logs")
    _caption(x_out, y_hi - 0.072, "Workpapers & Exports", "4-tab .xlsx · .docx\ndept-isolated .zip")
    _caption(x_out, y_lo - 0.072, "Privacy & Fact Gate", "3-tier mask · no raw notes\nDecimal verifier (<1 ms)", title_color=TERRACOTTA)

    # Main forward flow arrows (0-gap clean stems)
    _stealth_arrow(ax_arch, (x_spa + 0.040, y_mid), (x_in - 0.042, y_mid), color=DEEP_SLATE, lw=0.95)
    ax_arch.text((x_spa + x_in) / 2, y_mid + 0.025, "REST", fontsize=5.6, color=MID_SLATE, ha="center", fontweight="bold")

    _stealth_arrow(ax_arch, (x_in + 0.036, y_mid), (x_sieve - 0.040, y_mid), color=DEEP_SLATE, lw=0.95)

    # Split from Universal Ingest -> Upper Rules & Lower Reconciler
    _orthogonal_arrow(
        ax_arch,
        [(x_sieve + 0.030, y_mid + 0.015), (0.422, y_mid + 0.015), (0.422, y_hi), (x_core - 0.050, y_hi)],
        color=DEEP_SLATE,
        lw=0.88,
    )
    _orthogonal_arrow(
        ax_arch,
        [(x_sieve + 0.030, y_mid - 0.015), (0.422, y_mid - 0.015), (0.422, y_lo), (x_core - 0.048, y_lo)],
        color=SAGE,
        lw=0.88,
    )

    # Merge into SQLite WAL ledger
    _orthogonal_arrow(
        ax_arch,
        [(x_core + 0.048, y_hi), (0.614, y_hi), (0.614, y_mid + 0.014), (x_db - 0.035, y_mid + 0.014)],
        color=DEEP_SLATE,
        lw=0.88,
    )
    _orthogonal_arrow(
        ax_arch,
        [(x_core + 0.048, y_lo), (0.614, y_lo), (0.614, y_mid - 0.014), (x_db - 0.035, y_mid - 0.014)],
        color=SAGE,
        lw=0.88,
    )

    # Split from SQLite WAL -> Deliverables & Guardrailed Report
    _orthogonal_arrow(
        ax_arch,
        [(x_db + 0.035, y_mid + 0.014), (0.766, y_mid + 0.014), (0.766, y_hi), (x_out - 0.038, y_hi)],
        color=MID_SLATE,
        lw=0.88,
    )
    _orthogonal_arrow(
        ax_arch,
        [(x_db + 0.035, y_mid - 0.014), (0.766, y_mid - 0.014), (0.766, y_lo), (x_out - 0.036, y_lo)],
        color=TERRACOTTA,
        lw=0.95,
    )

    # Clean hairline return arcs back to SPA (zero label crossings!)
    _orthogonal_arrow(
        ax_arch,
        [(x_out + 0.038, y_hi), (0.948, y_hi), (0.948, 0.798), (x_spa, 0.798), (x_spa, y_mid + 0.046)],
        color=SOFT_SLATE,
        lw=0.7,
        ls=(0, (3.2, 2.0)),
    )
    ax_arch.text(
        0.50,
        0.806,
        "Audited downloads  (.xlsx  ·  .docx  ·  department-isolated .zip)",
        fontsize=5.8,
        color=MUTED_INK,
        ha="center",
        va="bottom",
        bbox={"facecolor": WHITE, "edgecolor": "none", "pad": 1.4},
    )

    _orthogonal_arrow(
        ax_arch,
        [
            (x_out + 0.036, y_lo),
            (0.948, y_lo),
            (0.948, 0.105),
            (0.015, 0.105),
            (0.015, y_mid),
            (x_spa - 0.038, y_mid),
        ],
        color=TERRACOTTA,
        lw=0.78,
        ls=(0, (3.2, 2.0)),
    )
    ax_arch.text(
        0.50,
        0.092,
        "Offline template or masked LLM slot polish  →  deterministic fact-verified report",
        fontsize=5.8,
        color=TERRACOTTA,
        ha="center",
        va="top",
        bbox={"facecolor": WHITE, "edgecolor": "none", "pad": 1.4},
    )

    # Thin subtle horizontal rule separating Panel a from Panels b & c
    fig.lines.append(
        plt.Line2D([0.03, 0.97], [0.415, 0.415], transform=fig.transFigure, color=HAIRLINE, lw=0.7)
    )

    # -----------------------------------------------------------------------
    # Panel b — Reproducible Ground-Truth Benchmark Dumbbell Lift (seed = 42)
    # -----------------------------------------------------------------------
    ax_b = fig.add_axes([0.195, 0.085, 0.37, 0.275])
    ax_b.set_facecolor(WHITE)

    fig.text(0.030, 0.382, "b", fontsize=10.5, fontweight="bold", color=INK)
    fig.text(0.046, 0.382, "Ground-truth benchmark lift  (F1, seed = 42)", fontsize=8.3, fontweight="bold", color=DEEP_SLATE)

    labels = [
        "Bank reconciliation",
        "Overall ledger audit",
        "Amount outliers (log_iqr)",
        "Split approvals",
        "Duplicate claims",
    ]
    v20 = np.array([50.0, 72.3, 41.4, 55.6, 63.2])
    v_now = np.array([100.0, 98.3, 100.0, 94.1, 100.0])
    # Exact deltas from benchmarks/reports/v34_full_summary.md (unrounded F1)
    deltas_pp = [50.0, 26.0, 58.6, 38.6, 36.8]
    y_pos = np.arange(len(labels))

    for i in range(len(labels)):
        bar_col = TERRACOTTA if i in (0, 1) else DEEP_SLATE
        ax_b.plot([v20[i], v_now[i]], [y_pos[i], y_pos[i]], color=bar_col, lw=1.8, alpha=0.82, zorder=2)
        ax_b.scatter([v20[i]], [y_pos[i]], s=34, facecolor=WHITE, edgecolor=SOFT_SLATE, linewidth=1.2, zorder=3, label="v2.0 baseline" if i == 0 else None)
        ax_b.scatter([v_now[i]], [y_pos[i]], s=40, facecolor=bar_col, edgecolor=WHITE, linewidth=0.6, zorder=4, label="v5.0 engine" if i == 0 else None)
        delta = deltas_pp[i]
        ax_b.text(
            v_now[i] + 2.4,
            y_pos[i],
            f"{v_now[i]:.1f}%  (+{delta:.1f} pp)",
            fontsize=6.2,
            color=bar_col,
            fontweight="bold",
            va="center",
            ha="left",
        )

    ax_b.set_yticks(y_pos)
    ax_b.set_yticklabels(labels, fontsize=6.8, color=INK)
    ax_b.set_xlim(32, 134)
    ax_b.set_xticks([40, 60, 80, 100])
    ax_b.set_xticklabels(["40%", "60%", "80%", "100%"], fontsize=6.4, color=MUTED_INK)
    ax_b.set_ylim(-0.65, len(labels) - 0.35)
    ax_b.xaxis.grid(True, linestyle=(0, (2, 2)), color=HAIRLINE, lw=0.55)
    ax_b.set_axisbelow(True)
    for spine in ("top", "right"):
        ax_b.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax_b.spines[spine].set_color(MID_SLATE)
        ax_b.spines[spine].set_linewidth(0.55)
    ax_b.tick_params(axis="y", length=0, pad=6)
    ax_b.tick_params(axis="x", length=2.5, width=0.55, color=MID_SLATE, pad=3)

    # Inline minimalist legend directly below Panel b title (no frame!)
    ax_b.scatter([37], [4.56], s=26, facecolor=WHITE, edgecolor=SOFT_SLATE, linewidth=1.1, clip_on=False)
    ax_b.text(40, 4.56, "v2.0 baseline", fontsize=5.8, color=MUTED_INK, va="center")
    ax_b.scatter([65], [4.56], s=28, facecolor=DEEP_SLATE, edgecolor=WHITE, linewidth=0.5, clip_on=False)
    ax_b.text(68, 4.56, "Rule engine", fontsize=5.8, color=DEEP_SLATE, va="center")
    ax_b.scatter([93], [4.56], s=28, facecolor=TERRACOTTA, edgecolor=WHITE, linewidth=0.5, clip_on=False)
    ax_b.text(96, 4.56, "Hero pillars", fontsize=5.8, color=TERRACOTTA, va="center")

    # -----------------------------------------------------------------------
    # Panel c — Verification & 30k-Row Chaos Stress Metrics (slim bars)
    # -----------------------------------------------------------------------
    ax_c = fig.add_axes([0.745, 0.085, 0.215, 0.275])
    ax_c.set_facecolor(WHITE)

    fig.text(0.612, 0.382, "c", fontsize=10.5, fontweight="bold", color=INK)
    fig.text(0.628, 0.382, "Guardrail & 30k-row stress checks", fontsize=8.3, fontweight="bold", color=DEEP_SLATE)

    c_labels = [
        "Offline tests passed",
        "Benign reports intact",
        "Hallucinations blocked",
        "30k DOM reduction",
    ]
    c_vals = [100.0, 100.0, 100.0, 96.4]
    c_text = ["113 / 113", "2 / 2  (0 false)", "10 / 10  (<1 ms)", "13,099 → 470"]
    c_cols = [DEEP_SLATE, SAGE, TERRACOTTA, MID_SLATE]
    cy_pos = np.arange(len(c_labels))

    # Slim proportions (height=0.38) per nature-figure-design law
    ax_c.barh(cy_pos, c_vals, height=0.38, color=c_cols, edgecolor="none", zorder=3)
    for i in range(len(c_labels)):
        ax_c.text(
            c_vals[i] + 3.0,
            cy_pos[i],
            c_text[i],
            fontsize=6.0,
            color=INK,
            va="center",
            ha="left",
            fontweight="bold" if i == 2 else "normal",
        )

    ax_c.set_yticks(cy_pos)
    ax_c.set_yticklabels(c_labels, fontsize=6.6, color=INK)
    ax_c.set_xlim(0, 158)
    ax_c.set_xticks([0, 50, 100])
    ax_c.set_xticklabels(["0%", "50%", "100%"], fontsize=6.4, color=MUTED_INK)
    ax_c.set_ylim(-0.6, len(c_labels) - 0.35)
    ax_c.xaxis.grid(True, linestyle=(0, (2, 2)), color=HAIRLINE, lw=0.55)
    ax_c.set_axisbelow(True)
    for spine in ("top", "right"):
        ax_c.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax_c.spines[spine].set_color(MID_SLATE)
        ax_c.spines[spine].set_linewidth(0.55)
    ax_c.tick_params(axis="y", length=0, pad=6)
    ax_c.tick_params(axis="x", length=2.5, width=0.55, color=MID_SLATE, pad=3)

    # Subtle bottom editorial footnote
    fig.text(
        0.030,
        0.016,
        "Zero-float Decimal & integer-cent arithmetic throughout  ·  is_balanced = True on 15k / 30k chaos ERP benchmarks  ·  3-job CI verified (pytest · Vite · Docker)",
        fontsize=5.9,
        color=MUTED_INK,
    )

    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=300, facecolor=WHITE)
    fig.savefig(out_svg, facecolor=WHITE)
    plt.close(fig)
    print(f"Saved {out_png} ({out_png.stat().st_size // 1024} KB)")
    print(f"Saved {out_svg} ({out_svg.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    build_figure(
        out_png=root / "docs" / "assets" / "architecture.png",
        out_svg=root / "docs" / "assets" / "architecture.svg",
    )
