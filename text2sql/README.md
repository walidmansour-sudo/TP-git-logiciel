# Text-to-SQL : interroger la base Chinook en français

> Sujet 8 : *Questions en français vers requêtes SQL (Text-to-SQL)*.

Pose une question en français (« Quels sont les 5 clients qui ont le plus dépensé ? ») : un modèle de langage
génère la requête SQL, elle est vérifiée (**SELECT uniquement**), exécutée sur la base Chinook (SQLite, **lecture seule**),
puis affichée avec son résultat. Le projet contient aussi un banc d'évaluation de 40 questions qui mesure objectivement
la qualité des requêtes générées.

Rapport détaillé : **[rapport_final.md](rapport_final.md)**.

## Sommaire

1. [Comment ça marche](#comment-ça-marche)
2. [Structure du projet](#structure-du-projet)
3. [Installation](#installation)
4. [Utilisation](#utilisation)
5. [Correspondance avec le sujet](#correspondance-avec-le-sujet)
6. [Technologies et justification](#technologies-et-justification)
7. [Évaluation et résultats](#évaluation-et-résultats)
8. [Tests](#tests)
9. [Sécurité](#sécurité)
10. [Mise en ligne (facultatif)](#mise-en-ligne-facultatif)
11. [Limites et améliorations possibles](#limites-et-améliorations-possibles)
12. [Licence et crédits](#licence-et-crédits)

## Comment ça marche

```
Question (français)
      │
      ▼
generator.py ── schéma (db.py) + consignes + 3 exemples ──► LLM (ollama : qwen2.5-coder:7b)
      │
      ▼
guard.py ── nettoyage (balises ```sql) + refus de tout ce qui n'est pas un SELECT
      │
      ▼
executor.py ── exécution en lecture seule (10 s maximum)
      │
      ├── erreur ──► message d'erreur renvoyé au modèle ──► nouvelle tentative (2 corrections max)
      ▼
Résultat (tableau, requête SQL, graphique) dans l'interface Streamlit (app.py)
```

**Comment on juge une requête correcte :** on exécute la requête générée et la requête de référence, puis on compare les
**résultats** (exactitude d'exécution), pas le texte SQL. Alias, ordre des lignes et ordre des colonnes sont ignorés ;
les nombres sont arrondis à 2 décimales (`executor.same_result`).

## Structure du projet

```
├── app.py                Interface Streamlit (conversation, SQL généré, tableau, graphique)
├── pipeline.py           Génération → garde-fou → exécution → boucle de correction
├── generator.py          Prompt système, exemples few-shot, appel du LLM (ollama / Groq)
├── guard.py              Nettoyage du SQL + validation « SELECT uniquement »
├── executor.py           Exécution avec délai maximal + comparaison de résultats
├── db.py                 Connexion en lecture seule + extraction automatique du schéma
├── examples.py           Les 3 exemples few-shot (un par niveau de difficulté)
├── build_questions.py    Construit questions.json et vérifie chaque requête de référence
├── questions.json        Les 40 questions de test + requête SQL de référence
├── evaluate.py           Évalue 4 configurations sur les 40 questions
├── report.py             Génère rapport.md et comparaison.png
├── show_failures.py      Affiche les questions ratées
├── tests.py              30 tests automatiques (sans ollama)
├── results_*.json        Résultats bruts des 4 configurations (modèle qwen2.5-coder:7b)
├── rapport.md            Tableaux générés automatiquement
├── rapport_final.md      Rapport : choix techniques, analyse des erreurs, problèmes rencontrés
├── comparaison.png       Graphique des résultats
├── data/chinook.sqlite   Base Chinook (11 tables)
├── v1/, v2/              Résultats d'anciennes versions (historique)
└── requirements.txt      Dépendances aux versions figées
```

## Installation

Prérequis : **Python 3.12 à 3.14** (testé) et [Ollama](https://ollama.com/download) pour le mode local.

```bash
git clone https://github.com/walidmansour-sudo/AIproject.git
cd AIproject

python -m venv .venv
.venv\Scripts\activate           # Windows (PowerShell : .venv\Scripts\Activate.ps1)
source .venv/bin/activate        # Linux / macOS

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

ollama pull qwen2.5-coder:7b     # télécharge le modèle (une seule fois)
ollama list                      # vérifier qu'il est présent
```

Les versions de `requirements.txt` sont figées (`==`). **Streamlit >= 1.50 est indispensable** : avant, `width="stretch"` plante l'application.
Si `pip install` échoue, vérifier : `python --version`, être dans le dossier qui contient `requirements.txt`, utiliser `python -m pip`.

Vérification rapide : `python db.py` doit afficher le schéma puis `[OK] écriture refusée`.

## Utilisation

```bash
python -m streamlit run app.py        # interface web (http://localhost:8501)
python generator.py                   # test de génération sur une question, sans interface
python tests.py                       # 30 tests automatiques
python evaluate.py --config all       # évaluation complète (nécessite ollama, plusieurs minutes)
python evaluate.py --config few_shot --model qwen2.5-coder:7b   # une seule configuration
python report.py                      # rapport.md + comparaison.png
python show_failures.py few_shot      # détail des questions ratées
python evaluate.py --mock --config all   # test du banc d'évaluation avec un faux modèle (sans ollama)
```

Dans l'interface : barre latérale pour choisir le modèle, activer les 3 exemples, régler le nombre de corrections (0 à 2),
ou poser l'une des 40 questions de test (le résultat est alors comparé à la référence : ✅ identique / ❌ différent).

## Correspondance avec le sujet

| # | Exigence du sujet                                                                                   | Où                                             |
| - | --------------------------------------------------------------------------------------------------- | ----------------------------------------------- |
| 1 | Base en lecture seule + schéma extrait automatiquement (tables, colonnes, clés)                   | `db.py`                                       |
| 2 | 40 questions : 15 une table, 15 jointures, 10 regroupements/agrégats, avec requête de référence | `questions.json`, `build_questions.py`      |
| 3 | Générer une requête depuis schéma + question ; refuser tout sauf SELECT                         | `generator.py`, `guard.py`                  |
| 4 | Exécuter et comparer au résultat de référence (exactitude d'exécution)                         | `executor.py`, `evaluate.py`                |
| 5 | 3 exemples dans le prompt, puis boucle de correction (2 essais max)                                 | `examples.py`, `pipeline.py`                |
| 6 | Résultats par niveau, analyse des erreurs, interface                                               | `report.py`, `rapport_final.md`, `app.py` |

« 2 essais au maximum » est interprété comme **2 corrections** après la première génération (3 tentatives au plus).

## Technologies et justification

| Outil                             | Rôle dans le projet                                                      | Pourquoi lui                                                                                                            |
| --------------------------------- | ------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `sqlite3`                       | ouvrir Chinook en lecture seule, lire le schéma, exécuter les requêtes | fourni avec Python ; le mode `ro` rend toute écriture impossible                                                     |
| `ollama` + `qwen2.5-coder:7b` | génère le SQL depuis le schéma et la question                          | 7 milliards de paramètres conseillés par le sujet ; modèle spécialisé code ; local, gratuit, sans donnée envoyée |
| `sqlparse`                      | nettoie la sortie du LLM, vérifie « une seule instruction SELECT »     | vraie analyse syntaxique, plus fiable qu'une regex                                                                      |
| `pandas`                        | tableaux de résultats, comparaison généré / référence               | `read_sql_query` et normalisation simple des lignes                                                                   |
| `streamlit`                     | interface : question, SQL généré, tableau, graphique                   | interface web moderne en Python pur                                                                                     |
| `matplotlib`                    | graphique automatique du résultat, graphique du rapport                  | option du sujet ; s'intègre à Streamlit                                                                               |
| `urllib` + Groq (optionnel)     | variante en ligne si `GROQ_API_KEY` est définie                        | permet de déployer sans GPU, sans dépendance de plus                                                                  |

Technique d'IA : **LLM guidé par prompt** (schéma dans le prompt, *few-shot* avec 3 exemples, auto-correction à partir des erreurs SQLite).
Le modèle n'est pas fine-tuné.

## Évaluation et résultats

Le jeu de test (`questions.json`) contient **40 questions** : 15 `simple`, 15 `jointure`, 10 `agrégat`.
Quatre configurations sont comparées : sans exemples, sans exemples + correction, 3 exemples, 3 exemples + correction.

| Configuration              | Simple (15)  | Jointure (15) | Agrégat (10) | Total (40)             |
| -------------------------- | ------------ | ------------- | ------------- | ---------------------- |
| Sans exemples              | 14/15 (93 %) | 13/15 (87 %)  | 7/10 (70 %)   | **34/40 (85 %)** |
| Sans exemples + correction | 14/15 (93 %) | 13/15 (87 %)  | 7/10 (70 %)   | **34/40 (85 %)** |
| 3 exemples                 | 14/15 (93 %) | 13/15 (87 %)  | 8/10 (80 %)   | **35/40 (88 %)** |
| 3 exemples + correction    | 14/15 (93 %) | 13/15 (87 %)  | 8/10 (80 %)   | **35/40 (88 %)** |

Observations :

- Les 3 exemples gagnent 1 question (34 → 35) ; sur 40 questions, c'est une tendance et non une preuve.
- La boucle de correction n'a sauvé aucune question : seules 2 requêtes ont produit une erreur SQL et le modèle a renvoyé la même requête.
- Erreurs restantes : confusion d'alias de tables (`T1`, `T2`), `NULL` confondu avec texte vide, question mal interprétée.

Analyse complète dans [rapport_final.md](rapport_final.md). Les résultats viennent du modèle local `qwen2.5-coder:7b`.

## Tests

`python tests.py` lance 30 tests automatiques, sans ollama (faux modèles) :

| Domaine            | Tests | Ce qui est vérifié                                                                        |
| ------------------ | ----- | ------------------------------------------------------------------------------------------- |
| Base de données   | 4     | lecture seule, 11 tables, clés primaires et étrangères                                   |
| Garde SELECT       | 4     | requêtes valides acceptées, DELETE/DROP/UPDATE/INSERT/PRAGMA/multiples refusés           |
| Exécution         | 5     | résultat, message d'erreur, délai maximal, comparaison insensible aux alias et à l'ordre |
| Questions          | 4     | 40 questions (15/15/10), références exécutables et non vides                             |
| Prompt et exemples | 4     | schéma dans le prompt, 3 exemples hors jeu de test, erreur renvoyée au modèle            |
| Pipeline           | 6     | succès, correction, 2 corrections maximum, requête interdite jamais exécutée            |
| Évaluation        | 3     | modèle parfait = 40/40, résultat faux détecté, 4 fichiers de résultats                 |

## Sécurité

Trois protections successives :

1. **`guard.py`** : une seule instruction, de type SELECT (les CTE `WITH … SELECT` sont acceptés), mots-clés d'écriture refusés même dans une sous-requête.
2. **Base ouverte en `mode=ro`** : même si le garde était contourné, toute écriture échoue.
3. **Délai maximal de 10 s** par requête (évite un produit cartésien accidentel).

Aucun secret dans le dépôt : la clé Groq vient d'une variable d'environnement ou des secrets Streamlit. Le modèle ne s'entraîne pas sur les questions des utilisateurs.

## Mise en ligne (facultatif)

1. Pousser le dépôt sur GitHub (avec `data/chinook.sqlite`, sans clé secrète).
2. Créer une clé gratuite sur [console.groq.com/keys](https://console.groq.com/keys).
3. Sur [share.streamlit.io](https://share.streamlit.io) : « New app », choisir le dépôt, fichier principal `app.py`.
4. Dans « Advanced settings » > « Secrets » :
   ```toml
   GROQ_API_KEY = "gsk_..."
   GROQ_MODEL = "llama-3.3-70b-versatile"
   ```

   (vérifier le nom du modèle sur [console.groq.com/docs/models](https://console.groq.com/docs/models) : les modèles gratuits changent).
5. Déployer. En ligne, l'application utilise Groq (limite de 15 questions par session) ; en local, elle utilise ollama. Le choix est automatique.

Les résultats d'évaluation correspondent au modèle local, pas au modèle en ligne.

## Limites et améliorations possibles

- Une seule base (Chinook), 40 questions, un seul modèle évalué, SQLite uniquement.
- Valeurs textuelles de la base en anglais (`'Brazil'`) alors que les questions sont en français.
- Pistes : few-shot dynamique (choisir les exemples les plus proches de la question), température > 0 ou consigne « ne répète pas la requête » lors d'une correction, évaluation sur d'autres bases (Spider), jeu de test plus grand.
- **Fine-tuning** (non réalisé) : entraîner un modèle (LoRA / QLoRA) sur des centaines de paires question/SQL vérifiées, avec jeux d'entraînement, validation et test séparés, puis le comparer au modèle de base avec les mêmes 40 questions.

## Licence et crédits

- Base de données : [Chinook](https://github.com/lerocha/chinook-database) (licence libre, voir son dépôt).
- Modèles : Qwen2.5-Coder (Alibaba Cloud) via Ollama ; Llama 3.3 (Meta) via Groq pour la variante en ligne.
- Projet universitaire réalisé en binôme.
