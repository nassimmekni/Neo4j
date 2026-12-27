import os

import altair as alt
import pandas as pd
import streamlit as st
from neo4j import GraphDatabase

from solver import A, B, V_REF, fuel, solve, v_eco

ROUTE, SHIP = "BCN-PMI", "Alizé"

Q_LEGS = """
MATCH (s:Ship {name:$ship})-[:PERFORMS]->(r:Route {id:$route})-[:HAS_LEG]->(l:Leg)
MATCH (l)-[:DEPARTS_FROM]->(d:Port)
MATCH (l)-[:ARRIVES_AT]->(a:Port)
MATCH (l)-[:CROSSES]->(w:WeatherZone)
OPTIONAL MATCH (l)-[:CROSSES]->(:Zone)-[:SUBJECT_TO]->(g:Regulation)-[:APPLIES_TO]->(s)
WITH s, r, l, d, a, w, collect(DISTINCT g.fuel_sulfur_max) AS sulfur_limits, collect(DISTINCT g.type) AS regs
RETURN l.name AS leg, l.distance_nm AS distance_nm, w.hs AS hs,
       d.name AS depart, a.name AS arrivee, d.lat AS dlat, d.lon AS dlon, a.lat AS alat, a.lon AS alon,
       sulfur_limits, regs, s.fuel_sulfur_pct AS ship_sulfur, s.max_speed_kn AS max_speed,
       s.loa AS loa, s.draft AS draft, a.max_loa AS max_loa, a.max_draft AS max_draft,
       r.departure_utc_hour AS dep_hour, r.deadline_utc_hour AS deadline_hour
ORDER BY l.distance_nm
"""
Q_GRAPH = """
MATCH (a)-[r]->(b)
RETURN labels(a)[0] AS la, coalesce(a.name, a.id) AS na, type(r) AS rel,
       labels(b)[0] AS lb, coalesce(b.name, b.id) AS nb
"""

st.set_page_config(page_title="Cap sur Palma", page_icon="⚓", layout="wide")


def secret(key):
    try:
        return st.secrets[key]
    except Exception:
        return os.getenv(key)


@st.cache_resource
def driver():
    d = GraphDatabase.driver(secret("NEO4J_URI"), auth=(secret("NEO4J_USER"), secret("NEO4J_PASSWORD")))
    d.verify_connectivity()
    return d


@st.cache_data(ttl=300, show_spinner="Lecture du graphe Neo4j…")
def query(q, **params):
    with driver().session() as s:
        return s.run(q, **params).data()


st.title("⚓ Cap sur Palma")
st.caption("Aide à la décision de vitesse d'un paquebot fictif, Barcelone → Palma. Graphe Neo4j + optimisation. "
           "Prototype pédagogique sur données simulées, non destiné à la conduite d'un navire.")

try:
    rows = query(Q_LEGS, ship=SHIP, route=ROUTE)
except Exception as e:
    st.error("Connexion à Neo4j impossible. Vérifiez les secrets (NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD) "
             "et que l'instance Aura est en état Running.")
    st.exception(e)
    st.stop()
if not rows:
    st.warning("Le graphe est vide : exécutez import.cypher dans Aura.")
    st.stop()

r0 = rows[0]
legs = []
for r in rows:
    port_ok = not ((r["loa"] and r["max_loa"] and r["loa"] > r["max_loa"])
                   or (r["draft"] and r["max_draft"] and r["draft"] > r["max_draft"]))
    legs.append({"leg": r["leg"], "distance_nm": r["distance_nm"], "hs": r["hs"],
                 "sulfur_max": min(r["sulfur_limits"]) if r["sulfur_limits"] else None, "port_ok": port_ok})

with st.sidebar:
    st.header("Contraintes")
    speeds = st.multiselect("Vitesses proposées (nœuds)", [12, 14, 16, 18, 20, 22], default=[14, 16, 20])
    deadline = st.slider("Échéance d'arrivée (h UTC, lendemain)", 5.0, 10.0, float(r0["deadline_hour"]), 0.25)
    hs_max = st.slider("Houle maximale acceptée Hs (m)", 0.5, 3.0, 2.0, 0.1)
    vmax = st.slider("Vitesse maximale du navire (nd)", 14.0, 26.0, float(r0["max_speed"] or 22), 0.5)
    sulfur = st.selectbox("Soufre du carburant embarqué (% m/m)", [0.10, 0.50, 3.50],
                          index=0, help="La règle ECA (0,10 %) vient du graphe.")
    continuous = st.checkbox("Ajouter la vitesse optimale continue", value=False)
    st.caption(f"Départ {r0['depart']} à {r0['dep_hour']} h UTC.")

avail = (deadline - r0["dep_hour"]) % 24
res = solve(legs, speeds, avail, r0["dep_hour"], hs_max, vmax, sulfur, continuous)
df = pd.DataFrame(res)
df["Statut"] = df["Décision"].map(lambda d: d if d in ("Minimum", "Admissible") else "Refusé")
best = df[df["Décision"] == "Minimum"]

tab1, tab2, tab3 = st.tabs(["Décision", "Graphe de connaissances", "Requêtes Cypher"])

with tab1:
    if best.empty:
        st.warning("Aucune option admissible. Relâchez l'échéance, le plafond de houle ou ajoutez des vitesses.")
    else:
        b = best.iloc[0]
        same = df[(df["Route"] == b["Route"]) & (df["Statut"].isin(["Admissible", "Minimum"]))]
        ref = same.loc[same["Vitesse (nd)"].idxmax()]
        gain = ref["Carburant (t)"] - b["Carburant (t)"]
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Option retenue", b["Option"])
        c2.metric("Carburant", f"{b['Carburant (t)']:.2f} t", f"{-gain:.2f} t vs {ref['Vitesse (nd)']:g} nd" if gain > 0 else None,
                  delta_color="inverse")
        c3.metric("Arrivée UTC", b["Arrivée UTC"], f"marge {b['Marge (min)']} min", delta_color="off")
        c4.metric("CO₂", f"{b['CO₂ (t)']:.2f} t")
        if gain > 0:
            st.success(f"Économie modélisée : {gain:.2f} t ({gain / ref['Carburant (t)']:.1%}) par rapport à "
                       f"{ref['Vitesse (nd)']:g} nœuds sur la même route. Valable pour ce navire, cette route et ce modèle.")
    st.dataframe(df.drop(columns=["Route", "Statut", "Vitesse (nd)"]), use_container_width=True, hide_index=True)
    colors = alt.Scale(domain=["Minimum", "Admissible", "Refusé"], range=["#2A7F8E", "#1F2F4D", "#C8742E"])
    st.altair_chart(alt.Chart(df).mark_bar().encode(
        x=alt.X("Option:N", sort=None, title=None, axis=alt.Axis(labelAngle=-30)),
        y=alt.Y("Carburant (t):Q"), color=alt.Color("Statut:N", scale=colors),
        tooltip=["Option", "Carburant (t)", "Arrivée UTC", "Décision"]).properties(height=300),
        use_container_width=True)
    vs = pd.DataFrame([{"v": v / 4, "Route": lg["leg"], "Carburant (t)": fuel(lg["distance_nm"], v / 4)}
                       for lg in legs for v in range(32, int(vmax * 4) + 1)])
    vmin = pd.DataFrame([{"Route": lg["leg"], "v": lg["distance_nm"] / avail} for lg in legs])
    curve = alt.Chart(vs).mark_line().encode(x=alt.X("v:Q", title="Vitesse (nd)"), y="Carburant (t):Q", color="Route:N")
    rule = alt.Chart(vmin).mark_rule(strokeDash=[5, 4]).encode(x="v:Q", color="Route:N")
    st.altair_chart((curve + rule).properties(height=260), use_container_width=True)
    st.caption(f"Carburant en fonction de la vitesse ; pointillés : vitesse minimale pour respecter l'échéance. "
               f"Le minimum théorique de F se situe à {v_eco():.1f} nd, au-dessus duquel F croît avec la vitesse. "
               f"Modèle : F = T × [{A:.2f} + {B:.2f} × (v/{V_REF:g})³].")
    st.map(pd.DataFrame({"lat": [r0["dlat"], r0["alat"]], "lon": [r0["dlon"], r0["alon"]]}), zoom=6)

with tab2:
    edges = query(Q_GRAPH)
    pal = {"Ship": "#1F2F4D", "Route": "#1F2F4D", "Leg": "#1F2F4D", "Port": "#1F2F4D",
           "WeatherZone": "#2A7F8E", "Zone": "#2A7F8E", "Regulation": "#A85A1F"}
    nodes, lines = set(), []
    for e in edges:
        for lab, nm in ((e["la"], e["na"]), (e["lb"], e["nb"])):
            nodes.add((lab, nm))
        lines.append(f'"{e["la"]}:{e["na"]}" -> "{e["lb"]}:{e["nb"]}" [label="{e["rel"]}"];')
    dot = ('digraph G { rankdir=LR; node [shape=box, style="rounded,filled", fontcolor=white, fontname="Helvetica"]; '
           'edge [fontsize=9, fontname="Helvetica"]; '
           + " ".join(f'"{l}:{n}" [label="{l}\\n{n}", fillcolor="{pal.get(l, "#555555")}"];' for l, n in sorted(nodes))
           + " ".join(lines) + " }")
    st.graphviz_chart(dot, use_container_width=True)
    st.caption("Graphe lu en direct dans Neo4j. Modifiez une règle ou une zone dans Aura : la décision se recalcule sans toucher au code.")

with tab3:
    st.markdown("**Contraintes applicables au navire sur la route** (alimente le solveur)")
    st.code(Q_LEGS, language="cypher")
    st.markdown("**Graphe affiché**")
    st.code(Q_GRAPH, language="cypher")
