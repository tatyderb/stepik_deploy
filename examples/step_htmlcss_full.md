# HTML и CSS: полный формат проверок
lesson: 0

## HTMLCSS Карточка курса

Создайте карточку курса:

* Используйте элемент `section` с идентификатором `course` и классом `card`.
* Внутри добавьте заголовок `h2` с текстом «HTML и CSS».
* Добавьте ссылку на `https://stepik.org/` с текстом «Перейти на Stepik».
* Задайте карточке ширину `320px`.
* Проверьте корректность HTML и CSS.

HTML
```html
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <title>Карточка курса</title>
</head>
<body>
    <!-- Добавьте карточку курса -->
</body>
</html>
```

CSS
```css
/* Добавьте стили карточки */
```

CHECKLIST
- name: В карточке есть заголовок второго уровня
  selector: "section#course"
  tests:
    - type: hasElement
      data:
        childSel: h2

- name: У карточки есть класс card
  selector: "section#course"
  tests:
    - type: checkClass
      data:
        className: card

- name: Ссылка ведёт на Stepik и содержит текст «Перейти на Stepik»
  selector: "section#course a"
  tests:
    - type: checkAttribute
      data:
        attr: href
        attrValue: "https://stepik.org/"
    - type: checkContent
      data:
        contentExpression: Перейти на Stepik

- name: Ширина карточки равна 320px
  selector: "section#course"
  tests:
    - type: checkCssStyle
      data:
        ruleName: width
        value: 320px

- name: Заголовок содержит название курса
  selector: "section#course h2"
  tests:
    - type: checkContent
      data:
        contentExpression: HTML и CSS

- name: В исходном HTML есть элемент section
  tests:
    - type: checkSource
      data:
        sourceType: html
        sourceExpression: '/<section\b[^>]*>[\s\S]*<\/section>/i'

- name: HTML и CSS проходят проверку валидности
  tests:
    - type: checkValidityOfSources
      data:
        sourceType: html + css

CONFIG
score: 2
