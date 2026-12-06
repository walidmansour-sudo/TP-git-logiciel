"""Étape 5 : les 3 exemples (few-shot) ajoutés au prompt : un par niveau de difficulté.
Ils ne figurent PAS parmi les 40 questions de test, pour ne pas fausser l'évaluation.

Nouveauté : EXAMPLE_BANK (une dizaine d'exemples couvrant les cas difficiles : NULL, auto-jointure,
regroupements...) et select_examples(question) qui choisit les exemples LES PLUS PROCHES de la question
au lieu de toujours envoyer les trois mêmes. EXAMPLES (les 3 exemples fixes) est conservé tel quel :
les résultats déjà mesurés restent reproductibles."""
import re
import unicodedata

EXAMPLES = [
    {   # une seule table
        "question": "Combien d'employés travaillent à Calgary ?",
        "sql": "SELECT COUNT(*) FROM Employee WHERE City = 'Calgary';",
    },
    {   # jointures (chaîne de 3 tables)
        "question": "Quel est le nom de l'artiste de la piste 'Princess of the Dawn' ?",
        "sql": ("SELECT Artist.Name FROM Artist "
                "JOIN Album ON Album.ArtistId = Artist.ArtistId "
                "JOIN Track ON Track.AlbumId = Album.AlbumId "
                "WHERE Track.Name = 'Princess of the Dawn';"),
    },
    {   # regroupement + agrégat
        "question": "Quel est le prix moyen des pistes pour chaque type de média ?",
        "sql": ("SELECT MediaType.Name, AVG(Track.UnitPrice) FROM MediaType "
                "JOIN Track ON Track.MediaTypeId = MediaType.MediaTypeId "
                "GROUP BY MediaType.MediaTypeId ORDER BY MediaType.Name;"),
    },
]

# Exemple de refus : montre au modèle qu'il a le droit de répondre NO_SQL.
OFF_TOPIC_EXAMPLE = {"question": "Quel temps fait-il à Paris aujourd'hui ?", "sql": "NO_SQL"}
INCLUDE_OFF_TOPIC_EXAMPLE = True   # mettre False pour l'enlever des prompts (comparer avec evaluate.py)

# Banque d'exemples : les 3 ci-dessus + des cas typiques. Aucune de ces questions n'est dans questions.json.
EXAMPLE_BANK = EXAMPLES + [
    {   # valeur manquante = NULL (pas '')
        "question": "Combien de clients n'ont pas de numéro de fax ?",
        "sql": "SELECT COUNT(*) FROM Customer WHERE Fax IS NULL;",
    },
    {   # auto-jointure (sens inverse : les subordonnés d'un employé)
        "question": "Quels employés sont dirigés par Nancy Edwards ?",
        "sql": ("SELECT e.FirstName, e.LastName FROM Employee e "
                "JOIN Employee m ON e.ReportsTo = m.EmployeeId "
                "WHERE m.FirstName = 'Nancy' AND m.LastName = 'Edwards' "
                "ORDER BY e.LastName, e.FirstName;"),
    },
    {   # on demande l'album : renvoyer la colonne de la bonne table
        "question": "Quel est l'album de la piste 'Fast As a Shark' ?",
        "sql": ("SELECT Album.Title FROM Album JOIN Track ON Track.AlbumId = Album.AlbumId "
                "WHERE Track.Name = 'Fast As a Shark';"),
    },
    {   # classement
        "question": "Quelles sont les 3 pistes les plus longues ?",
        "sql": "SELECT Name, Milliseconds FROM Track ORDER BY Milliseconds DESC LIMIT 3;",
    },
    {   # date
        "question": "Combien de factures ont été émises en 2010 ?",
        "sql": "SELECT COUNT(*) FROM Invoice WHERE strftime('%Y', InvoiceDate) = '2010';",
    },
    {   # jointure + regroupement par employé
        "question": "Combien de clients suit chaque conseiller ? Donne son prénom, son nom et le nombre de clients.",
        "sql": ("SELECT e.FirstName, e.LastName, COUNT(*) AS nb FROM Employee e "
                "JOIN Customer c ON c.SupportRepId = e.EmployeeId "
                "GROUP BY e.EmployeeId ORDER BY nb DESC, e.LastName;"),
    },
    {   # HAVING
        "question": "Quelles villes comptent au moins 2 clients, et combien ?",
        "sql": ("SELECT City, COUNT(*) AS nb FROM Customer GROUP BY City "
                "HAVING COUNT(*) >= 2 ORDER BY nb DESC, City;"),
    },
    {   # une ligne par élément
        "question": "Combien de pistes y a-t-il dans chaque playlist ?",
        "sql": ("SELECT Playlist.Name, COUNT(*) AS nb FROM Playlist "
                "JOIN PlaylistTrack ON PlaylistTrack.PlaylistId = Playlist.PlaylistId "
                "GROUP BY Playlist.PlaylistId ORDER BY nb DESC, Playlist.Name;"),
    },
    {   # somme pour une personne précise
        "question": "Combien le client Frank Harris a-t-il dépensé au total ?",
        "sql": ("SELECT SUM(Invoice.Total) FROM Invoice "
                "JOIN Customer ON Invoice.CustomerId = Customer.CustomerId "
                "WHERE Customer.FirstName = 'Frank' AND Customer.LastName = 'Harris';"),
    },
]

_STOP = {"le", "la", "les", "l", "un", "une", "des", "de", "du", "d", "et", "ou", "a", "au", "aux", "en", "dans",
         "par", "pour", "qui", "que", "quel", "quels", "quelle", "quelles", "est", "sont", "y", "il", "ya",
         "ont", "avec", "sur", "se", "ce", "ces", "donne", "combien", "chaque", "tous", "toutes", "base", "s"}


def _tokens(text: str) -> set:
    """Mots significatifs : minuscules, sans accents, sans mots vides, pluriel simplifié."""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    words = re.findall(r"[a-z0-9]+", text)
    return {w.rstrip("sx") if len(w) > 3 else w for w in words if w not in _STOP}


def select_examples(question: str, k: int = 3, bank=None) -> list:
    """Les k exemples de la banque dont la question ressemble le plus à `question` (mots en commun).
    Complète avec les 3 exemples fixes. L'exemple NO_SQL est ajouté (en tête, ou en dernier si rien ne
    ressemble à la question)."""
    bank = bank or EXAMPLE_BANK
    q = _tokens(question)
    scored = []
    for i, ex in enumerate(bank):
        t = _tokens(ex["question"])
        score = len(q & t) / (len(q | t) or 1)          # similarité de Jaccard
        scored.append((-score, i, ex))
    scored.sort(key=lambda s: (s[0], s[1]))              # meilleur score d'abord, puis ordre de la banque
    chosen = [ex for s, _, ex in scored[:k] if s < 0]    # seulement ceux qui ont au moins un mot en commun
    if not chosen:                                       # rien ne ressemble (question hors sujet ou inhabituelle) :
        # exemples fixes, puis l'exemple NO_SQL EN DERNIER (juste avant la question) pour qu'il pèse autant
        # que le dernier exemple SQL ; sinon le modèle recopie le dernier exemple (c'est le bug d'origine).
        return list(EXAMPLES) + ([OFF_TOPIC_EXAMPLE] if INCLUDE_OFF_TOPIC_EXAMPLE else [])
    for ex in EXAMPLES:                                  # complément : exemples fixes
        if len(chosen) >= k:
            break
        if ex not in chosen:
            chosen.append(ex)
    chosen = chosen[::-1]                                # le plus proche en dernier (juste avant la question)
    return ([OFF_TOPIC_EXAMPLE] if INCLUDE_OFF_TOPIC_EXAMPLE else []) + chosen


if __name__ == "__main__":
    from db import get_connection
    from executor import run_query
    conn = get_connection()
    for ex in EXAMPLE_BANK:
        df, err = run_query(conn, ex["sql"])
        print("OK " if err is None and len(df) else "ERREUR", ex["question"], "->", None if df is None else df.shape, err or "")