CREATE TABLE IF NOT EXISTS users (
    id INT PRIMARY KEY AUTO_INCREMENT,
    username VARCHAR(40) NOT NULL UNIQUE,
    password_hash VARCHAR(180) NOT NULL,
    role ENUM('member', 'dish_admin', 'user_admin') NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS sessions (
    token_hash CHAR(64) PRIMARY KEY,
    user_id INT NOT NULL,
    expires BIGINT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS profiles (
    user_id INT PRIMARY KEY,
    display_name VARCHAR(48) NOT NULL,
    age INT NOT NULL,
    sex ENUM('female', 'male') NOT NULL,
    height_cm DOUBLE NOT NULL,
    weight_kg DOUBLE NOT NULL,
    activity ENUM('low', 'light', 'moderate', 'high') NOT NULL,
    goal ENUM('maintain', 'lose', 'gain') NOT NULL,
    preferred_flavor VARCHAR(10) NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS ingredients (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(48) NOT NULL UNIQUE,
    category VARCHAR(24) NOT NULL,
    protein_100g DOUBLE NOT NULL,
    carbs_100g DOUBLE NOT NULL,
    fat_100g DOUBLE NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS profile_exclusions (
    user_id INT NOT NULL,
    ingredient_id INT NOT NULL,
    PRIMARY KEY (user_id, ingredient_id),
    FOREIGN KEY (user_id) REFERENCES profiles(user_id) ON DELETE CASCADE,
    FOREIGN KEY (ingredient_id) REFERENCES ingredients(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS dishes (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(48) NOT NULL UNIQUE,
    meal ENUM('breakfast', 'lunch', 'dinner') NOT NULL,
    flavor VARCHAR(10) NOT NULL,
    description VARCHAR(160) NOT NULL,
    image_key VARCHAR(128)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS dish_ingredients (
    dish_id INT NOT NULL,
    ingredient_id INT NOT NULL,
    grams INT NOT NULL,
    PRIMARY KEY (dish_id, ingredient_id),
    FOREIGN KEY (dish_id) REFERENCES dishes(id),
    FOREIGN KEY (ingredient_id) REFERENCES ingredients(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE OR REPLACE VIEW dish_nutrition AS
SELECT dish_id, SUM(grams) AS grams,
       SUM(grams * (protein_100g * 4 + carbs_100g * 4 + fat_100g * 9) / 100) AS kcal,
       SUM(grams * protein_100g / 100) AS protein,
       SUM(grams * carbs_100g / 100) AS carbs,
       SUM(grams * fat_100g / 100) AS fat
FROM dish_ingredients JOIN ingredients ON ingredients.id = dish_ingredients.ingredient_id
GROUP BY dish_id;
CREATE TABLE IF NOT EXISTS intake_records (
    id INT PRIMARY KEY AUTO_INCREMENT,
    user_id INT NOT NULL,
    dish_id INT NOT NULL,
    dish_name VARCHAR(48) NOT NULL,
    eaten_on CHAR(10) NOT NULL,
    meal ENUM('breakfast', 'lunch', 'dinner') NOT NULL,
    portions DOUBLE NOT NULL,
    kcal DOUBLE NOT NULL,
    protein DOUBLE NOT NULL,
    carbs DOUBLE NOT NULL,
    fat DOUBLE NOT NULL,
    photo MEDIUMBLOB,
    INDEX idx_intake_user_date (user_id, eaten_on, id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (dish_id) REFERENCES dishes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS intake_daily_meals (
    user_id INT NOT NULL,
    eaten_on CHAR(10) NOT NULL,
    meal ENUM('breakfast', 'lunch', 'dinner') NOT NULL,
    entries INT NOT NULL,
    kcal DOUBLE NOT NULL,
    protein DOUBLE NOT NULL,
    carbs DOUBLE NOT NULL,
    fat DOUBLE NOT NULL,
    PRIMARY KEY (user_id, eaten_on, meal),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS plans (
    id CHAR(32) PRIMARY KEY,
    user_id INT NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    request TEXT NOT NULL,
    status VARCHAR(16) NOT NULL,
    kcal DOUBLE NOT NULL,
    protein DOUBLE NOT NULL,
    carbs DOUBLE NOT NULL,
    fat DOUBLE NOT NULL,
    snapshot JSON NOT NULL,
    INDEX idx_plans_user_date (user_id, created_at, id),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS plan_meals (
    plan_id CHAR(32) NOT NULL,
    meal ENUM('breakfast', 'lunch', 'dinner') NOT NULL,
    dish_id INT NOT NULL,
    portions DOUBLE NOT NULL,
    grams DOUBLE NOT NULL,
    kcal DOUBLE NOT NULL,
    protein DOUBLE NOT NULL,
    carbs DOUBLE NOT NULL,
    fat DOUBLE NOT NULL,
    PRIMARY KEY (plan_id, meal),
    FOREIGN KEY (plan_id) REFERENCES plans(id) ON DELETE CASCADE,
    FOREIGN KEY (dish_id) REFERENCES dishes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS document_outbox (
    plan_id CHAR(32) PRIMARY KEY,
    payload JSON NOT NULL,
    delivered INT NOT NULL DEFAULT 0,
    INDEX idx_outbox_pending (delivered, plan_id),
    FOREIGN KEY (plan_id) REFERENCES plans(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Additive v5 migrations: preserve user history and built-in recipe identity.
CREATE TABLE IF NOT EXISTS disabled_users (
    user_id INT PRIMARY KEY,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS seed_recipes (
    seed_name VARCHAR(48) PRIMARY KEY,
    dish_id INT NOT NULL UNIQUE,
    FOREIGN KEY (dish_id) REFERENCES dishes(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS intake_record_weights (
    record_id INT PRIMARY KEY,
    grams DOUBLE NOT NULL,
    FOREIGN KEY (record_id) REFERENCES intake_records(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS document_deletions (
    plan_id CHAR(32) PRIMARY KEY,
    user_id INT NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Actual meals entered without a catalog recipe - additive migration.
CREATE TABLE IF NOT EXISTS manual_intake_records (
    id INT PRIMARY KEY AUTO_INCREMENT,
    user_id INT NOT NULL,
    record_kind ENUM('custom', 'skipped') NOT NULL,
    dish_name VARCHAR(240) NOT NULL,
    eaten_on CHAR(10) NOT NULL,
    meal ENUM('breakfast', 'lunch', 'dinner') NOT NULL,
    grams DOUBLE,
    amount_note VARCHAR(160),
    kcal DOUBLE,
    protein DOUBLE,
    carbs DOUBLE,
    fat DOUBLE,
    photo MEDIUMBLOB,
    INDEX idx_manual_intake_user_date (user_id, eaten_on, id),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

-- Common-unit display and manual estimate provenance.
CREATE TABLE IF NOT EXISTS catalog_intake_amounts (
    record_id INT PRIMARY KEY,
    quantity VARCHAR(24) NOT NULL,
    FOREIGN KEY (record_id) REFERENCES intake_records(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS manual_intake_estimates (
    record_id INT PRIMARY KEY,
    metadata TEXT NOT NULL,
    FOREIGN KEY (record_id) REFERENCES manual_intake_records(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
