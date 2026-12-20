"""Paired tests for the model lab (see PROTOCOL.md).

mcnemar(base_ok, cand_ok)     exact McNemar on two lists of booleans for the same items
bootstrap(base, cand, stat)   paired bootstrap of stat(cand) - stat(base), 95 % CI and a two-sided p-value
holm(pvalues)                 Holm-adjusted p-values, same order as given
signflip(base, cand)          exact paired sign-flip test of mean(cand - base); use it when few differences are non-zero,
                              where the bootstrap p-value is anti-conservative (it only asks whether a resample missed
                              every changed item)
"""
import numpy as np
from scipy.stats import binomtest


def mcnemar(base_ok: list[bool], cand_ok: list[bool]) -> dict:
    """b = baseline right / candidate wrong, c = baseline wrong / candidate right."""
    assert len(base_ok) == len(cand_ok)
    b = sum(1 for x, y in zip(base_ok, cand_ok) if x and not y)
    c = sum(1 for x, y in zip(base_ok, cand_ok) if y and not x)
    p = 1.0 if b + c == 0 else float(binomtest(min(b, c), b + c, 0.5).pvalue)
    return {"n": len(base_ok), "base": sum(base_ok), "cand": sum(cand_ok), "b_base_only": b, "c_cand_only": c, "p": p}


def bootstrap(base: list[float], cand: list[float], stat=np.mean, n: int = 10_000, seed: int = 0) -> dict:
    """Paired: the same resampled items for both arms. Returns the observed difference (cand - base), its 95 % CI,
    and p = 2 x min(share of resampled differences <= 0, share >= 0), floored at 1 / n."""
    a, b = np.asarray(base, dtype=float), np.asarray(cand, dtype=float)
    assert a.shape == b.shape and len(a) > 0
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(a), size=(n, len(a)))
    diffs = np.array([stat(b[i]) - stat(a[i]) for i in idx])
    obs = float(stat(b) - stat(a))
    p = max(1 / n, 2 * min(float((diffs <= 0).mean()), float((diffs >= 0).mean())))
    return {"diff": obs, "ci_low": float(np.percentile(diffs, 2.5)), "ci_high": float(np.percentile(diffs, 97.5)),
            "p": min(1.0, p), "base_stat": float(stat(a)), "cand_stat": float(stat(b))}


def signflip(base: list[float], cand: list[float], exact_max: int = 20, n: int = 100_000, seed: int = 0) -> dict:
    """Two-sided paired permutation test: under H0 each non-zero difference is as likely to have either sign.
    Exact over all 2^k sign patterns when k <= exact_max non-zero differences, Monte Carlo otherwise."""
    d = np.asarray(cand, dtype=float) - np.asarray(base, dtype=float)
    d = d[d != 0]
    k = len(d)
    if k == 0:
        return {"nonzero": 0, "p": 1.0}
    obs = abs(d.sum())
    if k <= exact_max:
        signs = np.array(np.meshgrid(*[[-1, 1]] * k)).reshape(k, -1).T
    else:
        signs = np.random.default_rng(seed).choice([-1, 1], size=(n, k))
    sums = np.abs((signs * np.abs(d)).sum(axis=1))
    hits = int((sums >= obs - 1e-12).sum())
    p = hits / len(sums) if k <= exact_max else (hits + 1) / (n + 1)   # Monte Carlo: never report p = 0
    return {"nonzero": k, "p": float(p)}


def holm(pvalues: list[float]) -> list[float]:
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    adj, running = [0.0] * m, 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adj[i] = running
    return adj


def flips(run1_ok: list[bool], run2_ok: list[bool]) -> int:
    """Noise floor: items whose outcome differs between two runs of the same arm."""
    return sum(1 for x, y in zip(run1_ok, run2_ok) if x != y)
