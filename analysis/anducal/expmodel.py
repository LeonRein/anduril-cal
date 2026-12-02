"""Models of the aw2016 exponential PWM curve, fitted on the measured range, for extrapolation.

  loglinear  ln f = a + b p                             (pure exponential, 2 parameters)
  quant12    f = max(round(4096 * 2^(k (p - 255) / 255 + c)), 1) / 4096, f(0) = 0
             (exponential on a 12-bit duty grid with a floor of one LSB, 2 parameters)

The model with the lower reduced chi-square is used for extrapolated values. Uncertainties of
predictions are statistical (the model is assumed); the difference between the two models is
reported as a hint of the model uncertainty.
"""

import numpy as np

QUANT_BITS = 12


def _quant(p, k, c, n=1 << QUANT_BITS):
    p = np.asarray(p, dtype=float)
    f = np.maximum(np.round(n * 2.0 ** (k * (p - 255) / 255 + c)), 1) / n
    return np.where(p > 0, f, 0.0)


def fit_loglinear(p, f, s):
    y = np.log(f)
    sy = s / f
    A = np.vstack([np.ones_like(p), p]).T / sy[:, None]
    coef, *_ = np.linalg.lstsq(A, y / sy, rcond=None)
    cov = np.linalg.inv(A.T @ A)
    res = (y - (coef[0] + coef[1] * p)) / sy
    dof = max(len(p) - 2, 1)
    chi2 = float(np.sum(res ** 2) / dof)
    cov = cov * max(chi2, 1.0)

    def predict(pq):
        pq = np.atleast_1d(np.asarray(pq, dtype=float))
        J = np.vstack([np.ones_like(pq), pq]).T
        lf = J @ coef
        sl = np.sqrt(np.einsum("ij,jk,ik->i", J, cov, J))
        return np.exp(lf), np.exp(lf) * sl
    rel = f / np.exp(coef[0] + coef[1] * p) - 1
    return dict(name="loglinear", formula="f = exp(a + b p)",
                params=dict(a=float(coef[0]), b=float(coef[1]),
                            octaves_over_full_range=float(coef[1] * 255 / np.log(2))),
                chi2_reduced=chi2, residual_rms=float(np.sqrt(np.mean(rel ** 2))),
                residual_max=float(np.max(np.abs(rel)))), predict


def fit_quant(p, f, s):
    def chi2_grid(ks, cs):
        K, C = np.meshgrid(ks, cs, indexing="ij")
        m = _quant(p[None, None, :], K[..., None], C[..., None])
        return np.sum(((f - m) / s) ** 2, axis=-1), K, C
    # coarse grid, then a fine grid around the best point
    X, K, C = chi2_grid(np.arange(6, 18.001, 0.05), np.arange(-0.6, 0.601, 0.02))
    i = np.unravel_index(np.argmin(X), X.shape)
    k0, c0 = K[i], C[i]
    X, K, C = chi2_grid(np.arange(k0 - 0.1, k0 + 0.1001, 0.002), np.arange(c0 - 0.04, c0 + 0.0401, 0.001))
    i = np.unravel_index(np.argmin(X), X.shape)
    k, c = float(K[i]), float(C[i])
    dof = max(len(p) - 2, 1)
    chi2 = float(X[i] / dof)
    # parameter sets compatible with the data (delta chi2 <= 1, scaled by the reduced chi2)
    ok = X <= X[i] + max(chi2, 1.0)
    Ks, Cs = K[ok], C[ok]
    if len(Ks) > 400:
        sel = np.linspace(0, len(Ks) - 1, 400).astype(int)
        Ks, Cs = Ks[sel], Cs[sel]

    def predict(pq):
        pq = np.atleast_1d(np.asarray(pq, dtype=float))
        best = _quant(pq, k, c)
        alt = _quant(pq[None, :], Ks[:, None], Cs[:, None])
        return best, 0.5 * (alt.max(axis=0) - alt.min(axis=0))
    rel = f / _quant(p, k, c) - 1
    return dict(name="quant12", formula="f = max(round(4096 * 2^(k (p - 255)/255 + c)), 1) / 4096",
                params=dict(k=k, c=c), chi2_reduced=chi2,
                residual_rms=float(np.sqrt(np.mean(rel ** 2))),
                residual_max=float(np.max(np.abs(rel)))), predict


def fit_models(points, max_rel_sigma=0.05):
    """points: merged exp curve [{p, f, sigma, valid}]. Returns (info, {name: predict}, chosen name)"""
    use = [q for q in points if q["valid"] and q["p"] > 0 and q["sigma"] / q["f"] < max_rel_sigma]
    if len(use) < 5:
        return None, {}, None
    p = np.array([q["p"] for q in use], dtype=float)
    f = np.array([q["f"] for q in use])
    s = np.array([q["sigma"] for q in use])
    models, preds = [], {}
    for fit in (fit_loglinear, fit_quant):
        info, pred = fit(p, f, s)
        models.append(info)
        preds[info["name"]] = pred
    chosen = min(models, key=lambda m: m["chi2_reduced"])["name"]
    return dict(models=models, chosen=chosen, fit_range=[int(p.min()), int(p.max())], n_points=len(p)), \
        preds, chosen
