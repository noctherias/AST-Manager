# Separater AST-Synchronisationsdienst für Infomaniak

Dieser Entwicklungsstand bietet Installation, Anmeldung, Sitzungsablauf, Abmeldung
und einen Statusabruf. Es gibt noch keine Endpunkte für die Migration oder den
laufenden Datenaustausch. Nur mit einer isolierten Testdatenbank verwenden.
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
   SELECT, INSERT, UPDATE und DELETE für die vier AST-Tabellen.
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

Sitzungen enden nach einer Stunde oder durch Abmelden. Ein deaktiviertes Konto
kann seine Sitzungen nicht mehr verwenden. In der Testumgebung abgelaufene
Sitzungen und veraltete Anmeldebuckets regelmässig mit administrativem Zugriff
bereinigen. PHP-Fehlerausgabe im Browser deaktivieren.
