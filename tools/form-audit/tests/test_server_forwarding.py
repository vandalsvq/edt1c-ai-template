"""Открытие формы и клиентские вызовы серверного метода."""
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET


audit = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'form-audit.py'))
form = ET.fromstring('''<Form>
    <handlers><event>OnOpen</event><name>Открытие</name></handlers>
    <formCommands><action><handler><name>Команда</name></handler></action></formCommands>
</Form>''')
server = '''
&НаСервереБезКонтекста
Функция Читать(Ключ)
    Возврат Ключ;
КонецФункции
'''


def findings(client):
    return audit['check_server_forwarding'](SimpleNamespace(root=form, module=client + server))


class ServerForwardingTest(unittest.TestCase):
    def test_open_via_private_wrapper(self):
        self.assertEqual(findings('''
&НаКлиенте
Процедура Открытие(Отказ)
    Обновить();
КонецПроцедуры
&НаКлиенте
Процедура Обновить()
    // В строке и комментарии могут быть скобки и разделители операторов.
    Читать(
        Ключ("); //"));
КонецПроцедуры
'''), ['Открытие → Обновить → Читать', 'Обновить → Читать'])

    def test_direct_open(self):
        self.assertEqual(findings('''
&НаКлиенте
Процедура Открытие(Отказ)
    ЭтотОбъект.Читать(Ключ);
КонецПроцедуры
'''), ['Открытие → Читать'])

    def test_wait_handler_is_required_client_entry(self):
        self.assertEqual(findings('''
&НаКлиенте
Процедура ПрименитьОтбор()
    ПодключитьОбработчикОжидания(
        "ОтложенноеОбновление", 1, Истина);
КонецПроцедуры
&НаКлиенте
Процедура ОтложенноеОбновление()
    Читать(Ключ);
КонецПроцедуры
'''), [])

    def test_binding_in_comment_or_string_does_not_hide_wrapper(self):
        self.assertEqual(findings('''
// ПодключитьОбработчикОжидания("Обновить", 1, Истина);
&НаКлиенте
Процедура ПоказатьПример()
    Пример = "ПодключитьОбработчикОжидания(""Обновить"", 1, Истина);";
КонецПроцедуры
&НаКлиенте
Процедура Обновить()
    Читать(Ключ);
КонецПроцедуры
'''), ['Обновить → Читать'])

    def test_client_logic_and_bound_handlers(self):
        self.assertEqual(findings('''
&НаКлиенте
Процедура Открытие(Отказ)
    Если НужнаЗагрузка Тогда
        Читать(Ключ);
    КонецЕсли;
КонецПроцедуры
&НаКлиенте
Процедура Команда(Команда)
    Читать(Ключ);
КонецПроцедуры
&НаКлиенте
Функция Расчет()
    Возврат Читать(1) + Читать(2);
КонецФункции
&НаКлиенте
Процедура ПослеЗакрытия(Результат, Контекст) Экспорт
    Читать(Контекст);
КонецПроцедуры
'''), [])


if __name__ == '__main__':
    unittest.main()
