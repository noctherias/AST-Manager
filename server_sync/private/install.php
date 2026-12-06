<?php
declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}

require __DIR__ . '/database.php';

function upgrade_schema(PDO $db): void
{
    $schema = file_get_contents(__DIR__ . '/schema.sql');
    if ($schema === false) {
        throw new RuntimeException('SQL-Schema fehlt.');
    }
    foreach (explode(';', $schema) as $statement) {
        if (trim($statement) !== '') {
            $db->exec($statement);
        }
    }
}

function create_user(PDO $db, string $email, string $role): void
{
    $email = strtolower(trim($email));
    if (strlen($email) > 254 || !filter_var($email, FILTER_VALIDATE_EMAIL)) {
        throw new InvalidArgumentException('Bitte eine gültige E-Mail-Adresse angeben.');
    }
    fwrite(STDERR, "Neues Kennwort über Standardeingabe einlesen.\n");
    $password = rtrim((string) fgets(STDIN), "\r\n");
    if (strlen($password) < 14 || strlen($password) > 72 || str_contains($password, "\0")) {
        throw new InvalidArgumentException('Das Kennwort muss 14 bis 72 Bytes lang sein.');
    }
    $db->beginTransaction();
    $db->query('SELECT id FROM ast_sync_state WHERE id = 1 FOR UPDATE')->fetch();
    $userCount = (int) $db->query('SELECT COUNT(*) FROM ast_sync_users')->fetchColumn();
    if ($role === 'admin' && $userCount !== 0) {
        throw new InvalidArgumentException('Die Ersteinrichtung ist bereits abgeschlossen.');
    }
    if ($role === 'member' && $userCount === 0) {
        throw new InvalidArgumentException('Zuerst das Administratorkonto einrichten.');
    }
    $db->prepare('INSERT INTO ast_sync_users(email, password_hash, role) VALUES (?, ?, ?)')
        ->execute([$email, password_hash($password, PASSWORD_DEFAULT), $role]);
    $db->commit();
    fwrite(STDOUT, "Konto erstellt. Die Datenfreigabe wird separat in config.php gesetzt.\n");
}

function check_setup(PDO $db, array $config): void
{
    $db->query('SELECT revision,digest,payload FROM ast_sync_dataset WHERE id=1 LIMIT 0');
    if ((int) $db->query('SELECT @@max_allowed_packet')->fetchColumn() <= SYNC_DATA_LIMIT + 1024) {
        throw new InvalidArgumentException('MariaDB max_allowed_packet muss über 8 MiB liegen.');
    }
    if (!shared_data_workspace($config) || !$config['shared_data_users']) {
        throw new InvalidArgumentException('Arbeitsbereich und Datenfreigaben in config.php einrichten.');
    }
    $lookup = $db->prepare('SELECT role FROM ast_sync_users WHERE email=? AND active=1');
    $adminReady = false;
    foreach ($config['shared_data_users'] as $email) {
        $lookup->execute([$email]);
        $role = $lookup->fetchColumn();
        if (!$role) {
            throw new InvalidArgumentException('Mindestens ein freigegebener Zugang fehlt oder ist deaktiviert.');
        }
        $adminReady = $adminReady || $role === 'admin';
    }
    if (!$adminReady) {
        throw new InvalidArgumentException('Die Datenfreigabe benötigt mindestens ein aktives Administratorkonto.');
    }
    fwrite(STDOUT, "MariaDB, Datenfreigaben und Schema sind bereit. HTTPS zusätzlich am Web-Endpunkt prüfen.\n");
}

try {
    $action = $argv[1] ?? '';
    if ($argc !== ($action === '--add-member' ? 3 : 2)) {
        throw new InvalidArgumentException('Aufruf: php install.php admin@firma.ch | --upgrade | --check | --add-member E-MAIL');
    }
    $config = sync_config();
    $db = sync_database($config);
    switch ($action) {
        case '--upgrade':
            upgrade_schema($db);
            fwrite(STDOUT, "Schema aktualisiert. Bestehende Konten und Datenstände bleiben erhalten.\n");
            break;
        case '--check':
            check_setup($db, $config);
            break;
        case '--add-member':
            create_user($db, $argv[2], 'member');
            break;
        default:
            if (!filter_var(trim($action), FILTER_VALIDATE_EMAIL)) {
                throw new InvalidArgumentException('Aufruf: php install.php admin@firma.ch');
            }
            upgrade_schema($db);
            create_user($db, $action, 'admin');
    }
} catch (Throwable $error) {
    if (isset($db) && $db->inTransaction()) {
        $db->rollBack();
    }
    $message = $error instanceof InvalidArgumentException
        ? $error->getMessage() : 'Vorgang fehlgeschlagen. PHP-Konfiguration und Datenbankzugriff prüfen.';
    fwrite(STDERR, $message . "\n");
    exit(1);
}
