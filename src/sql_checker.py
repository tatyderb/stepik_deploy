"""Генерация Python-проверки SQL-задачи из декларативных тестов."""

import ast
import json
from decimal import Decimal, InvalidOperation


def load_sql_json(text: str):
    """Читает ожидаемые данные без округления дробей и повторных ключей."""
    def read_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f'Повторный ключ JSON {key!r}.')
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError(f'Недопустимое число JSON: {value}.')

    def read_decimal(value):
        try:
            return Decimal(value)
        except InvalidOperation as exc:
            raise ValueError('Порядок десятичного числа JSON выходит за диапазон Decimal.') from exc

    return json.loads(text, parse_float=read_decimal, parse_constant=reject_constant,
                      object_pairs_hook=read_object)


def dump_sql_json(value) -> str:
    """Записывает JSON, сохраняя точное значение десятичных чисел."""
    if isinstance(value, float):
        value = Decimal(str(value))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError('JSON не поддерживает бесконечные и нечисловые значения.')
        number = str(value)
        # При повторном чтении это число тоже должно попасть в parse_float.
        if '.' not in number and 'E' not in number and 'e' not in number:
            number += '.0'
        return number
    if isinstance(value, list):
        return '[' + ', '.join(dump_sql_json(item) for item in value) + ']'
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError('Ключи JSON должны быть строками.')
            parts.append(json.dumps(key, ensure_ascii=False) + ': ' + dump_sql_json(item))
        return '{' + ', '.join(parts) + '}'
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


# Это передаётся в Stepik
SQL_CHECKER_TEMPLATE = r'''
from datetime import date, datetime, time
from fractions import Fraction


def _same_value(actual, expected, tolerance):
    if actual is None or expected is None:
        return actual is None and expected is None
    numbers = (int, float, Decimal)
    if (isinstance(actual, numbers) and not isinstance(actual, bool)
            and isinstance(expected, numbers) and not isinstance(expected, bool)):
        left, right = Decimal(str(actual)), Decimal(str(expected))
        if not left.is_finite() or not right.is_finite():
            return False
        # Обычное вычитание Decimal округляет по глобальному контексту.
        # Fraction сравнивает точные значения, в том числе на границе допуска.
        return abs(Fraction(left) - Fraction(right)) <= Fraction(tolerance)
    if isinstance(actual, datetime):
        actual = actual.isoformat(sep=' ')
    elif isinstance(actual, (date, time)):
        actual = actual.isoformat()
    return type(actual) is type(expected) and actual == expected


def _same_rows(actual, expected, ordered, tolerance):
    if not isinstance(actual, (list, tuple)) or len(actual) != len(expected):
        return False

    def same_row(left, right):
        return (isinstance(left, (list, tuple)) and len(left) == len(right)
                and all(_same_value(a, b, tolerance) for a, b in zip(left, right)))

    if ordered:
        return all(same_row(a, b) for a, b in zip(actual, expected))

    # Полное паросочетание сохраняет дубликаты и учитывает пересекающиеся допуски
    edges = [[j for j, row in enumerate(expected) if same_row(value, row)]
             for value in actual]
    matched = {}
    for start in range(len(actual)):
        queue, parent, seen = [start], {}, set()
        free = None
        for left in queue:
            for right in edges[left]:
                if right in seen:
                    continue
                seen.add(right)
                parent[right] = left
                if right not in matched:
                    free = right
                    break
                queue.append(matched[right])
            if free is not None:
                break
        if free is None:
            return False
        previous = {left: right for right, left in matched.items()}
        while free is not None:
            left = parent[free]
            matched[free] = left
            free = previous.get(left)
    return True


def check(query, result):
    for number, test in enumerate(_STEPKIT_SQL_TESTS, 1):
        if test['sql'] is None:
            index = test['result_index']
            if index is None:
                if isinstance(result, list):
                    return False, 'Проверка %s: укажите номер результата в TEST.' % number
                actual = result
            else:
                results = result if isinstance(result, list) else [result]
                if index > len(results):
                    return False, 'Проверка %s: отсутствует результат запроса %s.' % (number, index)
                actual = results[index - 1]
        else:
            try:
                affected = cursor.execute(test['sql'])
                columns = [column[0] for column in cursor.description] if cursor.description else []
                rows = cursor.fetchall() if cursor.description else []
                actual = {'rows': rows, 'columns': columns, 'affected_rows': affected}
            except Exception:
                return False, 'Проверка %s: не удалось выполнить проверочный SQL-запрос.' % number

        expected = test['expected']
        if not isinstance(actual, dict):
            return False, 'Проверка %s: неверный формат результата.' % number
        if 'columns' in expected and actual.get('columns') != expected['columns']:
            return False, 'Проверка %s: не совпадают имена или порядок столбцов.' % number
        if 'affected_rows' in expected:
            count = actual.get('affected_rows')
            if type(count) is not int or count != expected['affected_rows']:
                return False, 'Проверка %s: не совпадает число затронутых строк.' % number
        if 'rows' in expected:
            tolerance = Decimal(str(expected.get('tolerance', 0)))
            if not _same_rows(actual.get('rows'), expected['rows'],
                              expected.get('ordered', True), tolerance):
                return False, 'Проверка %s: результат не совпадает с ожидаемым.' % number
    return True
'''


def generate_sql_check(tests: list[dict]) -> str:
    """Создаёт модуль для Stepik с точными десятичными эталонами."""
    return ('# Проверка SQL, сгенерированная StepKIT.\n'
            'import json\nfrom decimal import Decimal\n\n'
            '_STEPKIT_SQL_TESTS_JSON = ' + repr(dump_sql_json(tests)) + '\n'
            '_STEPKIT_SQL_TESTS = json.loads(_STEPKIT_SQL_TESTS_JSON, parse_float=Decimal)\n' +
            SQL_CHECKER_TEMPLATE)


def extract_sql_tests(code: str) -> list[dict] | None:
    """Восстанавливает TEST только из неизменённого сгенерированного модуля"""
    try:
        tree = ast.parse(code)
        for assignment in tree.body:
            if not isinstance(assignment, ast.Assign) or len(assignment.targets) != 1:
                continue
            target = assignment.targets[0]
            if not isinstance(target, ast.Name) or target.id != '_STEPKIT_SQL_TESTS_JSON':
                continue
            text = ast.literal_eval(assignment.value)
            if not isinstance(text, str):
                return None
            tests = load_sql_json(text)
            if isinstance(tests, list) and generate_sql_check(tests).strip() == code.strip():
                return tests
    except (SyntaxError, ValueError, TypeError, IndexError):
        pass
    return None
