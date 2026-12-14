"""Сборка персональных PDF из шаблона с {{полями}} или из HTML-письма."""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf


ROOT = Path(__file__).resolve().parent.parent
ASSETS = Path(__file__).resolve().parent / "assets"
FONT_DIR = ROOT / "data" / "fonts"
# data/fonts (локально) → системные macOS → Liberation/DejaVu в Docker/Linux
FONT_CANDIDATES = [
    FONT_DIR / "TimesNewRoman.ttf",
    Path("/System/Library/Fonts/Supplemental/Times New Roman.ttf"),
    Path("/Library/Fonts/Times New Roman.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    Path("/Library/Fonts/Arial.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
]
FONT_BOLD_CANDIDATES = [
    FONT_DIR / "TimesNewRoman-Bold.ttf",
    Path("/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf"),
    Path("/Library/Fonts/Times New Roman Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("/Library/Fonts/Arial Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]

# Поля, которые подставляются в шаблон.
PLACEHOLDERS = [
    ("school", "Название школы / центра"),
    ("city", "Город с «г.» — например: г. Москва"),
    ("address", "Почтовый адрес"),
    ("email", "Электронная почта получателя"),
    ("phone", "Телефон"),
    ("director", "ФИО директора / контакта"),
    ("addressee", "Кому в шапке — Е. Ш. Ямбургу"),
    ("role_line", "Строка роли — Директору ГБОУ Школа № 109"),
    ("greeting", "Обращение — Уважаемый Евгений Шоломович,"),
    ("date", "Дата письма — «16» декабря 2025 г."),
    ("region", "Регион"),
    ("teams", "Команды через запятую"),
]

PLACEHOLDER_HELP = """
Рекомендуемый способ: режим «Текст на сайте» — поля {{…}} подставляются с нормальным переносом строк.

Режим «PDF-шаблон» хорошо для коротких полей в шапке (город, дата, адресат).
Если {{school}} стоит внутри абзаца, PDF не умеет раздвинуть строку: длинное название
сожмётся в узкое место или наедет на соседние слова. Для такого письма лучше текст на сайте.

Как разметить текст на сайте или PDF
1. В нужных местах впишите поле латиницей в двойных фигурных скобках.
2. Для PDF: экспорт текстом (не картинкой).
3. Примеры:
  {{city}}        →  г. Москва
  {{date}}        →  «16» декабря 2025 г.
  {{addressee}}   →  Е. Ш. Ямбургу
  {{role_line}}   →  Директору ГБОУ Школа № 109
  {{greeting}}    →  Уважаемый Евгений Шоломович,
  {{school}}      →  название школы

Важно: {{school}}, не {school}. Имя поля — латиница, цифры и _.
""".strip()

NBSP = "&nbsp;"  # сущность HTML — Story надёжнее держит неразрывность, чем U+00A0


# Контакты в шапке и подписи (полные имя + отчество)
CONTACT_NIKITA = f"Никита{NBSP}Евгеньевич{NBSP}Карпенко-Черников"
CONTACT_ALEX = f"Александр{NBSP}Алексеевич{NBSP}Зинкевич"
PHONE_NIKITA = f"+7{NBSP}(923){NBSP}147-42-44"
PHONE_ALEX = f"+7{NBSP}(913){NBSP}899-27-59"
MAIL_NIKITA = "chernikov.nikita@gmail.com"

HEADER_SITE = "https://rosypt.ru/"
HEADER_EMAIL = "rypt.methodicalcommittee@gmail.com"
HEADER_PHONE = f"+7{NBSP}(913){NBSP}899-27-59"
HEADER_VK = "vk.com/open_rypt"

BRAND_HEADER = f"""
<header class="brand">
  <table class="brand-top" width="100%">
    <tr>
      <td class="brand-logo" width="120" valign="middle">
        <img src="emblem-knights.png" width="100" height="80" />
      </td>
      <td class="brand-text" valign="middle">
        <p class="brand-title">Открытый Всероссийский Турнир Юных Физиков</p>
        <p class="brand-org">Московский государственный университет им.&nbsp;Ломоносова (МГУ)</p>
        <p class="brand-org">Новосибирский государственный университет (НГУ)</p>
        <p class="brand-org">ИАТЭ НИЯУ МИФИ</p>
        <p class="brand-org">Фонд «Турниры юных»</p>
      </td>
    </tr>
  </table>
  <div class="rule"></div>
  <table class="meta" width="100%">
    <tr>
      <td class="meta-left" width="55%" valign="top">
        <p class="meta-line-left"><b>Сайт:</b>{NBSP}{HEADER_SITE}</p>
        <p class="meta-line-left"><b>Email:</b>{NBSP}{HEADER_EMAIL}</p>
      </td>
      <td class="meta-right" width="45%" valign="top">
        <p class="meta-line-right"><b>Тел.:</b>{NBSP}{HEADER_PHONE}</p>
        <p class="meta-line-right"><b>VK:</b>{NBSP}{HEADER_VK}</p>
      </td>
    </tr>
  </table>
</header>
""".strip()

DEFAULT_LETTER_HTML = f"""
<section class="letter">
  {BRAND_HEADER}

  <table class="head" width="100%">
    <tr>
      <td class="head-left" valign="top" style="width:130px;">
        {{{{city}}}}<br/>
        {{{{date}}}}
      </td>
      <td class="head-right" valign="top">
        {{{{head_right}}}}
      </td>
    </tr>
  </table>

  <p class="greet">{{{{greeting}}}}</p>

  <p>
    Всероссийский оргкомитет Открытого Всероссийского турнира юных физиков
    приглашает <b>{{{{school}}}}</b> принять участие
    <b>в{NBSP}XLIX{NBSP}Открытом Всероссийском турнире юных физиков</b>,
    который состоится <b>с{NBSP}15{NBSP}по{NBSP}21{NBSP}марта 2027{NBSP}года</b>
    <b>в{NBSP}Москве</b>.
  </p>
  <p>
    Турнир <b>открытый</b>: в{NBSP}нём может принять участие любая команда.
    Отборочные физические бои планируется провести в{NBSP}помещениях
    <b>СУНЦ{NBSP}МГУ</b>; церемония открытия, финальный физический бой
    и{NBSP}церемония закрытия — <b>на{NBSP}Физическом факультете МГУ</b>.
  </p>
  <p>
    Турнир юных физиков (<b>ТЮФ</b>) — ежегодное командное состязание школьников
    старших классов в{NBSP}умении решать сложные исследовательские задачи,
    убедительно представлять результаты своей работы и{NBSP}отстаивать их
    в{NBSP}научной дискуссии — физическом бое. Турнир даёт возможность
    в{NBSP}полной мере проявить творческие способности, решая задания, которых
    нет в{NBSP}школьных задачниках или на{NBSP}предметных олимпиадах.
  </p>
  <p>
    В{NBSP}команде, включая капитана, обычно участвует 4–5 школьников;
    команду сопровождает один или два научных руководителя. Участие для{NBSP}команд,
    прошедших регистрацию, <b>бесплатное</b>. Оргкомитет дополнительно приглашает
    независимых членов жюри.
  </p>
  <p>
    Просим рассмотреть возможность формирования школьной команды и{NBSP}пройти
    предварительную регистрацию:<br/>
    <b>https://forms.gle/eGmvdaaVeoZREoPH9</b><br/>
    Регламент турнира: <b>https://rosypt.ru/rules/</b>
  </p>
  <p>
    Вскоре будет опубликовано второе информационное письмо: в{NBSP}нём мы укажем
    расписание турнира, варианты размещения команд и{NBSP}другую полезную
    организационную информацию. Руководители команд, прошедших
    предрегистрацию, будут получать эти материалы на{NBSP}почту.
  </p>
  <p class="flush">
    На{NBSP}вопросы о{NBSP}регистрации, подготовке и{NBSP}организации поездки ответят:
  </p>
  <p class="contact-line">
    <b>{CONTACT_NIKITA}</b><br/>
    {PHONE_NIKITA}, {MAIL_NIKITA}
  </p>
  <p class="contact-line">
    <b>{CONTACT_ALEX}</b><br/>
    {PHONE_ALEX}
  </p>
  <p class="flush">
    Будем благодарны, если Вы направите информацию о{NBSP}турнире
    заинтересованным преподавателям и{NBSP}учащимся.
  </p>
  <p>
    <b>Приложения:</b> 1){NBSP}первое информационное письмо от{NBSP}8{NBSP}октября
    2026{NBSP}г.; 2){NBSP}задания Российского и{NBSP}Международного ТЮФ 2027{NBSP}г.
  </p>

  <p class="sign">С{NBSP}уважением,</p>
  <table class="signers" width="100%">
    <tr>
      <td width="50%" valign="top">
        <b>{CONTACT_NIKITA}</b><br/>
        Президент Открытого Всероссийского<br/>турнира юных физиков
      </td>
      <td width="50%" valign="top">
        <b>{CONTACT_ALEX}</b><br/>
        Руководитель методической комиссии
      </td>
    </tr>
  </table>
</section>
""".strip()

CENTER_LETTER_HTML = f"""
<section class="letter">
  {BRAND_HEADER}

  <table class="head" width="100%">
    <tr>
      <td class="head-left" valign="top" style="width:130px;">
        {{{{city}}}}<br/>
        {{{{date}}}}
      </td>
      <td class="head-right" valign="top">
        {{{{head_right}}}}
      </td>
    </tr>
  </table>

  <p class="greet">{{{{greeting}}}}</p>

  <p>
    Всероссийский оргкомитет Открытого Всероссийского турнира юных физиков
    приглашает <b>{{{{school}}}}</b> принять участие
    <b>в{NBSP}XLIX{NBSP}Открытом Всероссийском турнире юных физиков</b>,
    который состоится <b>с{NBSP}15{NBSP}по{NBSP}21{NBSP}марта 2027{NBSP}года</b>
    <b>в{NBSP}Москве</b>.
  </p>
  <p>
    Турнир <b>открытый</b>: в{NBSP}нём может принять участие любая команда.
    Отборочные физические бои планируется провести в{NBSP}помещениях
    <b>СУНЦ{NBSP}МГУ</b>; церемония открытия, финальный физический бой
    и{NBSP}церемония закрытия — <b>на{NBSP}Физическом факультете МГУ</b>.
  </p>
  <p>
    Турнир юных физиков (<b>ТЮФ</b>) — ежегодное командное состязание школьников
    старших классов в{NBSP}умении решать сложные исследовательские задачи,
    убедительно представлять результаты своей работы и{NBSP}отстаивать их
    в{NBSP}научной дискуссии — физическом бое. Турнир даёт возможность
    в{NBSP}полной мере проявить творческие способности, решая задания, которых
    нет в{NBSP}школьных задачниках или на{NBSP}предметных олимпиадах.
  </p>
  <p>
    В{NBSP}команде, включая капитана, обычно участвует 4–5 школьников;
    команду сопровождает один или два научных руководителя. Участие для{NBSP}команд,
    прошедших регистрацию, <b>бесплатное</b>. Оргкомитет дополнительно приглашает
    независимых членов жюри.
  </p>
  <p>
    Просим рассмотреть возможность формирования команды (или нескольких команд)
    школьников вашего центра и{NBSP}пройти предварительную регистрацию:<br/>
    <b>https://forms.gle/eGmvdaaVeoZREoPH9</b><br/>
    Регламент турнира: <b>https://rosypt.ru/rules/</b>
  </p>
  <p>
    Одновременно просим <b>направить настоящее письмо и{NBSP}приложения к{NBSP}нему
    в{NBSP}школы, лицеи, гимназии и{NBSP}иные общеобразовательные организации
    вашего региона</b> — чтобы пригласить заинтересованные команды принять участие
    в{NBSP}турнире. Будем благодарны за{NBSP}содействие в{NBSP}распространении
    информации среди педагогов и{NBSP}учащихся.
  </p>
  <p>
    Вскоре будет опубликовано второе информационное письмо: в{NBSP}нём мы укажем
    расписание турнира, варианты размещения команд и{NBSP}другую полезную
    организационную информацию. Руководители команд, прошедших
    предрегистрацию, будут получать эти материалы на{NBSP}почту.
  </p>
  <p class="flush">
    На{NBSP}вопросы о{NBSP}регистрации, подготовке и{NBSP}организации поездки ответят:
  </p>
  <p class="contact-line">
    <b>{CONTACT_NIKITA}</b><br/>
    {PHONE_NIKITA}, {MAIL_NIKITA}
  </p>
  <p class="contact-line">
    <b>{CONTACT_ALEX}</b><br/>
    {PHONE_ALEX}
  </p>
  <p>
    <b>Приложения:</b> 1){NBSP}первое информационное письмо от{NBSP}8{NBSP}октября
    2026{NBSP}г.; 2){NBSP}задания Российского и{NBSP}Международного ТЮФ 2027{NBSP}г.
  </p>

  <p class="sign">С{NBSP}уважением,</p>
  <table class="signers" width="100%">
    <tr>
      <td width="50%" valign="top">
        <b>{CONTACT_NIKITA}</b><br/>
        Президент Открытого Всероссийского<br/>турнира юных физиков
      </td>
      <td width="50%" valign="top">
        <b>{CONTACT_ALEX}</b><br/>
        Руководитель методической комиссии
      </td>
    </tr>
  </table>
</section>
""".strip()

# Письмо для базовых школ РАН: акцент на исследовательской деятельности, только РосТЮФ.
RAN_LETTER_HTML = f"""
<section class="letter">
  {BRAND_HEADER}

  <table class="head" width="100%">
    <tr>
      <td class="head-left" valign="top" style="width:130px;">
        {{{{city}}}}<br/>
        {{{{date}}}}
      </td>
      <td class="head-right" valign="top">
        {{{{head_right}}}}
      </td>
    </tr>
  </table>

  <p class="greet">{{{{greeting}}}}</p>

  <p>
    Всероссийский оргкомитет Открытого Всероссийского турнира юных физиков
    приглашает учащихся <b>{{{{school}}}}</b> принять участие
    <b>в{NBSP}XLIX{NBSP}Открытом Всероссийском турнире юных физиков</b>,
    который состоится <b>с{NBSP}15{NBSP}по{NBSP}21{NBSP}марта 2027{NBSP}года</b>
    <b>в{NBSP}Москве</b>.
  </p>
  <p>
    Одной из{NBSP}важнейших задач проекта «Базовые школы РАН» является развитие
    исследовательской деятельности школьников, формирование у{NBSP}них навыков
    научной работы и{NBSP}интереса к{NBSP}современным научным проблемам.
    Турнир юных физиков непосредственно отвечает этим задачам: его участники
    выполняют самостоятельные исследования сложных физических явлений, выдвигают
    и{NBSP}проверяют гипотезы, проводят эксперименты, строят теоретические модели
    и{NBSP}представляют результаты своей работы в{NBSP}научной дискуссии —
    физическом бое.
  </p>
  <p>
    Мы убеждены, что участие в{NBSP}Турнире может стать важной частью
    исследовательской и{NBSP}образовательной деятельности базовых школ РАН,
    предоставляя учащимся возможность пройти все основные этапы настоящего
    научного исследования и{NBSP}обменяться результатами своей работы
    со{NBSP}сверстниками из{NBSP}других регионов России.
  </p>
  <p>
    <b>Что такое ТЮФ.</b> Это ежегодное командное состязание школьников
    старших классов. Команды по{NBSP}всей стране и{NBSP}в{NBSP}мире решают
    <b>одни и{NBSP}те{NBSP}же исследовательские задачи</b> по{NBSP}физике —
    задания, на{NBSP}решение которых обычно уходит значительное время.
    Их нет в{NBSP}школьных задачниках и{NBSP}на{NBSP}предметных олимпиадах.
    На{NBSP}турнире каждая команда не{NBSP}только рассказывает своё решение,
    но{NBSP}и{NBSP}слушает решения других команд, задаёт вопросы и{NBSP}ведёт
    с{NBSP}ними дискуссию — <b>физический бой</b>.
  </p>
  <p>
    Турнир <b>открытый</b>: в{NBSP}нём может принять участие любая команда.
    Отборочные физические бои планируется провести в{NBSP}помещениях
    <b>СУНЦ{NBSP}МГУ</b>; церемония открытия, финальный физический бой
    и{NBSP}церемония закрытия — <b>на{NBSP}Физическом факультете МГУ</b>.
  </p>
  <p>
    <b>Подготовка.</b> До{NBSP}начала турнира остаётся около четырёх месяцев —
    этого достаточно, чтобы собрать команду и{NBSP}всерьёз поработать над{NBSP}задачами.
    В{NBSP}комплекте турнира <b>17{NBSP}задач</b>; решать все необязательно.
    Для{NBSP}уверенного участия во{NBSP}Всероссийском турнире обычно достаточно
    подготовить <b>7–8{NBSP}задач</b> — подробности о{NBSP}формате боёв
    и{NBSP}требованиях к{NBSP}команде приведены в{NBSP}регламенте:<br/>
    <b>https://rosypt.ru/rules/</b>
  </p>
  <p>
    В{NBSP}команде, включая капитана, обычно участвует 4–5 школьников;
    команду сопровождает один или два научных руководителя. Участие для{NBSP}команд,
    прошедших регистрацию, <b>бесплатное</b>. Оргкомитет дополнительно приглашает
    независимых членов жюри.
  </p>
  <p>
    Мы всячески готовы помочь вам на{NBSP}старте: можем созвониться, ответить
    на{NBSP}вопросы о{NBSP}формате турнира, подготовке команды и{NBSP}организации
    участия, помочь разобраться в{NBSP}регламенте и{NBSP}задачах. Полезные
    материалы для{NBSP}подготовки опубликованы на{NBSP}сайте:<br/>
    <b>https://rosypt.ru/materials/</b>
  </p>
  <p>
    Просим рассмотреть возможность формирования школьной команды и{NBSP}пройти
    предварительную регистрацию:<br/>
    <b>https://forms.gle/eGmvdaaVeoZREoPH9</b>
  </p>
  <p>
    Вскоре будет опубликовано второе информационное письмо: в{NBSP}нём мы укажем
    расписание турнира, варианты размещения команд и{NBSP}другую полезную
    организационную информацию. Руководители команд, прошедших
    предрегистрацию, будут получать эти материалы на{NBSP}почту.
  </p>
  <p class="flush">
    На{NBSP}вопросы о{NBSP}регистрации, подготовке и{NBSP}организации поездки ответят:
  </p>
  <p class="contact-line">
    <b>{CONTACT_NIKITA}</b><br/>
    {PHONE_NIKITA}, {MAIL_NIKITA}
  </p>
  <p class="contact-line">
    <b>{CONTACT_ALEX}</b><br/>
    {PHONE_ALEX}
  </p>
  <p class="flush">
    Будем благодарны, если Вы направите информацию о{NBSP}турнире
    заинтересованным преподавателям и{NBSP}учащимся.
  </p>
  <p>
    <b>Приложения:</b> 1){NBSP}первое информационное письмо от{NBSP}8{NBSP}октября
    2026{NBSP}г.; 2){NBSP}задания Российского и{NBSP}Международного ТЮФ 2027{NBSP}г.;
    3){NBSP}полезные материалы — <b>https://rosypt.ru/materials/</b>
  </p>

  <p class="sign">С{NBSP}уважением,</p>
  <table class="signers" width="100%">
    <tr>
      <td width="50%" valign="top">
        <b>{CONTACT_NIKITA}</b><br/>
        Президент Открытого Всероссийского<br/>турнира юных физиков
      </td>
      <td width="50%" valign="top">
        <b>{CONTACT_ALEX}</b><br/>
        Руководитель методической комиссии
      </td>
    </tr>
  </table>
</section>
""".strip()

INFO_LETTER_HTML = f"""
<section class="letter">
  {BRAND_HEADER}

  <p class="doc-title">XLIX Открытый Всероссийский турнир юных физиков</p>
  <p class="doc-sub">Первое информационное письмо · 8 октября 2026 г.</p>

  <p>
    Оргкомитет Открытого Всероссийского турнира юных физиков приглашает команды
    школьников и{NBSP}их научных руководителей принять участие в{NBSP}XLIX Открытом
    Всероссийском турнире юных физиков, который состоится
    <b>15–21{NBSP}марта 2027{NBSP}года</b> в{NBSP}<b>Москве</b>.
  </p>
  <p>
    Турнир юных физиков (<b>ТЮФ</b>) — ежегодное командное состязание школьников
    в{NBSP}умении решать сложные исследовательские задачи, представлять результаты
    своей работы и{NBSP}отстаивать их в{NBSP}научной дискуссии — физическом бое.
    Турнир <b>открытый</b>: в{NBSP}нём может принять участие любая команда.
  </p>
  <p>
    <b>Сроки и{NBSP}площадки.</b> 15–21{NBSP}марта 2027{NBSP}года, Москва.
    Отборочные физические бои — в{NBSP}помещениях <b>СУНЦ{NBSP}МГУ</b>; открытие,
    финальный бой и{NBSP}закрытие — на{NBSP}<b>Физическом факультете МГУ</b>.
  </p>
  <p>
    <b>Предварительная регистрация.</b>
    <b>https://forms.gle/eGmvdaaVeoZREoPH9</b><br/>
    Руководители команд, прошедших предрегистрацию, будут получать организационную
    информацию на{NBSP}почту.
  </p>
  <p>
    <b>Второе информационное письмо</b> будет опубликовано вскоре: в{NBSP}нём мы
    укажем расписание турнира, варианты размещения команд и{NBSP}другую полезную
    организационную информацию.
  </p>
  <p>
    <b>Контакты.</b> {CONTACT_NIKITA} — {MAIL_NIKITA}, {PHONE_NIKITA};
    {CONTACT_ALEX} — {PHONE_ALEX}.
  </p>

  <p class="sign">С{NBSP}уважением,<br/>Оргкомитет Открытого Всероссийского турнира юных физиков</p>
</section>
""".strip()


def _font_path(candidates: list[Path]) -> str | None:
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def fontfile() -> str:
    path = _font_path(FONT_CANDIDATES)
    if not path:
        raise RuntimeError(
            "Не найден шрифт с кириллицей. "
            "На сервере нужны fonts-liberation или fonts-dejavu; локально — data/fonts/."
        )
    return path


EMBLEM_DIR = ROOT / "data" / "emblems"
EMBLEM_INSTITUTES = (
    (ASSETS / "emblems" / "institutes_row.png")
    if (ASSETS / "emblems" / "institutes_row.png").exists()
    else (EMBLEM_DIR / "institutes_row.png")
)
EMBLEM_KNIGHTS = (
    (ASSETS / "emblems" / "knights_header.png")
    if (ASSETS / "emblems" / "knights_header.png").exists()
    else (EMBLEM_DIR / "knights_header.png")
)
if not EMBLEM_KNIGHTS.exists():
    EMBLEM_KNIGHTS = EMBLEM_DIR / "logo_rypt_color.png"


def letter_archive() -> pymupdf.Archive:
    """Шрифты и эмблемы для Story: в CSS/HTML — короткие имена из архива."""
    arch = pymupdf.Archive()
    regular = fontfile()
    bold = _font_path(FONT_BOLD_CANDIDATES) or regular
    arch.add(regular, "letter-regular.ttf")
    arch.add(bold, "letter-bold.ttf")
    if EMBLEM_INSTITUTES.exists():
        arch.add(str(EMBLEM_INSTITUTES), "emblem-institutes.png")
    if EMBLEM_KNIGHTS.exists():
        arch.add(str(EMBLEM_KNIGHTS), "emblem-knights.png")
    return arch


def letter_css() -> str:
    return """
@font-face { font-family: LetterFace; src: url(letter-regular.ttf); }
@font-face { font-family: LetterFace; src: url(letter-bold.ttf); font-weight: bold; }
body {
  font-family: LetterFace, times, serif;
  font-size: 13pt;
  line-height: 1.38;
  color: #111;
}
.letter { padding: 0; }
table.meta, table.head, table.signers, table.brand-top, table.meta-pair {
  width: 100%;
  border-collapse: collapse;
  font-size: 13pt;
  line-height: 1.38;
}
table.meta td, table.head td, table.signers td, table.brand-top td, table.meta-pair td {
  font-size: 13pt;
  line-height: 1.38;
  vertical-align: top;
  padding: 0;
}
table.meta-pair td {
  font-size: 10.5pt;
  line-height: 1.35;
  vertical-align: baseline;
}
.meta-label {
  font-weight: bold;
  white-space: nowrap;
  width: 1%;
  padding-right: 8px;
}
.meta-value { font-weight: normal; padding-left: 2px; }
.brand-logo { width: 110px; padding-right: 10px; text-align: left; }
.brand-text { text-align: center; padding-left: 4px; }
.brand-title {
  font-size: 13.5pt;
  font-weight: bold;
  text-align: center;
  margin: 0 0 4px;
  line-height: 1.25;
}
.brand-org {
  font-size: 10pt;
  text-align: center;
  margin: 0 0 1px;
  line-height: 1.25;
}
.brand-logos { text-align: center; margin: 5px 0 6px; }
.rule {
  border-top: 1.15px solid #222;
  margin: 8px 0 6px;
}
.rule-soft { margin: 6px 0 0; }
.meta-left { text-align: left; padding-right: 12px; padding-top: 2px; line-height: 1.35; font-size: 10.5pt; }
.meta-right { text-align: right; padding-left: 12px; padding-top: 2px; line-height: 1.35; font-size: 10.5pt; }
.meta-line-left, .meta-line-right {
  margin: 0;
  font-size: 10.5pt;
  line-height: 1.35;
}
.meta-line-left { text-align: left; }
.meta-line-right { text-align: right; }
b, strong { font-weight: bold; }
table.head { margin: 16px 0 14px; }
.head-left {
  text-align: left;
  padding-right: 32px;
  font-size: 12pt;
  line-height: 1.55;
  width: 130px;
}
.head-right {
  text-align: left;
  padding-left: 32px;
  font-size: 12pt;
  line-height: 1.55;
}
.greet {
  margin: 0 0 10px;
  text-align: left;
  font-size: 13pt;
  line-height: 1.38;
}
.flush { text-align: left; font-size: 13pt; }
.contact-line {
  text-align: left;
  margin: 0 0 10px;
  line-height: 1.4;
  font-size: 13pt;
}
.doc-title {
  font-size: 13pt;
  font-weight: bold;
  text-align: center;
  margin: 12px 0 2px;
}
.doc-sub {
  font-size: 13pt;
  text-align: center;
  margin: 0 0 10px;
}
.sign { margin-top: 14px; text-align: left; font-size: 13pt; }
table.signers { margin-top: 8px; }
table.signers td { font-size: 13pt !important; }
p { margin: 0 0 8px; text-align: justify; font-size: 13pt; }
""".strip()


def list_placeholders(text: str) -> list[str]:
    return sorted(set(re.findall(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}", text or "")))


def _nbsp_phone(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    value = re.sub(r"\+7\s+", "+7&nbsp;", value)
    value = re.sub(r"(\+7(?:&nbsp;|\u00a0)?)\((\d{3})\)\s*", r"\1(\2)&nbsp;", value)
    return value


def _nbsp_name(value: str) -> str:
    """Неразрывные пробелы между частями ФИО / обращения."""
    parts = [p for p in re.split(r"\s+", (value or "").strip()) if p]
    return NBSP.join(parts)


def typography_fill(value: str) -> str:
    """Телефоны и короткие имена — с неразрывными пробелами."""
    text = value or ""
    if "@" in text and " " not in text.strip():
        return text
    if re.search(r"\+7|\d{3}[-–]\d{2}", text):
        return _nbsp_phone(text)
    if len(text.split()) <= 5 and re.search(r"[А-ЯЁа-яё]", text):
        return _nbsp_name(text)
    return text


def format_letter_date(value: str) -> str:
    """Дата в две строки, чтобы не прижималась к блоку «кому»."""
    text = (value or "").strip()
    match = re.match(r"^(«?\d+»?\s+\S+)\s+(\d{4}\s*г\.?)$", text, flags=re.IGNORECASE)
    if match:
        left = match.group(1).replace(" ", "&nbsp;")
        right = match.group(2).replace(" ", "&nbsp;")
        return f"{left}<br/>{right}"
    return typography_fill(text)


def render_text(template: str, data: dict | None) -> str:
    """Если data is None — оставляем {{поля}} как есть (шаблон)."""
    if data is None:
        return template or ""

    def repl(match):
        key = match.group(1)
        raw = str(data.get(key, "") or "")
        if key == "date":
            return format_letter_date(raw)
        if key in {"school", "address", "role_line", "head_right"}:
            return raw
        if key in {"greeting", "addressee", "director", "city", "phone"}:
            return typography_fill(raw)
        return raw

    return re.sub(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}", repl, template or "")


def sync_letter_chrome(html: str) -> str:
    """Подтянуть актуальную шапку и блок «кому» в сохранённый HTML рассылки."""
    text = html or ""
    if not text.strip():
        return DEFAULT_LETTER_HTML
    stale = (
        "emblem-institutes" in text
        or "brand-logos" in text
        or (
            "Карпенко-Черников" in text[:2500]
            and "emblem-knights" not in text
        )
    )
    # старая/новая шапка brand → текущая
    if re.search(r'<header\s+class="brand"\s*>', text, flags=re.I):
        text = re.sub(
            r'<header\s+class="brand"\s*>.*?</header>',
            BRAND_HEADER,
            text,
            count=1,
            flags=re.I | re.S,
        )
    elif stale:
        # нет нормального header — вернуть актуальный шаблон целиком
        return DEFAULT_LETTER_HTML
    # четыре строки адресата → один блок без пустых строк
    old_head = re.compile(
        r"\{\{\s*addressee\s*\}\}\s*<br\s*/?>\s*"
        r"\{\{\s*role_line\s*\}\}\s*<br\s*/?>\s*"
        r"\{\{\s*address\s*\}\}\s*<br\s*/?>\s*"
        r"\{\{\s*email\s*\}\}",
        flags=re.I,
    )
    text = old_head.sub("{{head_right}}", text)
    if "{{head_right}}" not in text and "{{addressee}}" in text:
        # на всякий случай: если разметка чуть другая
        text = text.replace("{{addressee}}<br/>\n        {{role_line}}<br/>\n        {{address}}<br/>\n        {{email}}", "{{head_right}}")
        text = text.replace("{{addressee}}<br/>{{role_line}}<br/>{{address}}<br/>{{email}}", "{{head_right}}")
    # «из {{school}}» ломает падеж на длинных названиях центров/школ
    text = re.sub(
        r"приглашает(?:\s+команды(?:\s+школьников)?)?\s*"
        r"(?:<b>\s*)?из(?:&nbsp;|\u00a0|\s)*\{\{\s*school\s*\}\}(?:\s*</b>)?",
        "приглашает <b>{{school}}</b>",
        text,
        flags=re.I,
    )
    return text


def _gap_after_rect(page: pymupdf.Page, rect: pymupdf.Rect) -> float:
    """Правая граница свободного места после {{поля}} — до следующего слова в строке."""
    mid_y = (rect.y0 + rect.y1) / 2
    right = page.rect.x1 - 36
    for x0, y0, x1, y1, *_ in page.get_text("words"):
        if x0 < rect.x1 - 0.5:
            continue
        if abs((y0 + y1) / 2 - mid_y) > max(6.0, (rect.y1 - rect.y0) * 0.7):
            continue
        right = min(right, x0 - 1.5)
    return max(rect.x1, right)


def _safe_bottom_below(page: pymupdf.Page, rect: pymupdf.Rect) -> float:
    """Нижняя граница правой колонки шапки. Считать ДО redaction.

    Обращение слева ({{greeting}}) не ограничивает правую колонку —
    стоп только по тексту, который пересекает эту колонку, или по
    широкому абзацу письма.
    """
    col_left = rect.x0 - 8
    bottom = min(rect.y0 + 90, page.rect.y1 - 48)
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        x0, y0, x1, y1 = block["bbox"]
        if y0 <= rect.y1 + 2:
            continue
        width = x1 - x0
        # широкий текстовый блок = абзац письма
        if width > page.rect.width * 0.55:
            bottom = min(bottom, y0 - 6)
            continue
        # узкий блок в нашей правой колонке
        if x1 >= col_left and x0 >= page.rect.width * 0.35:
            bottom = min(bottom, y0 - 4)
    return max(rect.y1 + 2, bottom)


def _span_style_at(page: pymupdf.Page, rect: pymupdf.Rect) -> tuple[float, bool]:
    """Кегль и жирность исходного {{поля}}."""
    mid_x = (rect.x0 + rect.x1) / 2
    mid_y = (rect.y0 + rect.y1) / 2
    best = None
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                x0, y0, x1, y1 = span["bbox"]
                if x0 <= mid_x <= x1 and y0 <= mid_y <= y1:
                    size = float(span.get("size") or 12)
                    bold = bool(span.get("flags", 0) & 2**4) or "Bold" in (span.get("font") or "")
                    return size, bold
                dist = abs((y0 + y1) / 2 - mid_y) + abs((x0 + x1) / 2 - mid_x) * 0.05
                if best is None or dist < best[0]:
                    best = (dist, float(span.get("size") or 12), bool(span.get("flags", 0) & 2**4))
    if best:
        return best[1], best[2]
    return 12.0, False


def _block_body_size(block: dict | None, fallback: float = 13.0) -> float:
    """Кегль обычного текста абзаца (не {{placeholder}} и не сверхмелкий)."""
    if not block:
        return fallback
    sizes: list[float] = []
    for line in block.get("lines") or []:
        for span in line.get("spans") or []:
            raw = (span.get("text") or "").replace("\xa0", " ").strip()
            if not raw or "{{" in raw or "}}" in raw:
                continue
            size = float(span.get("size") or 0)
            if 11.0 <= size <= 15.0:
                sizes.append(size)
    if not sizes:
        return fallback
    sizes.sort()
    return sizes[len(sizes) // 2]


def _block_for_rect(page: pymupdf.Page, rect: pymupdf.Rect) -> dict | None:
    mid_x = (rect.x0 + rect.x1) / 2
    mid_y = (rect.y0 + rect.y1) / 2
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        x0, y0, x1, y1 = block["bbox"]
        if x0 - 1 <= mid_x <= x1 + 1 and y0 - 1 <= mid_y <= y1 + 1:
            return block
    return None


def _block_plain_with_bold(block: dict) -> tuple[str, list[bool]]:
    """Текст блока как _block_plain + маска жирности по исходным span'ам.

    Важно: жирность привязана к позиции, а не к подстроке. Иначе короткие
    жирные куски вроде «юных»/«физиков» из «…турнире юных физиков» красят
    то же слово раньше в абзаце («…турнира юных физиков»), где оно не жирное.
    """
    line_bits: list[tuple[str, list[bool]]] = []
    for line in block.get("lines") or []:
        chars: list[str] = []
        mask: list[bool] = []
        for span in line.get("spans") or []:
            raw = (span.get("text") or "").replace("\xa0", " ")
            bold = bool(span.get("flags", 0) & 2**4) or "Bold" in (span.get("font") or "")
            for ch in raw:
                chars.append(ch)
                mask.append(bold)
        s = "".join(chars)
        start, end = 0, len(s)
        while start < end and s[start].isspace():
            start += 1
        while end > start and s[end - 1].isspace():
            end -= 1
        if start >= end:
            continue
        line_bits.append((s[start:end], mask[start:end]))
    if not line_bits:
        return "", []
    text_chars: list[str] = []
    text_mask: list[bool] = []
    for i, (piece, piece_mask) in enumerate(line_bits):
        if i:
            text_chars.append(" ")
            text_mask.append(False)
        text_chars.extend(piece)
        text_mask.extend(piece_mask)
    # как в _block_plain: схлопнуть повторяющиеся пробелы
    out_t: list[str] = []
    out_m: list[bool] = []
    prev_space = False
    for ch, bold in zip(text_chars, text_mask):
        if ch == " ":
            if prev_space:
                continue
            prev_space = True
        else:
            prev_space = False
        out_t.append(ch)
        out_m.append(bold)
    return "".join(out_t), out_m


def _block_plain(block: dict) -> str:
    return _block_plain_with_bold(block)[0]


def _replace_keeping_bold(
    text: str, mask: list[bool], needle: str, value: str
) -> tuple[str, list[bool]]:
    """Подставить value вместо needle, сохранив/перенеся жирность placeholder'а."""
    if not needle or needle not in text:
        return text, mask
    out_t: list[str] = []
    out_m: list[bool] = []
    i = 0
    while True:
        idx = text.find(needle, i)
        if idx < 0:
            out_t.extend(text[i:])
            out_m.extend(mask[i:])
            break
        out_t.extend(text[i:idx])
        out_m.extend(mask[i:idx])
        # жирность всего значения — как у исходного {{поля}}
        vb = mask[idx] if idx < len(mask) else False
        out_t.extend(value)
        out_m.extend([vb] * len(value))
        i = idx + len(needle)
    return "".join(out_t), out_m


def _wrap_line(text: str, font: pymupdf.Font, size: float, width: float) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for word in words:
        trial = (cur + " " + word).strip()
        if font.text_length(trial, fontsize=size) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _segments_from_mask(text: str, mask: list[bool]) -> list[tuple[str, bool]]:
    if not text:
        return []
    if len(mask) != len(text):
        mask = (mask + [False] * len(text))[: len(text)]
    segs: list[tuple[str, bool]] = []
    i = 0
    while i < len(text):
        j = i + 1
        while j < len(text) and mask[j] == mask[i]:
            j += 1
        segs.append((text[i:j], mask[i]))
        i = j
    return segs


def _segment_bold(text: str, bold_chunks: list[str]) -> list[tuple[str, bool]]:
    """Разбить текст на чередующиеся обычные/жирные фрагменты по bold_chunks.

    Устаревающий путь: для переписывания абзаца используйте маску позиций
    (_block_plain_with_bold), иначе короткие chunk'и красят чужие вхождения.
    """
    if not text:
        return []
    mask = [False] * len(text)
    for chunk in sorted((c for c in bold_chunks if c), key=len, reverse=True):
        start = 0
        while True:
            idx = text.find(chunk, start)
            if idx < 0:
                break
            for i in range(idx, idx + len(chunk)):
                mask[i] = True
            start = idx + max(1, len(chunk))
    return _segments_from_mask(text, mask)


def _seg_width(seg: str, bold: bool, font: pymupdf.Font, bold_font: pymupdf.Font, size: float) -> float:
    use = bold_font if bold else font
    return use.text_length(seg, fontsize=size)


def _wrap_segments(
    segments: list[tuple[str, bool]],
    font: pymupdf.Font,
    bold_font: pymupdf.Font,
    size: float,
    width: float,
) -> list[list[tuple[str, bool]]]:
    """Перенос по ширине с сохранением жирности (в т.ч. длинных названий)."""
    lines: list[list[tuple[str, bool]]] = []
    cur: list[tuple[str, bool]] = []
    cur_w = 0.0

    def flush():
        nonlocal cur, cur_w
        if cur:
            lines.append(cur)
        cur = []
        cur_w = 0.0

    for seg, bold in segments:
        parts = re.split(r"(\s+)", seg)
        for part in parts:
            if not part:
                continue
            w = _seg_width(part, bold, font, bold_font, size)
            if cur and cur_w + w > width and not part.isspace():
                flush()
                if part.isspace():
                    continue
            if not cur and part.isspace():
                continue
            cur.append((part, bold))
            cur_w += w
    flush()
    return lines


def _append_mixed(
    tw: pymupdf.TextWriter,
    origin: pymupdf.Point,
    line: str,
    *,
    font: pymupdf.Font,
    bold_font: pymupdf.Font,
    size: float,
    bold_chunks: list[str],
) -> None:
    """Пишет строку; куски из bold_chunks — жирным (в том числе частично на строке)."""
    x = origin.x
    y = origin.y
    for piece, bold in _segment_bold(line, bold_chunks):
        if not piece:
            continue
        use = bold_font if bold else font
        tw.append(pymupdf.Point(x, y), piece, font=use, fontsize=size)
        x += use.text_length(piece, fontsize=size)


def _fill_pdf_placeholders(src: Path, dst: Path, data: dict) -> list[str]:
    """Подставляет {{field}} в PDF. Возвращает список полей, которых не нашли."""
    doc = pymupdf.open(src)
    font_path = str(fontfile())
    bold_path = _font_path(FONT_BOLD_CANDIDATES) or font_path
    found = set()
    try:
        for page in doc:
            hits: list[dict] = []
            for key in sorted(data.keys(), key=len, reverse=True):
                value = str(data.get(key) or "").strip() or "—"
                value = value.replace("<br/>", "\n").replace("<br>", "\n")
                for needle in (f"{{{{{key}}}}}", f"{{{{ {key} }}}}"):
                    for rect in page.search_for(needle):
                        size, bold = _span_style_at(page, rect)
                        box = pymupdf.Rect(rect)
                        hits.append(
                            {
                                "key": key,
                                "rect": box,
                                "value": value,
                                "size": size,
                                "bold": bold,
                                "block": _block_for_rect(page, box),
                                # геометрию фиксируем ДО redaction — иначе «безопасное дно»
                                # пропадает вместе с абзацем и шапка лезет в текст письма
                                "write_right": _gap_after_rect(page, box),
                                "safe_bottom": _safe_bottom_below(page, box),
                            }
                        )
                        found.add(key)
            if not hits:
                continue

            font = pymupdf.Font(fontfile=font_path)
            bold_font = pymupdf.Font(fontfile=bold_path)
            para_jobs: list[dict] = []
            simple_jobs: list[dict] = []
            used_blocks: set[int] = set()
            for hit in hits:
                block = hit["block"]
                max_w = max(8.0, hit["write_right"] - hit["rect"].x0)
                need = max(
                    (font.text_length(line, fontsize=hit["size"]) for line in hit["value"].split("\n")),
                    default=0.0,
                )
                lines_in_block = len((block or {}).get("lines") or [])
                # длинное поле внутри абзаца → переписать весь блок
                cramped = (
                    hit["key"] == "school"
                    or need > max_w + 0.5
                    or (lines_in_block >= 3 and "\n" not in hit["value"])
                )
                if cramped and block is not None and "\n" not in hit["value"]:
                    bid = id(block)
                    if bid in used_blocks:
                        continue
                    used_blocks.add(bid)
                    # жирность — маска по позициям span'ов (не поиск подстрок)
                    plain, bold_mask = _block_plain_with_bold(block)
                    for other in hits:
                        for needle in (f"{{{{{other['key']}}}}}", f"{{{{ {other['key']} }}}}"):
                            plain, bold_mask = _replace_keeping_bold(
                                plain, bold_mask, needle, other["value"]
                            )
                    # кегль абзаца — как у соседнего обычного текста, не у {{school}}
                    body_size = _block_body_size(block, hit["size"] or 13.0)
                    para_jobs.append(
                        {
                            "bbox": pymupdf.Rect(block["bbox"]),
                            "text": plain,
                            "size": body_size,
                            "bold_mask": bold_mask,
                            "safe_bottom": hit["safe_bottom"],
                        }
                    )
                else:
                    if block is not None and id(block) in used_blocks:
                        continue
                    simple_jobs.append(hit)

            for job in para_jobs:
                # расширяем redaction вниз, если длинное название даёт больше строк
                size0 = job["size"]
                leading0 = size0 * 1.38
                segs0 = _segments_from_mask(job["text"], job["bold_mask"])
                wrapped0 = _wrap_segments(segs0, font, bold_font, size0, job["bbox"].width)
                need_h = max(job["bbox"].height, len(wrapped0) * leading0 + size0 * 0.35)
                bottom = min(job["safe_bottom"], job["bbox"].y0 + need_h)
                expand = pymupdf.Rect(job["bbox"].x0 - 1, job["bbox"].y0 - 1, job["bbox"].x1 + 1, bottom + 1)
                job["write_bbox"] = pymupdf.Rect(job["bbox"].x0, job["bbox"].y0, job["bbox"].x1, bottom)
                page.add_redact_annot(expand, fill=(1, 1, 1))
            for job in simple_jobs:
                page.add_redact_annot(job["rect"], fill=(1, 1, 1))
            page.apply_redactions(images=0)

            tw = pymupdf.TextWriter(page.rect)
            for job in para_jobs:
                # не уменьшаем кегль абзаца — иначе первый абзац с {{school}} мельче остальных
                size = job["size"]
                leading = size * 1.38
                segs = _segments_from_mask(job["text"], job["bold_mask"])
                box = job.get("write_bbox") or job["bbox"]
                wrapped = _wrap_segments(segs, font, bold_font, size, box.width)
                y = box.y0 + size * 0.8
                for i, line_segs in enumerate(wrapped):
                    x = box.x0
                    baseline = y + i * leading
                    if baseline > job["safe_bottom"] - 0.5:
                        break
                    for piece, bold in line_segs:
                        if not piece:
                            continue
                        use = bold_font if bold else font
                        tw.append(pymupdf.Point(x, baseline), piece, font=use, fontsize=size)
                        x += use.text_length(piece, fontsize=size)
            for job in simple_jobs:
                use_font = bold_font if job["bold"] else font
                size = min(job["size"], 11.0) if "\n" in job["value"] else job["size"]
                col_w = max(40.0, page.rect.x1 - 36 - job["rect"].x0)
                # каждая логическая строка шапки → перенос по ширине колонки
                chunks = [ln.strip() for ln in job["value"].split("\n") if ln.strip()]
                if not chunks:
                    chunks = ["—"]
                lines: list[str] = []
                for chunk in chunks:
                    lines.extend(_wrap_line(chunk, use_font, size, col_w))
                leading = size * 1.22
                room = max(size + 2, job["safe_bottom"] - job["rect"].y0)
                while len(lines) * leading > room + 1 and size > 7.5:
                    size -= 0.3
                    leading = size * 1.15
                    lines = []
                    for chunk in chunks:
                        lines.extend(_wrap_line(chunk, use_font, size, col_w))
                y = job["rect"].y0 + min(job["size"], 11.0) * 0.75
                for i, line in enumerate(lines):
                    baseline = y + i * leading
                    if baseline > job["safe_bottom"] - 0.5:
                        break
                    tw.append(
                        pymupdf.Point(job["rect"].x0, baseline),
                        line,
                        font=use_font,
                        fontsize=size,
                    )
            tw.write_text(page)
        dst.parent.mkdir(parents=True, exist_ok=True)
        doc.save(dst, garbage=4, deflate=True)
    finally:
        doc.close()
    probe = pymupdf.open(src)
    try:
        blob = "\n".join(page.get_text() for page in probe)
    finally:
        probe.close()
    expected = set(list_placeholders(blob))
    return sorted(expected - found)


_HANGING = (
    "или",
    "для",
    "при",
    "над",
    "под",
    "без",
    "из",
    "от",
    "до",
    "по",
    "со",
    "об",
    "ко",
    "во",
    "на",
    "не",
    "ни",
    "но",
    "то",
    "а",
    "и",
    "с",
    "к",
    "у",
    "о",
    "в",
)


def fix_hanging_prepositions(html: str) -> str:
    """Неразрывный пробел после предлогов/союзов в текстовых узлах HTML."""
    parts = re.split(r"(<[^>]+>)", html or "")
    out: list[str] = []
    for part in parts:
        if part.startswith("<"):
            out.append(part)
            continue
        for word in _HANGING:
            part = re.sub(
                rf"(?<![А-Яа-яЁёA-Za-z0-9])({word}) +(?=[А-Яа-яЁёA-Za-z0-9«\"(+])",
                rf"\1{NBSP}",
                part,
                flags=re.IGNORECASE,
            )
        out.append(part)
    return "".join(out)


def html_to_pdf(html_body: str, dst: Path, data: dict | None) -> None:
    filled = fix_hanging_prepositions(render_text(html_body, data))
    html = f"<html><head><style>{letter_css()}</style></head><body>{filled}</body></html>"
    tmp = dst.with_suffix(".tmp.pdf")
    writer = pymupdf.DocumentWriter(str(tmp))
    story = pymupdf.Story(html=html, archive=letter_archive())
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (50, 42, -50, -42)
    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    tmp.replace(dst)


def pdf_bytes_has_placeholders(data: bytes) -> bool:
    """PDF содержит {{поля}} — это шаблон письма, не просто приложение."""
    if not data:
        return False
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return False
    try:
        for page in doc:
            if "{{" in (page.get_text() or ""):
                return True
    finally:
        doc.close()
    return False


def first_annex_page(pdf_path: Path) -> int | None:
    """Индекс первой страницы приложений в общем PDF (письмо + инфо + задания)."""
    if not pdf_path or not pdf_path.exists():
        return None
    doc = pymupdf.open(pdf_path)
    try:
        texts = [(page.get_text() or "") for page in doc]
        # 1) страница сразу после строки «Приложения: …» в письме
        for idx, text in enumerate(texts):
            if re.search(r"приложения\s*:", text, flags=re.I):
                nxt = idx + 1
                if nxt < len(texts):
                    return nxt
        # 2) явное начало инфописьма / заданий
        for idx, text in enumerate(texts):
            head = "\n".join(text.splitlines()[:10]).casefold()
            if "задания российского" in head or "задания международного" in head:
                return idx
            if "первое информационное письмо" in head and "приложения:" not in text.casefold():
                return idx
        # 3) после последней страницы с {{полями}}
        last_ph = max((i for i, t in enumerate(texts) if "{{" in t), default=None)
        if last_ph is not None and last_ph + 1 < len(texts):
            return last_ph + 1
    finally:
        doc.close()
    return None


def extract_annex_pages(src: Path, dst: Path, from_page: int | None = None) -> Path | None:
    """Вырезать страницы приложений из общего шаблона (письмо+инфо+задания)."""
    if not src or not src.exists():
        return None
    start = first_annex_page(src) if from_page is None else from_page
    if start is None:
        return None
    doc = pymupdf.open(src)
    try:
        if start >= doc.page_count:
            return None
        out = pymupdf.open()
        out.insert_pdf(doc, from_page=start)
        if out.page_count == 0:
            out.close()
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        out.save(dst, garbage=4, deflate=True)
        out.close()
        return dst
    finally:
        doc.close()


def append_pdf(base: Path, annex: Path | None, dst: Path, annex_from_page: int = 0) -> None:
    out = pymupdf.open()
    try:
        first = pymupdf.open(base)
        out.insert_pdf(first)
        first.close()
        if annex and annex.exists():
            extra = pymupdf.open(annex)
            if annex_from_page < extra.page_count:
                out.insert_pdf(extra, from_page=annex_from_page)
            extra.close()
        dst.parent.mkdir(parents=True, exist_ok=True)
        out.save(dst, garbage=4, deflate=True)
    finally:
        out.close()


def merge_pdfs(parts: list[Path], dst: Path) -> None:
    out = pymupdf.open()
    try:
        for part in parts:
            if not part or not part.exists():
                continue
            src = pymupdf.open(part)
            out.insert_pdf(src)
            src.close()
        dst.parent.mkdir(parents=True, exist_ok=True)
        out.save(dst, garbage=4, deflate=True)
    finally:
        out.close()


def build_info_and_tasks_annex(*, info_html: str, tasks_pdf: Path | None, dst: Path) -> Path:
    """Инфописьмо в общем стиле + страница заданий без общей шапки."""
    info = dst.with_name(dst.stem + ".info.pdf")
    html_to_pdf(info_html or INFO_LETTER_HTML, info, data=None)
    parts = [info]
    if tasks_pdf and tasks_pdf.exists():
        tasks_only = dst.with_name(dst.stem + ".tasks.pdf")
        src = pymupdf.open(tasks_pdf)
        try:
            out = pymupdf.open()
            if src.page_count >= 2:
                # комбинированный PDF: 1-я стр. — чужое инфо, задания со 2-й
                out.insert_pdf(src, from_page=1)
            else:
                out.insert_pdf(src)
            if out.page_count:
                out.save(tasks_only, garbage=4, deflate=True)
                parts.append(tasks_only)
            out.close()
        finally:
            src.close()
    merge_pdfs(parts, dst)
    info.unlink(missing_ok=True)
    tasks_only = dst.with_name(dst.stem + ".tasks.pdf")
    tasks_only.unlink(missing_ok=True)
    return dst


def build_letter_pdf(
    *,
    dst: Path,
    data: dict | None,
    mode: str,
    html_template: str,
    template_pdf: Path | None,
    annex_pdf: Path | None,
) -> dict:
    """
    mode: 'html' | 'pdf'
    data=None — оставить {{поля}} (чистый шаблон).
    Возвращает {ok, missing, path}.
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    # PDF-подстановка плохо держит длинное {{school}} в абзаце — для длинных названий
    # собираем письмо из HTML (если он есть), приложения берём из PDF-шаблона.
    html_body = (html_template or "").strip() or DEFAULT_LETTER_HTML
    effective_annex = annex_pdf if annex_pdf and annex_pdf.exists() else None
    # Многостраничный «шаблон.pdf» часто = письмо + инфо + задания.
    # Если отдельного приложения нет — вырежем страницы без {{полей}}.
    scraped_annex: Path | None = None
    if (
        effective_annex is None
        and template_pdf
        and template_pdf.exists()
        and first_annex_page(template_pdf) is not None
    ):
        scraped_annex = dst.with_name(dst.stem + ".scraped-annex.pdf")
        if extract_annex_pages(template_pdf, scraped_annex):
            effective_annex = scraped_annex
        else:
            scraped_annex = None

    # PDF-подстановка сжимала кегль первого абзаца под длинное {{school}}.
    # Для заметно длинных названий сразу HTML — единый 13pt по всему письму.
    school_len = len(str((data or {}).get("school") or ""))
    if (
        mode == "pdf"
        and data is not None
        and school_len >= 36
        and "{{school}}" in html_body
    ):
        mode = "html"

    # PDF-режим: только загруженный PDF. Раньше из‑за {{school}} в старом HTML
    # тихий откат на html подставлял прошлый макет поверх нового шаблона.
    if mode == "pdf" and (not template_pdf or not template_pdf.exists()):
        return {"ok": False, "missing": [], "error": "Нет PDF-шаблона — загрузите файл или переключите режим"}

    try:
        if mode == "pdf":
            if data is None:
                dst.write_bytes(template_pdf.read_bytes())
                return {"ok": True, "missing": [], "path": dst, "error": ""}
            missing = _fill_pdf_placeholders(template_pdf, dst, data)
            return {"ok": True, "missing": missing, "path": dst, "error": ""}

        if effective_annex and effective_annex.exists():
            letter = dst.with_name(dst.stem + ".letter.pdf")
            html_to_pdf(html_body, letter, data)
            append_pdf(letter, effective_annex, dst, annex_from_page=0)
            letter.unlink(missing_ok=True)
        else:
            html_to_pdf(html_body, dst, data)
        return {"ok": True, "missing": [], "path": dst, "error": ""}
    except Exception as exc:
        return {"ok": False, "missing": [], "error": str(exc) or "Не удалось собрать PDF"}
    finally:
        if scraped_annex:
            scraped_annex.unlink(missing_ok=True)


# Обратная совместимость для импортов, ожидающих LETTER_CSS
LETTER_CSS = ""  # заполняется лениво через letter_css()
