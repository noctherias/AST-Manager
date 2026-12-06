# Separater AST-Synchronisationsdienst für Infomaniak

Dieser Entwicklungsstand synchronisiert synthetische Arbeitszeitbuchungen.
Es sind ausschliesslich Kennungen mit dem Präfix TEST- vorgesehen. Eine
Übernahme oder ein Abgleich der produktiven Verwaltungsdaten ist noch nicht
implementiert. Nur mit einer leeren, isolierten Testdatenbank verwenden.
Benötigt PHP 8.1 oder neuer mit PDO-MySQL.

1. Eine separate Testsubdomain mit HTTPS und eine leere MariaDB-Testdatenbank einrichten.
2. `server_sync` hochladen. Den Webstamm der Testsubdomain auf `server_sync/public`
   setzen. Der Ordner `private` muss ausserhalb aller erreichbaren Webstämme liegen.
   Den Prozesszugriff der öffentlichen Firmenwebsite auf diesen Ordner und die
   Datenbank durch getrennte Hosting-Berechtigungen ausschliessen.
3. Per SSH im Ordner `private` aus `config.example.php` eine `config.php` erstellen.
   Zugangsdaten des separaten Datenbankbenutzers einsetzen und einen zufälligen
   Schlüssel erzeugen, etwa mit `openssl rand -hex 32`. Die Datenbank benötigt
   beim ersten Aufruf Rechte zur Anlage des Schemas. Für den Betrieb genügen
   SELECT, INSERT, UPDATE und DELETE für die AST-Tabellen.
4. Das erste Administratorkonto per SSH mit `php install.php admin@example.ch`
   erstellen. Das Kennwort wird von der Standardeingabe gelesen und auf einem
   Terminal mit eingeschaltetem Echo angezeigt. In Bash kann es verdeckt
   eingelesen werden:

   ```bash
   read -r -s -p 'Neues Kennwort: ' ast_setup_password
   printf '\n'
   printf '%s\n' "$ast_setup_password" | php install.php admin@example.ch
   unset ast_setup_password
   ```

5. In der Desktop-Entwicklungsversion **Einstellungen → Zentraler Server** öffnen.
   Die HTTPS-Adresse der Testsubdomain eintragen und **Verbindung und Anmeldung
   prüfen** wählen. Erwartet wird eine erfolgreiche Anmeldung und der Hinweis,
   dass der Server auf Initialisierung wartet. Der PHP-Host muss den
   Authorization-Header an PHP weitergeben und `HTTPS=on` melden.
6. Auf zwei Instanzen der Desktop-Testversion **Einstellungen → Synchronisation
   testen** öffnen und sich am gleichen Testserver anmelden. Eine Testbuchung
   speichern. Die zweite Instanz fragt Änderungen im Normalbetrieb einmal pro
   Sekunde ab und zeigt die Buchung automatisch an. Änderungen am selben Tag
   werden anhand der zuletzt gesehenen Revision geprüft. Bei einer verlorenen
   Antwort kann dieselbe Buchung mit derselben Vorgangsnummer wiederholt werden.

Die App hält die Testtabelle und laufende Testbuchungen nur im Arbeitsspeicher.
Beim Neustart baut sie die Ansicht erneut aus dem Änderungsprotokoll auf.
Im Fehlerfall gibt es keine lokale Erfolgsmeldung. Eine abgelaufene Sitzung
verlangt eine erneute Anmeldung.

Sitzungen enden nach einer Stunde oder durch Abmelden. Ein deaktiviertes Konto
kann seine Sitzungen nicht mehr verwenden. In der Testumgebung abgelaufene
Sitzungen und veraltete Anmeldebuckets regelmässig mit administrativem Zugriff
bereinigen. PHP-Fehlerausgabe im Browser deaktivieren.

## Gemeinsamer Datenstand im Testbetrieb

Der zusätzliche Desktop-Bereich **Gemeinsamer Datenstand** überträgt die
Fachdaten aller Desktop-Module als gemeinsamen, versionierten Bestand.
Anmeldeinformationen, Exportpfade und das lokale Auditprotokoll werden nicht
übertragen. Für Bewerbungsunterlagen werden die Referenzen übertragen, die
Dateien selbst brauchen einen getrennten gemeinsamen Speicher.

1. Den Dienst und das aktuelle Schema in einer isolierten Umgebung mit
   fiktiven Datensätzen einrichten. Bei einer bestehenden Testinstallation
   das Schema über einen Datenbankzugang mit DDL-Rechten aktualisieren.
2. In der privaten Konfiguration eine neue, zufällige Arbeitsbereichskennung
   mit 32 Hex-Zeichen und die explizit freigegebenen E-Mail-Adressen eintragen.
   Eine Freigabe umfasst sämtliche Fachdaten, einschliesslich Lohn- und
   Personaldaten. Die Freigabeliste ist bei Auslieferung leer.
3. Die bisherige Web-Synchronisation auf allen Testarbeitsplätzen ausschalten.
   Als Administration einen Hauptbestand in der Desktop-App einmalig
   bereitstellen. Weitere Arbeitsplätze können mit leerem oder identischem
   Bestand beitreten. Verschiedene bestehende Bestände vor dem Beitritt über
   die Migrationsprüfung zusammenführen.
4. Die App prüft während der Anmeldung alle drei Sekunden auf Änderungen.
   Wenn zwei Arbeitsplätze unterschiedliche Änderungen zum gleichen
   Ausgangsstand haben, stoppt der Abgleich und lässt beide Stände intakt.
   Für den Abgleich nach Sitzungsablauf erneut anmelden.

Vor dem Betrieb mit echten Daten sind die Bereitstellung auf dem endgültigen
HTTPS-Endpunkt, Zugriff mit getrennten Benutzerkonten, Konfliktbehandlung,
Dateispeicher sowie ein erfolgreicher Sicherungs- und Wiederherstellungstest
noch abzunehmen.
