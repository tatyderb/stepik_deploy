# SQL: добавление пользователя
lesson: 0

## SQL Добавление пользователя

Добавьте в таблицу `users` пользователя с именем `Fluttershy`.
Существующие записи должны сохраниться.

INIT
CREATE TABLE users (
    id INT PRIMARY KEY AUTO_INCREMENT,
    name VARCHAR(20)
);

INSERT INTO users (name)
VALUES ('Rainbow Dash'), ('Twilight Sparkle');

SOLUTION
INSERT INTO users (name)
VALUES ('Fluttershy');

CHECK
def check(query, result):
    cursor.execute("SELECT id, name FROM users ORDER BY id")
    expected = [
        (1, "Rainbow Dash"),
        (2, "Twilight Sparkle"),
        (3, "Fluttershy"),
    ]
    if list(cursor.fetchall()) == expected:
        return True
    return False, "Добавьте Fluttershy, сохранив существующие записи."

CONFIG
score: 1
allow_any_query: true
allow_multiple_queries: false
