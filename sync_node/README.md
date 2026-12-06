# AST-Synchronisation in Infomaniak einrichten

Du brauchst zwei Dateien aus demselben GitHub-Testrelease.

- **AST-Infomaniak-Node-Sync.zip** für Infomaniak
- **AST-Verwaltung-Sync-Vorschau-Windows.zip** für Windows

Beginne mit Testdaten. Die Testversion verwendet eigene Datenordner.

## 1. Node.js im Infomaniak Manager starten

1. Öffne **Infomaniak Manager → Web & Domains** und wähle dein Hosting.
2. Für einen ersten Test kannst du eine freie Subdomain wie
   **sync-test.ast-elektro.ch** als Website einrichten. Wähle
   **Erweiterte Technologien → Node.js**. Falls die Zieladresse bereits eine
   Node.js-Website ist, kannst du deren Projektverwaltung verwenden.
3. Wähle **Node.js 24**, **Ein bestehendes Projekt importieren** und **.ZIP**.
   Lade **AST-Infomaniak-Node-Sync.zip** hoch. Die ZIP direkt hochladen,
   ohne sie vorher zu entpacken.
4. In der Maske **Node.js konfigurieren** trägst du Folgendes ein.

   | Feld | Wert |
   | --- | --- |
   | Einen Build-Befehl verwenden | Haken entfernen |
   | Ausführungsbefehl | `npm start` |
   | Empfangsport | `3000` |
   | Anwendung nach der Installation ausführen | Ein |

5. Klicke auf **Installation abschliessen**. Prüfe, dass HTTPS für die
   gewählte Subdomain aktiv ist.
6. Öffne bei **Ausführung der Anwendung** die **Konsole**. Wenn dort
   **AST-Sync bereit auf Port …** steht, läuft der Dienst.

[Node.js-Website bei Infomaniak erstellen](https://www.infomaniak.com/en/support/faq/2537/create-a-nodejs-website-with-infomaniak).
[Startbefehl und Port einstellen](https://www.infomaniak.com/en/support/faq/2535/modify-the-configuration-of-an-infomaniak-nodejs-site).

### Bestehende Testversion aktualisieren

Falls Node.js im Manager aktiv ist und du trotzdem die Wartungsseite siehst,
verwende das korrigierte Serverpaket. Bei einem vorhandenen Projekt genügt
es, die Datei `server.mjs` im Ausführungsordner durch die neue Version
zu ersetzen. Klicke danach auf **Neu starten** und öffne die HTTPS-Adresse
ohne `:3000`. Node.js lauscht damit auch an der Schnittstelle, über die
Infomaniak Anfragen an den Dienst weiterleitet.

## 2. Erstes Konto und zwei PCs freigeben

1. Kopiere aus der **Infomaniak-Startkonsole** den **einmaligen
   AST-Einrichtungscode**.
2. Öffne die HTTPS-Adresse deiner neuen Website im Browser. Klicke
   auf **Erstes AST-Konto einrichten**. Füge den Code ein, gib deine
   E-Mail-Adresse und ein neues Kennwort ein und klicke auf **Konto anlegen**.
3. Klicke auf **Ersten PC freigeben**. Gib deine AST-Admin-Anmeldung und
   einen Namen für den PC ein, zum Beispiel **Büro-PC**. Klicke
   auf **PC freigeben**. Kopiere den angezeigten Geräteschlüssel.
4. Für den zweiten PC gehst du genauso vor. Gib ihm einen anderen
   Namen, zum Beispiel **Laptop**. Verwende dort seinen eigenen Schlüssel.

Geräteschlüssel werden einmal angezeigt. Du kannst einen Schlüssel ersetzen,
indem du unter **PC freigeben** den betreffenden PC-Namen eingibst,
**PC sperren** klickst und danach denselben Namen wieder freigibst.

## 3. In Windows testen

1. Entpacke das **Windows-ZIP**. Starte **Testplatz A.bat**. Öffne
   **Einstellungen → Gemeinsamer Datenstand**.
2. Gib die **HTTPS-Adresse deiner neuen Website**, die **AST-E-Mail**,
   das **AST-Kennwort** und den **Geräteschlüssel des ersten PCs** ein.
3. Lege auf Testplatz A fiktive Datensätze an. Klicke einmal auf
   **Hauptbestand einmalig bereitstellen**.
4. Öffne **Testplatz B.bat** oder starte das Paket auf dem zweiten PC.
   Gib die Adresse und Anmeldung sowie den eigenen Geräteschlüssel ein.
   Klicke auf **Anmelden und automatisch abgleichen**. Die Einträge von
   Testplatz A sollen nach wenigen Sekunden angezeigt werden.

Weitere Anmeldungen kannst du auf der Website unter **Konto hinzufügen**
anlegen. Jeder freigegebene Benutzer sieht den gesamten gemeinsamen
Datenstand. Wenn zwei Arbeitsplätze verschiedene Änderungen am selben
Datenstand speichern, meldet AST einen Konflikt und erhält beide Stände.

## Zum Serverbetrieb

Die Datenbank liegt standardmässig im Infomaniak-Benutzerverzeichnis unter
`~/.ast-sync-node/ast-sync.sqlite3`, ausserhalb der Projektdateien. Bei mehreren
getrennten AST-Diensten auf dem gleichen Hosting muss jeder Dienst über
`AST_SYNC_DATA_DIR` einen eigenen Speicherordner erhalten. Vor dem Einsatz
echter Daten sind der Abgleich auf Infomaniak und eine wiederherstellbare
SQLite-Sicherung zu prüfen. Bewerbungsdateien und erzeugte Exporte bleiben
am jeweiligen Dateispeicher.
