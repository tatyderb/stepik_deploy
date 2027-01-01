"""Разбор HTML/CSS-задачи с короткими или полными проверками Stepik"""

from copy import deepcopy
import json
import re

import pyparsing as pp
import yaml

from src.markdown_parsing import ParseSchema, parse_error
from src.step import Step
from src.utils import markdown_to_html


class StepHtmlCss(Step):
    DEFAULT_SCORE = 1
    # Поля из редактора HTML/CSS-задач Stepik
    DEFAULT_BODY = {
        'stepSource': {
            'block': {
                'name': 'html',
                'text': '',
                'video': None,
                'options': None,
                'source': {
                    'html_template': '',
                    'css_template': '',
                    'checklist': [],
                },
            },
            'lesson': None,
            'position': None,
            'cost': DEFAULT_SCORE,
        },
    }

    def __init__(self, header: str = '', skip: bool = False):
        super().__init__(header=header, skip=skip)
        self.html_text = None
        self.html_template = ''
        self.css_template = ''
        self.checklist = []

    def parse(self, text: str):
        """Разбирает условие, начальный код, чек-лист и настройки"""
        res = ParseSchemaStepHtmlCss.parse_step_htmlcss(text)
        self.text = self.h2() + res['text']
        self.html_text = res.get('html_text')
        self.html_template = res.get('html', '')
        self.css_template = res.get('css', '')
        self.checklist = res['checklist']
        self.config = res['config']

    def to_dict(self) -> dict:
        """Собирает запрос к Stepik, не выполняя HTML/CSS и проверки"""
        d = deepcopy(self.DEFAULT_BODY)
        if self.html_text is None:
            d['stepSource']['block']['text'] = markdown_to_html(self.text)
        else:
            d['stepSource']['block']['text'] = self.html_text
        source = d['stepSource']['block']['source']
        source['html_template'] = self.html_template
        source['css_template'] = self.css_template
        source['checklist'] = deepcopy(self.checklist)
        d['stepSource']['cost'] = self.config.get('score', self.DEFAULT_SCORE)
        return d


class ChecklistLoader(yaml.SafeLoader):
    """Не позволяет случайно затереть проверку повторным YAML-ключом"""

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValueError('Ключи CHECKLIST должны быть строками.')
            if key in result:
                raise ValueError(f'Повторный ключ {key!r} в строке {key_node.start_mark.line + 1} CHECKLIST.')
            result[key] = self.construct_object(value_node, deep=deep)
        return result


class ParseSchemaStepHtmlCss(ParseSchema):
    SECTION_NAMES = ('HTML', 'CSS', 'CHECKLIST', 'CONFIG', 'TEXT')
    TEST_FIELDS = {
        'hasElement': ('childSel',),
        'checkClass': ('className',),
        'checkAttribute': ('attr', 'attrValue'),
        'checkCssStyle': ('ruleName', 'value'),
        'checkContent': ('contentExpression',),
        'checkSource': ('sourceType', 'sourceExpression'),
        'checkValidityOfSources': ('sourceType',),
    }

    @classmethod
    def step_htmlcss(cls) -> pp.ParserElement:
        """Секции начинаются с отдельной строки вне блоков кода"""
        names = '|'.join(cls.SECTION_NAMES)
        title = pp.Regex(r'(?m)^(?:' + names + r')[ \t]*(?:\r?\n|$)')
        title.set_parse_action(lambda t: 'html_text' if t[0].strip() == 'TEXT' else t[0].strip().lower())
        content = pp.SkipTo(title | pp.StringEnd(), ignore=cls.quoted)
        section = pp.Group(title('name') + content.copy()('body'))
        schema = content.copy()('text') + pp.ZeroOrMore(section)('sections')
        return schema.leave_whitespace().parse_with_tabs()

    @staticmethod
    def unwrap_code(text: str) -> str:
        """Снимает обёртку, сохраняя пустые строки и отступы внутри неё"""
        text = text.strip('\r\n')
        lines = text.splitlines(keepends=True)
        first = 0
        last = len(lines) - 1
        # Пробельные строки снаружи обёртки не являются частью кода
        while first <= last and not lines[first].strip():
            first += 1
        while last >= first and not lines[last].strip():
            last -= 1
        if first > last or not lines[first].lstrip(' \t').startswith('```'):
            return text
        if first == last or lines[last].strip() != '```':
            raise ValueError('Незакрытый блок кода ```.')
        code = ''.join(lines[first + 1:last])
        if '```' in code or lines[first].lstrip(' \t').startswith('````'):
            raise ValueError('В секции допускается только один блок кода; для обратных кавычек используйте JSON-строку.')
        # Один перевод строки отделяет код от закрывающих кавычек
        if code.endswith('\r\n'):
            return code[:-2]
        if code.endswith('\n'):
            return code[:-1]
        return code

    @classmethod
    def parse_code(cls, text: str) -> str:
        """Читает шаблон напрямую или из JSON-строки в обёртке ```json"""
        opening = next((line.strip() for line in text.splitlines() if line.strip()), '')
        code = cls.unwrap_code(text)
        if opening != '```json':
            return code
        try:
            value = json.loads(code)
        except ValueError as exc:
            raise ValueError('Блок ```json должен содержать JSON-строку с исходным кодом.') from exc
        if not isinstance(value, str):
            raise ValueError('Блок ```json должен содержать JSON-строку с исходным кодом.')
        return value

    @staticmethod
    def require_string(value, field: str, allow_empty: bool = False):
        """Проверяет строки, чтобы YAML-числа и булевы значения не меняли смысл"""
        if not isinstance(value, str):
            raise ValueError(f'{field}: ожидается строка; число или цвет с # заключите в кавычки.')
        if not allow_empty and not value.strip():
            raise ValueError(f'{field}: строка не должна быть пустой.')

    @classmethod
    def validate_test(cls, test: dict):
        """Проверяет форму штатного теста, не выполняя селектор или выражение"""
        if (not isinstance(test, dict) or not {'type', 'data'} <= set(test)
                or set(test) - {'type', 'data', 'isUndefined'}):
            raise ValueError('Каждый тест должен содержать type и data; допустим также флаг isUndefined.')
        # Редактор Stepik добавляет этот служебный флаг прямо в авторский source
        if 'isUndefined' in test and type(test['isUndefined']) is not bool:
            raise ValueError('isUndefined должен быть булевым значением.')
        kind = test['type']
        if not isinstance(kind, str) or kind not in cls.TEST_FIELDS:
            raise ValueError(f'Неизвестный тип проверки {kind!r}.')
        data = test['data']
        if not isinstance(data, dict):
            raise ValueError(f'{kind}: data должен быть словарём.')
        fields = set(cls.TEST_FIELDS[kind])
        if set(data) != fields:
            raise ValueError(f'{kind}: в data нужны поля {", ".join(cls.TEST_FIELDS[kind])}.')
        for field, value in data.items():
            cls.require_string(value, f'{kind}.{field}',
                               allow_empty=field in ('childSel', 'attrValue', 'contentExpression'))
        if kind in ('checkSource', 'checkValidityOfSources'):
            sources = ('html', 'css') if kind == 'checkSource' else ('html', 'css', 'html + css')
            if data['sourceType'] not in sources:
                raise ValueError(f'{kind}: sourceType должен быть {" / ".join(sources)}.')
        if kind == 'checkSource':
            expression = data['sourceExpression']
            # Синтаксис самих регулярных выражений проверяет JavaScript в Stepik
            if not re.fullmatch(r'/[^\n\r\u2028\u2029]*/[a-z]{0,20}', expression):
                raise ValueError('source: нужно регулярное выражение вида /.../ или /.../im.')

    @classmethod
    def short_tests(cls, key: str, value) -> list[dict]:
        """Переводит одно короткое поле в одну или несколько проверок Stepik"""
        tests = []
        if key == 'exists':
            if value is not True:
                raise ValueError('exists поддерживает только true: Stepik проверяет наличие элемента.')
            tests.append({'type': 'hasElement', 'data': {'childSel': ''}})
        elif key == 'child':
            cls.require_string(value, 'child')
            tests.append({'type': 'hasElement', 'data': {'childSel': value}})
        elif key == 'text':
            tests.append({'type': 'checkContent', 'data': {'contentExpression': value}})
        elif key == 'classes':
            if not isinstance(value, list) or not value:
                raise ValueError('classes: нужен непустой список классов, например [note, important].')
            for name in value:
                tests.append({'type': 'checkClass', 'data': {'className': name}})
        elif key in ('attrs', 'css', 'source'):
            if not isinstance(value, dict) or not value:
                raise ValueError(f'{key}: нужен непустой словарь.')
            for name, expected in value.items():
                if key == 'attrs':
                    # null означает пустое значение атрибута, например disabled=""
                    if expected is None:
                        expected = ''
                    tests.append({'type': 'checkAttribute', 'data': {'attr': name, 'attrValue': expected}})
                elif key == 'css':
                    tests.append({'type': 'checkCssStyle', 'data': {'ruleName': name, 'value': expected}})
                else:
                    tests.append({'type': 'checkSource', 'data': {'sourceType': name, 'sourceExpression': expected}})
        elif key == 'valid':
            tests.append({'type': 'checkValidityOfSources', 'data': {'sourceType': value}})
        else:
            raise ValueError(f'Неизвестное поле {key!r} в пункте CHECKLIST.')
        return tests

    @classmethod
    def parse_checklist(cls, text: str) -> list[dict]:
        """Разбирает YAML и разворачивает сокращения в штатный чек-лист"""
        try:
            items = yaml.load(text, Loader=ChecklistLoader)
        except yaml.YAMLError as exc:
            raise ValueError(f'Неверный YAML в CHECKLIST: {exc}') from exc
        if not isinstance(items, list) or not items:
            raise ValueError('CHECKLIST должен содержать непустой список проверок.')
        checklist = []
        for number, item in enumerate(items, 1):
            try:
                if not isinstance(item, dict):
                    raise ValueError('Ожидается пункт с name, selector и проверками.')
                cls.require_string(item.get('name'), 'name')
                selector = item.get('selector', '')
                cls.require_string(selector, 'selector', allow_empty=True)
                tests = []
                for key, value in item.items():
                    if key in ('name', 'selector'):
                        continue
                    if key == 'tests':
                        if not isinstance(value, list) or not value:
                            raise ValueError('tests должен быть непустым списком проверок.')
                        tests.extend(value)
                    else:
                        tests.extend(cls.short_tests(key, value))
                if not tests:
                    raise ValueError('Добавьте хотя бы одну проверку.')
                for test in tests:
                    cls.validate_test(test)
                checklist.append({'name': item['name'], 'selector': selector, 'tests': tests})
            except ValueError as exc:
                raise ValueError(f'Проверка № {number}: {exc}') from exc
        return checklist

    @classmethod
    def parse_config(cls, text: str) -> dict:
        """Разбирает score с привычными разделителями : и ="""
        config = {}
        assignment = pp.Word(pp.alphas + '_')('key') + pp.Suppress(pp.one_of(': =')) + pp.rest_of_line('value')
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                res = assignment.parse_string(line, parse_all=True)
            except pp.ParseException as exc:
                raise ValueError(f'CONFIG: неверная строка {line!r}.') from exc
            key, value = res['key'], res['value'].strip()
            if key != 'score':
                raise ValueError(f'CONFIG: неизвестная опция {key}.')
            if key in config:
                raise ValueError(f'CONFIG: повторная опция {key}.')
            if not value.isascii() or not value.isdecimal():
                raise ValueError('CONFIG: score должен быть целым неотрицательным числом.')
            config[key] = int(value)
        return config

    @classmethod
    def parse_step_htmlcss(cls, text: str) -> dict:
        """Разбирает шаг и сообщает об ошибках общим обработчиком проекта"""
        try:
            res = cls.step_htmlcss().parse_string(text, parse_all=True)
            result = {'text': res['text'].strip('\r\n')}
            for section in res['sections']:
                name = section['name']
                if name in result:
                    title = 'TEXT' if name == 'html_text' else name.upper()
                    raise ValueError(f'Секция {title} указана повторно.')
                if name in ('html', 'css'):
                    result[name] = cls.parse_code(section['body'])
                else:
                    result[name] = cls.unwrap_code(section['body'])
            if text.count('```') % 2:
                raise ValueError('Незакрытый блок кода ```.')
            if 'html_text' in result:
                if result['text'].strip():
                    raise ValueError('TEXT нельзя сочетать с обычным условием перед секциями.')
                try:
                    result['html_text'] = json.loads(result['html_text'])
                except ValueError as exc:
                    raise ValueError('TEXT должен содержать JSON-строку с HTML условия.') from exc
                if not isinstance(result['html_text'], str):
                    raise ValueError('TEXT должен содержать JSON-строку с HTML условия.')
            result['checklist'] = cls.parse_checklist(result.get('checklist', ''))
            result['config'] = cls.parse_config(result.get('config', ''))
            return result
        except pp.ParseException as exc:
            parse_error(exc.lineno, exc.line, f'HTMLCSS: {exc.msg}')
        except ValueError as exc:
            parse_error(error_msg=f'HTMLCSS: {exc}')
