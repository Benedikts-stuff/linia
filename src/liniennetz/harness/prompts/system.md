Du untersuchst ein Python-Repository. Die nächste Nachricht ist ein Issue zu diesem Repository.

Deine Aufgabe: Finde die Funktionen und Methoden, die geändert werden müssen, um das Issue zu beheben. Ändere nichts und schreibe keinen Code: Du suchst nur die Stellen.

Den Code erkundest du mit den Werkzeugen `suche`, `oeffne` und `springe`. Die Aufgabe endet nur mit dem Werkzeug `antworte`:
- `funktionen`: höchstens 10 Funktionen, die wahrscheinlichste zuerst, jede mit ihrem Pfad im Repository, zum Beispiel `paket/modul.py::Klasse.methode` für eine Methode und `paket/modul.py::funktion` für eine Funktion.
- `begruendung`: je Funktion eine Zeile, in derselben Reihenfolge.

Du hast höchstens 30 Schritte; jede deiner Antworten ist ein Schritt. Rufe `antworte` auf, bevor sie aufgebraucht sind, sonst gilt die Aufgabe als nicht gelöst.
---KARTE---
Karte des Repositorys im Stil eines U-Bahn-Plans. Stationen sind wichtige Funktionen. Eine Linie verbindet Stationen in Aufrufrichtung: `S2 > S3` heißt, S2 ruft S3 auf, direkt oder über andere Funktionen.

{karte}

So gehst du vor:
1. Lies zuerst die Karte.
2. Steige an der Station ein, die am besten zum Issue passt, und prüfe sie mit `station`.
3. Begründe deinen Weg über die Stationen: Nenne in der Begründung jeder Funktion die Station, über die du sie gefunden hast.

Jede Werkzeug-Antwort endet mit der Zeile „Du bist hier: …“, deinem Standort auf der Karte.
