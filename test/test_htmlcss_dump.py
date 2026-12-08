"""Тесты экспорта HTML/CSS-шагов и повторного чтения Markdown"""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from src.export.dump import HtmlCssDump, get_exporter
from src.lesson import Lesson
from src.settings import settings
from src.step_htmlcss import StepHtmlCss


@pytest.fixture
def htmlcss_source():
    """Исходные данные со всеми семью документированными видами проверок"""
    return {
        'html_template': '<div class="note">Привет!</div>',
        'css_template': '.note { color: blue; }',
        'checklist': [
            {
                'name': 'Проверки элемента',
                'selector': '.note',
                'tests': [
                    {'type': 'hasElement', 'data': {'childSel': ''}},
                    {'type': 'checkClass', 'data': {'className': 'note'}},
                    {'type': 'checkAttribute', 'data': {'attr': 'id', 'attrValue': 'note'}},
                    {'type': 'checkCssStyle', 'data': {'ruleName': 'color', 'value': 'blue'}},
                    {'type': 'checkContent', 'data': {'contentExpression': 'Привет!'}},
                ],
            },
            {
                'name': 'Проверки исходного кода',
                'selector': '',
                'tests': [
                    {'type': 'checkSource', 'data': {
                        'sourceType': 'html', 'sourceExpression': r'/<div\s+[^>]*>Привет!<\/div>/gm',
                    }},
                    {'type': 'checkValidityOfSources', 'data': {'sourceType': 'html + css'}},
                ],
            },
        ],
    }


def make_payload(source):
    """Создаёт данные шага, которые обычно приходят от Stepik"""
    return {
        'block': {
            'name': 'html',
            'text': '<h2>Заголовок задания</h2><p>Допишите страницу.</p>',
            'source': source,
        },
        'cost': 3,
    }


def parse_exported(exported):
    """Читает экспорт как часть полноценного урока без обращения к сети"""
    lesson = Lesson(lesson_id=123)
    lesson.parse_markdown('# HTML и CSS\nlesson: 0\n\n' + exported)
    assert len(lesson.steps) == 1
    assert isinstance(lesson.steps[0], StepHtmlCss)
    return lesson.steps[0]


@pytest.mark.parametrize('file_exists', [False, True])
def test_invalid_htmlcss_stops_lesson_dump(file_exists, tmp_path, monkeypatch, htmlcss_source):
    """Ошибка HTMLCSS не создаёт текстовую замену задачи и не портит старый файл"""
    from src.export import dump

    session = Mock()
    session.fetch_object.side_effect = [
        {'title': 'Урок', 'steps': [101, 102]},
        make_payload(htmlcss_source),
        {'block': {'name': 'html', 'text': '<p>Задача</p>', 'source': {}}, 'cost': 1},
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


@pytest.mark.parametrize('marker', ['##', '---1234'])
def test_htmlcss_round_trip(marker, monkeypatch, htmlcss_source):
    """Сохраняет все проверки, заголовок и баллы при двух разделителях шагов"""
    monkeypatch.setattr(settings, 'STEP_BEGIN', marker)
    payload = make_payload(htmlcss_source)
    before = deepcopy(payload)
    exporter = get_exporter(payload, 1)
    assert isinstance(exporter, HtmlCssDump)
    assert exporter.step_type == 'HTMLCSS'
    exported = exporter.export()
    assert exported.startswith(marker + ' HTMLCSS Заголовок задания\n')
    assert '\nCHECKLIST\n```yaml\n' in exported
    step = parse_exported(exported)
    restored = step.to_dict()['stepSource']
    assert restored['block']['source'] == htmlcss_source
    assert restored['cost'] == payload['cost']
    assert 'Допишите страницу.' in restored['block']['text']
    assert payload == before


@pytest.mark.parametrize('html,css', [
    ('', ''),
    ('\n\n<pre>\tТекст\n  с отступами</pre>\n\n', '\n\t.note {\n\t\tcolor: blue;\n\t}\n'),
    ('<!--\r\nHTML\r\nCSS\r\nCONFIG\r\n-->\r\n', '/*\r\nCHECKLIST\r\n*/\r\n'),
])
def test_htmlcss_preserves_templates(html, css, htmlcss_source):
    """Не теряет табуляцию, пустые строки, CRLF и названия секций в шаблонах"""
    htmlcss_source['html_template'] = html
    htmlcss_source['css_template'] = css
    exported = get_exporter(make_payload(htmlcss_source), 1).export()
    source = parse_exported(exported).to_dict()['stepSource']['block']['source']
    assert source['html_template'] == html
    assert source['css_template'] == css


@pytest.mark.parametrize('html', [
    '<p>CONFIG</p><p>HTML</p><p>CSS</p><p>CHECKLIST</p><p>TEXT</p>',
    '<pre>CONFIG\nHTML\nCSS\nCHECKLIST\nTEXT\n## HTMLCSS Другой шаг</pre>',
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
    '<pre>```html\n<h1>Пример</h1>\n```</pre>',
    '<p>Кириллица\rОдиночный CR\r\nПеренос\n\tТабуляция\u2028\u2029</p>',
    '',
])
@pytest.mark.parametrize('marker', ['##', '---1234'])
def test_htmlcss_preserves_original_condition(html, marker, monkeypatch, htmlcss_source):
    """Сохраняет точный HTML условия, не превращая его в служебную разметку"""
    monkeypatch.setattr(settings, 'STEP_BEGIN', marker)
    payload = make_payload(htmlcss_source)
    payload['block']['text'] = html
    exported = get_exporter(payload, 1).export()
    step = parse_exported(exported)
    assert step.skip is False
    assert step.to_dict()['stepSource']['block']['text'] == html
    assert step.to_dict()['stepSource']['block']['source'] == htmlcss_source


@pytest.mark.parametrize('code', ['\r', 'текст\r', '\r\r', '\r\n', 'текст\r\n\r'])
def test_htmlcss_preserves_final_carriage_return(code, htmlcss_source):
    """Служебный перевод строки перед закрывающей обёрткой не съедает CR кода"""
    htmlcss_source['html_template'] = code
    htmlcss_source['css_template'] = code
    exported = get_exporter(make_payload(htmlcss_source), 1).export()
    source = parse_exported(exported).to_dict()['stepSource']['block']['source']
    assert source == htmlcss_source


def test_htmlcss_public_options(htmlcss_source):
    """Выгружает публичный шаг, если его данные находятся в options"""
    payload = make_payload(None)
    payload['block']['options'] = htmlcss_source
    source = parse_exported(get_exporter(payload, 1).export()).to_dict()['stepSource']['block']['source']
    assert source == htmlcss_source


def test_htmlcss_source_has_priority(htmlcss_source):
    """Авторские данные имеют приоритет над публичными options"""
    payload = make_payload(htmlcss_source)
    payload['block']['options'] = {'checklist': []}
    source = parse_exported(get_exporter(payload, 1).export()).to_dict()['stepSource']['block']['source']
    assert source == htmlcss_source


@pytest.mark.parametrize('flag', [False, True])
def test_htmlcss_editor_flag(flag, htmlcss_source):
    """Сохраняет служебный флаг, который редактор Stepik добавляет в tests"""
    htmlcss_source['checklist'][0]['tests'][0]['isUndefined'] = flag
    exported = get_exporter(make_payload(htmlcss_source), 1).export()
    source = parse_exported(exported).to_dict()['stepSource']['block']['source']
    assert source == htmlcss_source


@pytest.mark.parametrize('test_number,field', [(0, 'childSel'), (2, 'attrValue')])
def test_htmlcss_missing_native_fields(test_number, field, htmlcss_source):
    """Сообщает о неполной проверке до создания неимпортируемого файла"""
    del htmlcss_source['checklist'][0]['tests'][test_number]['data'][field]
    with pytest.raises(ValueError, match='Проверка № 1: .*в data нужны поля'):
        get_exporter(make_payload(htmlcss_source), 1).export()


def test_htmlcss_empty_checklist(htmlcss_source):
    """Пустой чек-лист нельзя выгрузить как готовое задание"""
    htmlcss_source['checklist'] = []
    with pytest.raises(ValueError, match='непустой список проверок'):
        get_exporter(make_payload(htmlcss_source), 1).export()


def test_htmlcss_default_templates_and_score(htmlcss_source):
    """Восстанавливает пустые шаблоны и стандартную оценку при отсутствии полей"""
    del htmlcss_source['html_template']
    del htmlcss_source['css_template']
    payload = make_payload(htmlcss_source)
    del payload['cost']
    restored = parse_exported(get_exporter(payload, 1).export()).to_dict()['stepSource']
    assert restored['block']['source']['html_template'] == ''
    assert restored['block']['source']['css_template'] == ''
    assert restored['cost'] == StepHtmlCss.DEFAULT_SCORE


@pytest.mark.parametrize('source', [None, {}, {'checklist': None}, {'checklist': 'не список'}])
def test_htmlcss_missing_data(source):
    """Сообщает об отсутствии чек-листа вместо создания неполного задания"""
    with pytest.raises(ValueError, match='checklist'):
        get_exporter(make_payload(source), 1).export()


def test_htmlcss_unknown_source_field(htmlcss_source):
    """Не удаляет незнакомые параметры шага молча"""
    htmlcss_source['new_option'] = True
    with pytest.raises(ValueError, match='new_option'):
        get_exporter(make_payload(htmlcss_source), 1).export()


@pytest.mark.parametrize('field', ['html_template', 'css_template', 'checklist'])
def test_htmlcss_nested_fences(field, htmlcss_source, tmp_path):
    """Сохраняет обратные кавычки через JSON, даже после записи и чтения файла"""
    if field == 'checklist':
        htmlcss_source[field][0]['name'] = 'Добавьте ```\u0085строку\u2028и\u2029текст'
    else:
        htmlcss_source[field] = '```'
    filename = tmp_path / 'htmlcss.md'
    filename.write_text(get_exporter(make_payload(htmlcss_source), 1).export(), encoding='utf8')
    restored = parse_exported(filename.read_text(encoding='utf8'))
    assert restored.to_dict()['stepSource']['block']['source'] == htmlcss_source


@pytest.mark.parametrize('separator', ['\u0085', '\u2028', '\u2029'])
def test_htmlcss_checklist_unicode_line_breaks(separator, htmlcss_source, tmp_path):
    """Не превращает Unicode-переносы строк в пробелы при чтении YAML"""
    htmlcss_source['checklist'][0]['name'] = 'Первая' + separator + 'вторая' + separator
    filename = tmp_path / 'htmlcss.md'
    filename.write_text(get_exporter(make_payload(htmlcss_source), 1).export(), encoding='utf8')
    restored = parse_exported(filename.read_text(encoding='utf8'))
    assert restored.to_dict()['stepSource']['block']['source'] == htmlcss_source


@pytest.mark.parametrize('code', [
    '<pre>первая\r\nвторая\r</pre>\r',
    '\r\n\t<pre>```\nCONFIG\n## Пример\n```</pre>\r\n',
    '\n\n\t<p>Текст</p>\n\n',
])
def test_htmlcss_templates_survive_file_reading(code, htmlcss_source, tmp_path):
    """Читает Markdown как deploy.py: обычный open не должен менять исходники"""
    htmlcss_source['html_template'] = code
    htmlcss_source['css_template'] = '/*\r\n' + code + '\r\n*/\r'
    filename = tmp_path / 'htmlcss.md'
    filename.write_text(get_exporter(make_payload(htmlcss_source), 1).export(), encoding='utf8')
    with filename.open('r', encoding='utf8') as stream:
        restored = parse_exported(stream.read())
    assert restored.to_dict()['stepSource']['block']['source'] == htmlcss_source


def test_htmlcss_invalid_template(htmlcss_source):
    """Выдаёт понятную ошибку, если вместо исходника пришло другое значение"""
    htmlcss_source['html_template'] = None
    with pytest.raises(ValueError, match='html_template должен быть строкой'):
        get_exporter(make_payload(htmlcss_source), 1).export()


@pytest.mark.parametrize('score', [None, True, -1, 1.5, '2'])
def test_htmlcss_export_rejects_invalid_cost(score, htmlcss_source):
    """Оценка должна читаться обратно как целое неотрицательное число"""
    payload = make_payload(htmlcss_source)
    payload['cost'] = score
    with pytest.raises(ValueError, match='cost должен быть целым неотрицательным'):
        get_exporter(payload, 1).export()


@pytest.mark.parametrize('text', [None, 42, False, {}, ['Условие']])
def test_htmlcss_export_rejects_non_string_condition(text, htmlcss_source):
    """Ошибка исходного условия сообщается до обращения к HTML-парсеру"""
    payload = make_payload(htmlcss_source)
    payload['block']['text'] = text
    with pytest.raises(ValueError, match='text должен быть строкой'):
        get_exporter(payload, 1).export()


def test_htmlcss_export_zero_cost(htmlcss_source):
    """Нулевое число баллов допустимо и сохраняется без изменения"""
    payload = make_payload(htmlcss_source)
    payload['cost'] = 0
    restored = parse_exported(get_exporter(payload, 1).export()).to_dict()['stepSource']
    assert restored['cost'] == 0
