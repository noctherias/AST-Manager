# AST-Synchronisation auf Infomaniak

Das Paket enthält den PHP-Dienst für den gemeinsamen Datenstand in AST
Verwaltung. Er benötigt PHP 8.1 oder neuer, PDO-MySQL, MariaDB/InnoDB und HTTPS.
Der Dienst läuft auf einem PHP-Webhosting. Eine bestehende Node.js-Site kann
auf ihrer bisherigen Adresse bleiben, wenn der Dienst auf einer eigenen
PHP-Subdomain eingerichtet wird.

## Bereitstellen

1. Das Serverpaket per SFTP oder SSH in einen separaten Ordner entpacken.
   Beim Update die vorhandene private Konfiguration und den MariaDB-Bestand
   sichern. Die Dateien der neuen Version in einem neuen Ordner bereitstellen
   und erst nach der Prüfung den Webstamm umstellen.
2. Im Infomaniak Manager den Webstamm der PHP-Site auf
   `server_sync/public` setzen und HTTPS einrichten. Das Verzeichnis
   `server_sync/private` liegt ausserhalb aller Webstämme. Es muss für
   andere Websites und deren PHP-Prozesse unzugänglich bleiben.
   [Webstamm bei Infomaniak ändern](https://www.infomaniak.com/en/support/faq/963/edit-a-websites-folder)
3. In `server_sync/private` eine `config.php` aus `config.example.php`
   erstellen. Den MariaDB-Host aus dem Manager, den vorgesehenen Benutzer
   und die Datenbank `lp2qfs_ast_sync` eintragen. Für eine neue Umgebung
   einen zufälligen Anmeldeschlüssel mit 64 und eine separate
   Arbeitsbereichskennung mit 32 Hex-Zeichen erzeugen. Beim Update beide
   Kennungen beibehalten. Datenbankrechte auf die AST-Datenbank beschränken.
   [MariaDB-Verwaltung bei Infomaniak](https://www.infomaniak.com/en/support/faq/1981/manage-users-and-mysqlmariadb-databases)

## Konten und Schema einrichten

Die Befehle per SSH aus `server_sync/private` ausführen.

- Ersteinrichtung mit `php install.php admin@example.ch`.
- Schema einer bestehenden Installation mit `php install.php --upgrade`
  erweitern. Diese Operation erhält bestehende Konten und Datenstände.
  Für Installation und Schema-Update sind MariaDB-Rechte zur Tabellenanlage
  nötig. Der laufende Dienst benötigt SELECT, INSERT, UPDATE und DELETE.
- Ein zweites Konto mit `php install.php --add-member person@example.ch`
  anlegen.
- Beim Anlegen eines Kontos das Kennwort über die Standardeingabe übergeben.
  Bei SSH kann Bash es verdeckt einlesen. Das Kennwort gehört weder in
  den Befehlsverlauf noch in ein Upload-Paket.

```bash
read -r -s -p 'Neues AST-Kennwort: ' ast_setup_password
printf '\n'
printf '%s\n' "$ast_setup_password" | php install.php admin@example.ch
unset ast_setup_password
```

Die freigegebenen E-Mail-Adressen in Kleinbuchstaben in
`shared_data_users` eintragen. Der Zugriff umfasst auch Personal- und
Lohndaten. `php install.php --check` prüft Schema, Paketgrösse und aktive
Konten. Ein bestehender Datenbestand und der Anmeldeschlüssel bleiben
beim blossen Softwareupdate erhalten.

## Abnahme mit zwei Desktop-Instanzen

1. `https://<Dienstadresse>/sync.php?action=health` muss HTTP 200 und
   JSON mit `"service":"AST-Sync"` und `"ready":true` liefern.
   `?action=data-head` muss ohne Anmeldung HTTP 401 liefern. Direkte
   Anfragen nach `/private/config.php` und `/private/schema.sql` dürfen
   keine Dateien ausliefern.
2. Das Windows-Paket entpacken und `Testplatz A.bat` sowie `Testplatz B.bat`
   starten. Die beiden Launcher verwenden getrennte lokale Datenordner.
   Auf beiden Instanzen die bisherige Web-Synchronisation ausgeschaltet lassen.
3. Auf Testplatz A fiktive Daten eingeben. Unter **Einstellungen →
   Gemeinsamer Datenstand** die HTTPS-Adresse des Dienstes angeben.
   Das Administratorkonto stellt den Hauptbestand einmalig bereit.
   Testplatz B meldet sich mit seinem eigenen freigegebenen Konto an und
   übernimmt den Stand. Danach auf beiden Seiten eine Änderung vornehmen
   und jeweils die Übernahme auf dem anderen Testplatz prüfen.
4. Vor dem produktiven Umstieg eine MariaDB-Sicherung erstellen und die
   Wiederherstellung in einer getrennten Datenbank prüfen. Den
   Hauptbestand aus den vorhandenen Desktop-Sicherungen festlegen.
   Arbeitsplätze mit abweichenden Beständen vor dem Beitritt über die
   Migrationsprüfung abgleichen.

Während der Anmeldung prüft die App alle drei Sekunden auf Änderungen.
Bei widersprüchlichen Änderungen bleiben beide Stände erhalten und der
Abgleich hält an. Die Sitzung endet nach einer Stunde und erfordert eine
erneute Anmeldung. Bewerbungsanhänge und bereits erstellte Exporte liegen
weiterhin am jeweiligen Dateispeicher. Der Datenstand darf höchstens
8 MiB gross sein.
