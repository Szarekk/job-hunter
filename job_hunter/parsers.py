from __future__ import annotations

from datetime import date
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from .models import OfferStub, SourceConfig

# Obvious non-offer navigation/boilerplate links on BIP list pages
NAV_GARBAGE_EXACT = {
    "archiwum",
    "poprzednia",
    "następna",
    "dalej",
    "wstecz",
    "powrót",
    "strona główna",
    "redakcja",
    "instrukcja",
    "mapa strony",
    "mapa serwisu",
    "szukaj",
    "zaloguj",
    "kontakt",
    "deklaracja dostępności",
    "statut",
    "regulamin",
    "metryka",
    "zasady naboru",
    "polityka prywatności",
    "polityka cookies",
}

NAV_GARBAGE_SUBSTRINGS = (
    "archiwum",
    "klauzula informacyjna",
    "polityka cookies",
    "polityka prywatności",
    "deklaracja dostępności",
    "zgloszenia_naruszen_prawa",
    "zasady-naboru",
    "zasady_naboru",
    "regulamin-naboru",
    "regulamin_naboru",
    "przejdź do ",
    "bottom-content",
)

# Boilerplate attachments (blank forms / GDPR notices) to skip when picking job posting PDFs
BOILERPLATE_ATTACHMENT_KEYWORDS = (
    "kwestionariusz",
    "oswiadczen",
    "oświadczen",
    "klauzul",
    "rodo",
    "zgoda",
    "karta_zgloszenia",
    "karta-zgloszenia",
    "karta zgłoszenia",
    "druk",
    "wzor",
    "wzór",
    "wniosek",
    "regulamin",
    "zarzadzenie_w_sprawie_regulaminu",
)

YEAR_TOKEN_PATTERN = re.compile(r"\b(20\d{2})\b")


def _is_old_year_folder(title: str, today: date | None = None) -> bool:
    if len(title) >= 35:
        return False
    cutoff = (today or date.today()).year - 1
    years = [int(y) for y in YEAR_TOKEN_PATTERN.findall(title)]
    return bool(years) and max(years) < cutoff


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _is_nav_garbage(title: str, url: str) -> bool:
    t = normalize_whitespace(title).lower()
    u = url.lower()
    if not t or len(t) < 4:
        return True
    if t in NAV_GARBAGE_EXACT:
        return True
    if any(sub in t or sub in u for sub in NAV_GARBAGE_SUBSTRINGS):
        return True
    if u.startswith(("mailto:", "tel:", "javascript:")):
        return True
    if "/archiwum" in u:
        return True
    return False


def _dedupe_and_limit(items: list[OfferStub], max_items: int) -> list[OfferStub]:
    seen: set[str] = set()
    out: list[OfferStub] = []
    for item in items:
        if item.id in seen:
            continue
        seen.add(item.id)
        out.append(item)
        if len(out) >= max_items:
            break
    return out


def parse_list_page(html: str, source: SourceConfig, base_url: str) -> list[OfferStub]:
    soup = BeautifulSoup(html, "lxml")
    system = source.system

    if system == "bialystok":
        items = _parse_bialystok(soup, source, base_url)
    elif system == "wrota":
        items = _parse_wrota(soup, source, base_url)
    elif system == "podlaskie":
        items = _parse_podlaskie(soup, source, base_url)
    elif system == "lavina":
        items = _parse_lavina(soup, source, base_url)
    elif system == "joboffers":
        items = _parse_joboffers(soup, source, base_url)
    elif system == "pb":
        items = _parse_pb(soup, source, base_url)
    elif system in ("ebip", "uwb"):
        items = _parse_ebip(soup, source, base_url)
    elif system == "umb":
        items = _parse_umb(soup, source, base_url)
    elif system == "naszabiblioteka":
        items = _parse_naszabiblioteka(soup, source, base_url)
    elif system == "govpl":
        items = _parse_govpl(soup, source, base_url)
    elif system == "zus":
        items = _parse_zus(soup, source, base_url)
    else:
        items = []

    return _dedupe_and_limit(items, source.max_items)


def _parse_bialystok(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    for div in soup.select(".item"):
        a = div.select_one("h3 a, h2 a, h4 a, a[href]")
        if not a or not a.get("href"):
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        link = urljoin(base_url, a["href"])
        if _is_nav_garbage(title, link):
            continue
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="Białystok BIP",
                source_name=source.name,
            )
        )
    return items


def _parse_wrota(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    base_parsed = urlparse(base_url)
    base_path = base_parsed.path.rstrip("/")

    # 1. Prefer the dedicated page-list container (e.g. Wasilków, Supraśl)
    links: list[Tag] = soup.select(".component-page-list .component-item a[href]")
    if not links:
        # 2. Fallback: child links strictly under the configured section path (handles MOPR, Starostwo, PIK, etc.)
        if base_path and len(base_path) > 3:
            prefix = base_path + "/"
            links = []
            for a in soup.select("a[href]"):
                raw_href = a.get("href", "").strip()
                if not raw_href or raw_href.startswith("#"):
                    continue
                parsed_href = urlparse(urljoin(base_url, raw_href))
                if (
                    parsed_href.netloc == base_parsed.netloc
                    and parsed_href.path.startswith(prefix)
                    and parsed_href.path.rstrip("/") != base_path
                ):
                    links.append(a)
        if not links:
            content_root = (
                soup.select_one("#main")
                or soup.select_one("main")
                or soup.select_one(".page-content")
                or soup.select_one(".component-page")
                or soup
            )
            links = [
                a
                for a in content_root.select(".component-item a[href]")
                if not a.find_parent(["nav", "header", "footer"])
            ]

    items: list[OfferStub] = []
    for a in links:
        href = (a.get("href") or "").strip()
        if not href or href.startswith("#"):
            continue
        link = urljoin(base_url, href)
        parsed_link = urlparse(link)
        title = normalize_whitespace(a.get_text(" ", strip=True))
        if _is_nav_garbage(title, link):
            continue
        # Skip self-links (including #fragment anchors), CMS redirect links, and pagination links
        if link.rstrip("/") == base_url.rstrip("/") or (
            parsed_link.netloc == base_parsed.netloc
            and parsed_link.path.rstrip("/") == base_path
            and parsed_link.query == base_parsed.query
        ):
            continue
        if "/cms/page/link/" in link.lower() or "pagination" in link.lower() or "page=" in link.lower():
            continue
        # Skip obvious old year folders (older than previous year, e.g. "Nabory w 2023 roku")
        if _is_old_year_folder(title):
            continue
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="Wrota / Podlaskie BIP",
                source_name=source.name,
            )
        )
    return items


def _parse_podlaskie(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    table = soup.select_one("table tbody")
    if not table:
        return items
    for tr in table.select("tr"):
        tds = tr.select("td")
        if len(tds) < 3:
            continue
        a = tds[0].select_one("a")
        if not a or not a.get("href"):
            continue
        strong = a.select_one("strong")
        title = normalize_whitespace((strong or a).get_text(" ", strip=True))
        link = urljoin(base_url, a["href"])
        if _is_nav_garbage(title, link):
            continue
        dept = normalize_whitespace(tds[1].get_text(" ", strip=True))
        deadline = normalize_whitespace(tds[2].get_text(" ", strip=True)).replace("Do:", "").strip()
        place = f"{source.name} - {dept}" if dept else source.name
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=place,
                system="Podlaskie.eu",
                source_name=source.name,
                deadline_hint=deadline or None,
            )
        )
    return items


def _parse_lavina(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    for li in soup.select(".cms_single_article"):
        a = li.select_one(".panel a")
        if not a or not a.get("href"):
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        link = urljoin(base_url, a["href"])
        if _is_nav_garbage(title, link):
            continue
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="Lavina BIP",
                source_name=source.name,
            )
        )
    return items


def _parse_joboffers(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    table = soup.select_one("table")
    if not table:
        return items
    for tr in table.select("tbody tr"):
        tds = tr.select("td")
        if not tds:
            continue
        a = tds[0].select_one("a")
        if not a or not a.get("href"):
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        link = urljoin(base_url, a["href"])
        if _is_nav_garbage(title, link):
            continue
        deadline = normalize_whitespace(tds[2].get_text(" ", strip=True)) if len(tds) > 2 else None
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="Table BIP",
                source_name=source.name,
                deadline_hint=deadline or None,
            )
        )
    return items


def _parse_pb(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    for article in soup.select("article.news-employee-article"):
        a = article.select_one("a[href]")
        heading = article.select_one("h3, h2, h4, .title")
        if not a or not a.get("href"):
            continue
        title = normalize_whitespace((heading or a).get_text(" ", strip=True))
        link = urljoin(base_url, a["href"])
        if _is_nav_garbage(title, link):
            continue
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="Politechnika Białostocka",
                source_name=source.name,
            )
        )
    return items


def _parse_ebip(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    for li in soup.select("li.list.line"):
        a = li.select_one("a")
        h3 = li.select_one("h3")
        if not a or not a.get("href"):
            continue
        title = normalize_whitespace((h3 or a).get_text(" ", strip=True))
        link = urljoin(base_url, a["href"])
        if _is_nav_garbage(title, link):
            continue
        date_el = li.select_one(".dataFloat")
        deadline = normalize_whitespace(date_el.get_text(" ", strip=True)) if date_el else None
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="e-BIP",
                source_name=source.name,
                deadline_hint=deadline or None,
            )
        )
    return items


def _parse_umb(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    container = soup.select_one(".tresc_podstrony")
    if not container:
        return items
    for a in container.select("a"):
        href = a.get("href")
        if not href:
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        if len(title) < 15:
            continue
        link = urljoin(base_url, href)
        if _is_nav_garbage(title, link):
            continue
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="UMB",
                source_name=source.name,
            )
        )
    return items


def _parse_naszabiblioteka(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    for a in soup.select("a"):
        href = a.get("href", "")
        if "/bip/rekrutacja/n," not in href:
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        if not title or "czytaj dalej" in title.lower():
            continue
        link = urljoin(base_url, href)
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="NaszaBiblioteka BIP",
                source_name=source.name,
            )
        )
    return items


def _parse_govpl(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    links = soup.select(".art-prev li a[href]") or soup.select("a.file-download[href]")
    for a in links:
        href = a.get("href", "").strip()
        if not href:
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        link = urljoin(base_url, href)
        if _is_nav_garbage(title, link):
            continue
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="gov.pl",
                source_name=source.name,
            )
        )
    return items


def extract_zus_filter_form(
    html: str,
    base_url: str,
    branch_name: str,
) -> tuple[str, dict[str, str]] | None:
    """Locate the ZUS eRecruiter branch filter form and return (action_url, form_data)."""
    soup = BeautifulSoup(html, "lxml")
    form = soup.select_one("form[action*='erecruiter']")
    if not form or not form.get("action"):
        return None
    action_url = urljoin(base_url, form["action"])
    form_data: dict[str, str] = {}
    for inp in form.select("input[name]"):
        if inp.get("type", "text").lower() in ("hidden", "text"):
            form_data[inp["name"]] = inp.get("value", "")
    for sel in form.select("select[name]"):
        selected = sel.select_one("option[selected]") or sel.select_one("option")
        if selected:
            form_data[sel["name"]] = selected.get("value", "")
    form_data["organizationUnitId"] = branch_name
    return action_url, form_data


def _parse_zus(soup: BeautifulSoup, source: SourceConfig, base_url: str) -> list[OfferStub]:
    items: list[OfferStub] = []
    for a in soup.select("a[href*='erecruiter-job-offers']"):
        href = a.get("href", "").strip()
        if not href or "?" in href:
            continue
        title = normalize_whitespace(a.get_text(" ", strip=True))
        if not title or len(title) < 4 or title in (">>", "<<", "| →", "← |"):
            continue
        link = urljoin(base_url, href)
        items.append(
            OfferStub(
                id=link,
                title=title,
                link=link,
                place=source.name,
                system="ZUS eRecruiter",
                source_name=source.name,
            )
        )
    return items


def extract_detail_text_and_attachments(html: str, page_url: str, max_text_chars: int = 9000) -> tuple[str, list[tuple[str, str]]]:
    """
    Returns (cleaned_page_text, list of (attachment_url, label)) from an offer detail page.
    Skips obvious blank form templates (kwestionariusz, oświadczenie, RODO).
    """
    soup = BeautifulSoup(html, "lxml")

    # Select main content area when available to avoid mega-menu/sidebar noise
    main_area = (
        soup.select_one(".erecruiter-job-offers-portlet")
        or soup.select_one(".zus-job-offers")
        or soup.select_one(".main-column")
        or soup.select_one(".main-col")
        or soup.select_one(".component-main-content")
        or soup.select_one(".component-page")
        or soup.select_one(".tresc_podstrony")
        or soup.select_one("main")
        or soup.select_one("#main")
        or soup.select_one("article")
        or soup.body
        or soup
    )

    # Collect attachment links BEFORE stripping tags.
    # Include dedicated BIP attachment blocks (e.g. bip.bialystok.pl renders .component-attachment
    # as a sibling outside .component-main-content).
    attachments: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    candidate_anchors = list(main_area.select("a[href]"))
    for extra_a in soup.select(".component-attachment a[href], .list-attachment a[href]"):
        if not extra_a.find_parent(["nav", "header", "footer", "aside"]):
            candidate_anchors.append(extra_a)

    for a in candidate_anchors:
        href = a.get("href", "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_url = urljoin(page_url, href)
        label = normalize_whitespace(a.get_text(" ", strip=True))
        combined = f"{full_url} {label}".lower()

        classes = a.get("class") or []
        is_doc_link = (
            full_url.lower().endswith((".pdf", ".docx"))
            or ".pdf?" in full_url.lower()
            or ".docx?" in full_url.lower()
            or "/attachment/" in full_url.lower()
            or "file-download" in classes
            or "piwik_download" in classes
            or "matomo_download" in classes
        )
        if not is_doc_link:
            continue
        # Only PDF and DOCX are supported cleanly (gov.pl /attachment/ URLs have MIME checked on download)
        lower_path = urlparse(full_url).path.lower()
        if not (
            lower_path.endswith(".pdf")
            or lower_path.endswith(".docx")
            or "pdf" in combined
            or "docx" in combined
            or "/attachment/" in lower_path
        ):
            continue
        # Skip blank candidate forms & GDPR notices
        if any(bad in combined for bad in BOILERPLATE_ATTACHMENT_KEYWORDS):
            continue
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)
        attachments.append((full_url, label or lower_path.rsplit("/", 1)[-1]))

    # Prioritize attachments whose filename/label sounds like the main announcement,
    # preferring readable DOCX ("do odczytu") over scanned PDFs ("skan").
    def _priority(item: tuple[str, str]) -> tuple[int, int]:
        u_low = item[0].lower()
        c = f"{u_low} {item[1].lower()}"
        main_rank = (
            0
            if any(k in c for k in ("oglosz", "ogłosz", "nabor", "nabór", "oferta", "zarzadzen", "zarządzen", "konkurs"))
            else 1
        )
        if u_low.endswith(".docx") or "do odczytu" in c:
            fmt_rank = 0
        elif u_low.endswith(".pdf") and "skan" not in c:
            fmt_rank = 1
        elif u_low.endswith(".pdf"):
            fmt_rank = 2
        else:
            fmt_rank = 3
        return (main_rank, fmt_rank)

    attachments.sort(key=_priority)

    # Clean text extraction
    for tag in main_area.select("script, style, noscript, iframe, svg"):
        tag.decompose()
    for tag in main_area.select("nav, header, footer, aside, [role='navigation'], .breadcrumb, .breadcrumbs, .pagination"):
        tag.decompose()

    text = main_area.get_text(separator="\n", strip=True)
    # Collapse excessive blank lines
    lines = [normalize_whitespace(line) for line in text.splitlines()]
    lines = [line for line in lines if line]
    cleaned = "\n".join(lines)
    if len(cleaned) > max_text_chars:
        cleaned = cleaned[:max_text_chars] + "\n...[skrócono]"

    return cleaned, attachments
