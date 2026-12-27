"""Группы совпадений BSL и проверка проектного реестра до экспертного разбора."""

from collections import Counter, defaultdict
import re

ВИДЫ = ("synchronized", "independent", "false-positive", "planned", "deferred")
ПОЛЯ = ("id", "kind", "reason", "basis")
ДАТА = re.compile(r"\d{4}-\d{2}-\d{2}")


def _текст(значение):
    return isinstance(значение, str) and bool(значение.strip())


def _ключи(область):
    if область == "fragment":
        return ("signature", "context")
    return ("body", "signature", "context")


def _проверить(решение, номера):
    if not isinstance(решение, dict) or not all(_текст(решение.get(k)) for k in ПОЛЯ):
        raise ValueError("Для решения нужны непустые id, kind, reason и basis")
    номер, вид = решение["id"], решение["kind"]

    def проверить(условие, текст):
        if not условие:
            raise ValueError(f"{номер}: {текст}")

    проверить(номер not in номера, "идентификатор решения повторяется")
    номера.add(номер)
    проверить(вид in ВИДЫ, "неизвестный вид решения")
    участники = решение.get("members")
    проверить(isinstance(участники, list), "ожидался список members")
    поля = {*ПОЛЯ, "members", "accepted_at"}
    if вид == "synchronized":
        поля.add("compare")
        сравнить = решение.get("compare", ["body", "signature"])
        проверить(isinstance(сравнить, list) and "body" in сравнить
                  and all(k in ("body", "signature") for k in сравнить),
                  "compare должен включать body, дополнительно допустим signature")
        имена = участники
        минимум = 2
    else:
        поля.add("scope")
        область = решение.get("scope")
        проверить(область in ("method", "fragment"), "неизвестный scope")
        минимум = 2
        if область == "fragment":
            поля.add("statements")
            операторы = решение.get("statements")
            проверить(isinstance(операторы, list) and операторы and all(map(_текст, операторы)),
                      "нужна последовательность отпечатков statements")
        if вид == "planned":
            поля.add("issue")
            проверить(_текст(решение.get("issue")), "нужна ссылка на задачу issue")
        if вид == "deferred":
            поля.add("review_after")
            проверить("review_after_cycle" not in решение,
                      "review_after_cycle устарел, задайте дату пересмотра review_after")
            срок = решение.get("review_after")
            проверить(isinstance(срок, str) and ДАТА.fullmatch(срок),
                      "нужна дата пересмотра review_after в формате ГГГГ-ММ-ДД")
        ключи = {"method", *(k + "_hash" for k in _ключи(область))}
        проверить(all(isinstance(m, dict) and m.keys() == ключи and all(map(_текст, m.values()))
                      for m in участники), "нужны участники с отпечатками из evidence")
        имена = [m["method"] for m in участники]
    проверить(not решение.keys() - поля, "неизвестные поля решения")
    проверить(len(имена) >= минимум and all(map(_текст, имена)) and len(set(имена)) == len(имена),
              f"нужны разные адреса методов, минимум {минимум}")
    return имена


def _отпечаток(метод, область):
    return {"method": метод["id"],
            **{k + "_hash": метод["hashes"][k] for k in _ключи(область)}}


def _вхождения(метод, образец):
    цепочка = [s[2] for s in метод["statements"]]
    длина = len(образец)
    return [i for i in range(len(цепочка) - длина + 1)
            if цепочка[i] == образец[0] and цепочка[i:i + длина] == образец]


def _реестр(методы, решения, сегодня, результат):
    """Запись действует лишь при проверенном составе. Никогда не переносим её по сходству."""
    номера = set()
    принятые = defaultdict(set)
    фрагменты = defaultdict(list)
    по_телу = defaultdict(list)
    if решения:
        for имя, метод in методы.items():
            по_телу[метод["hashes"]["body"]].append(имя)
    for запись in решения:
        if isinstance(запись, dict) and запись.get("scope") == "family":
            # Семейства по ключевым словам удалены: старую запись не теряем молча.
            результат["alerts"].append({
                "id": запись.get("id"), "kind": запись.get("kind"), "members": [],
                "message": f"{запись.get('id')}: решение по семейству больше не проверяется, "
                           "запись можно удалить или перенести в behavior_checks"})
            continue
        имена = _проверить(запись, номера)
        вид, номер = запись["kind"], запись["id"]
        область = запись.get("scope", "method")
        синхронные = вид == "synchronized"
        сведения = {"id": номер, "kind": вид, "members": имена}

        def сигнал(текст, **детали):
            результат["alerts"].append({**сведения, "message": f"{номер}: {текст}", **детали})

        пропуски = [m for m in имена if m not in методы]
        if пропуски:
            # При синхронизации отпечаток может измениться сразу у всей группы.
            образец = next((методы[m]["hashes"]["body"] for m in имена if m in методы), None)
            старые = {} if синхронные else {u["method"]: u.get("body_hash") for u in запись["members"]}
            исключить = set(имена)
            адреса = {}
            варианты = {}
            for m in пропуски:
                тело = старые.get(m, образец)
                if тело not in адреса:
                    адреса[тело] = sorted(set(по_телу.get(тело, [])) - исключить)[:5]
                варианты[m] = адреса[тело]
            сигнал("Не найдены или не разобраны участники: " + ", ".join(пропуски),
                   missing=пропуски, possible_renames=варианты)
            continue
        if синхронные:
            отличия = [k for k in запись.get("compare", ["body", "signature"])
                       if len({методы[m]["hashes"][k] for m in имена}) != 1]
            if отличия:
                сигнал("Копии разошлись: " + ", ".join(отличия), differences=отличия)
                continue
        else:
            изменены = [m for m, u in zip(имена, запись["members"])
                        if методы[m]["status"] != "ok" or _отпечаток(методы[m], область) != u]
            if изменены:
                сигнал("Изменились отпечатки или неизвестен контекст: " + ", ".join(изменены),
                       changed=изменены)
                continue
            if вид == "deferred" and сегодня >= запись["review_after"]:
                сигнал("Наступил срок пересмотра")
                continue
        if область == "fragment":
            образец = запись["statements"]
            позиции = {m: _вхождения(методы[m], образец) for m in имена}
            if any(len(p) != 1 for p in позиции.values()):
                сигнал("Фрагмент отсутствует или встречается несколько раз")
                continue
            for m, (начало,) in позиции.items():
                фрагменты[m].append((начало, начало + len(образец), номер))
        else:
            for m in имена:
                принятые[m].add(номер)
        текст = f"{номер}: " + запись["reason"]
        if вид == "planned":
            текст += " (" + запись["issue"] + ")"
        результат["known"].append({**сведения, "message": текст})
    return принятые, фрагменты


def _остаток(покрытие):
    """Убираем участников, у которых разобраны все связи, без разворота в пары методов."""
    классы = defaultdict(list)
    for имя, метки in покрытие.items():
        классы[frozenset(метки)].append(имя)
    if frozenset() in классы:
        return sorted(покрытие)
    if len(классы) == 1:
        return []
    # Пересечение разрешений А-Б и Б-В не разрешает А-В.
    return sorted(m for ключ, имена in классы.items()
                  if any(ключ.isdisjoint(другой) for другой in классы) for m in имена)


def _цепочки(методы, размер):
    """Объединяем соседние окна с теми же вхождениями. Храним позиции, не пары."""
    окна = defaultdict(list)
    последовательности = {}
    for имя in sorted(методы):
        хеши = tuple(s[2] for s in методы[имя]["statements"])
        последовательности[имя] = хеши
        for i in range(len(хеши) - размер + 1):
            окна[хеши[i:i + размер]].append((имя, i))
    for позиции in окна.values():
        m, i = позиции[0]
        if m == позиции[-1][0]:
            continue
        хеши = последовательности[m]
        if i and окна[хеши[i - 1:i + размер - 1]] == [(n, j - 1) for n, j in позиции]:
            continue
        длина = размер
        while i + длина < len(хеши):
            сдвиг = длина - размер + 1
            if окна[хеши[i + сдвиг:i + длина + 1]] != [(n, j + сдвиг) for n, j in позиции]:
                break
            длина += 1
        yield list(хеши[i:i + длина]), позиции


def analyze(methods, decisions, today, min_lines=8, fragment_size=4):
    """Проверить реестр, собрать уникальные группы и передать новые связи на разбор.

    today - дата запуска ГГГГ-ММ-ДД для сроков отсрочки.
    """
    if not isinstance(decisions, list):
        raise ValueError("Ожидался список решений")
    if not all(type(n) is int and n >= 1 for n in (min_lines, fragment_size)):
        raise ValueError("Пороги поиска должны быть целыми положительными числами")
    if not isinstance(today, str) or not ДАТА.fullmatch(today):
        raise ValueError("Дата запуска нужна в формате ГГГГ-ММ-ДД")
    результат = {"candidates": [], "alerts": [], "known": []}
    частоты = Counter(m["id"] for m in methods)
    методы = {m["id"]: m for m in methods
              if m["status"] in ("ok", "isolated") and частоты[m["id"]] == 1}
    for адрес, число in частоты.items():
        if число > 1:
            результат["alerts"].append({"message": "Неоднозначный адрес метода: " + адрес,
                                         "members": [адрес]})
    принятые, фрагменты = _реестр(методы, decisions, today, результат)
    # Порог не должен скрывать третью копию согласованного короткого алгоритма.
    учтённые = [методы[m]["hashes"] for m in принятые]
    тела = {h["body"] for h in учтённые}
    нормы = {h["norm"] for h in учтённые}
    целиком = {m for m in методы if методы[m]["body_lines"] >= min_lines
               or методы[m]["hashes"]["body"] in тела or методы[m]["hashes"]["norm"] in нормы}

    def добавить(вид, имена, *, цепочка=None, позиции=None):
        область = "fragment" if цепочка else "method"
        покрытие = {}
        for m in имена:
            метки = set(принятые.get(m, ()))
            # Приоритет точного тела, затем переименований, затем фрагментов.
            if вид in ("normalized", "fragment") and m in целиком:
                метки.add(("body", методы[m]["hashes"]["body"]))
                if вид == "fragment":
                    метки.add(("norm", методы[m]["hashes"]["norm"]))
            if позиции and len(позиции[m]) == 1:
                начало = позиции[m][0]
                метки.update(номер for a, b, номер in фрагменты.get(m, ())
                             if a <= начало and начало + len(цепочка) <= b)
            покрытие[m] = метки
        адреса = _остаток(покрытие)
        if len(адреса) < 2:
            return
        учтены = defaultdict(list)
        for m in адреса:
            for метка in покрытие[m]:
                if isinstance(метка, str):
                    учтены[метка].append(m)
        основание = {"scope": область, "members": [_отпечаток(методы[m], область) for m in адреса]}
        запись = {"kind": вид, "members": адреса, "evidence": основание,
                  "covered": dict(sorted(учтены.items())),
                  "new_members": [m for m in адреса if not any(isinstance(k, str) for k in покрытие[m])]}
        if цепочка:
            основание["statements"] = цепочка
            запись["locations"] = {m: [[методы[m]["statements"][i][0],
                                         методы[m]["statements"][i + len(цепочка) - 1][1]]
                                        for i in позиции[m]] for m in адреса}
        результат["candidates"].append(запись)

    for вид, хеш in (("exact", "body"), ("normalized", "norm")):
        группы = defaultdict(list)
        for m in sorted(целиком):
            группы[методы[m]["hashes"][хеш]].append(m)
        for группа in группы.values():
            if len(группа) > 1:
                добавить(вид, группа)
    for цепочка, позиции in _цепочки(методы, fragment_size):
        по_методам = defaultdict(list)
        for m, i in позиции:
            по_методам[m].append(i)
        добавить("fragment", по_методам, цепочка=цепочка, позиции=по_методам)
    return результат
