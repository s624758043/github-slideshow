"""Independent half-time / full-time model — no default HT-draw padding."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.domain.poisson import ScoreMatrix, build_dixon_coles_matrix

HTFT_KEYS = ("HH", "HD", "HA", "DH", "DD", "DA", "AH", "AD", "AA")


def _result_letter(home: int, away: int) -> str:
    if home > away:
        return "H"
    if home < away:
        return "A"
    return "D"


@dataclass(frozen=True)
class HtFtResult:
    model_tag: str
    lambda_home_ht: float
    lambda_away_ht: float
    probs: dict[str, float]
    ht_draw_rate: float
    ft_marginal: dict[str, float]

    def total(self) -> float:
        return sum(self.probs.values())


def independent_htft(
    lambda_home_ft: float,
    lambda_away_ft: float,
    *,
    rho: float = -0.05,
    alpha_ht: float = 0.45,
    max_goals: int = 6,
    # Second-half intensity multipliers by HT state for home/away
    second_half_mult: dict[str, tuple[float, float]] | None = None,
) -> HtFtResult:
    """Half-time DC matrix + state-dependent second-half increments.

    FT = HT + 2H. This is NOT P(HT)*P(FT) independence, nor a constant HT-draw filler.
    """
    mult = second_half_mult or {
        "H": (0.90, 1.10),  # home leading → slightly fewer home / more away chase
        "D": (1.00, 1.00),
        "A": (1.10, 0.90),
    }
    lh_ht = max(lambda_home_ft * alpha_ht, 1e-6)
    la_ht = max(lambda_away_ft * alpha_ht, 1e-6)
    ht_mat = build_dixon_coles_matrix(
        lh_ht, la_ht, rho=rho, max_goals=max_goals, compute_max=max_goals
    )

    probs = {k: 0.0 for k in HTFT_KEYS}
    # Enumerate HT and 2H grids
    for hx in range(max_goals + 1):
        for hy in range(max_goals + 1):
            p_ht = float(ht_mat.grid[hx, hy])
            if p_ht <= 0:
                continue
            ht_res = _result_letter(hx, hy)
            m_h, m_a = mult[ht_res]
            # Remaining expected goals roughly (1-alpha)*λ with state mult
            lh_2 = max(lambda_home_ft * (1.0 - alpha_ht) * m_h, 1e-6)
            la_2 = max(lambda_away_ft * (1.0 - alpha_ht) * m_a, 1e-6)
            sh = build_dixon_coles_matrix(
                lh_2, la_2, rho=rho, max_goals=max_goals, compute_max=max_goals
            )
            for ux in range(max_goals + 1):
                for uy in range(max_goals + 1):
                    p2 = float(sh.grid[ux, uy])
                    fx, fy = hx + ux, hy + uy
                    key = ht_res + _result_letter(fx, fy)
                    probs[key] += p_ht * p2

    total = sum(probs.values())
    if total <= 0:
        raise ValueError("degenerate HTFT")
    probs = {k: v / total for k, v in probs.items()}
    ht_draw = sum(v for k, v in probs.items() if k[0] == "D")
    ft_marginal = {
        "H": sum(v for k, v in probs.items() if k[1] == "H"),
        "D": sum(v for k, v in probs.items() if k[1] == "D"),
        "A": sum(v for k, v in probs.items() if k[1] == "A"),
    }
    return HtFtResult(
        model_tag="htft-indep-0.1.0",
        lambda_home_ht=lh_ht,
        lambda_away_ht=la_ht,
        probs=probs,
        ht_draw_rate=ht_draw,
        ft_marginal=ft_marginal,
    )


def baseline_independent_product(
    ht_1x2: dict[str, float], ft_1x2: dict[str, float]
) -> HtFtResult:
    """Contrast model: P(HT=i)*P(FT=j). Not used for formal HTFT conclusions."""
    probs = {a + b: ht_1x2[a] * ft_1x2[b] for a in "HDA" for b in "HDA"}
    # remap keys
    mapped = {f"{a}{b}": probs[a + b] for a in "HDA" for b in "HDA"}
    return HtFtResult(
        model_tag="baseline-indep-htft",
        lambda_home_ht=0.0,
        lambda_away_ht=0.0,
        probs=mapped,
        ht_draw_rate=ht_1x2["D"],
        ft_marginal=dict(ft_1x2),
    )


def forbidden_default_ht_draw_generator() -> None:
    """Sentinel: formal path must not call a constant HT-draw filler.

    Exists so tests can assert this module does not export a
    `default_ht_draw_probs` used by PredictMatch.
    """
    raise RuntimeError("default HT-draw generator is forbidden on formal path")
