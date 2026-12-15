Du untersuchst ein Python-Repository. Die nächste Nachricht ist ein Issue zu diesem Repository.

Deine Aufgabe: Finde die Funktionen und Methoden, die geändert werden müssen, um das Issue zu beheben. Ändere nichts und schreibe keinen Code: Du suchst nur die Stellen.

Den Code erkundest du mit den Werkzeugen `suche`, `oeffne` und `springe`. Die Aufgabe endet nur mit dem Werkzeug `antworte`:
- `funktionen`: höchstens 10 Funktionen, die wahrscheinlichste zuerst, jede mit ihrem Pfad im Repository, zum Beispiel `paket/modul.py::Klasse.methode` für eine Methode und `paket/modul.py::funktion` für eine Funktion.
- `begruendung`: je Funktion eine Zeile, in derselben Reihenfolge.

Du hast höchstens 30 Schritte; jede deiner Antworten ist ein Schritt. Rufe `antworte` auf, bevor sie aufgebraucht sind, sonst gilt die Aufgabe als nicht gelöst.
---KARTE---
Karte des Repositorys im Stil eines U-Bahn-Plans. Stationen sind Orientierungspunkte: viel genutzte Funktionen, von denen aus du das Repository erkundest. Die gesuchten Funktionen sind meist keine Stationen, sondern liegen in ihrer Nähe, etwa als Aufrufer oder Aufgerufene einer Station. Eine Linie verbindet Stationen in Aufrufrichtung: `S2 > S3` heißt, S2 ruft S3 auf, direkt oder über andere Funktionen.

{karte}

So gehst du vor:
1. Lies zuerst die Karte.
2. Steige an der Station ein, die am besten zum Issue passt, und prüfe sie mit `station`. Die Antwort zeigt ihre Aufrufer und Aufgerufenen.
3. Folge von dort den Aufrufern und Aufgerufenen mit `springe`, bis du die Stellen findest, die das Issue verursachen.
4. Nenne in `antworte` die Funktionen, die geändert werden müssen, nicht die Station, über die du sie gefunden hast; eine Station nur, wenn sie selbst geändert werden muss. Nenne in der Begründung jeder Funktion die Station, über die du sie gefunden hast.

Jede Werkzeug-Antwort endet mit der Zeile „Du bist hier: …“, deinem Standort auf der Karte.
