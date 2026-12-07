# Résultats Text-to-SQL sur Chinook

## Exactitude d'exécution par niveau de difficulté

| Configuration | Simple (15) | Jointure (15) | Agrégat (10) | Total (40) |
|---|---|---|---|---|
| Sans exemples | 14/15 (93 %) | 12/15 (80 %) | 9/10 (90 %) | 35/40 (88 %) |
| Sans exemples + correction | 14/15 (93 %) | 12/15 (80 %) | 9/10 (90 %) | 35/40 (88 %) |
| 3 exemples | 15/15 (100 %) | 13/15 (87 %) | 9/10 (90 %) | 37/40 (92 %) |
| 3 exemples + correction | 15/15 (100 %) | 13/15 (87 %) | 9/10 (90 %) | 37/40 (92 %) |

Boucle de correction (Sans exemples + correction) : **0** question(s) sauvée(s) : aucune.

Boucle de correction (3 exemples + correction) : **0** question(s) sauvée(s) : aucune.

## Analyse des erreurs (3 exemples + correction)

| Type d'erreur | Nombre |
|---|---|
| Valeurs différentes (même forme) | 2 |
| Mauvais nombre de lignes (filtre, jointure ou agrégat) | 1 |

## Détail des échecs

### Q25 [jointure] — Valeurs différentes (même forme)
- Question : Qui est le supérieur hiérarchique de Nancy Edwards ?
- Requête de référence : `SELECT m.FirstName, m.LastName FROM Employee e JOIN Employee m ON e.ReportsTo = m.EmployeeId WHERE e.FirstName = 'Nancy' AND e.LastName = 'Edwards';`
- Requête générée : `SELECT e.FirstName, e.LastName FROM Employee e JOIN Employee m ON e.ReportsTo = m.EmployeeId WHERE e.FirstName = 'Nancy' AND e.LastName = 'Edwards';`
- Détail : attendu 1x2, obtenu 1x2
- Essais utilisés : 1

### Q29 [jointure] — Mauvais nombre de lignes (filtre, jointure ou agrégat)
- Question : Quels employés sont conseillers d'au moins un client brésilien ?
- Requête de référence : `SELECT DISTINCT e.FirstName, e.LastName FROM Employee e JOIN Customer c ON c.SupportRepId = e.EmployeeId WHERE c.Country = 'Brazil' ORDER BY e.LastName;`
- Requête générée : `SELECT Employee.FirstName, Employee.LastName FROM Employee JOIN Customer ON Customer.SupportRepId = Employee.EmployeeId WHERE Customer.Country = 'Brazil';`
- Détail : attendu 3x2, obtenu 5x2
- Essais utilisés : 1

### Q40 [agrégat] — Valeurs différentes (même forme)
- Question : Quel est le genre le plus vendu, en quantité ?
- Requête de référence : `SELECT Genre.Name, SUM(InvoiceLine.Quantity) AS qte FROM Genre JOIN Track ON Track.GenreId = Genre.GenreId JOIN InvoiceLine ON InvoiceLine.TrackId = Track.TrackId GROUP BY Genre.GenreId ORDER BY qte DESC LIMIT 1;`
- Requête générée : `SELECT T2.Name, SUM(T1.Quantity) AS TotalQuantity FROM InvoiceLine AS T1 JOIN Track AS T2 ON T1.TrackId = T2.TrackId JOIN Genre AS T3 ON T2.GenreId = T3.GenreId GROUP BY T3.Name ORDER BY TotalQuantity DESC LIMIT 1;`
- Détail : attendu 1x2, obtenu 1x2
- Essais utilisés : 1
