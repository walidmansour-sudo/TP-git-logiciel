"""Étape 3 : génération d'une requête SQL à partir du schéma et d'une question en français."""
import json
import os
import urllib.error
import urllib.request

from db import extract_schema, get_connection
from guard import UnsafeSQLError, safe_sql

MODEL = "qwen2.5-coder:7b"   # modèle ollama local (commande : ollama list)
GROQ_DEFAULT_MODEL = "llama-3.3-70b-versatile"   # modèle du service en ligne ; changeable via GROQ_MODEL
# Les noms de modèles gratuits changent souvent : voir https://console.groq.com/docs/models

NO_SQL = "NO_SQL"   # réponse attendue du modèle quand la question n'a rien à voir avec la base


def provider() -> str:
    """'groq' si une clé GROQ_API_KEY est définie (site en ligne), sinon 'ollama' (local)."""
    return "groq" if os.environ.get("GROQ_API_KEY") else "ollama"


def active_model_name() -> str:
    return os.environ.get("GROQ_MODEL", GROQ_DEFAULT_MODEL) if provider() == "groq" else MODEL


SYSTEM_PROMPT = """Tu es un expert SQLite. Tu traduis des questions en français en requêtes SQL.
Règles :
- Réponds UNIQUEMENT avec une requête SQL, sans explication ni commentaire.
- Écris une seule requête SELECT compatible SQLite.
- Utilise uniquement les tables et colonnes du schéma ci-dessous, avec leur orthographe exacte.
- Les valeurs textuelles de la base sont en anglais (ex : pays 'Brazil', 'USA', 'France').
- Pour un classement (« les N premiers »), utilise ORDER BY ... DESC LIMIT N.
- Dans une jointure, n'utilise JAMAIS les alias T1, T2, T3 : écris le nom complet des tables (ou un alias parlant : c pour Customer, e pour Employee) et préfixe chaque colonne par sa table ou son alias.
- Sélectionne exactement ce que la question demande : pour « le nom du genre », renvoie Genre.Name (pas un identifiant, pas le nom d'une autre table).
- « chaque » / « chacun(e) » = une ligne par élément (pas de somme globale unique).
- Si la question n'a aucun rapport avec cette base de données (question sur toi, discussion, météo, culture générale...), réponds exactement : NO_SQL

Schéma de la base :
{schema}

Notes sur les données :
{hints}
"""

# Indices sur le contenu réel de la base (vérifiés sur chinook.sqlite) : le schéma seul ne les révèle pas.
DATA_HINTS = """- Quand une information manque, la base contient NULL (jamais une chaîne vide '') : Customer.Company, Customer.State, Customer.PostalCode, Customer.Phone, Customer.Fax, Employee.ReportsTo, Invoice.BillingState, Invoice.BillingPostalCode, Track.Composer. Utilise IS NULL / IS NOT NULL, jamais = ''.
- Employee.ReportsTo contient l'EmployeeId du supérieur hiérarchique (auto-jointure : Employee e JOIN Employee m ON e.ReportsTo = m.EmployeeId).
- Customer.SupportRepId contient l'EmployeeId du conseiller (employé) du client.
- Les ventes (chiffre d'affaires) se trouvent dans Invoice.Total ; le détail des pistes achetées dans InvoiceLine (Quantity, UnitPrice)."""


def build_messages(schema: str, question: str, examples=None, previous_sql=None, error=None):
    """Construit la conversation envoyée au modèle.
    - examples : liste de dicts {"question", "sql"} (few-shot, étape 5)
    - previous_sql / error : utilisés par la boucle de correction (étape 5)"""
    messages = [{"role": "system", "content": SYSTEM_PROMPT.format(schema=schema, hints=DATA_HINTS)}]
    for ex in examples or []:
        messages.append({"role": "user", "content": ex["question"]})
        messages.append({"role": "assistant", "content": ex["sql"]})
    messages.append({"role": "user", "content": question})
    if previous_sql and error:
        messages.append({"role": "assistant", "content": previous_sql})
        messages.append({
            "role": "user",
            "content": f"Cette requête a produit l'erreur suivante : {error}\n"
                       f"Corrige-la en changeant ce qui cause l'erreur : ne renvoie PAS la même requête. "
                       f"Réponds uniquement avec la requête SQL corrigée "
                       f"(ou {NO_SQL} si la question n'a aucun rapport avec la base).",
        })
    return messages


def _call_groq(messages, model=None, temperature=0, seed=42) -> str:
    """Appel du service en ligne (API compatible OpenAI), sans dépendance supplémentaire."""
    body = json.dumps({"model": model or active_model_name(), "messages": messages,
                       "temperature": temperature, "seed": seed}).encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}",
                 "Content-Type": "application/json", "User-Agent": "text2sql-chinook/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Le service de génération a répondu {e.code} : {e.read().decode()[:300]}") from e


def call_llm(messages, model: str = None, temperature: float = 0, seed: int = 42) -> str:
    """Envoie la conversation au modèle. Température 0 par défaut : résultats reproductibles.
    (La boucle de correction monte la température et change la graine pour obtenir une autre requête.)
    En ligne (GROQ_API_KEY défini) : Groq. En local : ollama."""
    if provider() == "groq":
        return _call_groq(messages, model, temperature, seed)
    import ollama  # import ici : le reste du projet reste utilisable (mode --mock) sans ollama
    response = ollama.chat(
        model=model or MODEL,
        messages=messages,
        options={"temperature": temperature, "seed": seed, "num_ctx": 8192},
    )
    return response["message"]["content"]


def generate_sql(question: str, schema: str, model: str = None, examples=None,
                 previous_sql=None, error=None) -> str:
    """Une génération simple (sans exécution) : retourne la requête nettoyée et validée SELECT-only."""
    raw = call_llm(build_messages(schema, question, examples, previous_sql, error), model)
    return safe_sql(raw)


if __name__ == "__main__":
    schema = extract_schema(get_connection())
    question = "Quels sont les 5 artistes qui ont le plus d'albums ?"
    print("Question :", question)
    try:
        print("SQL      :", generate_sql(question, schema))
    except UnsafeSQLError as e:
        print("Requête refusée :", e)