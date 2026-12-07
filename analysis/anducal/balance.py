"""Colour balance of the aux LEDs (native aux run, section "aux-balance").

The section repeats red alone, green alone, blue alone, white (all three) and dark, 6 times, in two
blocks, each within one exposure group:
  balance-max:  30 mA range, CUR 15 : 4 : 5 (the stock white balance; also the stock per-colour current
                limits: red 30 mA, green 8 mA, blue 10 mA),
  balance-5ma:  5 mA range, CUR 15 each (all three LEDs at the same current).
The recording is raw: r, g, b = the camera's RAW channel means (black-level corrected, divided by
exposure x ISO / 100), i.e. linear camera-native RGB.

Camera RGB -> CIE XYZ, DNG style, from the camera's own calibration ("cameraFacts" in the recording or
run.json: SENSOR_FORWARD_MATRIX1/2, SENSOR_COLOR_TRANSFORM1/2, SENSOR_CALIBRATION_TRANSFORM1/2,
SENSOR_REFERENCE_ILLUMINANT1/2):
  camera -> XYZ(D50) = FM . diag(1 / (CM . XYZ_white)) . inverse(CC)      (DNG: AB = identity)
  XYZ = Bradford(D50 -> D65) . camera -> XYZ(D50) . camera_rgb
with the calibration set whose reference illuminant is closest to D65 (the matrices are fitted for
broadband reflectances under that illuminant; for narrowband LEDs they are not exact). As an indication
of the matrix error, the chromaticities are also computed with the inverse colour matrices
(XYZ -> camera, unadapted) of both sets; the largest difference is reported (0 for a colorimetric
camera). XYZ are relative:
Y = 1 for the stock white (balance-max). Without cameraFacts only the camera RGB results are given.

Caveats (repeated in the report): a phone camera is not colorimetric (its spectral sensitivities are not
a linear combination of the CIE colour matching functions), so chromaticities of narrowband LEDs can
be off by several 0.01 in x, y; white paper with optical brighteners fluoresces under blue light (use a
card without brighteners); the card's own colour and stray light enter the result.
"""

import re

import numpy as np

from .io import DARK
from .segment import segment
from .timing import find_timing

# EXIF / DNG LightSource codes -> CCT (K), and names
ILLUMINANTS = {1: ("daylight", 5500), 2: ("fluorescent", 4200), 3: ("tungsten", 2856), 4: ("flash", 5500),
               9: ("fine weather", 5500), 10: ("cloudy weather", 6500), 11: ("shade", 7500),
               12: ("daylight fluorescent", 6430), 13: ("day white fluorescent", 5000),
               14: ("cool white fluorescent", 4150), 15: ("white fluorescent", 3450), 17: ("standard A", 2856),
               18: ("standard B", 4874), 19: ("standard C", 6774), 20: ("D55", 5503), 21: ("D65", 6504),
               22: ("D75", 7504), 23: ("D50", 5003), 24: ("ISO studio tungsten", 3200)}
WHITE_XY = {"D65": (0.31271, 0.32902), "D50": (0.34567, 0.35850), "A": (0.44757, 0.40745)}
BRADFORD = np.array([[0.8951, 0.2664, -0.1614], [-0.7502, 1.7135, 0.0367], [0.0389, -0.0685, 1.0296]])
STOCK_LIMITS_MA = {"r": 30.0, "g": 8.0, "b": 10.0}       # stock per-colour current limits (30 mA range)
TARGETS = {"D65": WHITE_XY["D65"]}                        # + "5000 K" (Planckian), see targets()
DUV_OK = 0.005                                            # "close enough" white for the brightest choice


# ---------------- colour science helpers ----------------

def xy_to_XYZ(x, y, Y=1.0):
    return np.array([x * Y / y, Y, (1 - x - y) * Y / y])


def XYZ_to_xy(X):
    s = float(np.sum(X))
    return (float(X[0] / s), float(X[1] / s)) if s > 0 else (np.nan, np.nan)


def uv1976(x, y):
    d = -2 * x + 12 * y + 3
    return 4 * x / d, 9 * y / d


def uv1960(x, y):
    d = -2 * x + 12 * y + 3
    return 4 * x / d, 6 * y / d


def planck_xy(T):
    """CIE 1931 xy of the Planckian locus (Kang et al. 2002, 1667 .. 25000 K)"""
    T = float(T)
    if T <= 4000:
        x = -0.2661239e9 / T ** 3 - 0.2343589e6 / T ** 2 + 0.8776956e3 / T + 0.179910
    else:
        x = -3.0258469e9 / T ** 3 + 2.1070379e6 / T ** 2 + 0.2226347e3 / T + 0.240390
    if T <= 2222:
        y = -1.1063814 * x ** 3 - 1.34811020 * x ** 2 + 2.18555832 * x - 0.20219683
    elif T <= 4000:
        y = -0.9549476 * x ** 3 - 1.37418593 * x ** 2 + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x ** 3 - 5.87338670 * x ** 2 + 3.75112997 * x - 0.37001483
    return x, y


def cct_duv(x, y):
    """correlated colour temperature (K) and Duv (CIE 1960 uv distance to the Planckian locus, + above)
    by a search along the locus (1667 .. 25000 K)"""
    u, v = uv1960(x, y)
    Ts = np.geomspace(1667, 25000, 2000)
    pts = np.array([uv1960(*planck_xy(T)) for T in Ts])
    d = np.hypot(pts[:, 0] - u, pts[:, 1] - v)
    j = int(np.argmin(d))
    lo, hi = max(j - 1, 0), min(j + 1, len(Ts) - 1)
    Tf = np.geomspace(Ts[lo], Ts[hi], 400)
    pf = np.array([uv1960(*planck_xy(T)) for T in Tf])
    df = np.hypot(pf[:, 0] - u, pf[:, 1] - v)
    k = int(np.argmin(df))
    sign = 1.0 if v > pf[k, 1] else -1.0
    return float(Tf[k]), float(sign * df[k])


def bradford(src_xy, dst_xy):
    """chromatic adaptation XYZ(src white) -> XYZ(dst white)"""
    ws, wd = BRADFORD @ xy_to_XYZ(*src_xy), BRADFORD @ xy_to_XYZ(*dst_xy)
    return np.linalg.inv(BRADFORD) @ np.diag(wd / ws) @ BRADFORD


def targets():
    return {"D65": WHITE_XY["D65"], "5000 K": planck_xy(5000.0)}


# ---------------- camera facts ----------------

def _key(k):
    k = re.sub(r"[^a-z0-9]", "", str(k).lower())
    for pre in ("androidsensor", "sensor"):
        if k.startswith(pre):
            k = k[len(pre):]
    return k


def _matrix(v):
    """3x3 from a flat list of 9 numbers, nested 3x3 lists, 9 [num, den] pairs or "num/den" strings"""
    if v is None:
        return None
    a = v.get("values") or v.get("matrix") or v.get("elements") if isinstance(v, dict) else v
    if isinstance(a, (list, tuple)) and len(a) == 9 and all(isinstance(x, (list, tuple)) and len(x) == 2 for x in a):
        flat = [x[0] / x[1] if x[1] else np.nan for x in a]
    else:
        flat = []

        def plain(x):
            if isinstance(x, (list, tuple)):
                for y in x:
                    plain(y)
            elif isinstance(x, str) and "/" in x:
                n, d = x.split("/")
                flat.append(float(n) / float(d))
            else:
                flat.append(float(x))
        plain(a)
    if len(flat) != 9:
        return None
    return np.array(flat, dtype=float).reshape(3, 3)


def _illuminant(v):
    """(name, CCT, code) from a LightSource code or a name ("D65", "STANDARD_A", ...)"""
    if v is None:
        return None
    if isinstance(v, dict):
        v = v.get("code", v.get("name"))
    try:
        code = int(v)
        name, cct = ILLUMINANTS.get(code, (f"code {code}", None))
        return name, cct, code
    except (TypeError, ValueError):
        s = str(v).upper().replace("STANDARD_", "").replace("STANDARD ", "").strip()
        for code, (name, cct) in ILLUMINANTS.items():
            if name.upper().replace("STANDARD ", "") == s or name.upper() == s:
                return name, cct, code
        return str(v), None, None


def camera_sets(facts):
    """the DNG calibration sets {1: {fm, cm, cc, illuminant}, 2: ...} from cameraFacts"""
    if not isinstance(facts, dict):
        return {}
    k = {_key(a): b for a, b in facts.items()}
    out = {}
    for i in (1, 2):
        fm = _matrix(k.get(f"forwardmatrix{i}"))
        cm = _matrix(k.get(f"colortransform{i}") or k.get(f"colormatrix{i}"))
        cc = _matrix(k.get(f"calibrationtransform{i}")) if k.get(f"calibrationtransform{i}") is not None else None
        ill = _illuminant(k.get(f"referenceilluminant{i}"))
        if fm is None or cm is None:
            continue
        out[i] = dict(fm=fm, cm=cm, cc=cc if cc is not None else np.eye(3), illuminant=ill)
    return out


def camera_to_xyz(cs):
    """3x3 camera RGB -> XYZ (D65-relative, Bradford-adapted from the DNG D50 connection space)"""
    w65 = xy_to_XYZ(*WHITE_XY["D65"])
    ref_neutral = cs["cm"] @ w65
    d = np.diag(1.0 / ref_neutral)
    to_d50 = cs["fm"] @ d @ np.linalg.inv(cs["cc"])
    return bradford(WHITE_XY["D50"], WHITE_XY["D65"]) @ to_d50


def choose_set(sets):
    """the calibration set closest to D65 (by CCT), and the other one"""
    if not sets:
        return None, None
    order = sorted(sets, key=lambda i: abs(((sets[i]["illuminant"] or (None, None))[1] or 6504) - 6504))
    return order[0], (order[1] if len(order) > 1 else None)


# ---------------- the measurement ----------------

def is_balance_section(seq):
    return any(s["block"].startswith("balance-") for s in seq["steps"])


def _led_of(step):
    on = [i for i, c in enumerate(step.get("cur") or []) if c > 0 and (step.get("pwm") or [0, 0, 0])[i] > 0]
    if len(on) == 1:
        return "rgb"[on[0]]
    if len(on) == 3:
        return "white"
    return None


def measure_blocks(seq, stats):
    """{block: {led: dict(rgb, sigma, n, cur, imax)}} from the per-channel step statistics (dark level
    subtracted): the mean over the repetitions, sigma from their scatter"""
    steps = seq["steps"]
    out = {}
    for i, st in enumerate(steps):
        if not st["block"].startswith("balance-") or st["kind"] == DARK:
            continue
        led = _led_of(st)
        if led is None:
            continue
        b = out.setdefault(st["block"], {}).setdefault(led, dict(vals=[], cur=st["cur"], imax=st["imax"],
                                                                 pwm=st["pwm"], sat=[]))
        b["vals"].append([stats[c]["signal"][i] for c in "rgb"])
        b["sat"].append(max(stats[c]["saturated"][i] for c in "rgb"))
    for blk in out.values():
        for led, b in blk.items():
            v = np.array(b.pop("vals"), dtype=float)
            ok = np.all(np.isfinite(v), axis=1)
            v = v[ok]
            b["n"] = int(len(v))
            b["rgb"] = v.mean(axis=0) if len(v) else np.full(3, np.nan)
            b["sigma"] = (v.std(axis=0, ddof=1) / np.sqrt(len(v))) if len(v) > 1 else np.full(3, np.nan)
            b["saturated"] = bool(any(b.pop("sat")))
    return out


def _xyz_result(rgb, sig, M, Yref, M_alt=None, ndraw=300, rng=None):
    X = M @ rgb / Yref
    x, y = XYZ_to_xy(X)
    rng = rng or np.random.default_rng(0)
    d = rng.normal(0, 1, (ndraw, 3)) * np.nan_to_num(sig) + rgb
    xy = np.array([XYZ_to_xy(M @ r) for r in d])
    sY = np.sqrt(np.sum((M[1] * np.nan_to_num(sig)) ** 2)) / Yref
    r = dict(XYZ=X.tolist(), x=x, y=y, Y=float(X[1]), sigma_x=float(np.nanstd(xy[:, 0])),
             sigma_y=float(np.nanstd(xy[:, 1])), sigma_Y=float(sY))
    if M_alt:
        alts = [XYZ_to_xy(Ma @ rgb) for Ma in M_alt]
        d = [float(np.hypot(xa - x, ya - y)) for xa, ya in alts]
        r["other_matrix"] = dict(xy=[list(a) for a in alts], dxy=max(d))
    return r


def weights_search(XYZmax, lim, target_xy):
    """integer CUR weights c_i in 0..lim_i (light of each LED proportional to c_i / lim_i, measured at
    the limits): the closest to the target (CIE 1976 u'v') and the brightest within DUV_OK"""
    ut, vt = uv1976(*target_xy)
    rows = []
    for cr in range(lim[0] + 1):
        for cg in range(lim[1] + 1):
            for cb in range(lim[2] + 1):
                if cr + cg + cb == 0:
                    continue
                X = cr / lim[0] * XYZmax[0] + cg / lim[1] * XYZmax[1] + cb / lim[2] * XYZmax[2]
                x, y = XYZ_to_xy(X)
                u, v = uv1976(x, y)
                rows.append((float(np.hypot(u - ut, v - vt)), float(X[1]), (cr, cg, cb), x, y))
    best = min(rows, key=lambda r: (r[0], -r[1]))
    ok = [r for r in rows if r[0] <= DUV_OK]
    bright = max(ok, key=lambda r: r[1]) if ok else best

    def pack(r):
        cct, duv = cct_duv(r[3], r[4])
        return dict(cur=list(r[2]), duv=r[0], Y=r[1], x=r[3], y=r[4], cct=cct, duv_planck=duv)
    # exact: fractions w (of the limits) that hit the target, the brightest (max w_i = 1)
    A = np.array(XYZmax).T
    w = np.linalg.solve(A, xy_to_XYZ(*target_xy))
    exact = None
    if np.all(w > 0):
        w = w / w.max()
        exact = dict(fraction_of_limit=w.tolist(), cur=(w * np.array(lim)).tolist(), Y=float((A @ w)[1]),
                     pwm_at_limits=(255 * w).tolist())
    return dict(target=dict(x=target_xy[0], y=target_xy[1]), closest=pack(best), brightest_ok=pack(bright),
                tolerance_duv=DUV_OK, exact=exact,
                reachable=exact is not None)


def analyze_balance_section(rec, seq, facts=None, quadratic=True):
    model, timing = find_timing(rec, seq, quadratic=quadratic)
    warnings, notes = list(rec.warnings), list(rec.notes)
    if "warning" in timing:
        warnings.append(timing["warning"])
    stats = {c: segment(rec, seq, model, c) for c in "rgb"}
    blocks = measure_blocks(seq, stats)
    facts = facts if facts is not None else rec.raw.get("cameraFacts")
    sets = camera_sets(facts)
    i_use, i_alt = choose_set(sets)
    out = dict(label=rec.label, name=rec.name, section=seq["name"], timing=timing, warnings=warnings, notes=notes,
               camera_facts=bool(sets), blocks={})
    for blk, leds in blocks.items():
        if any(b["saturated"] for b in leds.values()):
            warnings.append(f"{blk}: saturated steps")
        out["blocks"][blk] = {led: dict(cur=b["cur"], imax=b["imax"], n=b["n"], rgb=b["rgb"].tolist(),
                                        sigma=b["sigma"].tolist(), saturated=b["saturated"])
                              for led, b in leds.items()}
    # additivity in camera RGB: white / (red + green + blue)
    for blk, leds in blocks.items():
        if all(k in leds for k in ("r", "g", "b", "white")):
            s = leds["r"]["rgb"] + leds["g"]["rgb"] + leds["b"]["rgb"]
            ss = np.sqrt(leds["r"]["sigma"] ** 2 + leds["g"]["sigma"] ** 2 + leds["b"]["sigma"] ** 2)
            ratio = leds["white"]["rgb"] / s
            rs = np.abs(ratio) * np.hypot(leds["white"]["sigma"] / leds["white"]["rgb"], ss / s)
            out["blocks"][blk]["_additivity_rgb"] = dict(ratio=ratio.tolist(), sigma=rs.tolist())
    if not sets:
        notes.append("no cameraFacts (forward / colour matrices) in the recording or run.json: camera RGB only")
        return out
    M = camera_to_xyz(sets[i_use])
    # the alternative: XYZ = inverse(CC . CM) . camera with the colour matrix (XYZ -> camera, no white
    # balance or adaptation) of each set; the largest chromaticity difference to the forward matrix
    # result indicates the matrix error for these lights (0 for a colorimetric camera)
    M_alts = [np.linalg.inv(sets[i]["cc"] @ sets[i]["cm"]) for i in sorted(sets)]
    ill = sets[i_use]["illuminant"]
    out["matrix"] = dict(set=i_use, illuminant=ill[0] if ill else None, cct=ill[1] if ill else None,
                         other=(sets[i_alt]["illuminant"][0] if i_alt is not None and sets[i_alt]["illuminant"] else None),
                         camera_to_xyz=M.tolist())
    ref = blocks.get("balance-max", {}).get("white") or next(iter(next(iter(blocks.values())).values()))
    Yref = float((M @ ref["rgb"])[1])
    col = {}
    for blk, leds in blocks.items():
        col[blk] = {}
        for led, b in leds.items():
            r = _xyz_result(b["rgb"], b["sigma"], M, Yref, M_alts)
            if led == "white":
                r["cct"], r["duv"] = cct_duv(r["x"], r["y"])
            col[blk][led] = r
        if all(k in leds for k in ("r", "g", "b", "white")):
            Ysum = sum(col[blk][k]["Y"] for k in "rgb")
            Xs = sum(np.array(col[blk][k]["XYZ"]) for k in "rgb")
            xs, ys = XYZ_to_xy(Xs)
            cct, duv = cct_duv(xs, ys)
            col[blk]["_additivity"] = dict(Y_white_over_sum=float(col[blk]["white"]["Y"] / Ysum),
                                           sum_x=xs, sum_y=ys, dxy=float(np.hypot(xs - col[blk]["white"]["x"],
                                                                                   ys - col[blk]["white"]["y"])),
                                           sum_cct=cct)
    out["colour"] = col
    # recommendations from the stock-current block (30 mA range, CUR at the per-colour limits)
    mx = blocks.get("balance-max")
    if mx and all(k in mx for k in "rgb"):
        cur = [mx[k]["cur"]["rgb".index(k)] for k in "rgb"]
        imax = mx["r"]["imax"]
        lim = [int(min(15, np.floor(15 * STOCK_LIMITS_MA[k] / imax + 1e-9))) for k in "rgb"]
        XYZ_at_cur = [np.array(col["balance-max"][k]["XYZ"]) for k in "rgb"]
        XYZ_lim = [X * l / c for X, l, c in zip(XYZ_at_cur, lim, cur)]       # (CUR linear: A5)
        rec_ = dict(limits_cur=lim, limits_ma=[STOCK_LIMITS_MA[k] for k in "rgb"], imax=imax,
                    measured_cur=cur, targets={})
        for name, txy in targets().items():
            rec_["targets"][name] = weights_search(XYZ_lim, lim, txy)
        # equal luminance of the colours (HSV hues with the same Y): factors on the limits
        Yl = np.array([X[1] for X in XYZ_lim])
        k = Yl.min() / Yl
        ci = [int(max(1, round(l * f))) for l, f in zip(lim, k)]
        Yi = [Yl[j] * ci[j] / lim[j] for j in range(3)]
        rec_["equal_luminance"] = dict(Y_at_limits=Yl.tolist(), factor=k.tolist(), cur_exact=(k * np.array(lim)).tolist(),
                                       cur=ci, Y_with_cur=[float(y) for y in Yi],
                                       spread=float(max(Yi) / min(Yi) - 1), pwm_at_limits=(255 * k).tolist())
        w = col["balance-max"].get("white")
        if w:
            rec_["stock"] = dict(cur=cur, x=w["x"], y=w["y"], cct=w["cct"], duv=w["duv"],
                                 duv_to_d65=float(np.hypot(*(np.array(uv1976(w["x"], w["y"])) -
                                                             np.array(uv1976(*WHITE_XY["D65"]))))))
        out["recommendation"] = rec_
    return out
