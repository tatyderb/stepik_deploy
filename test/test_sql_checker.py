"""Проверки сгенерированного модуля """

from datetime import date, datetime
from decimal import Decimal, localcontext
import json
import sqlite3
from pathlib import Path

import pytest

from src.step_sql import StepSql
from src.lesson import Lesson
from src.export.dump import get_exporter
from src.sql_checker import dump_sql_json, extract_sql_tests, generate_sql_check, load_sql_json


class SqliteCursor:
    """Адаптер курсора к используемой части интерфейса MySQL"""

    def __init__(self, connection):
        self.cursor = connection.cursor()
        self.description = None
        self.rows = []

    def execute(self, query):
        self.cursor.execute(query)
        self.description = self.cursor.description
        self.rows = self.cursor.fetchall() if self.description else []
        return len(self.rows) if self.description else self.cursor.rowcount

    def fetchall(self):
        return self.rows


@pytest.fixture
def database():
    """Создаёт базу с пользователями и заказами для каждого теста"""
    connection = sqlite3.connect(':memory:')
    connection.executescript('''
        CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, balance INTEGER);
        INSERT INTO users VALUES (1, 'Анна', 100), (2, 'Борис', 200);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, user_id INTEGER, amount INTEGER);
        INSERT INTO orders VALUES (1, 1, 10), (2, 1, 20), (3, 2, 40);
    ''')
    yield SqliteCursor(connection)
    connection.close()


def make_checker(blocks, cursor=None):
    """Компилирует именно код, который StepKIT отправляет в Stepik."""
    step = StepSql()
    step.parse('TEST\n' + '\n'.join(
        target + '\n----\n' + json.dumps(expected, ensure_ascii=False) + '\n===='
        for target, expected in blocks))
    namespace = {'cursor': cursor}
    exec(step.to_dict()['stepSource']['block']['source']['check_code'], namespace)
    return namespace['check'], step


def submit(cursor, query):
    """Формирует результат в формате, описанном документацией Stepik."""
    affected = cursor.execute(query)
    return {'rows': cursor.fetchall(),
            'columns': [col[0] for col in cursor.description] if cursor.description else [],
            'affected_rows': affected}


@pytest.mark.parametrize('query, valid', [
    ("INSERT INTO users (name) VALUES ('Fluttershy');", True),
    ("REPLACE INTO users (id, name) VALUES (1, 'insert'), (3, 'Fluttershy');", False),
    ("INSERT INTO users (name) VALUES ('Fluttershy'); DELETE FROM users WHERE id = 1;", False),
])
def test_manual_example_preserves_existing_users(query, valid):
    """Исполняет CHECK из примера: новый пользователь не оправдывает порчу старых."""
    example = Path(__file__).resolve().parents[1] / 'examples' / 'step_sql.md'
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown(example.read_text(encoding='utf8'))
    step = lesson.steps[0]
    connection = sqlite3.connect(':memory:')
    try:
        # Меняем только синтаксис автоинкремента для локальной SQLite.
        init_sql = step.init_sql.replace('INT PRIMARY KEY AUTO_INCREMENT',
                                         'INTEGER PRIMARY KEY AUTOINCREMENT')
        connection.executescript(init_sql)
        connection.executescript(query)
        namespace = {'cursor': connection.cursor()}
        exec(step.check_code, namespace)
        verdict = namespace['check'](query, {})
        assert (verdict is True) is valid
        if not valid:
            assert verdict == (False, 'Добавьте Fluttershy, сохранив существующие записи.')
    finally:
        connection.close()


def test_join_group_by_and_columns(database):
    """Принимает правильную группировку и отклоняет неверные данные и заголовки."""
    query = ('SELECT u.name, SUM(o.amount) AS total FROM users u '
             'JOIN orders o ON u.id=o.user_id GROUP BY u.name ORDER BY u.name')
    check, _ = make_checker([('RESULT', {'columns': ['name', 'total'],
                                        'rows': [['Анна', 30], ['Борис', 40]]})])
    assert check(query, submit(database, query)) is True
    assert check('', {'rows': [['Анна', 10], ['Борис', 40]], 'columns': ['name', 'total']})[0] is False
    assert check('', {'rows': [['Анна', 30], ['Борис', 40]], 'columns': ['name', 'sum']})[0] is False


@pytest.mark.parametrize('query, valid', [
    ("INSERT INTO users VALUES (3, 'Вера', 0)", True),
    ("INSERT INTO users VALUES (3, 'Галина', 0)", False),
    ("DELETE FROM users WHERE id=1", False),
])
def test_insert_and_preserved_rows(database, query, valid):
    """Проверяет состояние базы, включая сохранность исходных записей."""
    check, _ = make_checker([
        ('SELECT id, name FROM users ORDER BY id', [[1, 'Анна'], [2, 'Борис'], [3, 'Вера']]),
        ('SELECT COUNT(*) FROM orders', [[3]]),
    ], database)
    result = submit(database, query)
    verdict = check(query, result)
    assert (verdict is True) is valid


def test_multiple_statements_and_multiple_tables(database):
    """Проверяет результаты UPDATE и DELETE, а затем обе изменённые таблицы."""
    queries = ['UPDATE users SET balance=balance-10 WHERE id=1', 'DELETE FROM orders WHERE id=1']
    results = [submit(database, query) for query in queries]
    check, _ = make_checker([
        ('RESULT 1', {'affected_rows': 1}),
        ('RESULT 2', {'affected_rows': 1}),
        ('SELECT balance FROM users ORDER BY id', [[90], [200]]),
        ('SELECT id FROM orders ORDER BY id', [[2], [3]]),
    ], database)
    assert check(';'.join(queries), results) is True
    assert check('', results[:1])[0] is False
    check, _ = make_checker([('RESULT', [])])
    assert check('', results)[0] is False


def test_create_table_and_window_query(database):
    """Проверяет созданную таблицу и результат оконной функции."""
    submit(database, 'CREATE TABLE totals AS SELECT user_id, SUM(amount) AS total FROM orders GROUP BY user_id')
    check, _ = make_checker([
        ('SELECT user_id, total, ROW_NUMBER() OVER (ORDER BY total DESC) FROM totals ORDER BY total DESC',
         [[2, 40, 1], [1, 30, 2]])
    ], database)
    assert check('', {}) is True


@pytest.mark.parametrize('actual, expected, valid', [
    ([[2], [1], [1]], {'rows': [[1], [2], [1]], 'ordered': False}, True),
    ([[2], [2], [1]], {'rows': [[1], [2], [1]], 'ordered': False}, False),
    ([[2], [1]], {'rows': [[1], [2]]}, False),
    ([[None], ['']], {'rows': [[None], ['']]}, True),
    ([['NULL']], {'rows': [[None]]}, False),
    ([[Decimal('1.001')]], {'rows': [[1]], 'tolerance': 0.01}, True),
    ([[Decimal('1.02')]], {'rows': [[1]], 'tolerance': 0.01}, False),
    # Жадное сравнение выбирало бы для 0.1 строку 0 и отвергало правильный ответ.
    ([[0.1], [0]], {'rows': [[0], [0.2]], 'ordered': False, 'tolerance': 0.11}, True),
    ([[date(2026, 1, 2), datetime(2026, 1, 2, 3, 4, 5)]],
     {'rows': [['2026-01-02', '2026-01-02 03:04:05']]}, True),
    ([], {'rows': []}, True),
    ([[1]], {'rows': [['1']]}, False),
])
def test_comparison_rules(actual, expected, valid):
    """Проверяет порядок, дубликаты, NULL, точность чисел и даты."""
    check, _ = make_checker([('RESULT', expected)])
    assert (check('', {'rows': actual}) is True) is valid


@pytest.mark.parametrize('number, wrong', [
    ('0.123456789012345678901234567890', '0.12345678901234568'),
    ('123456789012345678901234567890.000000000000000000000000000001',
     '123456789012345678901234567890'),
    ('1e-400', '0'),
    ('-0e0', '1'),
])
def test_exact_decimal_expected_values(number, wrong):
    """Точная JSON-дробь принимается, а её округлённая замена — нет."""
    step = StepSql()
    step.parse('TEST\nRESULT\n----\n[[' + number + ']]\n====')
    namespace = {}
    exec(step.check_code, namespace)
    check = namespace['check']
    expected = step.tests[0]['expected']['rows'][0][0]
    assert isinstance(expected, Decimal)
    assert expected == Decimal(number)
    assert check('', {'rows': [[Decimal(number)]]}) is True
    assert check('', {'rows': [[Decimal(wrong)]]})[0] is False
    assert extract_sql_tests(step.check_code) == step.tests


@pytest.mark.parametrize('precision', [6, 28, 80])
def test_tolerance_is_exact_and_independent_of_decimal_context(precision):
    """Граница допуска не округляется и не зависит от настроек Decimal."""
    check, _ = make_checker([('RESULT', {'rows': [[0]], 'tolerance': 0.1})])
    with localcontext() as context:
        context.prec = precision
        assert check('', {'rows': [[Decimal('0.1')]]}) is True
        assert check('', {'rows': [[Decimal('0.09999999999999999999999999999')]]}) is True
        assert check('', {'rows': [[Decimal('0.10000000000000000000000000001')]]})[0] is False
        assert context.prec == precision


def test_large_integer_tolerance():
    """Большой целый допуск проверяется без преобразования во float."""
    tolerance = 10 ** 400
    check, _ = make_checker([('RESULT', {'rows': [[0]], 'tolerance': tolerance})])
    assert check('', {'rows': [[tolerance]]}) is True
    assert check('', {'rows': [[tolerance + 1]]})[0] is False


@pytest.mark.parametrize('number', [
    '1e1000000000000000000000000000',
    '1e-1000000000000000000000000000',
])
def test_decimal_exponent_out_of_range(number, capsys):
    """Недопустимый порядок числа даёт ошибку задания, а не traceback Decimal."""
    with pytest.raises(SystemExit) as exc:
        StepSql().parse('TEST\nRESULT\n----\n[[' + number + ']]\n====')
    assert exc.value.code == 1
    assert 'Порядок десятичного числа JSON' in capsys.readouterr().err


@pytest.mark.parametrize('expected,actual', [
    (0, False),
    (1, True),
    (1, 1.0),
    (1, Decimal('1')),
    (1, '1'),
    (1, None),
])
def test_affected_rows_requires_integer_result(expected, actual):
    """Неверный тип счётчика не равен целому числу затронутых строк."""
    check, _ = make_checker([('RESULT', {'affected_rows': expected})])
    assert check('', {'affected_rows': expected}) is True
    assert check('', {'affected_rows': actual}) == (
        False, 'Проверка 1: не совпадает число затронутых строк.')


@pytest.mark.parametrize('expected', [
    '{"rows": [[1]], "rows": [[2]]}',
    '{"rows": [], "ordered": true, "ordered": false}',
    '{"rows": [], "tolerance": 0, "tolerance": 1}',
])
def test_duplicate_json_keys_are_rejected(expected, capsys):
    """Повторное поле не должно незаметно менять ожидаемый результат."""
    with pytest.raises(SystemExit):
        StepSql().parse('TEST\nRESULT\n----\n' + expected + '\n====')
    assert 'Повторный ключ JSON' in capsys.readouterr().err


def test_exact_json_round_trip_and_safe_extraction():
    """Числа, строки и служебные символы проходят JSON без потери точности."""
    expected = {'rows': [[Decimal('1.2300'), Decimal('-0'), Decimal('1E-400'),
                          'Кавычки " и слеш \\ и\nперенос', None, True]]}
    restored = load_sql_json(dump_sql_json(expected))
    assert restored == expected
    assert all(isinstance(value, Decimal) for value in restored['rows'][0][:3])
    tests = [{'sql': None, 'result_index': None, 'expected': expected}]
    code = generate_sql_check(tests)
    assert extract_sql_tests(code) == tests
    literal = repr(dump_sql_json(tests))
    changed = code.replace(literal, 'exec("raise RuntimeError(\'Не выполнять\')")', 1)
    assert extract_sql_tests(changed) is None


def test_generator_normalizes_float_notation():
    """Публичный генератор одинаково записывает exponent у float и Decimal."""
    tests = [{'sql': None, 'result_index': None, 'expected': {'rows': [[1e30]]}}]
    code = generate_sql_check(tests)
    restored = extract_sql_tests(code)
    assert restored[0]['expected']['rows'] == [[Decimal('1e30')]]
    assert generate_sql_check(restored) == code


def test_query_error_is_not_accepted(database):
    """Отсутствующая таблица даёт отрицательный результат без раскрытия эталона."""
    check, _ = make_checker([('SELECT * FROM missing', [])], database)
    assert check('', {}) == (False, 'Проверка 1: не удалось выполнить проверочный SQL-запрос.')


def test_expected_strings_are_not_executed():
    """Кавычки и Python-код внутри ожидаемой строки остаются данными."""
    value = "'); raise RuntimeError('не выполнять') #"
    check, step = make_checker([('RESULT', [[value]])])
    assert check('', {'rows': [[value]]}) is True
    assert extract_sql_tests(step.check_code) == step.tests
    assert extract_sql_tests(step.check_code + '\n# Ручное изменение') is None


@pytest.mark.parametrize('target, expected', [
    ('RESULT 0', []), ('RESULT abc', []), ('', []),
    ('RESULT', {'rows': [1]}), ('RESULT', {'rows': [[1], [1, 2]]}),
    ('RESULT', {'rows': [[1]], 'columns': ['a', 'b']}),
    ('RESULT', {'rows': [], 'ordered': 'false'}),
    ('RESULT', {'rows': [], 'tolerance': -1}),
    ('RESULT', {'rows': [], 'tolerance': float('nan')}),
    ('RESULT', {'rows': [[float('inf')]]}),
    ('RESULT', {'affected_rows': True}), ('RESULT', {}),
    ('RESULT', {'ordered': False}), ('RESULT', {'column': ['a']}),
])
def test_invalid_tests(target, expected, capsys):
    """Неверные декларации отклоняются до отправки на Stepik."""
    with pytest.raises(SystemExit):
        make_checker([(target, expected)])
    assert 'TEST' in capsys.readouterr().err


@pytest.mark.parametrize('body', ['RESULT\n----\n[]', 'RESULT\n----\nне JSON\n====', ''])
def test_invalid_test_blocks(body, capsys):
    """Проверяет обязательные разделители и корректность JSON."""
    with pytest.raises(SystemExit):
        StepSql().parse('TEST\n' + body)
    assert 'TEST' in capsys.readouterr().err


def test_complete_examples_round_trip():
    """Проверяет оба документированных задания через разбор урока и экспорт."""
    example = Path(__file__).resolve().parents[1] / 'examples' / 'step_sql_test.md'
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown(example.read_text())
    assert len(lesson.steps) == 2
    assert [len(step.tests) for step in lesson.steps] == [1, 4]
    exported = '\n'.join(get_exporter(step.to_dict()['stepSource'], i).export()
                         for i, step in enumerate(lesson.steps, 1))
    imported = Lesson(lesson_id=123)
    imported.parse_markdown('# SQL\nlesson: 0\n\n' + exported)
    assert [step.to_dict() for step in imported.steps] == [step.to_dict() for step in lesson.steps]
