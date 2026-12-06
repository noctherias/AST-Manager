<?php
declare(strict_types=1);

const SYNC_DATA_LIMIT = 8388608;

function sync_config(): array
{
    $config = require __DIR__ . '/config.php';
    if (!is_array($config) || !is_string($config['login_key'] ?? null)
        || !preg_match('/\A[0-9a-f]{64}\z/', $config['login_key'])) {
        throw new RuntimeException('Invalid configuration.');
    }
    $users = $config['shared_data_users'] ?? [];
    if (!is_array($users)) {
        throw new RuntimeException('Invalid data permissions.');
    }
    foreach ($users as $email) {
        if (!is_string($email) || $email !== strtolower($email) || !filter_var($email, FILTER_VALIDATE_EMAIL)) {
            throw new RuntimeException('Invalid data permissions.');
        }
    }
    $config['shared_data_users'] = $users;
    return $config;
}

function shared_data_workspace(array $config): ?string
{
    $workspace = $config['shared_data_workspace'] ?? null;
    return is_string($workspace) && preg_match('/\A[0-9a-f]{32}\z/', $workspace) ? $workspace : null;
}

function sync_database(array $config): PDO
{
    return new PDO($config['dsn'], $config['user'], $config['password'], [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
        PDO::ATTR_EMULATE_PREPARES => false,
    ]);
}
