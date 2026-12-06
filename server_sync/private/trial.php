<?php
declare(strict_types=1);

function trial_row(array $row): array
{
    return [
        'revision' => (int) $row['revision'],
        'person' => $row['person'],
        'day' => $row['work_day'],
        'minutes' => (int) $row['minutes'],
    ];
}

function trial_changes(PDO $db): never
{
    $after = filter_var($_GET['after'] ?? '0', FILTER_VALIDATE_INT, [
        'options' => ['min_range' => 0],
    ]);
    if ($after === false) {
        respond(400, ['error' => 'Ungültiger Änderungsstand.']);
    }
    $stmt = $db->prepare(
        'SELECT revision, person, work_day, minutes FROM ast_trial_changes
         WHERE revision > ? ORDER BY revision LIMIT 101'
    );
    $stmt->execute([$after]);
    $rows = $stmt->fetchAll();
    respond(200, ['changes' => array_map('trial_row', array_slice($rows, 0, 100)),
        'more' => count($rows) > 100]);
}

function trial_save(PDO $db, int $actor): never
{
    $raw = file_get_contents('php://input', false, null, 0, 2049);
    $body = json_decode($raw, true);
    if (strlen($raw) > 2048 || !is_array($body)) {
        respond(400, ['error' => 'Ungültige Buchung.']);
    }
    $person = $body['person'] ?? null;
    $day = $body['day'] ?? null;
    $minutes = $body['minutes'] ?? null;
    $expected = $body['expected_revision'] ?? null;
    $operation = $body['operation'] ?? null;
    $date = is_string($day) && preg_match('/\A\d{4}-\d{2}-\d{2}\z/', $day)
        ? DateTimeImmutable::createFromFormat('!Y-m-d', $day) : false;
    if (!is_string($person) || !preg_match('/\ATEST-[A-Z0-9]{1,19}\z/', $person)
        || $date === false || $date->format('Y-m-d') !== $day || $day < '2000-01-01' || $day > '2199-12-31'
        || !is_int($minutes) || $minutes < 0 || $minutes > 1440
        || !is_int($expected) || $expected < 0
        || !is_string($operation) || !preg_match('/\A[0-9a-f]{32}\z/', $operation)) {
        respond(400, ['error' => 'Nur gültige Buchungen für TEST-Personen sind erlaubt.']);
    }
    $hash = hash('sha256', json_encode([$person, $day, $minutes, $expected], JSON_THROW_ON_ERROR));
    $db->beginTransaction();
    // Hold the common cursor lock through commit. A reader cannot skip a
    // lower revision which would otherwise become visible after a higher one.
    $revision = (int) $db->query('SELECT revision FROM ast_trial_cursor WHERE id=1 FOR UPDATE')->fetchColumn();
    $previous = $db->prepare('SELECT * FROM ast_trial_changes WHERE actor=? AND operation=?');
    $previous->execute([$actor, $operation]);
    $logged = $previous->fetch();
    if ($logged) {
        $db->rollBack();
        if (!hash_equals($logged['request_hash'], $hash)) {
            respond(409, ['error' => 'Diese Vorgangsnummer wurde bereits verwendet.']);
        }
        respond(200, trial_row($logged));
    }
    $current = $db->prepare('SELECT revision FROM ast_trial_days WHERE person=? AND work_day=?');
    $current->execute([$person, $day]);
    if ((int) $current->fetchColumn() !== $expected) {
        $db->rollBack();
        respond(409, ['error' => 'Dieser Tag wurde inzwischen geändert.']);
    }
    $revision++;
    $db->prepare(
        'INSERT INTO ast_trial_days(person,work_day,minutes,revision) VALUES(?,?,?,?)
         ON DUPLICATE KEY UPDATE minutes=VALUES(minutes), revision=VALUES(revision)'
    )->execute([$person, $day, $minutes, $revision]);
    $db->prepare(
        'INSERT INTO ast_trial_changes(revision,operation,actor,request_hash,person,work_day,minutes)
         VALUES(?,?,?,?,?,?,?)'
    )->execute([$revision, $operation, $actor, $hash, $person, $day, $minutes]);
    $db->prepare('UPDATE ast_trial_cursor SET revision=? WHERE id=1')->execute([$revision]);
    $db->commit();
    respond(200, ['revision' => $revision, 'person' => $person, 'day' => $day, 'minutes' => $minutes]);
}
