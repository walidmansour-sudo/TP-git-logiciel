"""Étape 5 : génération + exécution + boucle de correction.
En cas d'erreur (requête refusée ou erreur SQLite), le message d'erreur est renvoyé au modèle,
qui propose une version corrigée. MAX_RETRIES = nombre maximal de corrections (2 selon le sujet).

Nouveautés :
- questions hors sujet : le modèle répond NO_SQL (ou répond en texte sans aucun SQL) -> aucune requête
  n'est inventée, le résultat contient off_topic=True ;
- à la reprise, la température monte un peu et la graine change : à température 0 le modèle renvoyait
  exactement la même requête fausse (la correction ne sauvait aucune question)."""
import re

from executor import run_query
from generator import NO_SQL, build_messages, call_llm
from guard import UnsafeSQLError, safe_sql

MAX_RETRIES = 2
RETRY_TEMPERATURE = 0.3   # température utilisée pour les corrections (la 1re tentative reste à 0)

_SQL_WORD = re.compile(r"\b(SELECT|WITH|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|PRAGMA|ATTACH|"
                       r"DETACH|VACUUM|TRUNCATE)\b", re.IGNORECASE)


def is_off_topic(raw: str) -> bool:
    """Vrai si le modèle a répondu NO_SQL, ou a répondu en texte sans aucun mot-clé SQL
    (ex : « Je suis un assistant... »). Une réponse vide n'est PAS hors sujet : c'est un échec du modèle,
    traité par la boucle de correction."""
    text = (raw or "").strip().strip("`").strip()
    if not text:
        return False
    return text.upper().startswith(NO_SQL) or _SQL_WORD.search(text) is None


def solve(question, schema, conn, llm_fn=None, examples=None, max_retries=MAX_RETRIES, model=None):
    """Retourne un dict :
      sql        requête finale (None si toutes les tentatives ont été refusées ou question hors sujet)
      df         résultat (None en cas d'erreur)
      error      dernier message d'erreur (None si succès)
      attempts   nombre de tentatives utilisées (1 = pas de correction)
      history    liste {attempt, sql, error} pour chaque tentative
      off_topic  True si la question n'a aucun rapport avec la base"""
    history, prev_sql, error, last_sql = [], None, None, None

    for attempt in range(1, max_retries + 2):
        messages = build_messages(schema, question, examples, prev_sql, error)
        if llm_fn is not None:                       # faux modèle (tests, --mock)
            raw = llm_fn(messages)
        else:                                        # vrai modèle : 1re tentative déterministe, reprises variées
            raw = call_llm(messages, model,
                           temperature=0 if attempt == 1 else RETRY_TEMPERATURE,
                           seed=42 + attempt - 1)
        if is_off_topic(raw):
            history.append({"attempt": attempt, "sql": raw.strip()[:200], "error": "hors sujet"})
            return {"sql": None, "df": None, "error": "Question hors sujet (aucune requête générée).",
                    "attempts": attempt, "history": history, "off_topic": True}
        try:
            sql = safe_sql(raw)
        except UnsafeSQLError as e:                      # requête refusée par le garde
            prev_sql, error = raw.strip()[:500], str(e)
            history.append({"attempt": attempt, "sql": raw.strip()[:500], "error": error})
            continue
        last_sql = sql
        df, err = run_query(conn, sql)
        history.append({"attempt": attempt, "sql": sql, "error": err})
        if err is None:
            return {"sql": sql, "df": df, "error": None, "attempts": attempt, "history": history,
                    "off_topic": False}
        prev_sql, error = sql, err

    return {"sql": last_sql, "df": None, "error": error, "attempts": len(history), "history": history,
            "off_topic": False}