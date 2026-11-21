"""Пакет ТЗ на форму - команда `tz`.

Раздел ТЗ в Markdown собирается из модели и итога `render --png`: макет и снимки закладок,
таблица элементов (`table`), у доработки - правки и таблица изменений (`table --before`),
примечания с номерами, как на снимке примечаний. Порядок и состав раздела - `tz.md`
инструмента. Картинки и таблицы - вывод инструмента: правка - в модели и `tz` заново.
"""

from __future__ import annotations

from pathlib import Path

from .diff import as_drawn, display_title, note_numbers, note_of, preorder
from .tables import changes_table, elements_table

SUGGESTION = "предложение"      # примечание элемента, который агент добавил без задачи (скилл, сценарий 1)
NO_PNG = ("Снимков нет: Chrome не найден. Картинки появятся после `formmockup.py tz` на машине с Chrome, "
          "до тех пор форма - в интерактивном макете.")


def stale_files(folder: Path, stem: str) -> list:
    """Прежние файлы пакета этой модели: раздел, страница, снимки. Модели JSON не входят."""
    if not folder.is_dir():
        return []
    own = {f"{stem}.md", f"{stem}.html", f"{stem}.png"}
    return sorted(path for path in folder.iterdir() if path.is_file() and (
        path.name in own or path.name.startswith(f"{stem}__") and path.name.endswith(".png")))


def target(path: str) -> str:
    """Адрес ссылки Markdown: с пробелом или скобками - в угловых скобках, иначе как есть."""
    return f"<{path}>" if any(char in path for char in " ()<>") else path


def alt(text: str) -> str:
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def image(text: str, path: Path) -> str:
    return f"![{alt(text)}]({target(path.name)})"


def find(form: dict, name: str):
    return next((node for node in preorder(form) if node.get("name") == name), None)


class Titles:
    """Подписи закладок по моделям: сначала «стало», затем «было» (закладка с правкой бывает удаленной)."""

    def __init__(self, *forms):
        self.forms = [form for form in forms if form]
        panels = [node for node in preorder(self.forms[0]) if node.get("type") == "Pages"]
        # Панель в подписи - только когда их несколько: иначе «закладка «Товары»» однозначна
        self.with_panel = len(panels) > 1

    def title(self, name: str) -> str:
        for form in self.forms:
            node = find(form, name)
            if node is not None:
                return display_title(node)
        return name

    def page(self, shot) -> str:
        text = f"Закладка «{self.title(shot.page)}»"
        if self.with_panel:
            text += f" панели «{self.title(shot.pages)}»"
        return text


def build(model: dict, dictionary: dict, stem: str, shots: list, html_name: str, model_ref: str,
          before: dict = None, before_ref: str = None, diff=None, chrome: bool = True) -> str:
    """Раздел ТЗ на форму. `shots` - снимки `render` (`fmlib.render.Shot`); `model_ref`, `before_ref` - пути
    моделей от каталога пакета; `diff` - правки против `before` (доработка); `chrome` - снимки сняты."""
    form = as_drawn(model)["form"]
    titles = Titles(form, as_drawn(before)["form"] if before else None)
    title = model["form"].get("title") or stem
    kind = dictionary.get("values", {}).get("formKind", {}).get(model["form"].get("formKind", ""), "")
    lines = []
    add = lines.append
    add(f"### {'Изменения формы' if diff is not None else 'Форма'} «{title}»")
    add("")
    add(f"<!-- собрано formmockup.py tz из {model_ref}: правка - в модели, затем tz заново -->")
    add("")
    refs = [f"Вид формы: {kind}."] if kind else []
    refs.append(f"Модель: [`{model_ref}`]({target(model_ref)})")
    if before_ref:
        refs[-1] += f", было: [`{before_ref}`]({target(before_ref)})"
    mode = " (режимы «Было / Стало / Правки», список правок)" if diff is not None else ""
    refs[-1] += f"; интерактивный макет{mode}: [{html_name}]({target(html_name)})."
    add(" ".join(refs))
    add("")
    if diff is None:
        section_form(add, shots, titles, title, dictionary, model, chrome)
    else:
        section_changes(add, shots, titles, diff, dictionary, chrome)
    section_notes(add, shots, titles, form, chrome, diff is None)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"


def figures(add, shots: list, titles: Titles, kind: str, main: str, chrome: bool):
    """Снимок формы и закладок одного вида; закладка - с подписью строкой перед картинкой."""
    if not chrome:
        add(NO_PNG)
        add("")
        return
    for shot in (shot for shot in shots if shot.kind == kind):
        if shot.page is None:
            add(image(main, shot.path))
        else:
            caption = titles.page(shot)
            add(f"{caption}:")
            add("")
            add(image(f"{main}: {caption[:1].lower()}{caption[1:]}", shot.path))
        add("")


def section_form(add, shots, titles, title, dictionary, model, chrome):
    add("#### Макет")
    add("")
    figures(add, shots, titles, "form", f"Форма «{title}»", chrome)
    add("#### Элементы формы")
    add("")
    add(elements_table(model, dictionary).rstrip("\n"))
    add("")


def section_changes(add, shots, titles, diff, dictionary, chrome):
    add("#### Правки")
    add("")
    if diff.changes:
        add("Номер правки на рисунке - как в таблице изменений.")
        add("")
        figures(add, shots, titles, "diff", "Правки", chrome)
    add(changes_table(diff, dictionary).rstrip("\n"))
    add("")
    add("#### Стало")
    add("")
    figures(add, shots, titles, "after", "Стало", chrome)


def section_notes(add, shots, titles, form, chrome, with_table: bool):
    numbers = note_numbers(form)
    if not numbers:
        return
    add("#### Примечания")
    add("")
    where = "в колонке «№» таблицы элементов и в списке ниже" if with_table else "в списке ниже"
    add(f"Номер примечания на рисунке - как {where}.")
    add("")
    figures(add, shots, titles, "notes", "Примечания", chrome)
    suggested = []
    for node in preorder(form):
        number = numbers.get(id(node))
        if number is None:
            continue
        name = node.get("name")
        element = f"«{display_title(node)}»" + (f" (`{name}`)" if "type" in node and name else "")
        note = note_of(node)
        add(f"{number}. {element} - {note}")
        if note.lower().startswith(SUGGESTION):
            suggested.append(element)
    add("")
    if suggested:
        add(f"Предложено без задачи: {', '.join(suggested)} - оставить или убрать решает автор ТЗ.")
        add("")
