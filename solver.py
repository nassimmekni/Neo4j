"""Modele d'optimisation (pur Python, sans Neo4j) : decision par couple route-vitesse."""
import math

A, B, V_REF, CO2_PER_T = 0.60, 3.20, 18.0, 3.114   # F = T x [A + B (v/V_REF)^3], T en h, F en t


def fuel(distance_nm, v):
    return distance_nm / v * (A + B * (v / V_REF) ** 3)


def v_eco():
    """Vitesse minimisant F pour une distance donnee (dF/dv = 0)."""
    return (A * V_REF ** 3 / (2 * B)) ** (1 / 3)


def _hm(minutes):
    h, m = divmod(int(minutes), 60)
    return h, m


def solve(legs, speeds, avail_h, dep_hour, hs_max, vmax, ship_sulfur, continuous=False):
    """legs : liste de dict {leg, distance_nm, hs, sulfur_max, port_ok}. Retourne la liste des options."""
    rows = []
    for leg in legs:
        d = leg["distance_nm"]
        options = [(float(v), "") for v in speeds]
        if continuous:
            options.append((round(max(d / avail_h, v_eco()), 2), " (optimale)"))
        for v, tag in options:
            t = d / v
            f = fuel(d, v)
            reasons = []
            if leg["hs"] > hs_max + 1e-9:
                reasons.append("Houle > plafond")
            if t > avail_h + 1e-9:
                reasons.append("Trop tard")
            if leg["sulfur_max"] is not None and ship_sulfur > leg["sulfur_max"] + 1e-9:
                reasons.append("Carburant non conforme")
            if not leg["port_ok"]:
                reasons.append("Port incompatible")
            if v > vmax + 1e-9:
                reasons.append("Vitesse > vmax navire")
            tmin = math.floor(t * 60 + 0.5)
            amin = dep_hour * 60 + tmin
            rows.append({
                "Route": leg["leg"], "Vitesse (nd)": v, "Option": f"{leg['leg']} · {v:g} nd{tag}",
                "Traversée": "%d h %02d" % _hm(tmin), "Arrivée UTC": "%02d h %02d" % _hm(amin % 1440),
                "Marge (min)": round((avail_h - t) * 60), "Carburant (t)": round(f, 2),
                "CO₂ (t)": round(f * CO2_PER_T, 2), "Hs (m)": leg["hs"],
                "Décision": "Admissible" if not reasons else " ; ".join(reasons),
            })
    ok = [r for r in rows if r["Décision"] == "Admissible"]
    if ok:
        best = min(ok, key=lambda r: r["Carburant (t)"])
        best["Décision"] = "Minimum"
    return rows
