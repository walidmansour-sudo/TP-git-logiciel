"""Étapes 4 à 6 : évaluation sur les 40 questions, dans 4 configurations :
    zero_shot            prompt avec schéma seul, sans correction
    zero_shot_correction schéma seul + boucle de correction (mesure l'effet de la correction)
    few_shot             + 3 exemples dans le prompt
    few_shot_correction  + boucle de correction (2 essais max)

Utilisation :
    python evaluate.py --mock --config all     # test sans modèle (faux LLM avec erreurs volontaires)
    python evaluate.py --config all            # vraie évaluation avec ollama
    python evaluate.py --config few_shot --model qwen2.5-coder:7b
    python evaluate.py --config all --dynamic  # exemples choisis par similarité (écrit results_*_dynamic.json)
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from db import extract_schema, get_connection
from examples import EXAMPLES, select_examples
from executor import run_query, same_result
from pipeline import solve

HERE = Path(__file__).parent
QUESTIONS_PATH = HERE / "questions.json"
CONFIGS = {  # nom : (exemples dans le prompt ?, nombre max de corrections)
    "zero_shot": (False, 0),
    "zero_shot_correction": (False, 2),
    "few_shot": (True, 0),
    "few_shot_correction": (True, 2),
}


def evaluate_question(conn, item: dict, solve_fn) -> dict:
    """solve_fn(question) -> dict renvoyé par pipeline.solve."""
    res = {"id": item["id"], "niveau": item["niveau"], "question": item["question"],
           "sql_ref": item["sql_ref"], "sql_gen": None, "statut": None, "detail": "",
           "tentatives": 0, "historique": []}
    df_ref, err = run_query(conn, item["sql_ref"])
    assert err is None, f"Requête de référence invalide (Q{item['id']}) : {err}"

    out = solve_fn(item["question"])
    res.update(sql_gen=out["sql"], tentatives=out["attempts"], historique=out["history"])
    if out["sql"] is None:
        res.update(statut="refusee", detail=out["error"] or "")
    elif out["error"]:
        res.update(statut="erreur_sql", detail=out["error"])
    elif same_result(out["df"], df_ref):
        res["statut"] = "correct"
    else:
        res.update(statut="resultat_faux",
                   detail=f"attendu {df_ref.shape[0]}x{df_ref.shape[1]}, obtenu {out['df'].shape[0]}x{out['df'].shape[1]}")
    return res


def summarize(results: list):
    by = defaultdict(lambda: [0, 0])
    for r in results:
        by[r["niveau"]][1] += 1
        by[r["niveau"]][0] += r["statut"] == "correct"
    for niveau in ("simple", "jointure", "agrégat"):
        ok, n = by[niveau]
        print(f"  {niveau:9s} {ok:2d}/{n:2d}  ({100 * ok / max(n, 1):.0f} %)")
    ok, n = sum(v[0] for v in by.values()), sum(v[1] for v in by.values())
    corrigees = sum(1 for r in results if r["statut"] == "correct" and r["tentatives"] > 1)
    print(f"  {'TOTAL':9s} {ok:2d}/{n:2d}  ({100 * ok / max(n, 1):.0f} %)   dont {corrigees} sauvées par la correction")


# ---------------------------------------------------------------- faux modèle (test sans ollama)
def make_mock_llm(questions):
    """Simule un LLM : renvoie la requête de référence (habillée de balises markdown), sauf pour
    quelques questions sabotées. 'fixable' = le modèle se corrige quand on lui montre l'erreur."""
    ref = {q["question"]: q["sql_ref"] for q in questions}
    q = {i: questions[i - 1]["question"] for i in (3, 5, 7, 17, 31, 35)}
    first = {   # première tentative
        q[3]: "SELECT FirstName, LastName FROM Customer WHERE Country = 'France';",       # résultat faux
        q[5]: "SELECT COUNT(*) FROM Track WHERE Price = 1.99;",                            # colonne inexistante
        q[7]: "DELETE FROM Invoice WHERE Total > 20;",                                     # refusée
        q[17]: "SELECT Name FROM Artist WHERE ArtistId = 99999;",                          # résultat vide
        q[35]: "SELECT Genre.Name, COUNT(*) FROM Genre JOIN Track GROUP BY Genre.GenreId;" # jointure sans condition
    }
    fixable = {q[5], q[7]}   # corrigées à la 2e tentative

    def llm(messages):
        retry = messages[-1]["content"].startswith("Cette requête a produit l'erreur")
        question = messages[-3]["content"] if retry else messages[-1]["content"]
        zero_shot = len(messages) <= 2
        if zero_shot and question == q[31]:
            return "SELECT COUNT(*) FROM Track;"                  # le zero-shot se trompe ici
        if question in first and not (retry and question in fixable):
            return first[question]
        return f"```sql\n{ref[question]}\n```"
    return llm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", choices=list(CONFIGS) + ["all"], default="all")
    ap.add_argument("--mock", action="store_true", help="tester sans ollama")
    ap.add_argument("--model", default=None, help="nom du modèle ollama (défaut : generator.MODEL)")
    ap.add_argument("--dynamic", action="store_true",
                    help="few-shot dynamique : les exemples les plus proches de chaque question (examples.select_examples)")
    args = ap.parse_args()

    questions = json.loads(QUESTIONS_PATH.read_text(encoding="utf-8"))
    conn = get_connection()
    schema = extract_schema(conn)
    if args.mock:
        llm_fn = make_mock_llm(questions)
    else:
        from generator import call_llm
        llm_fn = lambda messages: call_llm(messages, args.model)

    for name in (CONFIGS if args.config == "all" else [args.config]):
        use_examples, retries = CONFIGS[name]
        print(f"\n=== Configuration : {name} ===")
        pick = (lambda qu: select_examples(qu)) if args.dynamic else (lambda qu: EXAMPLES)
        solve_fn = lambda qu: solve(qu, schema, conn, llm_fn, pick(qu) if use_examples else None, retries)
        results = []
        for item in questions:
            r = evaluate_question(conn, item, solve_fn)
            print(f"{'✓' if r['statut'] == 'correct' else '✗'} Q{r['id']:2d} [{r['niveau']:8s}] "
                  f"{r['statut']:13s} essais={r['tentatives']} {r['detail'][:55]}")
            results.append(r)
        print("\nExactitude d'exécution :")
        summarize(results)
        out = HERE / f"results_{name}{'_dynamic' if args.dynamic else ''}{'_mock' if args.mock else ''}.json"
        out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"→ {out.name}")


if __name__ == "__main__":
    main()