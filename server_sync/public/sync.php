<?php
declare(strict_types=1);

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');

function respond(int $status, array $data): never
{
    http_response_code($status);
    $body = json_encode($data, JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    header('Content-Length: ' . strlen($body));
    echo $body;
    exit;
}

if (!in_array(strtolower((string) ($_SERVER['HTTPS'] ?? '')), ['on', '1'], true)) {
    respond(403, ['error' => 'HTTPS erforderlich.']);
}

if (realpath($_SERVER['DOCUMENT_ROOT'] ?? '') !== __DIR__) {
    respond(503, ['error' => 'Der Webstamm muss auf das öffentliche Dienstverzeichnis zeigen.']);
}

function enforce_login_limit(PDO $db, string $email, string $secret): void
{
    $keys = [
        hash_hmac('sha256', 'ip:' . ($_SERVER['REMOTE_ADDR'] ?? ''), $secret),
        hash_hmac('sha256', 'email:' . $email, $secret),
    ];
    sort($keys);
    $db->beginTransaction();
    $increment = $db->prepare(
        'INSERT INTO ast_sync_login_limits VALUES (?, UTC_TIMESTAMP(), 1)
         ON DUPLICATE KEY UPDATE attempts = IF(window_start <= UTC_TIMESTAMP() - INTERVAL 5 MINUTE, 1,
             LEAST(attempts + 1, 1000)),
         window_start = IF(window_start <= UTC_TIMESTAMP() - INTERVAL 5 MINUTE, UTC_TIMESTAMP(), window_start)'
    );
    $read = $db->prepare('SELECT attempts FROM ast_sync_login_limits WHERE bucket = ?');
    $limited = false;
    foreach ($keys as $key) {
        $increment->execute([$key]);
        $read->execute([$key]);
        $limited = (int) $read->fetchColumn() > 12 || $limited;
    }
    $db->commit();
    if ($limited) {
        header('Retry-After: 300');
        respond(429, ['error' => 'Zu viele Anmeldeversuche.']);
    }
}

try {
    $action = $_GET['action'] ?? '';
    $method = $_SERVER['REQUEST_METHOD'] ?? '';
    require dirname(__DIR__) . '/private/database.php';
    $config = sync_config();
    $db = sync_database($config);
    if ($action === 'health' && $method === 'GET') {
        $hasSchema = $db->query('SELECT id FROM ast_sync_dataset WHERE id=1')->fetchColumn();
        if (!$hasSchema || !shared_data_workspace($config) || !$config['shared_data_users']) {
            respond(503, ['service' => 'AST-Sync', 'ready' => false]);
        }
        respond(200, ['service' => 'AST-Sync', 'protocol' => 1, 'ready' => true]);
    }
    if ($action === 'login' && $method === 'POST') {
        $raw = file_get_contents('php://input', false, null, 0, 4097);
        $body = json_decode($raw, true);
        if (strlen($raw) > 4096 || !is_array($body)
            || !is_string($body['email'] ?? null) || !is_string($body['password'] ?? null)) {
            respond(400, ['error' => 'Ungültige Anmeldung.']);
        }
        $email = strtolower(trim($body['email']));
        $password = $body['password'];
        if (strlen($email) > 254 || !filter_var($email, FILTER_VALIDATE_EMAIL)
            || strlen($password) > 72 || str_contains($password, "\0")) {
            respond(400, ['error' => 'Ungültige Anmeldung.']);
        }
        enforce_login_limit($db, $email, $config['login_key']);
        $stmt = $db->prepare('SELECT id, password_hash FROM ast_sync_users WHERE email = ? AND active = 1');
        $stmt->execute([$email]);
        $user = $stmt->fetch();
        $valid = password_verify($password, $user['password_hash']
            ?? '$2y$10$92IXUNpkjO0rOQ5byMi.Ye4oKoEa3Ro9llC/.og/at2uheWG/igi.');
        if (!$user || !$valid) {
            respond(401, ['error' => 'Anmeldung fehlgeschlagen.']);
        }
        $token = bin2hex(random_bytes(32));
        $db->prepare('INSERT INTO ast_sync_sessions VALUES (?, ?, UTC_TIMESTAMP() + INTERVAL 1 HOUR)')
            ->execute([hash('sha256', $token), $user['id']]);
        respond(200, ['token' => $token, 'expires_in' => 3600]);
    }
    if (!preg_match('/\ABearer ([0-9a-f]{64})\z/', $_SERVER['HTTP_AUTHORIZATION'] ?? $_SERVER['REDIRECT_HTTP_AUTHORIZATION'] ?? '', $matches)) {
        respond(401, ['error' => 'Anmeldung erforderlich.']);
    }
    $hash = hash('sha256', $matches[1]);
    $session = $db->prepare(
        'SELECT u.id, u.email, u.role FROM ast_sync_sessions s JOIN ast_sync_users u ON u.id = s.user_id
         WHERE s.token_hash = ? AND s.expires_at > UTC_TIMESTAMP() AND u.active = 1'
    );
    $session->execute([$hash]);
    $user = $session->fetch();
    if (!$user) {
        respond(401, ['error' => 'Die Sitzung ist abgelaufen oder wurde widerrufen.']);
    }
    if ($action === 'status' && $method === 'GET') {
        $state = $db->query('SELECT revision, initialized FROM ast_sync_state WHERE id = 1')->fetch();
        unset($user['id']);
        respond(200, ['protocol' => 1, 'schema' => 1, 'revision' => (int) $state['revision'],
            'initialized' => (bool) $state['initialized'], 'user' => $user]);
    }
    if ($action === 'logout' && $method === 'POST') {
        $db->prepare('DELETE FROM ast_sync_sessions WHERE token_hash = ?')->execute([$hash]);
        respond(200, ['ok' => true]);
    }
    if ($action === 'trial-changes' && $method === 'GET') {
        require dirname(__DIR__) . '/private/trial.php';
        trial_changes($db);
    }
    if ($action === 'trial-save' && $method === 'POST') {
        require dirname(__DIR__) . '/private/trial.php';
        trial_save($db, (int) $user['id']);
    }
    if (in_array($action, ['data-head', 'data-read', 'data-write'], true)) {
        require dirname(__DIR__) . '/private/shared_data.php';
        shared_data($db, $config, $user, $action, $method);
    }
    respond(404, ['error' => 'Unbekannte Funktion.']);
} catch (Throwable $error) {
    if (isset($db) && $db->inTransaction()) {
        $db->rollBack();
    }
    respond(503, ['error' => 'Der Synchronisationsdienst ist vorübergehend nicht verfügbar.']);
}
