"""Тесты экспорта SQL-шагов в Markdown."""

from pathlib import Path
import json
from unittest.mock import Mock

import pytest

from src.export.dump import get_exporter
from src.lesson import Lesson
from src.step_sql import StepSql


@pytest.fixture
def sql_step():
    """Создаёт SQL-шаг для проверки экспорта из примера задания."""
    example = Path(__file__).resolve().parents[1] / 'examples' / 'step_sql.md'
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown(example.read_text())
    return lesson.steps[0]


@pytest.mark.parametrize('marker', ['##', '---1234'])
def test_sql_dump_round_trip(marker, monkeypatch, sql_step):
    """Проверяет экспорт и повторный импорт с двумя разделителями шагов."""
    from src.settings import settings
    step = sql_step
    monkeypatch.setattr(settings, 'STEP_BEGIN', marker)
    payload = step.to_dict()['stepSource']
    exported = get_exporter(payload, 1).export()
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# SQL\nlesson: 0\n\n' + exported)
    assert lesson.steps[0].to_dict()['stepSource']['block']['source'] == payload['block']['source']
    assert lesson.steps[0].to_dict()['stepSource']['cost'] == payload['cost']


def test_sql_dump_requires_author_source():
    """Проверяет ошибку при отсутствии авторского кода проверки."""
    with pytest.raises(ValueError, match='авторский доступ'):
        get_exporter({'block': {'name': 'sql', 'text': 'Условие'}}, 1).export()


@pytest.mark.parametrize('field,value,message', [
    ('new_native_option', {'enabled': True}, 'неизвестные поля source'),
    ('init_sql', None, 'init_sql должен быть строкой'),
    ('solve_sql', ['SELECT 1'], 'solve_sql должен быть строкой'),
    ('check_code', {}, 'check_code должен быть строкой'),
    ('check_code', ' \n\t', 'авторский доступ'),
    ('is_run_user_code_allowed', 2, 'должен быть булевым'),
    ('is_run_user_code_allowed', 0, 'должен быть булевым'),
    ('is_multiple_statements_allowed', 'false', 'должен быть булевым'),
    ('is_multiple_statements_allowed', None, 'должен быть булевым'),
])
def test_sql_export_rejects_bad_native_source(field, value, message, sql_step):
    """Повреждённые или незнакомые поля не теряются и не создают неверный файл."""
    payload = sql_step.to_dict()['stepSource']
    payload['block']['source'][field] = value
    with pytest.raises(ValueError, match=message):
        get_exporter(payload, 1).export()


@pytest.mark.parametrize('score', [None, True, -1, 1.5, '2'])
def test_sql_export_rejects_invalid_cost(score, sql_step):
    """Оценка должна читаться обратно как целое неотрицательное число."""
    payload = sql_step.to_dict()['stepSource']
    payload['cost'] = score
    with pytest.raises(ValueError, match='cost должен быть целым неотрицательным'):
        get_exporter(payload, 1).export()


@pytest.mark.parametrize('text', [None, 42, False, {}, ['Условие']])
def test_sql_export_rejects_non_string_condition(text, sql_step):
    """Ошибка исходного условия сообщается до обращения к HTML-парсеру."""
    payload = sql_step.to_dict()['stepSource']
    payload['block']['text'] = text
    with pytest.raises(ValueError, match='text должен быть строкой'):
        get_exporter(payload, 1).export()


def test_sql_export_defaults_and_zero_cost(sql_step):
    """Отсутствующие необязательные поля и нулевая оценка остаются допустимыми."""
    payload = sql_step.to_dict()['stepSource']
    source = payload['block']['source']
    for field in ('init_sql', 'solve_sql', 'is_run_user_code_allowed', 'is_multiple_statements_allowed'):
        del source[field]
    payload['cost'] = 0
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# SQL\nlesson: 0\n' + get_exporter(payload, 1).export())
    restored = lesson.steps[0].to_dict()['stepSource']
    assert restored['cost'] == 0
    assert restored['block']['source']['init_sql'] == ''
    assert restored['block']['source']['solve_sql'] == ''
    assert restored['block']['source']['is_run_user_code_allowed'] is True
    assert restored['block']['source']['is_multiple_statements_allowed'] is False


@pytest.mark.parametrize('modified', [False, True])
def test_generated_check_round_trip(modified):
    """Восстанавливает TEST, но сохраняет вручную изменённый модуль как CHECK."""
    step = StepSql()
    step.parse('TEST\nRESULT 1\n----\n{"rows": [[1]], "ordered": false}\n====\n'
               'SELECT COUNT(*) FROM users\n----\n[[3]]\n====')
    if modified:
        step.check_code += '\n# Дополнительный комментарий автора\n'
    payload = step.to_dict()['stepSource']
    exported = get_exporter(payload, 1).export()
    assert ('\nTEST\n' in exported) is not modified
    assert ('\nCHECK\n' in exported) is modified
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# SQL\nlesson: 0\n\n' + exported)
    assert lesson.steps[0].check_code.strip() == step.check_code.strip()
    assert lesson.steps[0].tests == ([] if modified else step.tests)


@pytest.mark.parametrize('target', ['RESULT', 'RESULT 2',
    "SELECT 'первая\n----\n====\nCONFIG\n## TEXT\nпоследняя' AS value;"])
def test_generated_tests_preserve_targets_and_expected_data(target):
    """Сохраняет цель теста, разделители внутри SQL и все параметры результата."""
    expected = {
        'columns': ['имя', 'остаток'],
        'rows': [['строка с "кавычками" и\nпереносом', None], ['Анна', 1.25]],
        'affected_rows': 2, 'ordered': False, 'tolerance': 0.001,
    }
    step = StepSql()
    step.parse('TEST\n```sql\n' + target + '\n```\n----\n' +
               json.dumps(expected, ensure_ascii=False) + '\n====')
    payload = step.to_dict()['stepSource']
    exported = get_exporter(payload, 1).export()
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# SQL\nlesson: 0\n\n' + exported)
    assert len(lesson.steps) == 1
    assert lesson.steps[0].tests == step.tests
    assert lesson.steps[0].check_code == step.check_code


def test_export_does_not_execute_author_check():
    """Авторский Python передаётся как текст и не выполняется при экспорте."""
    code = 'raise RuntimeError("Не выполнять")\n\ndef check(query, result):\n    return True'
    step = StepSql()
    step.parse('CHECK\n' + code)
    exported = get_exporter(step.to_dict()['stepSource'], 1).export()
    assert '\nCHECK\n' in exported
    assert code in exported


def test_export_preserves_exact_decimal_expected_values():
    """Длинная дробь и малый допуск проходят весь путь через Markdown и JSON."""
    from decimal import Decimal

    step = StepSql()
    step.parse('TEST\nRESULT\n----\n'
               '{"rows": [[0.123456789012345678901234567890, 1e-400]], "tolerance": 1e-100}\n====')
    exported = get_exporter(step.to_dict()['stepSource'], 1).export()
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# SQL\nlesson: 0\n' + exported)
    restored = lesson.steps[0]
    assert restored.tests == step.tests
    assert restored.tests[0]['expected']['rows'][0][0] == Decimal('0.123456789012345678901234567890')
    assert restored.check_code == step.check_code


@pytest.mark.parametrize('html', [
    '<p>CONFIG</p><p>CHECK</p><p>TEST</p><p>TEXT</p>',
    '<pre>CONFIG\nINIT\nSOLUTION\nCHECK\nTEST\nTEXT\n## SQL Другой шаг</pre>',
    '<h2>Заголовок</h2><p>Условие</p><h2>Пример</h2><p>Продолжение</p>',
    '<h2>SKIP этот заголовок</h2><p>Условие</p>',
    '<h2>SKIP</h2><p>Условие</p>',
    '<h2>SKIP: этот заголовок</h2><p>Условие</p>',
    '<h2>SKIP-режим</h2><p>Условие</p>',
    '<h2>SKIP!</h2><p>Условие</p>',
    '<h2>SKIP(пример)</h2><p>Условие</p>',
    '<h2>SKIPé</h2><p>Условие</p>',
    '<p>Добавьте &lt;h1&gt; и &lt;/h1&gt;, пример &lt;script&gt;alert(1)&lt;/script&gt;.</p>',
    '<p>## Текст *со звёздочками* и _подчёркиванием_</p>',
    '<pre>```python\nprint("пример")\n```</pre>',
    '<p>Кириллица\rОдиночный CR\r\nПеренос\n\tТабуляция\u2028\u2029</p>',
    '',
])
@pytest.mark.parametrize('marker', ['##', '---1234'])
def test_sql_preserves_original_condition(html, marker, monkeypatch, sql_step):
    """Условие не становится настройками, отдельным шагом или другой разметкой."""
    from src.settings import settings

    monkeypatch.setattr(settings, 'STEP_BEGIN', marker)
    payload = sql_step.to_dict()['stepSource']
    payload['block']['text'] = html
    exported = get_exporter(payload, 1).export()
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# SQL\nlesson: 0\n\n' + exported)
    assert len(lesson.steps) == 1
    restored = lesson.steps[0]
    assert isinstance(restored, StepSql)
    assert restored.skip is False
    assert restored.to_dict()['stepSource']['block'] == payload['block']


@pytest.mark.parametrize('body', [
    'TEXT\nне JSON',
    'TEXT\nnull',
    'TEXT\n{"text": "Условие"}',
    'TEXT\n123',
    'TEXT\n"Первое"\nTEXT\n"Второе"',
    'Обычное условие\nTEXT\n"<p>Другое условие</p>"',
])
def test_sql_rejects_invalid_original_condition(body, capsys):
    """Неверная или неоднозначная секция исходного HTML отклоняется явно."""
    with pytest.raises(SystemExit):
        StepSql().parse(body + '\nCHECK\ndef check(query, result):\n    return True')
    assert 'TEXT' in capsys.readouterr().err


def test_sql_original_condition_ignores_file_title_and_resets():
    """Заголовок файла не дублирует HTML; повторный parse сбрасывает режим TEXT."""
    step = StepSql(header='Подпись в файле')
    step.parse('TEXT\n"<h2>Исходный заголовок</h2>"\nCHECK\n'
               'def check(query, result):\n    return True')
    assert step.to_dict()['stepSource']['block']['text'] == '<h2>Исходный заголовок</h2>'
    step.parse('Обычное условие\nCHECK\ndef check(query, result):\n    return True')
    assert step.html_text is None
    assert 'Подпись в файле' in step.to_dict()['stepSource']['block']['text']


def test_sql_fences_with_whitespace_around_them():
    """Пробельные строки снаружи обёртки не превращают код в некорректный Python."""
    step = StepSql()
    step.parse('INIT\n \n```sql\nCREATE TABLE t (id INT);\n```\n \n'
               'CHECK\n\t\n```python\ndef check(query, result):\n\treturn True\n```\n \t\n')
    assert step.init_sql == 'CREATE TABLE t (id INT);'
    assert step.check_code == 'def check(query, result):\n\treturn True'


def test_sql_sources_survive_file_reading(sql_step, tmp_path):
    """Код, переводы строк и обратные кавычки сохраняются через настоящий файл."""
    sql_step.init_sql = "\nINSERT INTO t VALUES ('первая\r\nвторая ```');\r\n"
    sql_step.solve_sql = "SELECT '```';\n\n"
    sql_step.check_code = '\n# Пример ```\r\ndef check(query, result):\r\n\treturn True\r\n'
    payload = sql_step.to_dict()['stepSource']
    filename = tmp_path / 'sql.md'
    filename.write_text('# SQL\nlesson: 0\n' + get_exporter(payload, 1).export(), encoding='utf8')
    restored = Lesson(lesson_id=123)
    with filename.open('r', encoding='utf8') as stream:
        restored.parse_markdown(stream.read())
    assert restored.steps[0].to_dict()['stepSource'] == payload


def test_sql_test_query_and_expected_fences_survive_file(sql_step, tmp_path):
    """TEST сохраняет SQL с CR и строковые эталоны с обратными кавычками."""
    query = "SELECT 'первая\r\n```\r\nвторая';"
    query_json = json.dumps(query, ensure_ascii=False).replace('`', r'\u0060')
    expected_json = json.dumps({'rows': [['```']]}, ensure_ascii=False).replace('`', r'\u0060')
    sql_step.parse('TEST\n```json\n' + query_json + '\n```\n----\n' + expected_json + '\n====')
    payload = sql_step.to_dict()['stepSource']
    filename = tmp_path / 'sql_test.md'
    filename.write_text('# SQL\nlesson: 0\n' + get_exporter(payload, 1).export(), encoding='utf8')
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown(filename.read_text(encoding='utf8'))
    assert lesson.steps[0].tests == sql_step.tests
    assert lesson.steps[0].tests[0]['sql'] == query
    assert lesson.steps[0].check_code == sql_step.check_code


@pytest.mark.parametrize('file_exists', [False, True])
def test_invalid_sql_stops_lesson_dump(file_exists, tmp_path, monkeypatch, sql_step):
    """Ошибка SQL не создаёт текстовую замену задачи и не портит старый файл"""
    from src.export import dump

    session = Mock()
    session.fetch_object.side_effect = [
        {'title': 'Урок', 'steps': [101, 102]},
        sql_step.to_dict()['stepSource'],
        {'block': {'name': 'sql', 'text': '<p>Задача</p>', 'source': {}}, 'cost': 1},
    ]
    monkeypatch.setattr(dump, 'setup_logger', Mock())
    monkeypatch.setattr(dump, 'read_or_create_auth_data', Mock())
    monkeypatch.setattr(dump, 'StepikSession', lambda: session)
    filename = tmp_path / 'lesson.md'
    old_text = '# Сохранённый ранее урок\n'
    if file_exists:
        filename.write_text(old_text, encoding='utf8')

    with pytest.raises(ValueError):
        dump.dump_lesson(123, filename)

    if file_exists:
        assert filename.read_text(encoding='utf8') == old_text
    else:
        assert not filename.exists()
