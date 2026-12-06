<?php
declare(strict_types=1);

const DATA_LIMIT = 8388608;

function shared_data(PDO $db, array $config, array $user, string $action, string $method): never
{
    // Each enabled account must be entitled to read and update the entire
    // shared dataset. Ordinary pilot accounts cannot access these actions.
    if (!in_array($user['email'], $config['shared_data_users'] ?? [], true)) {
        respond(403, ['error' => 'Kein Zugriff auf den gemeinsamen Datenstand.']);
    }
    $workspace = $config['shared_data_workspace'] ?? '';
    if (!is_string($workspace) || !preg_match('/\A[0-9a-f]{32}\z/', $workspace)) {
        respond(503, ['error' => 'Kein gemeinsamer Datenstand konfiguriert.']);
    }
    if ($method === 'GET' && in_array($action, ['data-head', 'data-read'], true)) {
        $columns = $action === 'data-read' ? 'revision,digest,payload' : 'revision,digest';
        $row = $db->query("SELECT $columns FROM ast_sync_dataset WHERE id=1")->fetch();
        $head = ['workspace' => $workspace, 'revision' => (int) $row['revision'], 'digest' => $row['digest']];
        if ($action === 'data-read') {
            if (!$head['revision']) {
                respond(409, ['error' => 'Der zentrale Bestand ist leer.']);
            }
            $head['data'] = json_decode($row['payload'], false, 32, JSON_THROW_ON_ERROR);
        }
        respond(200, $head);
    }
    if ($method !== 'POST' || $action !== 'data-write') {
        respond(404, ['error' => 'Unbekannte Funktion.']);
    }
    $raw = file_get_contents('php://input', false, null, 0, DATA_LIMIT + 1);
    if ($raw === false || strlen($raw) > DATA_LIMIT) {
        respond(413, ['error' => 'Der gemeinsame Datenstand ist zu gross.']);
    }
    $body = json_decode($raw, false, 32);
    $expected = $body->expected_revision ?? null;
    $dataset = $body->data ?? null;
    $digest = $body->digest ?? null;
    if (!is_int($expected) || $expected < 0 || !is_string($digest)
        || !is_object($dataset) || ($dataset->schema ?? null) !== 18
        || !is_object($dataset->tables ?? null) || !is_object($dataset->settings ?? null)) {
        respond(400, ['error' => 'Ungültiger Datenstand.']);
    }
    $payload = json_encode(
        canonical_data($dataset), JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE
        | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_LINE_TERMINATORS
    );
    if (!hash_equals(hash('sha256', $payload), $digest)) {
        respond(400, ['error' => 'Ungültige Prüfsumme.']);
    }
    $db->beginTransaction();
    $current = $db->query('SELECT revision,digest FROM ast_sync_dataset WHERE id=1 FOR UPDATE')->fetch();
    $revision = (int) $current['revision'];
    if ($revision === 0 && $user['role'] !== 'admin') {
        $db->rollBack();
        respond(403, ['error' => 'Nur die Administration kann den Bestand initialisieren.']);
    }
    if (hash_equals($current['digest'], $digest)) {
        $db->commit();
        respond(200, ['workspace' => $workspace, 'revision' => $revision, 'digest' => $digest]);
    }
    if ($revision !== $expected) {
        $db->rollBack();
        respond(409, ['error' => 'Der Server hat inzwischen einen neueren Stand.']);
    }
    $revision++;
    $db->prepare('UPDATE ast_sync_dataset SET revision=?,digest=?,payload=? WHERE id=1')
        ->execute([$revision, $digest, $payload]);
    $db->commit();
    respond(200, ['workspace' => $workspace, 'revision' => $revision, 'digest' => $digest]);
}

function canonical_data(mixed $value): mixed
{
    if (is_array($value)) {
        return array_map('canonical_data', $value);
    }
    if (is_object($value)) {
        $entries = get_object_vars($value);
        ksort($entries, SORT_STRING);
        return (object) array_map('canonical_data', $entries);
    }
    return $value;
}
