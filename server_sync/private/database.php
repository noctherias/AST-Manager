<?php
declare(strict_types=1);

function sync_config(): array
{
    $config = require __DIR__ . '/config.php';
    if (!preg_match('/\A[0-9a-f]{64}\z/', $config['login_key'] ?? '')) {
        throw new RuntimeException('Invalid configuration.');
    }
    return $config;
}

function sync_database(array $config): PDO
{
    return new PDO($config['dsn'], $config['user'], $config['password'], [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
        PDO::ATTR_EMULATE_PREPARES => false,
    ]);
}
