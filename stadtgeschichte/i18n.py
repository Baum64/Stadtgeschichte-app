"""Sprachen der Oberfläche: Deutsch (Standard), Englisch, Türkisch.

Wie bei gettext ist der deutsche Text selbst der Schlüssel: ``tr("Stadt suchen")`` liefert
ihn in der aktuellen Sprache, Platzhalter werden als ``tr("Lade {title} …", title=…)``
übergeben. ``tests/test_i18n.py`` prüft, dass jeder verwendete Text übersetzt ist.

Die aktuelle Sprache steht in einer ``ContextVar``: Jede Streamlit-Sitzung läuft in einem
eigenen Thread, die App setzt die Sprache zu Beginn jedes Durchlaufs mit ``set_lang``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

LANGUAGES: dict[str, str] = {"de": "Deutsch", "en": "English", "tr": "Türkçe"}
DEFAULT_LANGUAGE = "de"
# Reihenfolge, in der Namen, Beschreibungen und Wikipedia-Artikel gesucht werden
LANGUAGE_ORDER: dict[str, tuple[str, ...]] = {
    "de": ("de", "en", "tr"),
    "en": ("en", "de", "tr"),
    "tr": ("tr", "en", "de"),
}
# Weitere Landessprachen der erlaubten Länder (wikidata.LOCAL_LANGS): nur als Rückfall für Labels,
# Beschreibungen und Wikipedia-Artikel, nach den Oberflächensprachen (Folgeabfrage "lokal").
# Reihenfolge: grob nach Größe der Wikipedia.
FALLBACK_LANGS: tuple[str, ...] = ("fr", "it", "es", "pl", "nl", "pt", "sv", "cs", "hu", "fi", "ro", "el",
                                   "da", "bg", "sk", "hr", "lt", "sl", "et", "lv", "lb", "mt", "uk",
                                   "ru", "ar", "no", "ca", "sr", "bs", "sq", "mk", "be", "is",
                                   "hy", "az", "ka", "ja", "ko", "hi")

MONTHS: dict[str, tuple[str, ...]] = {
    "de": ("Januar", "Februar", "März", "April", "Mai", "Juni",
           "Juli", "August", "September", "Oktober", "November", "Dezember"),
    "en": ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December"),
    "tr": ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
           "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"),
}

_current: ContextVar[str] = ContextVar("stadtgeschichte_lang", default=DEFAULT_LANGUAGE)


def get_lang() -> str:
    return _current.get()


def set_lang(lang: str) -> None:
    _current.set(lang if lang in LANGUAGES else DEFAULT_LANGUAGE)


@contextmanager
def use_lang(lang: str):
    """Sprache vorübergehend setzen (für gecachte Funktionen und Tests)."""
    token = _current.set(lang if lang in LANGUAGES else DEFAULT_LANGUAGE)
    try:
        yield
    finally:
        _current.reset(token)


def tr(text: str, /, **values) -> str:
    """Deutschen Text in der aktuellen Sprache; unbekannte Texte bleiben unverändert."""
    lang = get_lang()
    if lang != "de" and text in TEXTS:
        text = TEXTS[text][0 if lang == "en" else 1]
    return text.format(**values) if values else text


def format_int(n: int) -> str:
    """Ganze Zahl mit Tausendertrennzeichen der Sprache: 52.000 bzw. 52,000."""
    text = f"{n:,}"
    return text if get_lang() == "en" else text.replace(",", ".")


def capitalize(text: str) -> str:
    """Ersten Buchstaben groß, im Türkischen mit "i" -> "İ"."""
    first = "İ" if get_lang() == "tr" and text.startswith("i") else text[:1].upper()
    return first + text[1:]


def ordinal_en(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def decade_suffix_tr(year: int) -> str:
    """Vokalharmonie für "1750'li yıllar": richtet sich nach dem gesprochenen Zahlwort."""
    if year % 100:
        return {10: "lu", 20: "li", 30: "lu", 40: "lı", 50: "li",
                60: "lı", 70: "li", 80: "li", 90: "lı"}.get(year % 100, "li")
    if year == 0:
        return "lı"  # sıfır
    return "li" if year % 1000 == 0 else "lü"  # bin / yüz


# Deutscher Text -> (Englisch, Türkisch)
TEXTS: dict[str, tuple[str, str]] = {
    # --- Länder und Aufzählungen
    "Deutschland": ("Germany", "Almanya"),
    "Österreich": ("Austria", "Avusturya"),
    "der Türkei": ("Turkey", "Türkiye"),
    "Dänemark": ("Denmark", "Danimarka"),
    "Frankreich": ("France", "Fransa"),
    "Italien": ("Italy", "İtalya"),
    "Belgien": ("Belgium", "Belçika"),
    "Bulgarien": ("Bulgaria", "Bulgaristan"),
    "Estland": ("Estonia", "Estonya"),
    "Finnland": ("Finland", "Finlandiya"),
    "Griechenland": ("Greece", "Yunanistan"),
    "Irland": ("Ireland", "İrlanda"),
    "Kroatien": ("Croatia", "Hırvatistan"),
    "Lettland": ("Latvia", "Letonya"),
    "Litauen": ("Lithuania", "Litvanya"),
    "Luxemburg": ("Luxembourg", "Lüksemburg"),
    "Malta": ("Malta", "Malta"),
    "den Niederlanden": ("the Netherlands", "Hollanda"),
    "Polen": ("Poland", "Polonya"),
    "Portugal": ("Portugal", "Portekiz"),
    "Rumänien": ("Romania", "Romanya"),
    "Schweden": ("Sweden", "İsveç"),
    "der Slowakei": ("Slovakia", "Slovakya"),
    "Slowenien": ("Slovenia", "Slovenya"),
    "Spanien": ("Spain", "İspanya"),
    "Tschechien": ("Czechia", "Çekya"),
    "Ungarn": ("Hungary", "Macaristan"),
    "Zypern": ("Cyprus", "Kıbrıs"),
    "der Ukraine": ("Ukraine", "Ukrayna"),
    "Albanien": ("Albania", "Arnavutluk"),
    "Andorra": ("Andorra", "Andorra"),
    "Armenien": ("Armenia", "Ermenistan"),
    "Aserbaidschan": ("Azerbaijan", "Azerbaycan"),
    "Georgien": ("Georgia", "Gürcistan"),
    "Belarus": ("Belarus", "Belarus"),
    "Bosnien und Herzegowina": ("Bosnia and Herzegovina", "Bosna-Hersek"),
    "Island": ("Iceland", "İzlanda"),
    "dem Kosovo": ("Kosovo", "Kosova"),
    "Liechtenstein": ("Liechtenstein", "Lihtenştayn"),
    "der Republik Moldau": ("Moldova", "Moldova"),
    "Monaco": ("Monaco", "Monako"),
    "Montenegro": ("Montenegro", "Karadağ"),
    "Nordmazedonien": ("North Macedonia", "Kuzey Makedonya"),
    "Norwegen": ("Norway", "Norveç"),
    "Russland": ("Russia", "Rusya"),
    "San Marino": ("San Marino", "San Marino"),
    "der Schweiz": ("Switzerland", "İsviçre"),
    "Serbien": ("Serbia", "Sırbistan"),
    "der Vatikanstadt": ("Vatican City", "Vatikan"),
    "dem Vereinigten Königreich": ("the United Kingdom", "Birleşik Krallık"),
    "Ägypten": ("Egypt", "Mısır"),
    "Algerien": ("Algeria", "Cezayir"),
    "Libyen": ("Libya", "Libya"),
    "Marokko": ("Morocco", "Fas"),
    "Tunesien": ("Tunisia", "Tunus"),
    "Kanada": ("Canada", "Kanada"),
    "Indien": ("India", "Hindistan"),
    "Südkorea": ("South Korea", "Güney Kore"),
    "Nordkorea": ("North Korea", "Kuzey Kore"),
    "Japan": ("Japan", "Japonya"),
    "Europa, der Türkei, Nordafrika, Kanada, Indien, Korea oder Japan": (
        "Europe, Turkey, North Africa, Canada, India, Korea or Japan",
        "Avrupa, Türkiye, Kuzey Afrika, Kanada, Hindistan, Kore veya Japonya"),
    "Europa, der Türkei, Nordafrika, Kanada, Indien, Korea und Japan": (
        "Europe, Turkey, North Africa, Canada, India, Korea and Japan",
        "Avrupa, Türkiye, Kuzey Afrika, Kanada, Hindistan, Kore ve Japonya"),
    "und": ("and", "ve"),
    "oder": ("or", "veya"),
    # --- Datumsangaben
    "{year} v. Chr.": ("{year} BC", "MÖ {year}"),
    "{day}. {month} {year}": ("{day} {month} {year}", "{day} {month} {year}"),
    "{start}er Jahre": ("{start}s", "{start}'{suffix} yıllar"),
    "{start}er Jahre v. Chr.": ("{start}s BC", "MÖ {start}'{suffix} yıllar"),
    "{n}. Jahrhundert": ("{ordinal} century", "{n}. yüzyıl"),
    "{n}. Jahrhundert v. Chr.": ("{ordinal} century BC", "MÖ {n}. yüzyıl"),
    "{n}. Jahrtausend": ("{ordinal} millennium", "{n}. binyıl"),
    "{n}. Jahrtausend v. Chr.": ("{ordinal} millennium BC", "MÖ {n}. binyıl"),
    "um {year}": ("c. {year}", "yaklaşık {year}"),
    "seit {date}": ("since {date}", "{date} – günümüz"),
    "bis {date}": ("until {date}", "bitiş: {date}"),
    # --- Genauigkeiten
    "Sekunde": ("second", "saniye"),
    "Minute": ("minute", "dakika"),
    "Stunde": ("hour", "saat"),
    "Tag": ("day", "gün"),
    "Monat": ("month", "ay"),
    "Jahr": ("year", "yıl"),
    "Jahrzehnt": ("decade", "on yıl"),
    "Jahrhundert": ("century", "yüzyıl"),
    "Jahrtausend": ("millennium", "binyıl"),
    "10.000 Jahre": ("10,000 years", "10.000 yıl"),
    "100.000 Jahre": ("100,000 years", "100.000 yıl"),
    "1 Million Jahre": ("1 million years", "1 milyon yıl"),
    "10 Millionen Jahre": ("10 million years", "10 milyon yıl"),
    "100 Millionen Jahre": ("100 million years", "100 milyon yıl"),
    "1 Milliarde Jahre": ("1 billion years", "1 milyar yıl"),
    "Genauigkeit {precision}": ("precision {precision}", "hassasiyet {precision}"),
    # --- Spuren und Kategorien
    "Einwohner": ("Population", "Nüfus"),
    "Vorgängersiedlungen": ("Predecessor settlements", "Önceki yerleşimler"),
    "Zugehörigkeit": ("Affiliation", "Bağlılık"),
    "Bürgermeister": ("Mayors", "Belediye başkanları"),
    "Personen": ("People", "Kişiler"),
    "Ereignisse": ("Events", "Olaylar"),
    "Sportereignisse": ("Sports events", "Spor etkinlikleri"),
    "Bauwerke & Institutionen": ("Buildings & institutions", "Yapılar ve kurumlar"),
    "↳ Sport": ("↳ Sport", "↳ Spor"),
    "Sport": ("Sport", "Spor"),
    "Vorgänger": ("Predecessors", "Öncekiler"),
    "Bauwerke": ("Buildings", "Yapılar"),
    "Stammdaten": ("Basic data", "Temel veriler"),
    "Ereignisse an der Stadt (P793)": ("Events of the city (P793)", "Şehrin olayları (P793)"),
    "Ereignisse in der Stadt": ("Events in the city", "Şehirdeki olaylar"),
    # --- Zeitstrahl: Tooltips, Einwohnerkurve, Export
    "Klick: Details und Links": ("Click: details and links", "Tıklayın: ayrıntılar ve bağlantılar"),
    "(Wikidata, P1082)": ("(Wikidata, P1082)", "(Wikidata, P1082)"),
    "Linie: monotone kubische Interpolation · Klick: Details": (
        "Line: monotone cubic interpolation · Click: details",
        "Çizgi: monoton kübik interpolasyon · Tıklayın: ayrıntılar"),
    "Einwohner: {value}": ("Population: {value}", "Nüfus: {value}"),
    "Genauigkeit: {precision}": ("Precision: {precision}", "Hassasiyet: {precision}"),
    "Wikipedia (deutsch)": ("Wikipedia (German)", "Vikipedi (Almanca)"),
    "Wikipedia (englisch)": ("Wikipedia (English)", "Vikipedi (İngilizce)"),
    "Wikipedia (türkisch)": ("Wikipedia (Turkish)", "Vikipedi (Türkçe)"),
    # --- Daten aus Wikidata
    "QLever-Spiegel von Wikidata (Uni Freiburg)": (
        "QLever mirror of Wikidata (University of Freiburg)",
        "Wikidata'nın QLever yansısı (Freiburg Üniversitesi)"),
    "Zeitüberschreitung nach {seconds} s": ("Timed out after {seconds} s", "{seconds} sn sonra zaman aşımı"),
    "Netzwerkfehler: {error}": ("Network error: {error}", "Ağ hatası: {error}"),
    "Antwort ist kein gültiges JSON": ("Response is not valid JSON", "Yanıt geçerli bir JSON değil"),
    "Zu viele Anfragen": ("Too many requests", "Çok fazla istek"),
    "{name}: drosselt, nächster Versuch in {seconds} s": (
        "{name}: rate limited, next attempt in {seconds} s",
        "{name}: istekler kısıtlanıyor, sonraki deneme {seconds} sn sonra"),
    "Kein SPARQL-Endpunkt konfiguriert": ("No SPARQL endpoint configured", "SPARQL uç noktası yapılandırılmamış"),
    "Wikidata-Suche: {error}": ("Wikidata search: {error}", "Wikidata araması: {error}"),
    "Fehler": ("Error", "Hata"),
    "Antwort nicht auswertbar ({error})": (
        "Response could not be processed ({error})", "Yanıt işlenemedi ({error})"),
    "Geschichte von {city}": ("History of {city}", "{city} tarihi"),
    "Geschichte (Abschnitt im Wikipedia-Artikel „{city}“)": (
        "History (section of the Wikipedia article “{city}”)",
        "Tarihçe (“{city}” Vikipedi maddesindeki bölüm)"),
    "Gründung": ("Founding", "Kuruluş"),
    "Ersterwähnung": ("First mention", "İlk kayıt"),
    "{event} von {city}": ("{event} of {city}", "{city}: {event}"),
    "{event} ({prop}) laut Wikidata": ("{event} ({prop}) according to Wikidata", "Wikidata'ya göre {event} ({prop})"),
    "; {count} Einträge in Wikidata": ("; {count} entries in Wikidata", "; Wikidata'da {count} kayıt"),
    "{count} Ausgabe(n): {years}": ("{count} edition(s): {years}", "{count} düzenleme: {years}"),
    "wiederkehrende Sportveranstaltung ({count} Ausgaben)": (
        "recurring sports event ({count} editions)", "yinelenen spor etkinliği ({count} düzenleme)"),
    "wiederkehrende Veranstaltung ({count} Ausgaben)": (
        "recurring event ({count} editions)", "yinelenen etkinlik ({count} düzenleme)"),
    "Staat: ": ("State: ", "Devlet: "),
    "Hauptstadt von ": ("Capital of ", "Başkentlik: "),
    "geboren hier": ("born here", "burada doğdu"),
    "gestorben hier": ("died here", "burada öldü"),
    "Wohnort": ("residence", "ikamet yeri"),
    "Wirkungsort": ("place of work", "çalışma yeri"),
    "geb. {date}": ("b. {date}", "d. {date}"),
    "{where} {date}": ("{where}: {date}", "{where}: {date}"),
    "{period} (Lebensdaten {life})": ("{period} (lifetime {life})", "{period} (yaşam: {life})"),
    "Sportler": ("Athlete", "Sporcu"),
    "Vorgängersiedlung": ("Predecessor settlement", "Önceki yerleşim"),
    "Vorgängersiedlung von {city}": ("Predecessor settlement of {city}", "{city} öncesi yerleşim"),
    "Vorgänger: {name}": ("Predecessor: {name}", "Önceki yerleşim: {name}"),
    # --- App: Kopf und Suche
    "Stadtgeschichte": ("City History", "Şehir Tarihi"),
    "Die Geschichte von Städten in {countries} als Zeitstrahl – mit Fakten aus Wikidata.": (
        "The history of cities in {countries} as a timeline – with facts from Wikidata.",
        "{countries} şehirlerinin tarihi, zaman çizelgesi olarak – Wikidata verileriyle."),
    "„{value}“ ist keine gültige Wikidata-ID (erwartet z. B. Q4122).": (
        "“{value}” is not a valid Wikidata ID (expected e.g. Q4122).",
        "“{value}” geçerli bir Wikidata kimliği değil (örnek: Q4122)."),
    "Stadt suchen": ("Search for a city", "Şehir ara"),
    "Name einer Stadt in {countries}, z. B. Wolfenbüttel oder Izmir – oder eine QID wie Q4122": (
        "Name of a city in {countries}, e.g. Wolfenbüttel or Izmir – or a QID such as Q4122",
        "Şehir adı ({countries}), örn. Wolfenbüttel veya İzmir – ya da Q4122 gibi bir QID"),
    "Die Suche ist gerade nicht möglich: {error}": (
        "Search is currently unavailable: {error}", "Arama şu anda yapılamıyor: {error}"),
    "{qid} ist laut Wikidata keine Stadt oder Siedlung in {countries}.": (
        "According to Wikidata, {qid} is not a city or settlement in {countries}.",
        "Wikidata'ya göre {qid}, şu ülkelerde bir şehir veya yerleşim değil: {countries}."),
    "Keine Stadt oder Siedlung in {countries} zu „{text}“ gefunden.": (
        "No city or settlement in {countries} found for “{text}”.",
        "“{text}” için {countries} içinde şehir veya yerleşim bulunamadı."),
    "{count} Treffer in {countries}": ("{count} results in {countries}", "{count} sonuç ({countries})"),
    "Beispiele:": ("Examples:", "Örnekler:"),
    "Konnte nicht prüfen, ob {qid} in {countries} liegt: {error}": (
        "Could not check whether {qid} is in {countries}: {error}",
        "{qid} öğesinin {countries} içinde olup olmadığı denetlenemedi: {error}"),
    "{qid} ist laut Wikidata keine Stadt oder Siedlung in {countries} "
    "(geprüft: Staat P17 mit bestem Rang und ohne Enddatum, Klasse P31/P279* = menschliche Siedlung oder Gemeinde).": (
        "According to Wikidata, {qid} is not a city or settlement in {countries} "
        "(checked: country P17 with best rank and no end date, class P31/P279* = human settlement or municipality).",
        "Wikidata'ya göre {qid}, şu ülkelerde bir şehir veya yerleşim değil: {countries} "
        "(denetlenen: en yüksek dereceli ve bitiş tarihi olmayan ülke P17, sınıf P31/P279* = insan yerleşimi "
        "veya belediye)."),
    # --- App: Laden
    "Lade Daten aus Wikidata …": ("Loading data from Wikidata …", "Wikidata'dan veriler yükleniyor …"),
    "Sportler-Erkennung": ("Athlete detection", "Sporcu tespiti"),
    # --- Fachgebiete
    "Wissenschaft & Ingenieurwesen": ("Science & engineering", "Bilim ve mühendislik"),
    "Politik": ("Politics", "Siyaset"),
    "Religion": ("Religion", "Din"),
    "Kunst & Sport": ("Arts & sports", "Sanat ve spor"),
    "Ohne Zuordnung": ("Unassigned", "Sınıflandırılmamış"),
    "Fachgebiet": ("Field", "Alan"),
    "Fachgebiete": ("Fields", "Alanlar"),
    "Namen in der Landessprache": ("Names in the local language", "Yerel dildeki adlar"),
    "Bekanntheit (Wikipedia-Sprachversionen)": ("Fame (Wikipedia language versions)",
                                                 "Tanınırlık (Vikipedi dil sürümleri)"),
    "Fachgebiet: {fields}": ("Field: {fields}", "Alan: {fields}"),
    # --- Themen (segments.py)
    "Themen": ("Topics", "Konular"),
    "Themen: {themes}": ("Topics: {themes}", "Konular: {themes}"),
    "Legende = Filter: Ein Thema anklicken blendet seine Einträge in Zeitstrahl, Karte, Tabelle und "
    "Bildern aus, ein zweiter Klick wieder ein. Ein Eintrag mit mehreren Themen bleibt, solange eines davon "
    "gewählt ist; die Farbe richtet sich nach dem spezifischsten. Zugehörigkeit, Vorgänger und Einwohner "
    "bleiben immer. Grundlage: Berufe, Typen und Denkmalstatus in Wikidata.": (
        "Legend = filter: clicking a topic hides its entries in the timeline, map, table and images, a second "
        "click shows them again. An entry with several topics stays as long as one of them is selected; its "
        "colour follows the most specific one. Affiliation, predecessors and population always stay. "
        "Based on occupations, types and heritage status in Wikidata.",
        "Açıklama = filtre: bir konuya tıklamak kayıtlarını zaman çizelgesinde, haritada, tabloda ve "
        "görsellerde gizler, ikinci tıklama yeniden gösterir. Birden fazla konusu olan bir kayıt, bunlardan "
        "biri seçili olduğu sürece kalır; rengi en özgül olana göre belirlenir. Bağlılık, önceki yerleşimler "
        "ve nüfus her zaman kalır. Dayanak: Wikidata'daki meslekler, türler ve koruma statüsü."),
    "Themen werden noch zugeordnet …": ("Topics are still being assigned …", "Konular henüz atanıyor …"),
    "Nichts gewählt = alle. Ein Eintrag kann zu mehreren Themen gehören. "
    "Grundlage: Berufe, Typen und Denkmalstatus in Wikidata.": (
        "Nothing selected = all. An entry can belong to several topics. "
        "Based on occupations, types and heritage status in Wikidata.",
        "Seçim yok = tümü. Bir kayıt birden fazla konuya ait olabilir. "
        "Dayanak: Wikidata'daki meslekler, türler ve koruma statüsü."),
    "Architektur & Denkmäler": ("Architecture & monuments", "Mimari ve anıtlar"),
    "Bibliotheken & Drucke": ("Libraries & printing", "Kütüphaneler ve basılı eserler"),
    "Museen, Archive & Medien": ("Museums, archives & media", "Müzeler, arşivler ve medya"),
    "Politik, Verwaltung, Militär": ("Politics, administration, military", "Siyaset, yönetim, askeriye"),
    "Wirtschaft & Industrie": ("Economy & industry", "Ekonomi ve sanayi"),
    "Bildung & Wissenschaft": ("Education & science", "Eğitim ve bilim"),
    "Sonstiges": ("Other", "Diğer"),
    # --- Bilder (S6)
    "Bilder": ("Images", "Görseller"),
    "Bilder zu": ("Images for", "Görseller"),
    "{city} im Zeitraum": ("{city} in the period", "Dönemde {city}"),
    "Quellen": ("Sources", "Kaynaklar"),
    "Nur Bilder": ("Images only", "Yalnızca görseller"),
    "Ohne Texte wie Drucke, Akten und Bücher (Europeana, DDB).": (
        "Without texts such as prints, files and books (Europeana, DDB).",
        "Baskılar, dosyalar ve kitaplar gibi metinler olmadan (Europeana, DDB)."),
    "Mindestens eine Quelle wählen.": ("Choose at least one source.", "En az bir kaynak seçin."),
    "Lade Bilder …": ("Loading images …", "Görseller yükleniyor …"),
    "Bilder zu {what}. Treffer: {totals}": ("Images for {what}. Results: {totals}",
                                           "{what} için görseller. Sonuçlar: {totals}"),
    "{source} ist gerade nicht erreichbar. {error}": ("{source} is not reachable right now. {error}",
                                                      "{source} şu anda erişilemiyor. {error}"),
    "Keine frei nutzbaren Bilder für diese Auswahl gefunden.": (
        "No freely reusable images found for this selection.",
        "Bu seçim için serbestçe kullanılabilir görsel bulunamadı."),
    "Mehr laden": ("Load more", "Daha fazla yükle"),
    "{source} nach Themen: {counts}": ("{source} by topic: {counts}", "Konulara göre {source}: {counts}"),
    "Zum Objekt ↗": ("To the object ↗", "Nesneye git ↗"),
    "Lizenz: {license}": ("Licence: {license}", "Lisans: {license}"),
    "Nur frei nachnutzbare Bilder (Public Domain, CC0, CC BY, CC BY-SA). Lizenz und Datengeber "
    "stehen bei jedem Bild; „Zum Objekt“ führt zum Original beim Datengeber.": (
        "Only freely reusable images (public domain, CC0, CC BY, CC BY-SA). Licence and data provider "
        "are shown with every image; “To the object” leads to the original at the data provider.",
        "Yalnızca serbestçe yeniden kullanılabilir görseller (kamu malı, CC0, CC BY, CC BY-SA). Lisans ve "
        "veri sağlayıcı her görselde belirtilir; “Nesneye git” veri sağlayıcıdaki orijinale götürür."),
    "Bilder dazu": ("Related images", "İlgili görseller"),
    # --- In der Nähe (S7)
    "In der Nähe": ("Nearby", "Yakında"),
    "Für {city} kennt Wikidata keine Koordinaten.": ("Wikidata has no coordinates for {city}.",
                                                    "Wikidata'da {city} için koordinat yok."),
    "Lade Orte aus Wikipedia …": ("Loading places from Wikipedia …", "Wikipedia'dan yerler yükleniyor …"),
    "„In der Nähe“ ist gerade nicht verfügbar. {error}": ("“Nearby” is not available right now. {error}",
                                                          "“Yakında” şu anda kullanılamıyor. {error}"),
    "Was stand hier um …?": ("What stood here around …?", "Burada … civarında ne vardı?"),
    "Nur Orte mit bekanntem Beginn (Gründung, Bau) und ohne Ende davor.": (
        "Only places with a known beginning (founding, construction) and no end before.",
        "Yalnızca başlangıcı (kuruluş, inşa) bilinen ve öncesinde sona ermemiş yerler."),
    "Zeitpunkt (Jahr)": ("Point in time (year)", "Zaman noktası (yıl)"),
    "Keine Orte für diese Auswahl.": ("No places for this selection.", "Bu seçim için yer yok."),
    " um {year}": (" around {year}", " ({year} civarı)"),
    "{count} Orte{when} im Umkreis von {distance} um {name} (mindestens die 25 nächsten bis 10 km), "
    "{dated} mit Jahr aus Wikidata. Quelle: Wikipedia-Geosuche. Kartendaten: © OpenStreetMap-Mitwirkende, "
    "© CARTO. Dein Standort wird nicht abgefragt.": (
        "{count} places{when} within {distance} of {name} (at least the 25 nearest up to 10 km), "
        "{dated} with a year from Wikidata. Source: Wikipedia geosearch. Map data: © OpenStreetMap contributors, "
        "© CARTO. Your location is not requested.",
        "{name} çevresinde {distance} içinde {count} yer{when} (10 km'ye kadar en yakın en az 25), "
        "{dated} tanesi Wikidata'dan yıllı. Kaynak: Wikipedia coğrafi arama. Harita verileri: © OpenStreetMap "
        "katkıcıları, © CARTO. Konumunuz sorulmaz."),
    "Ort": ("Place", "Yer"),
    "Entfernung": ("Distance", "Uzaklık"),
    "seit {start}": ("since {start}", "{start} yılından beri"),
    "bis {end}": ("until {end}", "{end} yılına kadar"),
    "Mittelalter (bis 1499)": ("Middle Ages (to 1499)", "Orta Çağ (1499'a kadar)"),
    "Frühe Neuzeit (1500–1799)": ("Early modern (1500–1799)", "Erken modern (1500–1799)"),
    "19. Jahrhundert": ("19th century", "19. yüzyıl"),
    "1900–1945": ("1900–1945", "1900–1945"),
    "seit 1946": ("since 1946", "1946'dan beri"),
    "ohne Jahr": ("no year", "yılsız"),
    "Bilder aus Europeana, DDB und Commons zu diesem Eintrag": (
        "Images from Europeana, DDB and Commons for this entry",
        "Bu kayıt için Europeana, DDB ve Commons'tan görseller"),
    "Bauwerke der Stadtbezirke": ("Buildings in the city districts", "Şehrin ilçelerindeki yapılar"),
    "Bauwerke ohne Datum (Karte)": ("Undated buildings (map)", "Tarihsiz yapılar (harita)"),
    "Prüfung der DDB-Links": ("Checking the DDB links", "DDB bağlantılarının denetimi"),
    "Bauwerke ohne Datum": ("Undated buildings", "Tarihsiz yapılar"),
    "ohne Datum": ("undated", "tarihsiz"),
    "**Ohne Datum:** Wikidata kennt weder Gründung/Bau (P571) noch Abriss/Auflösung (P576), daher nur auf der Karte.": (
        "**Undated:** Wikidata has neither inception (P571) nor dissolution/demolition (P576), so it appears on the map only.",
        "**Tarihsiz:** Wikidata'da ne kuruluş/yapım (P571) ne de yıkım/kapanış (P576) tarihi var, bu yüzden yalnızca haritada.",
    ),
    "Dazu {count} Bauwerke ohne Gründungs- oder Abrissdatum (blasse Punkte), die im Zeitstrahl fehlen.": (
        "Plus {count} buildings without a founding or demolition date (pale dots), not shown on the timeline.",
        "Ayrıca kuruluş veya yıkım tarihi olmayan {count} yapı (soluk noktalar); zaman çizelgesinde yok.",
    ),
    "{title} der Vorgängersiedlung {name}": (
        "{title} of predecessor settlement {name}", "Önceki yerleşim {name}: {title}"),
    "**{title}** konnte nicht geladen werden. {error}": (
        "**{title}** could not be loaded. {error}", "**{title}** yüklenemedi. {error}"),
    "Erneut versuchen": ("Try again", "Yeniden dene"),
    # --- App: Bilder und Zusammenfassungen
    "Dateiseite": ("file page", "dosya sayfası"),
    "Bild: {artist} · {license} · {source}": ("Image: {artist} · {license} · {source}",
                                             "Görsel: {artist} · {license} · {source}"),
    "Bild: {license} · {source}": ("Image: {license} · {source}", "Görsel: {license} · {source}"),
    "Bild bei Wikimedia Commons": ("Image on Wikimedia Commons", "Wikimedia Commons'taki görsel"),
    "Lade Zusammenfassung aus Wikipedia …": ("Loading summary from Wikipedia …", "Wikipedia'dan özet yükleniyor …"),
    "Text: {article} · {license}": ("Text: {article} · {license}", "Metin: {article} · {license}"),
    # --- App: Ansichten
    "Filter": ("Filters", "Filtreler"),
    "Darstellung": ("Display", "Görünüm ayarları"),
    "Bedienung": ("How to use", "Kullanım"),
    "▶ Beginn · ◀ Ende · Balken = Zeitraum · hell und gestrichelt = unscharf · W↗ = Wikipedia": (
        "▶ start · ◀ end · bar = period · light and dashed = imprecise · W↗ = Wikipedia",
        "▶ başlangıç · ◀ bitiş · çubuk = dönem · açık ve kesikli = belirsiz · W↗ = Wikipedia"),
    "Ansicht": ("View", "Görünüm"),
    "Tabelle": ("Table", "Tablo"),
    "Lade Koordinaten aus Wikidata …": ("Loading coordinates from Wikidata …", "Koordinatlar Wikidata'dan yükleniyor …"),
    "Die Karte ist gerade nicht verfügbar. {error}": (
        "The map is currently unavailable. {error}", "Harita şu anda kullanılamıyor. {error}"),
    "Keine Einträge mit Ort für die gewählten Filter.": (
        "No entries with a location for the selected filters.", "Seçilen filtreler için konumu olan kayıt yok."),
    "Für die gewählten Einträge kennt Wikidata keine Koordinaten.": (
        "Wikidata has no coordinates for the selected entries.", "Wikidata'da seçilen kayıtlar için koordinat yok."),
    "{shown} von {total} Einträgen mit Ort haben Koordinaten in Wikidata (P625). "
    "Punkt anklicken für Details. Kartendaten: © OpenStreetMap-Mitwirkende, © CARTO.": (
        "{shown} of {total} entries with a location have coordinates in Wikidata (P625). "
        "Click a point for details. Map data: © OpenStreetMap contributors, © CARTO.",
        "Konumu olan {total} kaydın {shown} tanesinin Wikidata'da koordinatı var (P625). "
        "Ayrıntılar için bir noktaya tıklayın. Harita verileri: © OpenStreetMap katkıcıları, © CARTO."),
    "Tippe auf einen Eintrag, um Details zu sehen.": (
        "Tap an entry to see details.", "Ayrıntıları görmek için bir kayda dokunun."),
    "Klicke auf einen Eintrag, um Details zu sehen.": (
        "Click an entry to see details.", "Ayrıntıları görmek için bir kayda tıklayın."),
    "laut Wikidata ({prop})": ("according to Wikidata ({prop})", "Wikidata'ya göre ({prop})"),
    "Stand: {date}": ("As of {date}", "Tarih: {date}"),
    "Einträge": ("Entries", "Kayıtlar"),
    "Datierte Einträge im Zeitstrahl (alle Kategorien)": (
        "Dated entries in the timeline (all categories)", "Zaman çizelgesindeki tarihli kayıtlar (tüm kategoriler)"),
    "Fragt nur die fehlenden Teile neu ab.": (
        "Only the missing parts are requested again.", "Yalnızca eksik kısımlar yeniden istenir."),
    "Wikidata ist gerade ausgelastet und bittet, etwas zu warten.": (
        "Wikidata is busy right now and asks us to wait a little.",
        "Wikidata şu anda yoğun ve biraz beklemeyi istiyor."),
    "Wikidata hat nicht rechtzeitig geantwortet, meist wegen hoher Last.": (
        "Wikidata did not answer in time, usually because of high load.",
        "Wikidata zamanında yanıt vermedi, genellikle yoğunluk nedeniyle."),
    "Keine Verbindung zu Wikidata.": ("No connection to Wikidata.", "Wikidata'ya bağlantı yok."),
    "Die Antwort von Wikidata ließ sich nicht verarbeiten.": (
        "The response from Wikidata could not be processed.", "Wikidata'nın yanıtı işlenemedi."),
    # --- App: Stadtkopf
    "Commons-Kategorie": ("Commons category", "Commons kategorisi"),
    "Karte": ("Map", "Harita"),
    "**Archive:** {links}": ("**Archives:** {links}", "**Arşivler:** {links}"),
    "**Mehr zur Geschichte:** {link}": ("**More on the history:** {link}", "**Tarihçe için:** {link}"),
    "**Vorgängersiedlungen:** {links}": ("**Predecessor settlements:** {links}", "**Önceki yerleşimler:** {links}"),
    "Bild": ("Picture", "Görsel"),
    "Suche in Europeana": ("Search Europeana", "Europeana'da ara"),
    "Suche in der DDB": ("Search the DDB", "DDB'de ara"),
    # --- App: Anzeige und Filter
    "Anzeige und Filter": ("Display and filters", "Görünüm ve filtreler"),
    "Anzeige": ("Display", "Görünüm"),
    "Handy-Ansicht": ("Phone view", "Telefon görünümü"),
    "Filter über dem Zeitstrahl statt in der Sidebar, niedrigerer Zeitstrahl, schmalere Tabelle.": (
        "Filters above the timeline instead of in the sidebar, lower timeline, narrower table.",
        "Filtreler kenar çubuğu yerine çizelgenin üstünde; daha alçak çizelge, daha dar tablo."),
    "Kategorien": ("Categories", "Kategoriler"),
    "Einträge der Vorgängersiedlungen": (
        "Entries of predecessor settlements", "Önceki yerleşimlerin kayıtları"),
    "Ereignisse, Bauwerke und Personen von {names}. In Tooltip und Tabelle mit „Vorgänger: …“ markiert.": (
        "Events, buildings and people of {names}. Marked “Predecessor: …” in tooltip and table.",
        "{names} olayları, yapıları ve kişileri. İpucunda ve tabloda “Önceki yerleşim: …” diye işaretlenir."),
    "Dichte: Einträge je Spur und Zeitabschnitt": (
        "Density: entries per lane and time slice", "Yoğunluk: şerit ve zaman dilimi başına kayıt"),
    "alle": ("all", "tümü"),
    "Der Zeitraum wird in 20 gleich breite Abschnitte geteilt. Je Spur und Abschnitt "
    "erscheinen die bekanntesten Einträge (nach Zahl der Wikipedia-Sprachversionen), "
    "der Rest als „+N weitere“. Ein Klick darauf grenzt den Zeitraum ein: Die "
    "Abschnitte werden schmaler, es erscheinen mehr. Karte und Tabelle zeigen alles.": (
        "The period is split into 20 equal slices. Per lane and slice the best-known entries "
        "appear (by number of Wikipedia language editions), the rest as “+N more”. Clicking it "
        "narrows the period: the slices get narrower and more entries appear. Map and table show everything.",
        "Dönem 20 eşit dilime bölünür. Her şerit ve dilimde en tanınan kayıtlar (Vikipedi dil sürümü "
        "sayısına göre) görünür, geri kalanı “+N daha” olarak. Tıklamak dönemi daraltır: dilimler "
        "küçülür, daha fazla kayıt görünür. Harita ve tablo her şeyi gösterir."),
    "{count} weitere: {lane}, {start}–{end}": (
        "{count} more: {lane}, {start}–{end}", "{count} daha: {lane}, {start}–{end}"),
    "Klick: Zeitraum eingrenzen, dann erscheinen mehr": (
        "Click: narrow the period to see more", "Tıklayın: dönemi daraltın, daha fazlası görünür"),
    "+{count} weitere": ("+{count} more", "+{count} daha"),
    "+N weitere = weniger bekannte Einträge (Klick grenzt den Zeitraum ein; "
    "alle: „Darstellung“ → Dichte)": (
        "+N more = less-known entries (click narrows the period; all: “Display” → Density)",
        "+N daha = daha az tanınan kayıtlar (tıklamak dönemi daraltır; tümü: “Görünüm ayarları” → Yoğunluk)"),
    "Bauwerke kompakt (Punkt beim Gründungsjahr)": (
        "Compact buildings (point at founding year)", "Yapılar sıkışık (kuruluş yılında nokta)"),
    "Balken bis heute brauchen je eine eigene Zeile; Punkte teilen sich Zeilen. "
    "Mit bekanntem Ende bleibt es ein Balken von ▶ bis ◀. "
    "Tooltip, Details und Tabelle zeigen weiter den ganzen Zeitraum. "
    "Nur Jahrzehnt/Jahrhundert bleibt ein Balken.": (
        "Bars reaching to the present each need their own row; points share rows. "
        "With a known end it remains a bar from ▶ to ◀. "
        "Tooltip, details and table still show the whole period. "
        "Entries known only to the decade/century remain bars.",
        "Günümüze uzanan çubukların her biri ayrı satır ister; noktalar satırları paylaşır. "
        "Bitişi bilinenler ▶ ile ◀ arasında çubuk olarak kalır. "
        "İpucu, ayrıntılar ve tablo yine tüm dönemi gösterir. "
        "Yalnızca on yılı/yüzyılı bilinenler çubuk olarak kalır."),
    "Zeitraum (Jahre)": ("Period (years)", "Dönem (yıllar)"),
    "{start} bis {end}": ("{start} to {end}", "{start} – {end}"),
    "Abgefragt über: {names}": ("Queried via: {names}", "Sorgulanan kaynak: {names}"),
    "Daten neu laden": ("Reload data", "Verileri yeniden yükle"),
    "Cache leeren und alles neu aus Wikidata abfragen": (
        "Clear the cache and query everything from Wikidata again",
        "Önbelleği temizle ve her şeyi Wikidata'dan yeniden sorgula"),
    # --- App: Zeitstrahl
    "Lade Daten aus Wikidata:": ("Loading data from Wikidata:", "Wikidata'dan veriler yükleniyor:"),
    "Erste Ergebnisse. Es wird noch geladen:": (
        "First results. Still loading:", "İlk sonuçlar. Yükleme sürüyor:"),
    "{title} (Vorgängersiedlung)": ("{title} (predecessor settlement)", "{title} (önceki yerleşim)"),
    "Der Zeitstrahl erscheint, sobald Daten da sind.": (
        "The timeline appears as soon as data has arrived.", "Veriler gelince zaman çizelgesi görünecek."),
    "wird geladen …": ("loading …", "yükleniyor …"),
    "Zeitstrahl": ("Timeline", "Zaman çizelgesi"),
    "Wikidata enthält für diese Stadt keine datierten Einträge in den abgefragten Kategorien.": (
        "Wikidata has no dated entries for this city in the queried categories.",
        "Wikidata'da bu şehir için sorgulanan kategorilerde tarihli kayıt yok."),
    "Keine Einträge für die gewählten Filter.": (
        "No entries for the selected filters.", "Seçilen filtrelere uyan kayıt yok."),
    "Zwei Finger: zoomen · Wischen: verschieben · Antippen: Details. Bauwerke: ▶ Beginn, ◀ Ende. "
    "Punkte = genaues Datum; Balken = Zeitraum; hell und gestrichelt = nur Jahrzehnt oder "
    "Jahrhundert bekannt. W↗ = Wikipedia. Einwohner antippen für Diagramm und Tabelle.": (
        "Two fingers: zoom · Swipe: move · Tap: details. Buildings: ▶ start, ◀ end. "
        "Points = exact date; bars = period; pale and dashed = only decade or century known. "
        "W↗ = Wikipedia. Tap the population for chart and table.",
        "İki parmak: yakınlaştır · Kaydır: hareket ettir · Dokun: ayrıntılar. Yapılar: ▶ başlangıç, ◀ bitiş. "
        "Nokta = kesin tarih; çubuk = dönem; soluk ve kesikli = yalnızca on yıl veya yüzyıl biliniyor. "
        "W↗ = Vikipedi. Grafik ve tablo için nüfusa dokunun."),
    "Mausrad: zoomen · Ziehen: verschieben (seitlich) bzw. blättern (hoch/runter) · Klick: Details. "
    "Punkte = genaues Datum (Tag, Monat, Jahr); Balken = Zeitraum; "
    "hell und gestrichelt = nur Jahrzehnt oder Jahrhundert bekannt; ausgeblendetes Ende = bis heute. "
    "Bauwerke: ▶ = Beginn (Gründung/Bau), ◀ = Ende (Abriss/Auflösung). "
    "Personen: Balken = Zeit am Wohn-/Wirkungsort, wenn bekannt, sonst Lebensdaten. W↗ = Wikipedia. "
    "Einwohner: Kurve folgt dem Zoom; Werte im Tooltip, Klick für Diagramm und Tabelle.": (
        "Mouse wheel: zoom · Drag: move (sideways) or scroll (up/down) · Click: details. "
        "Points = exact date (day, month, year); bars = period; "
        "pale and dashed = only decade or century known; faded end = up to the present. "
        "Buildings: ▶ = start (founding/construction), ◀ = end (demolition/dissolution). "
        "People: bar = time of residence/work in the city if known, otherwise lifetime. W↗ = Wikipedia. "
        "Population: the curve follows the zoom; values in the tooltip, click for chart and table.",
        "Fare tekerleği: yakınlaştır · Sürükle: yana hareket ettir veya yukarı/aşağı kaydır · Tıkla: ayrıntılar. "
        "Nokta = kesin tarih (gün, ay, yıl); çubuk = dönem; "
        "soluk ve kesikli = yalnızca on yıl veya yüzyıl biliniyor; silikleşen uç = günümüze kadar. "
        "Yapılar: ▶ = başlangıç (kuruluş/yapım), ◀ = bitiş (yıkım/kapanış). "
        "Kişiler: çubuk = biliniyorsa şehirde yaşadığı/çalıştığı süre, yoksa yaşam süresi. W↗ = Vikipedi. "
        "Nüfus: eğri yakınlaştırmayı izler; değerler ipucunda, grafik ve tablo için tıklayın."),
    # --- App: Einwohner, Details, Tabelle
    "kubisch interpoliert": ("cubic interpolation", "kübik interpolasyon"),
    "{date}: {value} Einwohner": ("{date}: population {value}", "{date}: nüfus {value}"),
    "Stichtag": ("Date", "Tarih"),
    "{count} Einwohnerzahlen in Wikidata (P1082 mit Stichtag P585); "
    "Punkte = Messwerte, Linie = monotone kubische Interpolation.": (
        "{count} population figures in Wikidata (P1082 with point in time P585); "
        "points = recorded values, line = monotone cubic interpolation.",
        "Wikidata'da {count} nüfus verisi (P1082, tarih P585); "
        "noktalar = kayıtlı değerler, çizgi = monoton kübik interpolasyon."),
    "Einwohner von {city}": ("Population of {city}", "{city} nüfusu"),
    "**{date}** · Genauigkeit: {precision}": (
        "**{date}** · Precision: {precision}", "**{date}** · Hassasiyet: {precision}"),
    " (unscharf)": (" (approximate)", " (yaklaşık)"),
    "Auswahl aufheben": ("Clear selection", "Seçimi kaldır"),
    "Datum": ("Date", "Tarih"),
    "Eintrag": ("Entry", "Kayıt"),
    "Kategorie": ("Category", "Kategori"),
    "Typ": ("Type", "Tür"),
    "Beschreibung": ("Description", "Açıklama"),
    "Genauigkeit": ("Precision", "Hassasiyet"),
    "Artikel": ("Article", "Madde"),
    "Eintrag ↗": ("Record ↗", "Kayıt ↗"),
    "Europeana-Seite, wenn Wikidata die Europeana-ID (P7704) kennt": (
        "Europeana page, if Wikidata has the Europeana ID (P7704)",
        "Wikidata'da Europeana kimliği (P7704) varsa Europeana sayfası"),
    "Deutsche Digitale Bibliothek, wenn Wikidata die DDB-ID (P13049/P13081/P4948) kennt": (
        "German Digital Library, if Wikidata has the DDB ID (P13049/P13081/P4948)",
        "Wikidata'da DDB kimliği (P13049/P13081/P4948) varsa Alman Dijital Kütüphanesi"),
    "Wikipedia deutsch, sonst englisch, sonst türkisch, sonst Wikidata": (
        "English Wikipedia, otherwise German, otherwise Turkish, otherwise Wikidata",
        "Türkçe Vikipedi, yoksa İngilizce, yoksa Almanca, yoksa Wikidata"),
    "{shown} von {total} Einträgen.": ("{shown} of {total} entries.", "{total} kayıttan {shown} tanesi."),
    "Zeile antippen für Details.": ("Tap a row for details.", "Ayrıntılar için satıra dokunun."),
    "Zeile anklicken für Details.": ("Click a row for details.", "Ayrıntılar için satıra tıklayın."),
    "TimelineJS-Export (JSON)": ("TimelineJS export (JSON)", "TimelineJS dışa aktarımı (JSON)"),
    "Die gefilterten Einträge im TimelineJS3-Format, z. B. für eine statische Seite": (
        "The filtered entries in TimelineJS3 format, e.g. for a static page",
        "Filtrelenen kayıtlar TimelineJS3 biçiminde, örn. statik bir sayfa için"),
    # --- App: Datenlage und Fußzeile
    "Datenlage in Wikidata": ("Data coverage in Wikidata", "Wikidata'daki veri durumu"),
    "Treffer": ("Results", "Sonuç"),
    "mit Datum": ("with date", "tarihli"),
    "Genauigkeiten": ("Precisions", "Hassasiyetler"),
    "Quelle": ("Source", "Kaynak"),
    "↳ Einträge aus {name}": ("↳ Entries from {name}", "↳ {name} kayıtları"),
    "Treffer ohne Datum (z. B. Zugehörigkeiten ohne Beginn/Ende) erscheinen nicht im Zeitstrahl.": (
        "Results without a date (e.g. affiliations without start/end) do not appear in the timeline.",
        "Tarihsiz sonuçlar (örn. başlangıcı/bitişi olmayan bağlılıklar) zaman çizelgesinde görünmez."),
    "Daten: {data} ({cc0}), Texte: {texts} ({ccbysa})": (
        "Data: {data} ({cc0}), texts: {texts} ({ccbysa})",
        "Veriler: {data} ({cc0}), metinler: {texts} ({ccbysa})"),
    "Diagnose": ("Diagnostics", "Tanılama"),
    "Abfrage": ("Query", "Sorgu"),
    "Herkunft": ("Origin", "Köken"),
    "Dauer (s)": ("Duration (s)", "Süre (sn)"),
    "fertig nach (s)": ("done after (s)", "bitiş (sn)"),
    "Zeilen": ("Rows", "Satırlar"),
    "Endpunkt": ("Endpoint", "Uç nokta"),
    "Letzte Anfragen (ohne Query-Parameter)": (
        "Recent requests (without query parameters)", "Son istekler (sorgu parametreleri olmadan)"),
    "Zeit": ("Time", "Zaman"),
    "Ziel": ("Target", "Hedef"),
    "Status": ("Status", "Durum"),
    "Datei-Cache: {count} Einträge, {mib} MiB": (
        "File cache: {count} entries, {mib} MiB", "Dosya önbelleği: {count} kayıt, {mib} MiB"),
    "Datei-Cache aus": ("File cache off", "Dosya önbelleği kapalı"),
    "API-Keys: {keys}": ("API keys: {keys}", "API anahtarları: {keys}"),
    "hinterlegt": ("set", "kayıtlı"),
    "fehlt": ("missing", "eksik"),
    "Gerade nicht verfügbar: {names}. Beim nächsten Aufruf wird es erneut versucht.": (
        "Currently unavailable: {names}. It will be tried again on the next visit.",
        "Şu anda kullanılamıyor: {names}. Bir sonraki ziyarette yeniden denenecek."),
}
