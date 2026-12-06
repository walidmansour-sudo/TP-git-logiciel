"""Interface Streamlit (style conversation) : on pose une question en français, le système répond avec
le résultat, la requête SQL générée, un graphique éventuel et l'historique des corrections.
Lancement :  python -m streamlit run app.py"""
import json
import os
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from db import extract_schema, get_connection
from examples import select_examples
from executor import run_query, same_result
from generator import MODEL, active_model_name, provider
from pipeline import solve

HERE = Path(__file__).parent
st.set_page_config(page_title="Text-to-SQL Chinook", page_icon="🎵", layout="centered")

try:  # en ligne : la clé de l'API est dans les « Secrets » de Streamlit (jamais dans le code)
    for _k in ("GROQ_API_KEY", "GROQ_MODEL"):
        if _k in st.secrets:
            os.environ.setdefault(_k, str(st.secrets[_k]))
except Exception:
    pass  # en local, il n'y a pas de fichier de secrets
CLOUD = provider() == "groq"
MAX_QUESTIONS = 15  # limite par visiteur en ligne, pour protéger le quota gratuit
SUGGESTIONS = [
    "Combien d'artistes y a-t-il dans la base ?",
    "Quels sont les 5 clients qui ont le plus dépensé ?",
    "Combien de pistes y a-t-il par genre ?",
    "Quels artistes ont au moins 5 albums, et combien ?",
]


@st.cache_data
def get_schema() -> str:
    return extract_schema(get_connection())


@st.cache_data
def get_questions() -> list:
    p = HERE / "questions.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def ask(question: str):
    st.session_state["queued"] = question


def clear_chat():
    st.session_state["messages"] = []


st.session_state.setdefault("messages", [])


# ---------------------------------------------------------------- barre latérale
with st.sidebar:
    st.header("Paramètres")
    if CLOUD:
        model = None
        st.info(f"Modèle : {active_model_name()} (service en ligne)")
    else:
        model = st.text_input("Modèle ollama", MODEL)
    use_examples = st.checkbox("Ajouter des exemples au prompt (les plus proches de la question)", value=True)
    retries = st.slider("Corrections automatiques (max)", 0, 2, 2)

    st.divider()
    st.subheader("Questions de test")
    questions = get_questions()
    chosen = st.selectbox("Choisir une question", [""] + [q["question"] for q in questions], label_visibility="collapsed")
    st.button("Poser cette question", disabled=not chosen, on_click=ask, args=(chosen,), width="stretch")
    st.button("Effacer la conversation", on_click=clear_chat, width="stretch")

    with st.expander("Résultats de l'évaluation"):
        labels = {"zero_shot": "Sans exemples", "zero_shot_correction": "Sans exemples + correction",
                  "few_shot": "3 exemples", "few_shot_correction": "3 exemples + correction"}
        rows = []
        for key, label in labels.items():
            p = HERE / f"results_{key}.json"
            if p.exists():
                r = pd.DataFrame(json.loads(p.read_text(encoding="utf-8")))
                r["ok"] = r["statut"] == "correct"
                rows.append({"Configuration": label, "Total": f"{int(r.ok.sum())}/{len(r)}"})
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            if (HERE / "comparaison.png").exists():
                st.image(str(HERE / "comparaison.png"))
        else:
            st.caption("Lance `python evaluate.py --config all` puis `python report.py`.")
    st.caption("Base ouverte en lecture seule : seules les requêtes SELECT sont exécutées.")


# ---------------------------------------------------------------- affichage d'une réponse
def render_answer(d: dict):
    if d.get("off_topic"):
        st.info("Cette question n'a pas de rapport avec la base Chinook (artistes, albums, pistes, clients, "
                "factures, employés...), donc je ne génère pas de requête SQL. Reformule-la ou essaie une "
                "des questions suggérées.")
    elif d["sql"] is None:
        st.warning("Je n'ai pas pu produire une requête de lecture (SELECT) valide pour cette demande. "
                   f"Détail : {d['error']}")
    elif d["error"]:
        st.error(f"La requête a échoué après {d['attempts']} tentative(s) : {d['error'][:300]}")
    else:
        df = d["df"]
        st.markdown(f"Voici le résultat : **{len(df)} ligne{'s' if len(df) > 1 else ''}**.")
        st.dataframe(df, width="stretch", hide_index=True)

    notes = [f"{d['seconds']:.1f} s", f"{d['attempts']} tentative{'s' if d['attempts'] > 1 else ''}"]
    if d.get("ref_match") is True:
        notes.append("✅ identique à la référence")
    elif d.get("ref_match") is False:
        notes.append("❌ différent de la référence")
    st.caption(" · ".join(notes))

    if d["sql"]:
        with st.expander("Requête SQL générée"):
            st.code(d["sql"], language="sql")
    df = d["df"]
    if df is not None and len(df.columns) >= 2 and 1 < len(df) <= 40:
        num_cols = [c for c in df.columns[1:] if pd.api.types.is_numeric_dtype(df[c])]
        if num_cols:
            try:
                import matplotlib.pyplot as plt
                with st.expander("Graphique"):
                    fig, ax = plt.subplots(figsize=(7, 3.5))
                    df.plot.bar(x=df.columns[0], y=num_cols[0], ax=ax, legend=False)
                    ax.set_ylabel(num_cols[0])
                    plt.xticks(rotation=45, ha="right")
                    fig.tight_layout()
                    st.pyplot(fig)
                    plt.close(fig)
            except Exception:
                pass  # pas de graphique plutôt qu'une erreur (ex : colonnes en double)
    if d["attempts"] > 1:
        with st.expander("Historique des corrections"):
            for h in d["history"]:
                st.markdown(f"**Tentative {h['attempt']}** : {'✅ OK' if not h['error'] else '❌ ' + h['error'][:200]}")
                st.code(h["sql"] or "", language="sql")


# ---------------------------------------------------------------- conversation
st.title("🎵 Interroger la base Chinook")
st.caption("Pose une question en français, je génère la requête SQL et j'affiche le résultat.")

prompt = st.chat_input("Pose ta question sur la base Chinook…")
prompt = prompt or st.session_state.pop("queued", None)

if not st.session_state["messages"] and not prompt:
    with st.chat_message("assistant"):
        st.markdown("Bonjour ! Chinook est la base d'un magasin de musique (artistes, albums, pistes, clients, factures). "
                    "Pose-moi une question, ou essaie l'une de celles-ci :")
        for s in SUGGESTIONS:
            st.button(s, on_click=ask, args=(s,), key=f"sg_{s}", width="stretch")

for m in st.session_state["messages"]:
    with st.chat_message(m["role"]):
        if m["role"] == "user":
            st.markdown(m["content"])
        else:
            render_answer(m["data"])

if prompt:
    prompt = prompt.strip()
    st.session_state["messages"].append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        if CLOUD and st.session_state.get("n_questions", 0) >= MAX_QUESTIONS:
            st.warning(f"Limite de {MAX_QUESTIONS} questions atteinte pour cette session. Recharge la page pour continuer.")
            st.stop()
        st.session_state["n_questions"] = st.session_state.get("n_questions", 0) + 1
        conn = get_connection()
        start = time.time()
        try:
            with st.spinner("Je génère la requête…"):
                res = solve(prompt, get_schema(), conn, None, select_examples(prompt) if use_examples else None, retries, model)
        except Exception as e:
            if CLOUD:
                st.error(f"Le service de génération n'a pas répondu : {e}\n\nRéessaie dans une minute (quota gratuit partagé).")
            else:
                st.error(f"Impossible de joindre ollama ou le modèle « {model} » : {e}\n\n"
                         "Vérifie que ollama est lancé et que le modèle est installé (`ollama list`).")
            st.session_state["messages"].pop()   # la question sans réponse n'est pas gardée
            st.stop()
        res["seconds"] = time.time() - start
        res["ref_match"] = None
        ref = next((q for q in questions if q["question"] == prompt), None)
        if ref and res["df"] is not None:
            ref_df, _ = run_query(conn, ref["sql_ref"])
            res["ref_match"] = same_result(res["df"], ref_df)
        st.session_state["messages"].append({"role": "assistant", "data": res})
        render_answer(res)