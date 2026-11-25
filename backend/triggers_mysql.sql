CREATE TRIGGER intake_after_insert
AFTER INSERT ON intake_records
FOR EACH ROW
INSERT INTO intake_daily_meals
VALUES (NEW.user_id, NEW.eaten_on, NEW.meal, 1, NEW.kcal, NEW.protein, NEW.carbs, NEW.fat)
ON DUPLICATE KEY UPDATE
    entries = entries + 1, kcal = kcal + NEW.kcal, protein = protein + NEW.protein,
    carbs = carbs + NEW.carbs, fat = fat + NEW.fat
-- next-trigger
CREATE TRIGGER intake_after_delete
AFTER DELETE ON intake_records
FOR EACH ROW
BEGIN
    UPDATE intake_daily_meals SET entries = entries - 1, kcal = kcal - OLD.kcal,
        protein = protein - OLD.protein, carbs = carbs - OLD.carbs, fat = fat - OLD.fat
    WHERE user_id = OLD.user_id AND eaten_on = OLD.eaten_on AND meal = OLD.meal;
    DELETE FROM intake_daily_meals
    WHERE user_id = OLD.user_id AND eaten_on = OLD.eaten_on AND meal = OLD.meal AND entries = 0;
END
