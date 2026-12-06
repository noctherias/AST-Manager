<?php
declare(strict_types=1);

// Save as config.php and limit its filesystem permissions to the application.
return [
    'dsn' => 'mysql:host=DATABASE_HOST;dbname=DATABASE_NAME;charset=utf8mb4',
    'user' => 'DATABASE_USER',
    'password' => 'DATABASE_PASSWORD',
    'login_key' => 'REPLACE_WITH_64_RANDOM_HEX_CHARACTERS',
    // Disabled until a test workspace and the authorized accounts are defined.
    'shared_data_workspace' => '',
    'shared_data_users' => [],
];
