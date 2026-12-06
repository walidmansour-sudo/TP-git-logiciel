"""Tests automatiques du projet (aucun modèle ni connexion nécessaire).

Lancement :  python tests.py          (ou : python -m unittest tests -v)
Ils vérifient chaque exigence du sujet : base en lecture seule, schéma automatique, 40 questions
(15 / 15 / 10), refus de tout ce qui n'est pas SELECT, comparaison de résultats, 3 exemples dans le prompt,
boucle de correction limitée à 2 essais, etc. Le LLM est remplacé par de faux modèles.
"""
import json
import sqlite3
import unittest
from collections import Counter
from unittest import mock
from pathlib import Path

import pandas as pd

import executor
from db import extract_schema, get_connection
from examples import EXAMPLE_BANK, EXAMPLES, select_examples
from executor import run_query, same_result
from generator import build_messages
from guard import UnsafeSQLError, clean_sql, safe_sql
from pipeline import MAX_RETRIES, RETRY_TEMPERATURE, is_off_topic, solve

HERE = Path(__file__).parent
QUESTIONS = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ étape 1 : base + schéma
class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.conn = get_connection()

    def test_database_is_read_only(self):
        for sql in ("DELETE FROM Artist", "DROP TABLE Album", "UPDATE Customer SET Email = 'x'",
                    "INSERT INTO Genre (Name) VALUES ('Test')"):
            with self.assertRaises(sqlite3.OperationalError, msg=sql):
                self.conn.execute(sql)

    def test_data_untouched_after_attempts(self):
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Artist").fetchone()[0], 275)

    def test_schema_has_the_11_tables(self):
        schema = extract_schema(self.conn)
        for t in ("Album", "Artist", "Customer", "Employee", "Genre", "Invoice", "InvoiceLine",
                  "MediaType", "Playlist", "PlaylistTrack", "Track"):
            self.assertIn(f'CREATE TABLE "{t}"', schema)
        self.assertEqual(schema.count("CREATE TABLE"), 11)

    def test_schema_contains_columns_and_keys(self):
        schema = extract_schema(self.conn)
        self.assertIn('"ArtistId" INTEGER PRIMARY KEY', schema)
        self.assertIn('FOREIGN KEY ("ArtistId") REFERENCES "Artist"("ArtistId")', schema)
        self.assertIn('PRIMARY KEY ("PlaylistId", "TrackId")', schema)   # clé composite


# ------------------------------------------------------------------ étape 3 : garde SELECT-only
class TestGuard(unittest.TestCase):
    def test_accepts_select(self):
        for raw in ("SELECT * FROM Artist LIMIT 3;",
                    "```sql\nSELECT Name FROM Genre\n```",
                    "Voici la requête :\nSELECT Name FROM Genre",
                    "WITH t AS (SELECT 1 AS a) SELECT a FROM t;",
                    "select count(*) from track where name like '%delete%';",
                    "SELECT REPLACE(Name, 'a', 'b') FROM Artist LIMIT 2;"):
            self.assertTrue(safe_sql(raw).upper().startswith(("SELECT", "WITH")), raw)

    def test_refuses_everything_else(self):
        for raw in ("DELETE FROM Artist;", "DROP TABLE Album;", "UPDATE Customer SET Email='x';",
                    "INSERT INTO Genre (Name) VALUES ('x');", "ALTER TABLE Artist ADD COLUMN x INT;",
                    "CREATE TABLE t (a INT);", "PRAGMA table_info(Artist);", "ATTACH DATABASE 'x' AS y;",
                    "SELECT 1; DROP TABLE Album;", "WITH x AS (DELETE FROM Artist RETURNING *) SELECT * FROM x;",
                    "", "   "):
            with self.assertRaises(UnsafeSQLError, msg=raw):
                safe_sql(raw)

    def test_output_is_single_statement_ending_with_semicolon(self):
        sql = safe_sql("```sql\nselect name from genre\n```")
        self.assertTrue(sql.endswith(";"))
        self.assertEqual(sql.count(";"), 1)

    def test_clean_sql_strips_markdown(self):
        self.assertNotIn("```", clean_sql("```sql\nSELECT 1\n```"))


# ------------------------------------------------------------------ étape 4 : exécution + comparaison
class TestExecutor(unittest.TestCase):
    def setUp(self):
        self.conn = get_connection()

    def test_run_query_ok(self):
        df, err = run_query(self.conn, "SELECT COUNT(*) AS n FROM Artist;")
        self.assertIsNone(err)
        self.assertEqual(int(df.iloc[0, 0]), 275)

    def test_run_query_returns_error_message(self):
        df, err = run_query(self.conn, "SELECT Nope FROM Artist;")
        self.assertIsNone(df)
        self.assertIn("no such column", err)

    def test_timeout_stops_heavy_query(self):
        old = executor.TIMEOUT_S
        executor.TIMEOUT_S = 0.3
        try:
            df, err = run_query(self.conn, "SELECT COUNT(*) FROM Track a, Track b, Track c;")
        finally:
            executor.TIMEOUT_S = old
        self.assertIsNone(df)
        self.assertIn("interrupted", err.lower())

    def test_same_result_ignores_aliases_row_and_column_order(self):
        ref = pd.DataFrame({"Name": ["a", "b"], "n": [1, 2]})
        self.assertTrue(same_result(pd.DataFrame({"x": ["b", "a"], "y": [2.0, 1.0]}), ref))   # alias + lignes
        self.assertTrue(same_result(pd.DataFrame({"n": [1, 2], "Name": ["a", "b"]}), ref))   # colonnes permutées

    def test_same_result_detects_differences(self):
        ref = pd.DataFrame({"Name": ["a", "b"], "n": [1, 2]})
        self.assertFalse(same_result(pd.DataFrame({"Name": ["a", "b"], "n": [1, 3]}), ref))   # valeur
        self.assertFalse(same_result(pd.DataFrame({"Name": ["a"], "n": [1]}), ref))           # nb de lignes
        self.assertFalse(same_result(pd.DataFrame({"Name": ["a", "b"]}), ref))                # nb de colonnes


# ------------------------------------------------------------------ étape 2 : les 40 questions
class TestQuestions(unittest.TestCase):
    def test_40_questions_split_15_15_10(self):
        self.assertEqual(len(QUESTIONS), 40)
        self.assertEqual(Counter(q["niveau"] for q in QUESTIONS), {"simple": 15, "jointure": 15, "agrégat": 10})

    def test_ids_and_questions_unique(self):
        self.assertEqual([q["id"] for q in QUESTIONS], list(range(1, 41)))
        self.assertEqual(len({q["question"] for q in QUESTIONS}), 40)

    def test_every_reference_query_is_a_select_and_returns_rows(self):
        conn = get_connection()
        for q in QUESTIONS:
            safe_sql(q["sql_ref"])
            df, err = run_query(conn, q["sql_ref"])
            self.assertIsNone(err, f"Q{q['id']}: {err}")
            self.assertGreater(len(df), 0, f"Q{q['id']} renvoie 0 ligne")

    def test_difficulty_levels_match_sql_shape(self):
        for q in QUESTIONS:
            sql = q["sql_ref"].upper()
            if q["niveau"] == "simple":
                self.assertNotIn(" JOIN ", sql, f"Q{q['id']} : une seule table attendue")
            elif q["niveau"] == "jointure":
                self.assertIn(" JOIN ", sql, f"Q{q['id']}")
                self.assertNotIn("GROUP BY", sql, f"Q{q['id']}")
            else:
                self.assertTrue("GROUP BY" in sql, f"Q{q['id']} : regroupement attendu")


# ------------------------------------------------------------------ étape 5 : exemples + correction
class TestPromptAndExamples(unittest.TestCase):
    def setUp(self):
        self.schema = extract_schema(get_connection())

    def test_exactly_3_examples_none_in_test_set(self):
        self.assertEqual(len(EXAMPLES), 3)
        test_questions = {q["question"] for q in QUESTIONS}
        test_sql = {q["sql_ref"] for q in QUESTIONS}
        for ex in EXAMPLES:
            self.assertNotIn(ex["question"], test_questions)
            self.assertNotIn(ex["sql"], test_sql)

    def test_examples_are_valid_select_queries(self):
        conn = get_connection()
        for ex in EXAMPLES:
            safe_sql(ex["sql"])
            df, err = run_query(conn, ex["sql"])
            self.assertIsNone(err)
            self.assertGreater(len(df), 0)

    def test_prompt_contains_schema_and_examples(self):
        zero = build_messages(self.schema, "Question ?")
        few = build_messages(self.schema, "Question ?", EXAMPLES)
        self.assertIn('CREATE TABLE "Artist"', zero[0]["content"])
        self.assertEqual(len(zero), 2)                         # système + question
        self.assertEqual(len(few), 2 + 2 * len(EXAMPLES))      # + 3 paires question/réponse
        self.assertEqual(few[-1]["content"], "Question ?")

    def test_correction_prompt_contains_error_message(self):
        msgs = build_messages(self.schema, "Question ?", None, "SELECT x FROM y;", "no such table: y")
        self.assertIn("no such table: y", msgs[-1]["content"])
        self.assertEqual(msgs[-2]["content"], "SELECT x FROM y;")


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.conn = get_connection()
        self.schema = extract_schema(self.conn)

    def _llm(self, answers):
        seen = []

        def llm(messages):
            seen.append(messages)
            return answers[min(len(seen) - 1, len(answers) - 1)]
        llm.seen = seen
        return llm

    def test_first_try_success(self):
        llm = self._llm(["```sql\nSELECT COUNT(*) FROM Artist;\n```"])
        out = solve("Combien d'artistes ?", self.schema, self.conn, llm)
        self.assertIsNone(out["error"])
        self.assertEqual(out["attempts"], 1)
        self.assertEqual(int(out["df"].iloc[0, 0]), 275)

    def test_sql_error_is_sent_back_and_fixed(self):
        llm = self._llm(["SELECT COUNT(*) FROM Artists;", "SELECT COUNT(*) FROM Artist;"])
        out = solve("Combien d'artistes ?", self.schema, self.conn, llm)
        self.assertEqual(out["attempts"], 2)
        self.assertIsNone(out["error"])
        self.assertIn("no such table: Artists", llm.seen[1][-1]["content"])   # l'erreur est renvoyée au LLM

    def test_refused_query_is_corrected_too(self):
        llm = self._llm(["DELETE FROM Artist;", "SELECT COUNT(*) FROM Artist;"])
        out = solve("Supprime les artistes", self.schema, self.conn, llm)
        self.assertEqual(out["attempts"], 2)
        self.assertIsNone(out["error"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Artist").fetchone()[0], 275)

    def test_at_most_2_corrections(self):
        self.assertEqual(MAX_RETRIES, 2)
        llm = self._llm(["SELECT x FROM nowhere;"])
        out = solve("?", self.schema, self.conn, llm)
        self.assertEqual(out["attempts"], 3)          # 1 génération + 2 corrections, pas plus
        self.assertEqual(len(llm.seen), 3)
        self.assertIsNotNone(out["error"])
        self.assertIsNone(out["df"])

    def test_no_correction_when_disabled(self):
        llm = self._llm(["SELECT x FROM nowhere;"])
        out = solve("?", self.schema, self.conn, llm, max_retries=0)
        self.assertEqual(out["attempts"], 1)

    def test_only_forbidden_queries_never_executes_anything(self):
        llm = self._llm(["DROP TABLE Album;"])
        out = solve("?", self.schema, self.conn, llm)
        self.assertIsNone(out["sql"])
        self.assertIsNone(out["df"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM Album").fetchone()[0], 347)


# ------------------------------------------------------------------ améliorations : hors sujet, reprises, exemples dynamiques
class TestOffTopicAndRetries(unittest.TestCase):
    def setUp(self):
        self.conn = get_connection()
        self.schema = extract_schema(self.conn)

    def _llm(self, answers):
        seen = []

        def llm(messages):
            seen.append(messages)
            return answers[min(len(seen) - 1, len(answers) - 1)]
        llm.seen = seen
        return llm

    def test_no_sql_answer_is_off_topic_and_nothing_is_executed(self):
        llm = self._llm(["NO_SQL"])
        out = solve("est-ce que tu es une personne ?", self.schema, self.conn, llm)
        self.assertTrue(out["off_topic"])
        self.assertIsNone(out["sql"])
        self.assertIsNone(out["df"])
        self.assertEqual(out["attempts"], 1)
        self.assertEqual(len(llm.seen), 1)               # pas de correction inutile

    def test_plain_text_answer_is_off_topic(self):
        self.assertTrue(is_off_topic("Je suis un assistant qui traduit des questions en SQL."))
        out = solve("Bonjour", self.schema, self.conn, self._llm(["Bonjour ! Comment puis-je vous aider ?"]))
        self.assertTrue(out["off_topic"])

    def test_sql_and_empty_answers_are_not_off_topic(self):
        self.assertFalse(is_off_topic("```sql\nSELECT 1;\n```"))
        self.assertFalse(is_off_topic("DELETE FROM Artist;"))      # refusée par le garde, pas hors sujet
        self.assertFalse(is_off_topic(""))                         # échec du modèle -> boucle de correction
        out = solve("?", self.schema, self.conn, self._llm([""]))
        self.assertFalse(out["off_topic"])
        self.assertEqual(out["attempts"], 3)

    def test_normal_result_is_not_off_topic(self):
        out = solve("Combien d'artistes ?", self.schema, self.conn, self._llm(["SELECT COUNT(*) FROM Artist;"]))
        self.assertFalse(out["off_topic"])

    def test_system_prompt_explains_no_sql_and_data_hints(self):
        msgs = build_messages(self.schema, "Question ?")
        self.assertIn("NO_SQL", msgs[0]["content"])
        self.assertIn("IS NULL", msgs[0]["content"])

    def test_correction_prompt_forbids_repeating_the_same_query(self):
        msgs = build_messages(self.schema, "Question ?", None, "SELECT x FROM y;", "no such table: y")
        self.assertTrue(msgs[-1]["content"].startswith("Cette requête a produit l'erreur"))
        self.assertIn("ne renvoie PAS la même requête", msgs[-1]["content"])

    def test_retries_use_higher_temperature_and_other_seed(self):
        with mock.patch("pipeline.call_llm", return_value="SELECT x FROM nowhere;") as m:
            solve("?", self.schema, self.conn)                     # vrai chemin (sans faux modèle), LLM simulé
        temps = [c.kwargs["temperature"] for c in m.call_args_list]
        seeds = [c.kwargs["seed"] for c in m.call_args_list]
        self.assertEqual(temps, [0, RETRY_TEMPERATURE, RETRY_TEMPERATURE])
        self.assertEqual(len(set(seeds)), 3)

    def test_example_bank_is_valid_and_disjoint_from_test_set(self):
        test_questions = {q["question"] for q in QUESTIONS}
        test_sql = {q["sql_ref"] for q in QUESTIONS}
        conn = get_connection()
        for ex in EXAMPLE_BANK:
            self.assertNotIn(ex["question"], test_questions)
            self.assertNotIn(ex["sql"], test_sql)
            safe_sql(ex["sql"])
            df, err = run_query(conn, ex["sql"])
            self.assertIsNone(err)
            self.assertGreater(len(df), 0)

    def test_select_examples_picks_similar_ones_and_adds_no_sql_example(self):
        ex = select_examples("Combien de clients n'ont pas de société renseignée ?")
        self.assertIn("Fax IS NULL", " ".join(e["sql"] for e in ex))
        self.assertIn("NO_SQL", [e["sql"] for e in ex])
        # question sans rapport : exemples fixes, et l'exemple NO_SQL est le DERNIER (le plus proche de la question)
        ex = select_examples("est ce que tu es un personne?")
        self.assertEqual(ex[-1]["sql"], "NO_SQL")


# ------------------------------------------------------------------ étape 6 : évaluation
class TestEvaluation(unittest.TestCase):
    def test_perfect_model_scores_40_out_of_40(self):
        from evaluate import evaluate_question
        conn = get_connection()
        ref = {q["question"]: q["sql_ref"] for q in QUESTIONS}
        schema = extract_schema(conn)
        results = [evaluate_question(conn, q, lambda qu: solve(qu, schema, conn, lambda m: ref[m[-1]["content"]], None, 0))
                   for q in QUESTIONS]
        self.assertTrue(all(r["statut"] == "correct" for r in results))

    def test_wrong_result_is_detected(self):
        from evaluate import evaluate_question
        conn = get_connection()
        schema = extract_schema(conn)
        res = evaluate_question(conn, QUESTIONS[0],
                                lambda qu: solve(qu, schema, conn, lambda m: "SELECT COUNT(*) FROM Album;", None, 0))
        self.assertEqual(res["statut"], "resultat_faux")

    def test_saved_results_cover_40_questions_and_4_configs(self):
        for cfg in ("zero_shot", "zero_shot_correction", "few_shot", "few_shot_correction"):
            data = json.loads((HERE / f"results_{cfg}.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data), 40, cfg)


if __name__ == "__main__":
    unittest.main(verbosity=2)