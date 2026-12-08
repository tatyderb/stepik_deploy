"""Тесты разбора HTML/CSS-задач без выполнения кода и обращения к Stepik"""

from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from src.lesson import Lesson
from src.step import Step
from src.step_htmlcss import StepHtmlCss, ParseSchemaStepHtmlCss


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


def parse_items(items):
    """Создаёт шаг из списка пунктов проверки"""
    step = StepHtmlCss()
    step.parse('Условие\nCHECKLIST\n' + yaml.safe_dump(items, allow_unicode=True, sort_keys=False))
    return step


def test_simple_example_and_transport():
    """Собирает реальный Markdown-пример и проверяет отправку через заглушку"""
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown((EXAMPLES / 'step_htmlcss.md').read_text())
    step = lesson.steps[0]
    assert isinstance(step, StepHtmlCss)
    body = step.body(123, 2)
    data = body['stepSource']
    assert data['block']['name'] == 'html'
    assert data['lesson'] == 123
    assert data['position'] == 2
    assert data['cost'] == 1
    source = data['block']['source']
    assert source['checklist'] == [
        {'name': 'Добавлен заголовок с текстом «Привет!»', 'selector': 'h1', 'tests': [
            {'type': 'hasElement', 'data': {'childSel': ''}},
            {'type': 'checkContent', 'data': {'contentExpression': 'Привет!'}},
        ]},
        {'name': 'Заголовок синего цвета', 'selector': 'h1', 'tests': [
            {'type': 'checkCssStyle', 'data': {'ruleName': 'color', 'value': 'blue'}},
        ]},
    ]
    assert '<!-- Добавьте заголовок -->' in source['html_template']
    assert '/* Добавьте стили */' in source['css_template']
    assert 'Добавьте заголовок' not in data['block']['text']
    session = Mock()
    session.create_object.return_value = 456
    assert step.create(session, 123, 2) == 456
    session.create_object.assert_called_once_with('step-sources', body)
    step.update(session, 123, 456, 2)
    session.update_object.assert_called_once_with('step-sources', 456, body)


def test_all_short_checks_and_mixed_order():
    """Проверяет все сокращения, несколько значений и порядок смешанных проверок"""
    step = parse_items([{
        'name': 'Карточка', 'selector': '.card',
        'exists': True, 'child': 'h2', 'classes': ['card', 'note'],
        'attrs': {'id': 'course', 'disabled': None},
        'tests': [{'type': 'checkContent', 'data': {'contentExpression': '<h2>Курс</h2>'}}],
        'css': {'color': 'blue', 'width': '320px'},
        'text': r'/<h2>.*<\/h2>/i',
        'source': {'html': r'/<section\b/', 'css': r'/\.card\s*\{/'},
        'valid': 'html + css',
    }])
    assert step.checklist[0]['tests'] == [
        {'type': 'hasElement', 'data': {'childSel': ''}},
        {'type': 'hasElement', 'data': {'childSel': 'h2'}},
        {'type': 'checkClass', 'data': {'className': 'card'}},
        {'type': 'checkClass', 'data': {'className': 'note'}},
        {'type': 'checkAttribute', 'data': {'attr': 'id', 'attrValue': 'course'}},
        {'type': 'checkAttribute', 'data': {'attr': 'disabled', 'attrValue': ''}},
        {'type': 'checkContent', 'data': {'contentExpression': '<h2>Курс</h2>'}},
        {'type': 'checkCssStyle', 'data': {'ruleName': 'color', 'value': 'blue'}},
        {'type': 'checkCssStyle', 'data': {'ruleName': 'width', 'value': '320px'}},
        {'type': 'checkContent', 'data': {'contentExpression': r'/<h2>.*<\/h2>/i'}},
        {'type': 'checkSource', 'data': {'sourceType': 'html', 'sourceExpression': r'/<section\b/'}},
        {'type': 'checkSource', 'data': {'sourceType': 'css', 'sourceExpression': r'/\.card\s*\{/'}},
        {'type': 'checkValidityOfSources', 'data': {'sourceType': 'html + css'}},
    ]


def test_full_example_covers_seven_types():
    """Читает полный пример и проверяет, что в нём представлены все типы Stepik"""
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown((EXAMPLES / 'step_htmlcss_full.md').read_text())
    kinds = set()
    for step in lesson.steps:
        for item in step.checklist:
            for test in item['tests']:
                kinds.add(test['type'])
    assert kinds == set(ParseSchemaStepHtmlCss.TEST_FIELDS)


def test_defaults_and_independent_data():
    """Пустой селектор оставляет выбор body платформе, шаблоны и копии независимы"""
    default = deepcopy(StepHtmlCss.DEFAULT_BODY)
    step = parse_items([{'name': 'Пустое содержимое body', 'text': ''}])
    body = step.to_dict()['stepSource']
    assert body['cost'] == 1
    source = body['block']['source']
    assert source['html_template'] == source['css_template'] == ''
    assert source['checklist'][0]['selector'] == ''
    source['checklist'][0]['tests'][0]['data']['contentExpression'] = 'изменено'
    assert step.checklist[0]['tests'][0]['data']['contentExpression'] == ''
    assert StepHtmlCss.DEFAULT_BODY == default
    step.parse('CHECKLIST\n- name: Другая задача\n  valid: css')
    assert step.checklist[0]['tests'] == [
        {'type': 'checkValidityOfSources', 'data': {'sourceType': 'css'}},
    ]


def test_fences_section_order_and_incomplete_html():
    """Код остаётся исходным, даже если содержит названия секций или незакрытые теги"""
    html = '\n\t<pre>\r\nCONFIG\r\nCSS\r\n'
    step = Step.create_by_type('HTMLCSS', header='Задача')
    step.parse('Условие\n```text\nCHECKLIST\n```\n'
               'CONFIG\nscore=0\nCHECKLIST\n```yaml\n- name: Проверка\n  exists: true\n```\n'
               'CSS\n```css\n\t#card { color: red; }\n```\nHTML\n```html\n' + html + '\n```\n')
    assert step.html_template == html
    assert step.css_template == '\t#card { color: red; }'
    assert 'CHECKLIST' in step.text
    assert step.to_dict()['stepSource']['cost'] == 0


@pytest.mark.parametrize('indent', [' ', '   ', '\t'])
def test_indented_fences_are_not_part_of_template(indent):
    """Отступ перед обёрткой не должен отправлять обратные кавычки ученику"""
    step = StepHtmlCss()
    step.parse('HTML\n' + indent + '```html\n\t<p>Текст</p>\n' + indent +
               '```\nCHECKLIST\n- name: Элемент\n  exists: true')
    assert step.html_template == '\t<p>Текст</p>'


@pytest.mark.parametrize('prefix,suffix', [('', '\n   \n'), (' \t\n', ''), (' \t\n', '\n \t\n')])
def test_whitespace_around_code_fences(prefix, suffix):
    """Пробельные строки вокруг обёртки не мешают разбору и не меняют код"""
    code = '\n\t<pre>Текст</pre>\n   \n'
    body = 'HTML\n' + prefix + '```html\n' + code + '\n```' + suffix
    body += '\nCHECKLIST\n- name: Проверка\n  exists: true'
    step = StepHtmlCss()
    step.parse(body)
    assert step.html_template == code
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# Урок\nlesson: 0\n## HTMLCSS Задача\n' + body)
    assert lesson.steps[0].html_template == code


def test_raw_code_indentation_is_preserved():
    """Начальные пробелы в исходнике без обёртки остаются частью кода"""
    step = StepHtmlCss()
    step.parse('HTML\n   <pre>Текст</pre>\nCHECKLIST\n- name: Проверка\n  exists: true')
    assert step.html_template == '   <pre>Текст</pre>'


@pytest.mark.parametrize('fenced', [False, True])
def test_html_condition_from_json(fenced):
    """Сохраняет исходный HTML условия и не добавляет к нему подпись шага"""
    html = '<h2>Название</h2>\n<p>TEXT</p><h2>Требования</h2><p>&lt;div&gt; ```</p>'
    encoded = json.dumps(html, ensure_ascii=False).replace('`', r'\u0060')
    if fenced:
        encoded = '```json\n' + encoded + '\n```'
    step = StepHtmlCss(header='Подпись для файла')
    step.parse('TEXT\n' + encoded + '\nCHECKLIST\n- name: Проверка\n  exists: true')
    assert step.to_dict()['stepSource']['block']['text'] == html
    step.parse('Обычное условие\nCHECKLIST\n- name: Проверка\n  exists: true')
    assert step.html_text is None
    assert 'Обычное условие' in step.to_dict()['stepSource']['block']['text']


@pytest.mark.parametrize('selector', ['', 'body', 'table > tr:nth-child(2)', 'a[href]'])
def test_native_selectors(selector):
    """Передаёт CSS-селекторы без переписывания, включая пустой селектор body"""
    step = parse_items([{'name': 'Элемент', 'selector': selector, 'exists': True}])
    assert step.checklist[0]['selector'] == selector


@pytest.mark.parametrize('source', ['html', 'css', 'html + css'])
def test_valid_sources(source):
    """Поддерживает все три режима проверки валидности"""
    step = parse_items([{'name': 'Валидность', 'valid': source}])
    assert step.checklist[0]['tests'][0]['data']['sourceType'] == source


@pytest.mark.parametrize('item,message', [
    ({'name': None, 'exists': True}, 'name'),
    ({'name': ''}, 'name'),
    ({'name': 'Пункт'}, 'хотя бы одну'),
    ({'selector': None, 'exists': True}, 'selector'),
    ({'exists': False}, 'только true'),
    ({'exists': 1}, 'только true'),
    ({'child': ''}, 'child'),
    ({'classes': 'note'}, 'список'),
    ({'classes': []}, 'список'),
    ({'classes': [False]}, 'className'),
    ({'attrs': {}}, 'словарь'),
    ({'attrs': {'width': 100}}, 'attrValue'),
    ({'css': {'color': None}}, 'value'),
    ({'text': 42}, 'contentExpression'),
    ({'source': {'js': '/alert/'}}, 'sourceType'),
    ({'source': {'html': '<head>'}}, '/.../'),
    ({'valid': 'javascript'}, 'sourceType'),
    ({'texts': 'опечатка'}, 'Неизвестное поле'),
    ({'tests': []}, 'непустым списком'),
    ({'tests': {}}, 'непустым списком'),
    ({'tests': [{'type': 'unknown', 'data': {}}]}, 'Неизвестный тип'),
    ({'tests': [{'type': 'hasElement', 'data': {}}]}, 'childSel'),
    ({'tests': [{'type': 'hasElement', 'data': {'childSel': '', 'extra': 1}}]}, 'childSel'),
    ({'tests': [{'type': 'hasElement', 'data': {'childSel': ''}, 'extra': 1}]}, 'type и data'),
    ({'tests': [{'type': 'hasElement', 'data': {'childSel': ''}, 'isUndefined': 'false'}]}, 'isUndefined'),
])
def test_invalid_items(item, message, capsys):
    """Ошибки не теряют номер проблемного пункта и имя поля"""
    item = {'name': 'Пункт', **item}
    with pytest.raises(SystemExit) as exc:
        parse_items([{'name': 'Верный пункт', 'exists': True}, item])
    assert exc.value.code == 1
    error = capsys.readouterr().err
    assert 'Проверка № 2' in error
    assert message in error


@pytest.mark.parametrize('expression', [r'/<\/h1>/', r'/https:\/\/stepik.org/', '/a/b/', '/CONFIG/m'])
def test_source_regex_with_slashes(expression):
    """Сохраняет слеши, обратные слеши и флаги регулярного выражения"""
    step = parse_items([{'name': 'Исходник', 'source': {'html': expression}}])
    assert step.checklist[0]['tests'][0]['data']['sourceExpression'] == expression


@pytest.mark.parametrize('separator', ['\n', '\r', '\u2028', '\u2029'])
def test_source_regex_rejects_actual_line_separators(separator, capsys):
    """Обрамление выражения соблюдает правила JavaScript для разделителей строк"""
    with pytest.raises(SystemExit):
        parse_items([{'name': 'Исходник', 'source': {'html': '/a' + separator + 'b/'}}])
    assert '/.../' in capsys.readouterr().err


@pytest.mark.parametrize('body,message', [
    ('Условие', 'непустой список'),
    ('CHECKLIST\n[]', 'непустой список'),
    ('CHECKLIST\nname: Пункт', 'непустой список'),
    ('CHECKLIST\n- [', 'YAML'),
    ('CHECKLIST\n- name: Первый\n  name: Второй\n  exists: true', 'Повторный ключ'),
    ('CHECKLIST\n- name: Пункт\n  css:\n    color: blue\n    color: red', 'Повторный ключ'),
    ('CHECKLIST\n- name: Пункт\n  css: {1: red}', 'Ключи CHECKLIST'),
    ('CHECKLIST\n!!python/object/apply:os.system [echo]', 'YAML'),
    ('HTML\n```html\n<p>', 'Незакрытый'),
    ('HTML\n<p>\nHTML\n<p>', 'повторно'),
    ('CHECKLIST\n- name: Проверка\n  exists: true\nCONFIG\nscore: -1', 'score'),
    ('CHECKLIST\n- name: Проверка\n  exists: true\nCONFIG\nscore: 1.5', 'score'),
    ('CHECKLIST\n- name: Проверка\n  exists: true\nCONFIG\nscore: 1\nscore: 2', 'повторная'),
    ('CHECKLIST\n- name: Проверка\n  exists: true\nCONFIG\nshuffle: true', 'неизвестная'),
    ('CHECKLIST\n- name: Проверка\n  source: {html: " /head/ "}', '/.../'),
    ('TEXT\nне JSON\nCHECKLIST\n- name: Проверка\n  exists: true', 'JSON-строку'),
    ('TEXT\n{}\nCHECKLIST\n- name: Проверка\n  exists: true', 'JSON-строку'),
    ('Условие\nTEXT\n"<p>Другое</p>"\nCHECKLIST\n- name: Проверка\n  exists: true', 'нельзя сочетать'),
    ('TEXT\n"Первое"\nTEXT\n"Второе"\nCHECKLIST\n- name: Проверка\n  exists: true', 'повторно'),
])
def test_invalid_sections(body, message, capsys):
    """Отлавливает неверные секции, YAML, дубликаты ключей и настройки"""
    with pytest.raises(SystemExit):
        StepHtmlCss().parse(body)
    assert message in capsys.readouterr().err


@pytest.mark.parametrize('section,field', [('HTML', 'html_template'), ('CSS', 'css_template')])
def test_json_templates_preserve_source(section, field, tmp_path):
    """JSON-строка сохраняет шаблон при обычном чтении Markdown-файла"""
    code = '\n\r\n<pre>```\r\nCONFIG\r\nTEXT</pre>\r\n\n'
    encoded = json.dumps(code, ensure_ascii=False).replace('`', r'\u0060')
    text = '# HTMLCSS\nlesson: 0\n## HTMLCSS Пример\n' + section + '\n```json\n' + encoded + '\n```\n'
    text += 'CHECKLIST\n- name: Проверка\n  exists: true'
    filename = tmp_path / 'htmlcss.md'
    filename.write_text(text, encoding='utf-8')
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown(filename.read_text(encoding='utf-8'))
    assert lesson.steps[0].to_dict()['stepSource']['block']['source'][field] == code


@pytest.mark.parametrize('value', ['null', '123', '{}', '[]', 'не JSON'])
def test_invalid_json_template(value, capsys):
    """JSON-обёртка шаблона принимает только строку с исходным кодом"""
    with pytest.raises(SystemExit):
        StepHtmlCss().parse('HTML\n```json\n' + value + '\n```\nCHECKLIST\n'
                            '- name: Проверка\n  exists: true')
    assert 'JSON-строку' in capsys.readouterr().err


@pytest.mark.parametrize('section', ['HTML', 'CSS'])
def test_multiple_template_blocks_rejected(section, capsys):
    """Две обёртки одной секции явно отклоняются вместо порчи шаблона"""
    lesson = Lesson(lesson_id=123)
    with pytest.raises(SystemExit):
        lesson.parse_markdown('# HTMLCSS\nlesson: 0\n## HTMLCSS Пример\n' + section +
                              '\n```html\n<p>Первый</p>\n```\n```html\n<p>Второй</p>\n```\n'
                              'CHECKLIST\n- name: Проверка\n  exists: true')
    assert 'один блок кода' in capsys.readouterr().err
