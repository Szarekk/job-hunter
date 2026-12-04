from job_hunter.models import SourceConfig
from job_hunter.parsers import extract_detail_text_and_attachments, parse_list_page


def test_wrota_ignores_sidebar_menu_and_archive():
    html = """
    <html><body>
      <nav>
        <div class="component-item"><a href="/kontakt">Kontakt</a></div>
        <div class="component-item"><a href="/menu-item">Menu link</a></div>
      </nav>
      <div class="component-page-list">
        <div class="component-item"><a href="/nabor/archiwum/">Archiwum</a></div>
        <div class="component-item"><a href="/nabor/2024/">2024 rok</a></div>
        <div class="component-item"><a href="/nabor/zarzadzenie-218-2026.html">ZARZĄDZENIE NR 218/2026</a></div>
        <div class="component-item"><a href="/nabor/inspektor-ds-zamowien.html">Inspektor ds. zamówień publicznych</a></div>
      </div>
    </body></html>
    """
    src = SourceConfig(name="Test BIP", url="https://bip.example.pl/nabor/", system="wrota")
    items = parse_list_page(html, src, src.url)
    assert len(items) == 2
    assert items[0].title == "ZARZĄDZENIE NR 218/2026"
    assert items[1].link == "https://bip.example.pl/nabor/inspektor-ds-zamowien.html"


def test_ebip_parses_wfosigw_and_uwb():
    html = """
    <html><body>
      <ul>
        <li class="list line">
          <a href="/wfb/praca/19993,nabor.html"><h3>NABÓR NA STANOWISKO Specjalista</h3></a>
          <span class="dataFloat">2026-12-10</span>
        </li>
      </ul>
    </body></html>
    """
    src = SourceConfig(name="WFOŚiGW", url="https://bip.wfosigw.bialystok.pl/wfb/praca", system="ebip")
    items = parse_list_page(html, src, src.url)
    assert len(items) == 1
    assert items[0].deadline_hint == "2026-12-10"
    assert items[0].link == "https://bip.wfosigw.bialystok.pl/wfb/praca/19993,nabor.html"


def test_naszabiblioteka_skips_czytaj_dalej():
    html = """
    <html><body>
      <a href="/bip/rekrutacja/n,bibliotekarz-3">Rekrutacja na wolne stanowisko - bibliotekarz</a>
      <a href="/bip/rekrutacja/n,bibliotekarz-3">czytaj dalej » na temat: Rekrutacja</a>
      <a href="/bip/program">Program</a>
    </body></html>
    """
    src = SourceConfig(
        name="Biblioteka Sokółka",
        url="http://www.sokolka.naszabiblioteka.com/bip/rekrutacja",
        system="naszabiblioteka",
    )
    items = parse_list_page(html, src, src.url)
    assert len(items) == 1
    assert "bibliotekarz" in items[0].title


def test_extract_detail_prioritizes_ogloszenie_and_skips_rodo_forms():
    html = """
    <html><body>
      <main>
        <h1>Ogłoszenie o naborze</h1>
        <p>Wymagania niezbędne: wykształcenie wyższe, prawo jazdy kat. B.</p>
        <a href="/files/kwestionariusz_osobowy.pdf">Kwestionariusz osobowy</a>
        <a href="/files/klauzula_rodo.pdf">Klauzula informacyjna RODO</a>
        <a href="/files/oswiadczenie_kandydata.docx">Oświadczenie</a>
        <a href="/files/ogloszenie_nabor_2026.pdf">Treść ogłoszenia o naborze</a>
        <a href="/files/zalacznik_opis.docx">Opis stanowiska</a>
      </main>
    </body></html>
    """
    text, atts = extract_detail_text_and_attachments(html, "https://bip.example.pl/oferta/1")
    assert "wykształcenie wyższe" in text
    urls = [u for u, _ in atts]
    assert len(urls) == 2
    assert urls[0].endswith("ogloszenie_nabor_2026.pdf")
    assert urls[1].endswith("zalacznik_opis.docx")


def test_govpl_parses_arimr_and_kowr():
    html = """
    <html><body>
      <div class="art-prev">
        <ul>
          <li><a href="/web/arimr/arimr-or10-12-26">ARiMR/OR10/12/26 — Specjalista</a></li>
        </ul>
      </div>
    </body></html>
    """
    src = SourceConfig(
        name="ARiMR Podlaski",
        url="https://www.gov.pl/web/arimr/ogloszenia-aktualne---or10-podlaski",
        system="govpl",
    )
    items = parse_list_page(html, src, src.url)
    assert len(items) == 1
    assert items[0].link == "https://www.gov.pl/web/arimr/arimr-or10-12-26"


def test_zus_parses_offers_and_skips_pagination():
    html = """
    <html><body>
      <a href="/o-zus/praca-w-zus/aktualne-ogloszenia-o-prace/-/erecruiter-job-offers/1/stanowisko-ds-nieruchomosci">Stanowisko ds. zarządzania nieruchomościami</a>
      <a href="/o-zus/praca-w-zus/aktualne-ogloszenia-o-prace/-/erecruiter-job-offers/1?_erecruiter_cur=2">&gt;&gt;</a>
    </body></html>
    """
    src = SourceConfig(
        name="ZUS Oddział w Białymstoku",
        url="https://www.zus.pl/o-zus/praca-w-zus/aktualne-ogloszenia-o-prace",
        system="zus",
        filter_value="ZUS Oddział w Białymstoku",
    )
    items = parse_list_page(html, src, src.url)
    assert len(items) == 1
    assert "nieruchomościami" in items[0].title


def test_extract_detail_finds_sibling_component_attachment_and_prefers_docx():
    html = """
    <html><body>
      <div class="component component-accepted">
        <div class="component component-pagedata component-main-content item">
          <p>Stanowisko: główny specjalista</p>
          <p>Termin składania dokumentów: 2026-12-15</p>
        </div>
      </div>
      <div class="component component-accepted">
        <div class="component-attachment item">
          <ul class="list-attachment">
            <li><a href="/resource/107474/Ogloszenie_Nr_45_26_(skan).pdf">Ogłoszenie o naborze Nr 45/26 (skan)</a></li>
            <li><a href="/resource/107474/Ogloszenie_Nr_45_26_(do_odczytu).docx">Ogłoszenie o naborze Nr 45/26 (do odczytu)</a></li>
          </ul>
        </div>
      </div>
    </body></html>
    """
    text, atts = extract_detail_text_and_attachments(
        html, "https://www.bip.bialystok.pl/postepowania/nabor/oferta.html"
    )
    assert "główny specjalista" in text
    assert len(atts) == 2
    assert atts[0][0].endswith(".docx")
    assert atts[1][0].endswith(".pdf")


def test_wrota_skips_fragment_skiplinks_and_bottom_content():
    html = """
    <html><body>
      <a href="#main-content">Przejdź do głównej treści</a>
      <a href="#menu">Przejdź do menu</a>
      <a href="bottom-content">Przejdź do stopki</a>
      <a href="/naborpracownikow/specjalista-ds-administracji.html">Specjalista ds. administracji</a>
    </body></html>
    """
    src = SourceConfig(name="MOPR", url="https://bipmopr.um.bialystok.pl/naborpracownikow/", system="wrota")
    items = parse_list_page(html, src, src.url)
    assert len(items) == 1
    assert items[0].title == "Specjalista ds. administracji"
