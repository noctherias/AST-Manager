<?php
declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}

require __DIR__ . '/database.php';

try {
    $email = strtolower(trim($argv[1] ?? ''));
    if (strlen($email) > 254 || !filter_var($email, FILTER_VALIDATE_EMAIL)) {
        throw new InvalidArgumentException('Aufruf: php install.php admin@firma.ch');
    }
    fwrite(STDERR, "Neues Administratorkennwort über Standardeingabe einlesen.\n");
    $password = rtrim((string) fgets(STDIN), "\r\n");
    if (strlen($password) < 14 || strlen($password) > 72 || str_contains($password, "\0")) {
        throw new InvalidArgumentException('Das Kennwort muss 14 bis 72 Bytes lang sein.');
    }
    $db = sync_database(sync_config());
    foreach (explode(';', file_get_contents(__DIR__ . '/schema.sql')) as $statement) {
        if (trim($statement) !== '') {
            $db->exec($statement);
        }
    }
    $db->beginTransaction();
    $db->query('SELECT id FROM ast_sync_state WHERE id = 1 FOR UPDATE')->fetch();
    if ((int) $db->query('SELECT COUNT(*) FROM ast_sync_users')->fetchColumn() !== 0) {
        $db->rollBack();
        throw new InvalidArgumentException('Die Ersteinrichtung ist bereits abgeschlossen.');
    }
    $stmt = $db->prepare("INSERT INTO ast_sync_users(email, password_hash, role) VALUES (?, ?, 'admin')");
    $stmt->execute([$email, password_hash($password, PASSWORD_DEFAULT)]);
    $db->commit();
    fwrite(STDOUT, "Administratorkonto erstellt. Es wurden keine Verwaltungsdaten übernommen.\n");
} catch (InvalidArgumentException $error) {
    fwrite(STDERR, $error->getMessage() . "\n");
    exit(1);
} catch (Throwable $error) {
    fwrite(STDERR, "Installation fehlgeschlagen. PHP-Konfiguration und Datenbankzugriff prüfen.\n");
    exit(1);
}
