import json
import sys
from abc import abstractmethod, ABC
from collections import defaultdict
from importlib import invalidate_caches
from pathlib import Path
from typing import Optional, Dict, Any, List, Type
from markdownify import markdownify as md
from bs4 import BeautifulSoup, NavigableString, Comment, Tag

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.auth import read_or_create_auth_data
from src.stepik_api import StepikSession
from src.logged_requests import setup_logger
from src.settings import settings
import click


class BaseExporter(ABC):
    """Базовый класс для экспорта шагов в markdown"""

    def __init__(self, step_data: Dict[str, Any], position: int) -> None:
        self.step_data = step_data
        self.position = position
        self.block = step_data.get("block", {})
        self.step_type = self.block.get("name", "unknown").upper()
        self.html = self.block.get("text", "")
        self.soup = BeautifulSoup(self.html, 'html.parser')
        self.set_type()

    def set_type(self):
        """Здесь можно установить другое название типа для markdown"""
        self.step_type = self.block.get("name", "unknown").upper()

    def export(self) -> str:
        """Окончательное преобразование json в markdown"""
        # при дампе: строго новый формат начала шага
        return f"{settings.STEP_BEGIN} {self.step_type}\n\n{self.format_output()}\n"

    @abstractmethod
    def format_output(self) -> str:
        """Представление шага в формате markdown."""
        pass

    @classmethod
    def process_code_blocks(cls, soup: BeautifulSoup) -> BeautifulSoup:
        """Заменяет блоки кода на markdown-формат с языком программирования"""
        for pre in soup.find_all('pre'):
            code = pre.find('code')
            if not code or not isinstance(code, Tag):
                continue

            lang: Optional[str] = None
            if code.has_attr('class') and isinstance(code['class'], list):
                for cls in code['class']:
                    if cls.startswith('language-'):
                        lang = cls[9:]
                    elif cls.startswith('lang-'):
                        lang = cls[5:]

            code_text = code.get_text().strip()
            new_text = f'```{lang or ""}\n{code_text}\n```'
            pre.replace_with(NavigableString(f'\n\n{new_text}\n\n'))

        return soup

    @classmethod
    def fix_latex(cls, text: str) -> str:
        r"""
        Исправляет LaTeX формулы в тексте после конвертации markdownify.

        Проблема: markdownify не умеет обрабатывать математические формулы,
        поэтому в результирующем markdown они остаются в исходном LaTeX-формате
        с разделителями \(...\) и \[...\].

        Пример исходного текста (после markdownify):
            "Вставка отдельной формулы \(e=mc^2\) в тексте.
            Отдельно стоящая формула \[y = \sin x\]"

        Требуется преобразовать в:
            "Вставка отдельной формулы $e=mc^2$ в тексте.
            Отдельно стоящая формула

            $$y = \sin x$$"

        Где:
        - \(...\) → $...$  (inline формулы)
        - \[...\] → \n\n$$...$$\n\n  (display формулы с переносами)
        """
        parts = text.split('\\[')
        result: List[str] = [parts[0]]

        for part in parts[1:]:
            if '\\]' in part:
                before, after = part.split('\\]', 1)
                result.append(f'\n\n$${before}$$\n\n{after}')
            else:
                result.append('\\[' + part)

        text = ''.join(result)
        parts = text.split('\\(')
        result = [parts[0]]

        for part in parts[1:]:
            if '\\)' in part:
                before, after = part.split('\\)', 1)
                result.append(f'${before}${after}')
            else:
                result.append('\\(' + part)

        return ''.join(result)

    @classmethod
    def html_to_markdown(cls, soup: BeautifulSoup, has_codeblock: bool = True, has_latex: bool = True):
        """Преобразует текст из html в mardown с корректным преобразованием вставок кода и математических формул.
        has_codeblock: вставлять ли название языка в блок кода для подсветки синтаксиса
        has_latex: могут ли быть в тексте математические формулы
        """
        if has_codeblock:
            soup = cls.process_code_blocks(soup)

        text = md(
            str(soup),
            heading_style="ATX",
            code_language="",
            code_block="```",
            strip=['script', 'style'],
            autolinks=True,
            escape_underscores=False,
            escape_asterisks=False,
        )

        if has_latex:
            text = cls.fix_latex(text)

        return text

    def dump_config(self, source: dict, step_data: dict) -> List[str]:
        """
        Общий метод для дампа конфигурации шага.
        TODO: писать только то, что отличается от настроек типа.
        """
        config_lines: List[str] = []

        if "cost" in step_data:
            config_lines.append(f"score: {step_data['cost']}")

        allowed_params = {
            'text': [],
            'number': [],
            'string': ['case_sensitive', 'use_re'],
            'choice': [],
            'matching': ['shuffle', 'html'],
            'sorting': ['html'],
            'table': ['allow_multiple', 'shuffle_columns', 'accept_any_answer', 'shuffle_rows'],
            'free-answer': ['is_attachments_enabled', 'is_html_enabled', 'manual_scoring'],
            'code': ['lang', 'mode', 'open_tests', 'checker'],
            'fill-blanks': ['case_sensitive', 'visual_feedback', 'partial_correct']
        }

        step_type = self.block.get('name', 'unknown')
        allowed = allowed_params.get(step_type, [])

        for param_name, param_value in source.items():
            if param_name in allowed and isinstance(param_value, (bool, str, int, float)):
                config_lines.append(f"{param_name}: {param_value}")

        return config_lines


class BaseNotImplementedExporter(BaseExporter):
    def export(self) -> str:
        """Окончательное преобразование json в markdown"""
        # заглушка для нереализованных типов
        return f"{settings.STEP_BEGIN} SKIP {self.step_type}\n\nNot implemented yet!\n"

    def format_output(self) -> str:
        pass


class TextDump(BaseExporter):
    """Обработка текстовых шагов"""

    def format_output(self) -> str:
        text = self.html_to_markdown(self.soup)
        return text.strip()


class QuizDump(BaseExporter):
    """Обработка QUIZ шагов (выбор одного или нескольких вариантов)"""

    def set_type(self):
        self.step_type = "QUIZ"

    def format_output(self) -> str:
        """
        Из
        {
          "block": {
            "name": "choice",
            "text": "текст условия задачи в html",
            "source": {
              "options": [
                {"is_correct": true, "text": "<p>5</p>"},
                {"is_correct": false, "text": "<p>-5</p>"},
                {"is_correct": false, "text": "<p>0</p>"},
                {"is_correct": false, "text": "<p>55</p>"}
              ],
              "is_multiple_choice": false,
              "is_html_enabled": true
            }
          },
        }
        возвращаем в виде строки
        текст условия задачи в html

        A. 5
        B. -5
        C. 0
        D. 55

        ANSWER: A

        :return: шаг в формате markdown
        """
        source: dict[str, any] = self.block.get("source", {})
        options: list[dict[str, any]] = source.get("options", [])
        is_html_enabled = source.get("is_html_enabled", False)

        variants = []
        for idx, opt in enumerate(options):
            opt_text = opt.get("text", "")
            letter = chr(ord('A') + idx)

            if is_html_enabled and opt_text:
                soup = BeautifulSoup(opt_text, 'html.parser')
                processed_text = self.html_to_markdown(
                    soup, 
                    has_codeblock=True, 
                    has_latex=True
                ).strip()
            else:
                processed_text = BeautifulSoup(opt_text, 'html.parser').get_text().strip()

            variants.append(f"{letter}. {processed_text}")
        
        correct = []
        for idx, opt in enumerate(options):
            if opt.get("is_correct", False):
                correct.append(chr(ord('A') + idx))
        
        answers = [f"ANSWER: {', '.join(correct)}"]
        
        result_parts: list[str] = [
            self.html_to_markdown(self.soup),
            "",
            *variants,
            "",
            *answers,
            "",
            "CONFIG",
            *self.dump_config(source, self.step_data)
        ]
        
        return "\n".join(result_parts) + "\n"


class NumberDump(BaseExporter):
    """Обработка численных задач (NUMBER)"""

    def format_output(self) -> str:
        """
        Из
        {
          "block": {
            "name": "number",
            "text": "текст условия задачи в html",
            "source": {
              "options": [{
                  "answer": "4.0",
                  "max_error": "0.0"
                },
                {
                  "answer": "-8.5",
                  "max_error": "0.1"
                }],
            },
          },
        }
        возвращаем в виде строки
        текст условия задачи в markdown

        ANSWER: 4.0
        ANSWER: -8.5 +- 0.1

        :return: шаг в виде строки в формате markdown
        """

        source: dict[str, any] = self.block.get("source", {})
        options: list[dict[str, str]] = source.get("options", [])

        self.soup = self.process_code_blocks(self.soup)

        # Правильных ответов может быть несколько
        answers: list[str] = []
        for opt in options:
            answer: str = opt["answer"]
            max_error: str = opt.get("max_error", "0")

            try:
                if max_error and float(max_error) != 0:
                    answers.append(f"ANSWER: {answer} +-{max_error}")
                else:
                    answers.append(f"ANSWER: {answer}")
            except ValueError:
                raise ValueError(
                    f"WARNING: Некорректное значение max_error='{max_error}' для ответа '{answer}' в шаге {self.position}"
                )

        result_parts: list[str] = [
            self.html_to_markdown(self.soup).strip(),
            "",
            *answers,
            "",
            "CONFIG",
            *self.dump_config(source, self.step_data)
        ]
        return "\n".join(result_parts) + "\n"


class StringDump(BaseExporter):
    """Обработка STRING шагов"""

    def format_output(self) -> str:
        """
        Преобразует json в markdown
        {
          "block": {
            "name": "string",
            "text": "<h2>Регулярные выражения</h2>\n<p>Напишите север или юг</p>",
            "source": {
              "pattern": "север|юг",
              "use_re": true,
              "match_substring": false,
              "case_sensitive": false,
              "is_text_disabled": false,
              "is_file_disabled": true
            }
          },
        }
        в
        ##  Регулярные выражения
        Напишите север или юг
        ANSWER: север|юг
        CONFIG
        use_re: false
        match_substring: false
        case_sensitive: false
        is_text_disabled: false
        is_file_disabled: true

        :return: текст в формате markdown
        """
        source: dict[str, any] = self.block.get("source", {})

        result_parts: list[str] = [
            self.html_to_markdown(self.soup).strip(),
            "",
            f"ANSWER: {source['pattern']}",
            "",
            "CONFIG",
            *self.dump_config(source, self.step_data)
        ]
        return "\n".join(result_parts) + "\n"


class EssayDump(BaseExporter):
    """Обработка шагов с открытым ответом (ESSAY)"""

    def set_type(self):
        self.step_type = "ESSAY"

    def format_output(self) -> str:
        source: dict[str, any] = self.block.get("source", {})

        self.soup = self.process_code_blocks(self.soup)

        result_parts: list[str] = [
            self.html_to_markdown(self.soup).strip(),
            "",
            "CONFIG",
            *self.dump_config(source, self.step_data)
        ]
        return "\n".join(result_parts) + "\n"


class SortDump(BaseExporter):
    """Обработка SORT шагов (задачи на сортировку/упорядочивание)"""

    def set_type(self):
        self.step_type = "SORT"

    def format_output(self) -> str:
        source: dict[str, any] = self.block.get("source", {})
        options: list[dict[str, str]] = source.get("options", [])
        
        sort_items = []
        for opt in options:
            opt_text = opt.get("text", "").strip()
            if opt_text:
                sort_items.append(opt_text)
                sort_items.append("====")
        
        result_parts: list[str] = [
            self.html_to_markdown(self.soup).strip(),
            "",
            "SORT",
            *sort_items,
            "",
            "CONFIG",
            *self.dump_config(source, self.step_data)
        ]
        
        return "\n".join(result_parts) + "\n"


class MatchDump(BaseExporter):
    """Обработка MATCH шагов (задачи на сопоставление)"""

    def set_type(self):
        self.step_type = "MATCH"

    def format_output(self) -> str:
        source: dict[str, any] = self.block.get("source", {})
        pairs: list[dict[str, str]] = source.get("pairs", [])
        preserve_firsts_order: bool = source.get("preserve_firsts_order", True)
        
        match_items = []
        if pairs:
            for pair in pairs:
                first = pair.get("first", "").strip()
                second = pair.get("second", "").strip()
                match_items.append(first)
                match_items.append("----")
                match_items.append(second)
                match_items.append("====")
        
        config_lines = self.dump_config(source, self.step_data)
        config_lines.insert(0, f"shuffle: {not preserve_firsts_order}")   

        result_parts: list[str] = [
            self.html_to_markdown(self.soup).strip(),
            "",
            "MATCH",
            *match_items,
            "",
            "CONFIG",
            *config_lines
        ]
        
        return "\n".join(result_parts) + "\n"    


class TableDump(BaseExporter):
    """Обработка TABLE шагов (табличные задачи)"""

    def set_type(self):
        self.step_type = "TABLE"

    def _calculate_column_widths(self, rows: list[list[str]]) -> list[int]:
        """Вычисляет максимальную ширину каждой колонки для выравнивания."""
        if not rows:
            return []

        num_cols = len(rows[0])
        widths = [0] * num_cols

        for row in rows:
            for i, cell in enumerate(row):
                cell_len = len(cell)
                if cell_len > widths[i]:
                    widths[i] = cell_len

        return widths

    def _format_table_row(self, row: list[str], widths: list[int]) -> str:
        """Форматирует строку таблицы с выравниванием пробелами."""
        formatted_cells = []
        for i, cell in enumerate(row):
            formatted_cells.append(cell.ljust(widths[i]))
        return "| " + " | ".join(formatted_cells) + " |"

    def _format_separator_row(self, widths: list[int]) -> str:
        """Форматирует строку-разделитель (---) для таблицы."""
        separators = []
        for width in widths:
            separators.append("-" * max(0, width))
        return "| " + " | ".join(separators) + " |"

    def dump_config(self, source: dict, step_data: dict) -> List[str]:
        """Дополняем родительский метод специфичными для TABLE параметрами."""
        config_lines = super().dump_config(source, step_data)

        options = source.get("options", {})

        is_randomize_rows = options.get("is_randomize_rows", True)
        config_lines.append(f"shuffle_rows: {is_randomize_rows}")

        is_randomize_columns = options.get("is_randomize_columns", True)
        config_lines.append(f"shuffle_columns: {is_randomize_columns}")

        is_always_correct = source.get("is_always_correct", False)
        config_lines.append(f"accept_any_answer: {is_always_correct}")

        is_checkbox = options.get("is_checkbox", False)
        config_lines.append(f"allow_multiple: {is_checkbox}")

        return config_lines

    def format_output(self) -> str:
        """Преобразует json в markdown"""
        source: dict[str, any] = self.block.get("source", {})
        options: dict[str, any] = source.get("options", {})

        description = source.get("description", "")
        desc_text = self.html_to_markdown(
            BeautifulSoup(description, "html.parser"),
            has_codeblock=False,
            has_latex=True,
        ).strip()

        columns = source.get("columns", [])
        column_names = []
        for col in columns:
            col_name = col.get("name", "")
            col_text = self.html_to_markdown(BeautifulSoup(col_name, "html.parser")).strip()
            column_names.append(col_text)

        header_row = [desc_text] + column_names

        rows = source.get("rows", [])
        data_rows = []

        for row in rows:
            row_name = row.get("name", "")
            row_text = self.html_to_markdown(BeautifulSoup(row_name, "html.parser")).strip()

            columns_data = row.get("columns", [])
            row_cells = [row_text]

            for col_data in columns_data:
                is_correct = col_data.get("choice", False)
                row_cells.append("+" if is_correct else "")

            data_rows.append(row_cells)

        all_rows = [header_row] + data_rows
        widths = self._calculate_column_widths(all_rows)

        formatted_rows = []
        formatted_rows.append(self._format_table_row(header_row, widths))
        formatted_rows.append(self._format_separator_row(widths))

        for row in data_rows:
            formatted_rows.append(self._format_table_row(row, widths))

        condition_text = self.html_to_markdown(self.soup, has_codeblock=False, has_latex=True).strip()
        config_lines = self.dump_config(source, self.step_data)

        result_parts = [condition_text]
        if condition_text:
            result_parts.append("")

        result_parts.extend(["TABLE", *formatted_rows, "", "CONFIG", *config_lines])

        return "\n".join(result_parts) + "\n"
    

class SpaceDump(BaseExporter):
    """Обработка SPACE шагов (заполнение пропусков)"""

    def set_type(self):
        self.step_type = "SPACE"

    def dump_config(self, source: dict, step_data: dict) -> List[str]:
        """Дополняем родительский метод специфичными для TABLE параметрами."""
        
        config_lines = super().dump_config(source, step_data)

        is_case_sensitive = source.get("is_case_sensitive", False)
        config_lines.append(f"case_sensitive: {is_case_sensitive}")

        is_detailed_feedback = source.get("is_detailed_feedback", False)
        config_lines.append(f"visual_feedback: {is_detailed_feedback}")

        is_partially_correct = source.get("is_partially_correct", False)
        config_lines.append(f"partial_correct: {is_partially_correct}")

        return config_lines

    def format_output(self) -> str:
        """
        Преобразует json в markdown
        {
          "block": {
            "name": "fill-blanks",
            "text": "<h2>Заголовок</h2><p>Условие</p>",
            "source": {
              "components": [
                {
                  "type": "text", 
                  "text": "Поэму написал ", "options": []},
                {
                  "type": "select",
                  "options": [{"text": "Пушкин", "is_correct": false}, {"text": "Некрасов", "is_correct": true}]
                }
              ],
              "is_case_sensitive": false,
              "is_detailed_feedback": false,
              "is_partially_correct": false
              }
            },
          "cost": 2
        }
        в
        ## Заголовок
        Условие
        Поэму написал <*[Пушкин], [Некрасов]>
        CONFIG
        score: 2
        case_sensitive: False
        visual_feedback: False
        partial_correct: False

        :return: шаг в виде строки в формате markdown
        """
        source: dict[str, any] = self.block.get("source", {})
        components: list[dict] = source.get("components", [])

        output_parts = []
        for comp in components:
            comp_type = comp.get("type")
            
            if comp_type == "text":
                text = comp.get("text", "")
                soup = BeautifulSoup(text, 'html.parser')
                md_text = self.html_to_markdown(soup, has_codeblock=True, has_latex=True)
                output_parts.append(md_text)

            elif comp_type in ("input", "select"):
                options = comp.get("options", [])
                option_strings = []
                for opt in options:
                    text = opt.get("text", "")
                    if comp_type == "select" and not opt.get("is_correct", False):
                        option_strings.append(f"*[{text}]")
                    else:
                        option_strings.append(f"[{text}]")
                if option_strings:
                    output_parts.append("<" + ", ".join(option_strings) + ">")
                else:
                    output_parts.append("<[]>")

        markdown_text = "".join(output_parts).strip()
        config_lines = self.dump_config(source, self.step_data)

        result_parts = [
            self.html_to_markdown(self.soup, has_codeblock=True, has_latex=True).strip(),
            "",
            markdown_text,
            "",
            "CONFIG",
            *config_lines
        ]
        return "\n".join(result_parts) + "\n"


class GennumberDump(BaseExporter):
    """Обработка GENNUMBER шагов (численная задача со случайной генерацией условия)"""

    def set_type(self):
        self.step_type = "GENNUMBER"

    def format_output(self) -> str:
        r"""
        Преобразует json в markdown

        Из:
        {
          "block": {
            "name": "random-tasks",
            "text": "<p><img alt=\"Картинка со шмелём\" src=\"https://stepik.org/media/attachments/lesson/2330913/%D0%BC%D0%B8%D0%BB%D1%8B%D0%B9_%D1%88%D0%BC%D0%B5%D0%BB%D1%8C.jpeg\" /></p>",
            "source": {
              "task": \n\n"В саду цветут яблони и груши.\nПчела опылила \\x цветочков, а шмель \\y.\nСколько цветочков они опылили вместе?\n",
              "solve": "x+y",
              "max_error": "0",
              "ranges": [
                {
                  "variable": "x",
                  "num_from": "1",
                  "num_to": "20",
                  "num_step": "1"
                },
                {
                  "variable": "y",
                  "num_from": "1",
                  "num_to": "15",
                  "num_step": "1"
                }
              ],
              "combinations": "266"
            }
          },
        }

        В:
        ![Картинка со шмелём](https://stepik.org/media/attachments/lesson/2330913/%D0%BC%D0%B8%D0%BB%D1%8B%D0%B9_%D1%88%D0%BC%D0%B5%D0%BB%D1%8C.jpeg)

        CONDITION
        
        В саду цветут яблони и груши.
        Пчела опылила \x цветочков, а шмель \y.
        Сколько цветочков они опылили вместе?

        ANSWER
        x+y

        VAR
        x (1, 20, 1)
        y (1, 15, 1)

        :return: шаг в формате markdown
        """
        source: dict[str, any] = self.block.get("source", {})
        
        text_html: str = self.block.get("text", "")
        task_text: str = source.get("task", "")
        solve: str = source.get("solve", "")
        max_error: str = source.get("max_error", "0")
        ranges: list[dict] = source.get("ranges", [])


        if max_error and float(max_error) != 0:
            answer_line = f"ANSWER\n{solve} +- {max_error}"
        else:
            answer_line = f"ANSWER\n{solve}"

        var_lines = ["VAR"]
        for r in ranges:
            variable = r.get("variable", "")
            num_from = r.get("num_from", "")
            num_to = r.get("num_to", "")
            num_step = r.get("num_step", "")
            
            var_lines.append(f"{variable} ({num_from}, {num_to}, {num_step})")

        result_parts: list[str] = [
            text_html.strip(),
            "",
            "CONDITION",
            "",
            task_text.strip(),
            "",
            answer_line,
            "",
            "\n".join(var_lines),
            "",
            "CONFIG",
            *self.dump_config(source, self.step_data)
        ]
        
        return "\n".join(result_parts) + "\n"


class TaskinlineDump(BaseExporter):
    """
    Обработка TASKINLINE шагов (задачи на программирование)
    """

    def set_type(self):
        self.step_type = "TASKINLINE"

    @classmethod
    def _parse_template_part(cls, template) -> tuple[str|None, list[str]]:
        """
        Из различных вариантов содержимого block.template_data получаем
        Или блоки HEADER/FOOTER/CODE (если есть указанные части)
        Или блок TEMPLATE, если языков указано несколько и невозможно раскидать по HEADER/FOOTER/CODE
        :param template:
        :return: язык или None и преобразованное поле block.template_data в виде списка строк с заголовками секций
        None, []
        None, ['TEMPLATE', template]
        'c_valgrind', ['CODE', *code_lines, 'FOOTER', *footer_lines, 'HEADER', *header_lines]
        """

        # убираем пустые строки в начале и в конце
        template_lines: list[str] = template.strip().splitlines()
        # раздел может быть пустым
        if not template_lines:
            return None, []

        # Если несколько языков, то формируем единый блок TEMPLATE
        section_keywords = {'header', 'code', 'footer'}
        sections = {line[2:].rstrip() for line in template_lines if line.startswith("::")}
        languages = sections - section_keywords
        # TODO: список поддерживаемых языков и проверка, что указанные языки строго из списка
        if len(languages) > 1:
            return None, ["TEMPLATE", template, ""]

        # один язык разбиваем на блоки HEADER/FOOTER/CODE и если они не пустые, добавляем
        # сначала идет определение языка
        language = template_lines.pop(0)[2:].rstrip()

        lines = defaultdict(list)
        template_part: str | None = None
        for line in template_lines:
            if line.startswith("::"):
                template_part = line[2:].rstrip()
                continue
            lines[template_part].append(line)

        invalid_sections = set(lines.keys()) - section_keywords
        if invalid_sections:
            raise KeyError(f"Недопустимые заголовки секций {invalid_sections}. Разрешены только {section_keywords}")

        result = []
        for section, section_lines in lines.items():
            result.extend([section.upper(), '\n'.join(section_lines), ""])
        return language, result


    def format_output(self) -> str:
        """
        Преобразует json в markdown
        {
            "block": {
                "name": "code",
                "text": "<h2>Сумма чисел</h2><p>Условие</p>",
                "source": {
                "test_cases": [["2 3", "5"]],
                "templates_data": "::c\\n::header\\n...\\n::code\\n...\\n::footer\\n...",
                "samples_count": 1,
                }
            },
        }
        в
        ## Сумма чисел

        Условие

        TEST
        2 3
        ----
        5
        ====

        HEADER
        ...

        FOOTER
        ...

        CODE
        ...
        CONFIG
        lang=c
        open_tests=1  (не пишется, если количество тестов совпадает с количеством открытых тестов)

        Для многоязычных задач используется TEMPLATE

        :return: шаг в виде строки в формате markdown
        """
        source: dict[str, any] = self.block.get("source", {})
        test_cases: list[list[str]] = source.get("test_cases", [])
        templates_data: str = source.get("templates_data", "")
        open_tests: int = source.get("samples_count", 0)
        
        # тесты
        tests_lines = []
        if test_cases:
            tests_lines.append("TEST")
            for test_input, test_output in test_cases:
                tests_lines.extend([test_input.strip(), "----", test_output.strip(), "===="])
            tests_lines.append("")

        # вкладка языки и шаблоны
        task_language, template_lines = self._parse_template_part(templates_data)
        # язык указываем в конфиге задачи
        task_language_config = f"lang: {task_language}" if task_language else ""

        # количество открытых тестов указываем в конфиге только если оно не совпадает с общим количеством тестов
        open_test_config = f"open_tests: {open_tests}" if open_tests != len(test_cases) else ""

        result_parts: list[str] = [
            self.html_to_markdown(self.soup).strip(),
            "",
            *tests_lines,
            *template_lines,
            "CONFIG",
            *self.dump_config(source, self.step_data),
            # TODO: добавить в dump_config следующие параметры
            task_language_config,
            open_test_config
        ]

        return "\n".join(result_parts) + "\n"
    

def dump_source_code(code: str, language: str) -> str:
    """Защищает исходники SQL/HTMLCSS от границ блоков и замены CR при чтении файла."""
    if '\r' in code or '```' in code:
        value = json.dumps(code, ensure_ascii=False).replace('`', r'\u0060')
        return f'```json\n{value}\n```'
    return f'```{language}\n{code}\n```'


class SqlDump(BaseExporter):
    """Обработка SQL шагов"""

    def __init__(self, step_data: Dict[str, Any], position: int) -> None:
        if not isinstance(step_data.get('block', {}).get('text', ''), str):
            raise ValueError('Экспорт SQL: text должен быть строкой.')
        super().__init__(step_data, position)

    def export(self) -> str:
        title = ''
        heading = self.soup.find()
        if heading is not None and heading.name == 'h2':
            name = heading.get_text().strip()
            # SKIP после типа шага — служебное слово, а не часть названия.
            if name and len(name.splitlines()) == 1 and not name.startswith('SKIP'):
                title = ' ' + name
        return f'{settings.STEP_BEGIN} SQL{title}\n\n{self.format_output()}\n'

    @staticmethod
    def dump_tests(tests: list[dict]) -> str:
        """Восстанавливает секцию TEST из данных сгенерированной проверки."""
        from src.sql_checker import dump_sql_json

        parts = ['TEST']
        for test in tests:
            query = test['sql']
            if query is None:
                query = 'RESULT'
                if test['result_index'] is not None:
                    query += ' ' + str(test['result_index'])
            else:
                # Обёртка защищает названия секций и разделители внутри SQL.
                query = dump_source_code(query, 'sql')
            expected = dump_sql_json(test['expected']).replace('`', r'\u0060')
            parts.extend([query, '----', expected, '===='])
        return '\n'.join(parts)

    def format_output(self) -> str:
        from src.step_sql import StepSql
        from src.sql_checker import extract_sql_tests

        source = self.block.get('source')
        if not isinstance(source, dict) or 'check_code' not in source:
            raise ValueError('Для экспорта нужен step-source с check_code (авторский доступ).')
        fields = {'init_sql', 'solve_sql', 'check_code'}
        fields.update(field for field, default in StepSql.SOURCE_FLAGS.values())
        unknown = set(source) - fields
        if unknown:
            names = ', '.join(sorted(str(field) for field in unknown))
            raise ValueError('Экспорт SQL: неизвестные поля source: ' + names)
        for field in ('init_sql', 'solve_sql', 'check_code'):
            if not isinstance(source.get(field, ''), str):
                raise ValueError(f'Экспорт SQL: {field} должен быть строкой.')
        if not source['check_code'].strip():
            raise ValueError('Для экспорта нужен step-source с check_code (авторский доступ).')
        for field, default in StepSql.SOURCE_FLAGS.values():
            if type(source.get(field, default)) is not bool:
                raise ValueError(f'Экспорт SQL: {field} должен быть булевым значением.')
        score = self.step_data.get('cost', StepSql.DEFAULT_SCORE)
        if type(score) is not int or score < 0:
            raise ValueError('Экспорт SQL: cost должен быть целым неотрицательным числом.')
        # JSON-строка сохраняет HTML условия без повторного разбора как Markdown.
        # Обратные кавычки кодируем, чтобы они не открыли блок кода внутри JSON.
        text = json.dumps(self.html, ensure_ascii=False).replace('`', r'\u0060')
        parts = ['TEXT\n' + text]
        tests = extract_sql_tests(source['check_code'])
        sections = [('INIT', 'init_sql', 'sql'), ('SOLUTION', 'solve_sql', 'sql')]
        if not tests:
            # Изменённый или авторский модуль остаётся CHECK без подмены его логики.
            sections.append(('CHECK', 'check_code', 'python'))
        for section, field, language in sections:
            code = source.get(field, '')
            parts.append(section + '\n' + dump_source_code(code, language))
        if tests:
            parts.append(self.dump_tests(tests))
        config = [f"score: {self.step_data.get('cost', StepSql.DEFAULT_SCORE)}"]
        for option, (field, default) in StepSql.SOURCE_FLAGS.items():
            config.append(f'{option}: {str(source.get(field, default)).lower()}')
        parts.append('CONFIG\n' + '\n'.join(config))
        return '\n\n'.join(parts)


class HtmlCssDump(BaseExporter):
    """Экспорт HTML/CSS-шагов с полным чек-листом Stepik."""

    def __init__(self, step_data: Dict[str, Any], position: int) -> None:
        if not isinstance(step_data.get('block', {}).get('text', ''), str):
            raise ValueError('Экспорт HTMLCSS: text должен быть строкой.')
        super().__init__(step_data, position)

    def set_type(self):
        self.step_type = 'HTMLCSS'

    def export(self) -> str:
        title = ''
        heading = self.soup.find()
        if heading is not None and heading.name == 'h2':
            name = heading.get_text().strip()
            if name and len(name.splitlines()) == 1 and not name.startswith('SKIP'):
                title = ' ' + name
        return f'{settings.STEP_BEGIN} HTMLCSS{title}\n\n{self.format_output()}\n'

    def format_output(self) -> str:
        import yaml

        from src.step_htmlcss import ParseSchemaStepHtmlCss, StepHtmlCss

        source = self.block.get('source')
        if source is None:
            source = self.block.get('options')
        if not isinstance(source, dict) or not isinstance(source.get('checklist'), list):
            raise ValueError('Для экспорта HTMLCSS нужны шаблоны и checklist из source или options.')
        unknown = set(source) - {'html_template', 'css_template', 'checklist'}
        if unknown:
            names = ', '.join(sorted(str(field) for field in unknown))
            raise ValueError('Экспорт HTMLCSS: неизвестные поля source/options: ' + names)
        score = self.step_data.get('cost', StepHtmlCss.DEFAULT_SCORE)
        if type(score) is not int or score < 0:
            raise ValueError('Экспорт HTMLCSS: cost должен быть целым неотрицательным числом.')

        text = json.dumps(self.html, ensure_ascii=False).replace('`', r'\u0060')
        parts = ['TEXT\n' + text]
        for section, field, language in [('HTML', 'html_template', 'html'), ('CSS', 'css_template', 'css')]:
            code = source.get(field, '')
            if not isinstance(code, str):
                raise ValueError(f'Экспорт HTMLCSS: {field} должен быть строкой.')
            parts.append(section + '\n' + dump_source_code(code, language))

        checklist = yaml.safe_dump(source['checklist'], allow_unicode=True, sort_keys=False).rstrip('\n')
        language = 'yaml'
        if '```' in checklist or any(char in checklist for char in '\u0085\u2028\u2029'):
            # YAML иначе воспринимает буквальные NEL/U+2028/U+2029 как переводы строк.
            checklist = json.dumps(source['checklist'], ensure_ascii=True).replace('`', r'\u0060')
            language = 'json'
        ParseSchemaStepHtmlCss.parse_checklist(checklist)
        parts.append(f'CHECKLIST\n```{language}\n{checklist}\n```')
        parts.append(f"CONFIG\nscore: {self.step_data.get('cost', StepHtmlCss.DEFAULT_SCORE)}")
        return '\n\n'.join(parts)


class VideoDump(BaseNotImplementedExporter):
    """Заглушка для VIDEO шагов"""
    pass


def get_exporter(step_data: Dict[str, Any], position: int) -> BaseExporter:
    """Возвращает подходящий экспортер для шага"""
    block = step_data.get("block", {})
    step_type = block.get("name", "unknown")

    exporters: Dict[str, Type[BaseExporter]] = {
        "text": TextDump,
        "choice": QuizDump,
        "number": NumberDump,
        "string": StringDump,
        "free-answer": EssayDump,
        "sorting": SortDump,
        "table": TableDump,
        "code": TaskinlineDump,
        "video": VideoDump,
        "matching": MatchDump,
        "fill-blanks": SpaceDump,
        "random-tasks": GennumberDump,
        "sql": SqlDump,
        "html": HtmlCssDump,
    }

    exporter_class = exporters.get(step_type, TextDump)
    return exporter_class(step_data, position)


def get_lesson_info(session: StepikSession, lesson_id: int) -> tuple[str, List[int]]:
    """
    Получает информацию об уроке: заголовок и список ID шагов
    """
    lesson = session.fetch_object("lesson", lesson_id)
    lesson_title: str = lesson.get("title", "Без названия")
    step_ids: List[int] = lesson.get("steps", [])
    return lesson_title, step_ids


def generate_lesson_header(lesson_title: str, lesson_id: int) -> List[str]:
    """
    Генерирует заголовок урока в markdown формате
    """
    return [f"# {lesson_title}", "", f"lesson: {lesson_id}", ""]

def lesson_snapshot_to_markdown(snapshot: dict) -> str:
    """Преобразует снапшот с json или результат запроса содержимого урока в markdown."""
    lesson_id = snapshot['metadata']['lesson_id']
    lesson_title = snapshot['metadata']['title']
    all_markdown: list[str] = generate_lesson_header(lesson_title, lesson_id)
    # print(f"{all_markdown=}")

    for snapshot_step in snapshot['steps']:
        # print("+++++++++++++++++++++++++++++++++++++++ SNAPSHOT")
        # print(snapshot_step)
        # print("+++++++++++++++++++++++++++++++++++++++ MARKDOWN")
        exporter = get_exporter(step_data=snapshot_step['data']['stepSource'], position=snapshot_step['position'])
        step_markdown = exporter.export()
        # print(step_markdown)
        # print("+++++++++++++++++++++++++++++++++++++++")
        all_markdown.append(step_markdown)

    return '\n'.join(all_markdown)

def dump_lesson(lesson_id: int, filename: str | Path | None = None) -> None:
    """
    Скачивает урок со Stepik и сохраняет в markdown файл
    """
    setup_logger()
    read_or_create_auth_data()
    session = StepikSession()

    lesson_title, step_ids = get_lesson_info(session, lesson_id)

    if not step_ids:
        print(f"Урок {lesson_id} не содержит шагов")
        return

    all_markdown: List[str] = generate_lesson_header(lesson_title, lesson_id)

    for i, step_id in enumerate(step_ids, 1):
        step_type = None
        try:
            print(f"Обработка шага {i}/{len(step_ids)} (ID: {step_id})...")
            step_data: Dict[str, Any] = session.fetch_object("step-source", step_id)
            step_type = step_data.get('block', {}).get('name')
            # print("\n-----\n", repr(json.dumps(step_data, ensure_ascii=False, indent=2)), '\n----\n')
            exporter = get_exporter(step_data, i)
            step_markdown: str = exporter.export()

            all_markdown.append(step_markdown)

        except Exception as e:
            print(f"Ошибка при обработке шага {step_id}: {e}")
            # Заглушка при повторном деплое заменила бы SQL/HTMLCSS-задачу текстом.
            if step_type in ('sql', 'html'):
                raise
            all_markdown.append(f"## Шаг {i}\n\n[Ошибка экспорта: {e}]\n")

    if not filename:
        filename = f"lesson_{lesson_id}.md"

    with open(filename, "w", encoding="utf-8") as f:
        f.write("\n".join(all_markdown))

    print(f"Дамп урока {lesson_id} сохранен в {filename}")

CONTEXT_SETTINGS = dict(help_option_names=['-h', '--help'])
HELP_EPILOG = '''\b
Примеры:
  python dump.py 1945916                    Скачать урок с ID 1945916 в lesson_1945916.md
  python dump.py 1945916 -o lesson.md       Скачать урок в указанный файл

\b
Об ошибках сообщайте по адресу: <https://github.com/tatyderb/stepik_deploy/issues>
Репозиторий проекта: <https://github.com/tatyderb/stepik_deploy>
'''


@click.command(context_settings=CONTEXT_SETTINGS, epilog=HELP_EPILOG, no_args_is_help=True)
@click.argument('lesson_id', type=int, required=True, metavar='LESSON_ID')
@click.option('-o', '--output', type=click.Path(), default=None, metavar='FILENAME',
              help='Имя выходного файла (по умолчанию: lesson_{LESSON_ID}.md)')
@click.help_option('-h', '--help', help='Показать эту справку и выйти')
def main(lesson_id: int, output: str | None):
    """
    Скачивание урока со Stepik в markdown файл.
    
    LESSON_ID - ID урока на Stepik (целое число)
    """
    dump_lesson(lesson_id, output)


if __name__ == "__main__":
    main()
