"""
Fetch a fixed list of Don't Starve Together pages from dontstarve.wiki.gg,
clean them to plain text, and save one .txt file per page.

Run from src/:
    pip install beautifulsoup4
    python fetch_dst_wiki.py

Output (in ./dst_corpus/):
    docs/<slug>.txt     one cleaned page per file: title first, then paragraphs separated by
                        blank lines; section headings are their own "## Heading" lines
    manifest.json       title, which wiki page was used, URL, revision ID, fetch time
    ATTRIBUTION.md      license credit for the wiki text (CC BY-SA 4.0)
    missing.txt         page titles the wiki didn't have (fix these in PAGES and re-run)

Rules:
- For each title, try "<Title>/DST" first (wiki.gg keeps DST-specific versions there),
  then "<Title>/Don't Starve Together", then "<Title>". The manifest records which one was used.
- Inside a page, tabs (tabbers and infobox tabs) keep only the DST tab when there is one;
  otherwise every tab is kept with its label, e.g. "[Reign of Giants]".
- Drops sections that are noise for Q&A: quotes, gallery, trivia, bugs, references, etc.,
  plus character examine quotes ("...", –Wilson) wherever they appear.
- Turns every table row into one line, so stats in infoboxes and tables survive.
- Pinned by revision ID: re-running fetches the latest revisions and overwrites the files.
"""

import json
from collections import Counter
import re
import ssl
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

try:
    import certifi  # python.org's Python on macOS doesn't use the system certificates
    SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CONTEXT = ssl.create_default_context()

API = "https://dontstarve.wiki.gg/api.php"
WIKI = "https://dontstarve.wiki.gg/wiki/"
OUT = Path("./dst_corpus")
BOILERPLATE_MIN_PAGES = 3
DELAY_SECONDS = 1.5  # be polite to the wiki
USER_AGENT = "dst-rag-portfolio/0.1 (personal learning project; one-off fetch)"

# Built from the question sheet's "Wiki pages needed" column.
# Wortox is left out on purpose: it's the "known to the model, missing from the corpus" decline test.
PAGES = [
    # Sanity
    "Sanity", "Night", "Day-Night Cycle", "Shadow Creatures", "Nightmare Fuel",
    # Food & cooking
    "Food", "Crock Pot", "Dishes", "Food Value", "Spoilage", "Ice Box", "Tent",
    "Meat", "Cooked Meat", "Meatballs", "Meaty Stew", "Pierogi", "Taffy", "Powdercake",
    # Seasons & temperature
    "Seasons", "Winter", "Freezing", "Overheating", "Thermal Stone", "Puffy Vest", "Beefalo Hat",
    # Beefalo
    "Beefalo", "Guides/Taming a Beefalo", "Beefalo Treats", "Forget-Me-Lots", "Birchnut",
    # Characters
    "Characters", "Wigfrid", "Wilson", "Wendy", "Willow", "Wolfgang", "Wickerbottom",
    # Bosses & mobs
    "Deerclops", "Bearger", "Antlion", "Moose/Goose", "Bee Queen", "Celestial Champion",
    "Lunar Island", "Spider", "Spider Queen", "Spider Den", "Tentacle", "Tallbird",
    # Gear
    "Battle Spear", "Battle Helm", "Ham Bat", "Spear", "Gold Nugget", "Pig King", "Pig",
    "Pig House", "Sewing Kit",
    # Guides (for open-ended questions)
    "Guides/Getting Started Guide", "Guides/Combatting Bosses",
]

DROP_SECTIONS = {
    "quotes", "gallery", "trivia", "bugs", "references", "see also", "mentions",
    "blueprint", "blueprints", "external links", "notes and references", "skins",
}
REMOVE_SELECTORS = [
    "script", "style", "sup.reference", "span.mw-editsection", ".mw-editsection",
    "#toc", ".toc", ".navbox", "table.navbox", ".thumb", "figure", ".gallery",
    "ul.gallery", ".mw-references-wrap", "ol.references", ".noprint", ".mw-empty-elt",
    ".audio", "audio",
]


def slug(title: str) -> str:
    """'Guides/Taming a Beefalo' -> 'Guides__Taming_a_Beefalo' (stable, filesystem-safe)."""
    s = title.replace("/", "__").replace(" ", "_")
    return re.sub(r"[^A-Za-z0-9_\-]", "", s)


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def api_parse(page: str) -> dict | None:
    """Return the API's 'parse' object, or None if the page doesn't exist."""
    params = {
        "action": "parse", "page": page, "prop": "text|revid|displaytitle",
        "redirects": "1", "disablelimitreport": "1", "format": "json", "formatversion": "2", "maxlag": "5",
    }
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30, context=SSL_CONTEXT) as resp:
        data = json.load(resp)
    time.sleep(DELAY_SECONDS)
    if "error" in data:
        if data["error"].get("code") == "missingtitle":
            return None
        raise RuntimeError(f"{page}: {data['error']}")
    return data["parse"]


# ---------- HTML -> text ----------

HEADING_LINE = re.compile(r"^(#{2,6}) (.+)$")


def is_heading(p: str) -> bool:
    return "\n" not in p and HEADING_LINE.match(p) is not None


def heading_level(p: str) -> int:
    return len(HEADING_LINE.match(p).group(1))


def heading_info(el: Tag) -> tuple[int, str] | None:
    """Return (level, text) if el is a heading (h2-h4, or MediaWiki's div.mw-heading wrapper)."""
    if el.name in ("h2", "h3", "h4"):
        return int(el.name[1]), clean_text(el.get_text(" "))
    if el.name == "div" and "mw-heading" in (el.get("class") or []):
        h = el.find(["h2", "h3", "h4"])
        if h:
            return int(h.name[1]), clean_text(h.get_text(" "))
    return None


TABLE_ROWS_PER_CHUNK = 20
TABLE_CHARS_PER_CHUNK = 3000  # ~750 tokens


def is_hits_to_kill_table(table: Tag) -> bool:
    """The 'how many hits does each weapon need' tables: rows of bare numbers, useless as text."""
    for tr in table.find_all("tr"):
        first = tr.find(["th", "td"])
        if first is not None and clean_text(first.get_text(" ")).lower() in ("weapon", "weapons"):
            return True
    return False


def dedupe_repeat(s: str) -> str:
    """'Twigs Twigs' -> 'Twigs' (an icon's name followed by the same name as text)."""
    return re.sub(r"\b([A-Z][\w'\-]*(?: [\w'\-]+){0,3}) \1\b", r"\1", s)


def table_to_lines(table: Tag) -> list[str]:
    classes = table.get("class") or []
    rows = table.find_all("tr")
    lines = []
    is_infobox = any("infobox" in c for c in classes)
    header = None
    pending_sub: list[int] = []
    carry: dict[int, list] = {}  # column -> [text, rows still covered] for cells with rowspan
    for tr in rows:
        cells = tr.find_all(["th", "td"], recursive=False)
        texts = [dedupe_repeat(clean_text(c.get_text(" "))) for c in cells]
        if header is not None and not all(c.name == "th" for c in cells):
            # rebuild the full row: cells merged down from rows above (rowspan) fill their columns
            full, col = [], 0
            pending = list(zip(cells, texts))
            idx = 0
            while idx < len(pending) or col in carry:
                if col in carry:
                    full.append(carry[col][0])
                    carry[col][1] -= 1
                    if carry[col][1] <= 0:
                        del carry[col]
                    col += 1
                    continue
                c, t = pending[idx]
                idx += 1
                span = int(c.get("colspan", 1) or 1)
                down = int(c.get("rowspan", 1) or 1)
                for _ in range(span):
                    if down > 1:
                        carry[col] = [t, down - 1]
                    full.append(t)
                    col += 1
            texts = full
        if not any(texts):
            continue
        if is_infobox or (len(cells) == 2 and cells[0].name == "th" and cells[1].name == "td"):
            # label/value row
            if len(texts) == 2 and texts[0] and texts[1]:
                lines.append(f"{texts[0]}: {texts[1]}")
            else:
                lines.append(" | ".join(t for t in texts if t))
            continue
        if all(c.name == "th" for c in cells):
            if header is None:
                # expand merged header cells: colspan=2 "Recipe" covers two columns
                header, sub_slots = [], []
                for c, t in zip(cells, texts):
                    span = int(c.get("colspan", 1) or 1)
                    for _ in range(span):
                        if span > 1 or int(c.get("rowspan", 1) or 1) == 1:
                            sub_slots.append(len(header))  # a second header row may fill these
                        header.append(t)
                pending_sub = sub_slots if any(int(c.get("colspan", 1) or 1) > 1 for c in cells) else []
                continue
            if pending_sub:
                # second header row ("Ingredients", "Notes") names the columns under a merged cell
                for slot, t in zip(pending_sub, texts):
                    header[slot] = f"{header[slot]} {t}".strip() if header[slot] and header[slot] != t else t
                pending_sub = []
                continue
        if header and len(header) == len(texts):
            lines.append("; ".join(f"{h}: {v}" if h else v for h, v in zip(header, texts) if v))
        else:
            lines.append(" | ".join(t for t in texts if t))
    return lines


def is_dst_label(label: str) -> bool:
    l = label.lower()
    return "together" in l or re.search(r"\bdst\b", l) is not None


def source_to_label(source: str) -> str:
    """'attack_period' / 'attackPeriod' -> 'Attack period' (used when the label is only an icon)."""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", source).replace("_", " ").replace("-", " ").strip()
    return s[:1].upper() + s[1:].lower() if s else ""


def pi_items(container: Tag) -> list[str]:
    lines = []
    for item in container.find_all(class_="pi-data"):
        label = item.find(class_="pi-data-label")
        value = item.find(class_="pi-data-value")
        if not value:
            continue
        label_text = clean_text(label.get_text(" ")) if label else ""
        if not label_text:
            label_text = source_to_label(item.get("data-source") or "")
        value_text = clean_text(value.get_text(" "))
        lines.append(f"{label_text}: {value_text}" if label_text else value_text)
    return lines


def label_for(cell: Tag) -> str:
    """Text of a label cell, or its data-source name when the label is only an icon."""
    text = clean_text(cell.get_text(" "))
    return text or source_to_label(cell.get("data-source") or "")


def pi_horizontal_lines(container: Tag) -> list[str]:
    """Infobox rows laid out as a row of labels over a row of values, e.g. a food's
    Hunger / Health / Sanity icons above '25 20 15'. Pairs each value with its label."""
    lines = []
    for table in container.select("table.pi-horizontal-group"):
        labels = [label_for(th) for th in table.select("th.pi-horizontal-group-item, thead th")]
        values = [clean_text(td.get_text(" ")) for td in table.select("td.pi-horizontal-group-item, tbody td")]
        caption = table.find("caption")
        pairs = [f"{l}: {v}" if l else v for l, v in zip(labels, values) if v]
        if pairs:
            prefix = f"{clean_text(caption.get_text(' '))}: " if caption and clean_text(caption.get_text(" ")) else ""
            lines.append(prefix + "; ".join(pairs))
        table.decompose()
    for group in container.select("section.pi-smart-group"):
        labels = [label_for(h) for h in group.select(".pi-smart-data-label")]
        values = [clean_text(v.get_text(" ")) for v in group.select(".pi-smart-data-value")]
        pairs = [f"{l}: {v}" if l else v for l, v in zip(labels, values) if v]
        if pairs:
            lines.append("; ".join(pairs))
        group.decompose()
    return lines


def portable_infobox_lines(aside: Tag) -> list[str]:
    lines = []
    title = aside.find(class_="pi-title")
    if title:
        lines.append(clean_text(title.get_text(" ")))
    lines.extend(pi_horizontal_lines(aside))
    # Infoboxes can have their own tabs (e.g. one per game). Keep the DST tab if there is one,
    # otherwise keep every tab with its label so values from different games aren't mixed up.
    tabs = aside.select(".pi-section-tab")
    contents = aside.select(".pi-section-content")
    if tabs and contents:
        labels = {t.get("data-ref"): clean_text(t.get_text(" ")) for t in tabs}
        dst = [c for c in contents if is_dst_label(labels.get(c.get("data-ref"), ""))]
        for c in (dst or contents):
            label = labels.get(c.get("data-ref"), "")
            items = pi_items(c)
            if items and not dst and label:
                lines.append(f"[{label}]")
            lines.extend(items)
        for c in contents:
            c.decompose()  # so the other tabs' values aren't picked up below
    lines.extend(pi_items(aside))
    return lines


TABBER_PANEL_CLASSES = ("tabbertab", "tabber__panel", "wds-tab__content")
TAB_LABEL_ATTRS = ("data-mw-tabber-title", "data-title", "data-tabber-title", "title")


def tabber_panels(tabber: Tag) -> list[tuple[str, Tag]]:
    panels = []
    for el in tabber.find_all(True):
        classes = el.get("class") or []
        if any(c in TABBER_PANEL_CLASSES for c in classes):
            label = next((el.get(a) for a in TAB_LABEL_ATTRS if el.get(a)), "")
            panels.append((clean_text(label), el))
    return panels


# Character examine quotes ("–Wilson", "–Woodie, when examining a Beefalo") are noise for Q&A.
QUOTE_LINE = re.compile(r"^\s*[–—]\s*[A-Z][\w\-' ]{1,30}(,.*)?$")  # en/em dash only: "- " is a list item


def is_quote_noise(text: str) -> bool:
    if text.startswith("You may be looking for") or "This article may contain" in text:
        return True
    if len(text) < 120 and ("Main article:" in text or "See also:" in text):
        return True
    if QUOTE_LINE.match(text) or "when examining" in text:
        return True
    t = text.strip()
    return len(t) < 200 and t[:1] in "“\"" and t[-1:] in "”\""


def html_to_paragraphs(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find(class_="mw-parser-output") or soup
    for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()  # e.g. MediaWiki's hidden "NewPP limit report"
    for sel in REMOVE_SELECTORS:
        for el in root.select(sel):
            el.decompose()
    for h in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        for img in h.find_all("img"):
            img.decompose()
    # Icons carry meaning here (recipe ingredients, infobox labels like Health/Damage),
    # so replace each image with its name instead of dropping it.
    for img in root.find_all("img"):
        parent_a = img.find_parent("a")
        name = (parent_a.get("title") if parent_a and parent_a.get("title") else img.get("alt")) or ""
        if not name.strip():
            # last resort: the file name, e.g. ".../thumb/Hunger.png/32px-Hunger.png" -> "Hunger"
            src = img.get("data-src") or img.get("src") or ""
            name = urllib.parse.unquote(src.split("?")[0].rstrip("/").split("/")[-1])
            name = re.sub(r"^\d+px-", "", name).replace("_", " ")
        name = re.sub(r"\.(png|gif|jpe?g|webp|svg)$", "", name.strip(), flags=re.I)
        if not name or re.search(r"button|variant|portrait|filter", name, re.I):
            img.decompose()
        else:
            img.replace_with(f" {name} ")

    paragraphs: list[str] = []
    state = {"skip": False, "heading": None}

    def emit(text: str):
        text = text.strip()
        if not text or state["skip"]:
            return
        if state["heading"]:
            text = f"{state['heading']}\n{text}"  # keep heading attached to its first paragraph
            state["heading"] = None
        paragraphs.append(text)

    def walk(el):
        for child in el.children:
            if isinstance(child, NavigableString):
                t = clean_text(str(child))
                if t and child.parent is root:
                    emit(t)
                continue
            if not isinstance(child, Tag):
                continue
            h = heading_info(child)
            if h:
                level, text = h
                if level == 2:
                    t = text.lower()
                    state["skip"] = t in DROP_SECTIONS or any(t.startswith(d) for d in DROP_SECTIONS)
                elif state["skip"]:
                    continue
                if not state["skip"] and text:
                    paragraphs.append(f"{'#' * level} {text}")
                state["heading"] = None
                continue
            if state["skip"]:
                continue
            name = child.name
            classes = child.get("class") or []
            if any("tabber" in c and "__" not in c for c in classes):
                panels = tabber_panels(child)
                dst = [(l, p) for l, p in panels if is_dst_label(l)]
                for label, panel in (dst or panels):
                    if label and not dst:
                        state["heading"] = f"[{label}]"
                    walk(panel)
                if not panels:
                    walk(child)
                continue
            if name == "p":
                emit(clean_text(child.get_text(" ")))
            elif name in ("ul", "ol"):
                items = [clean_text(li.get_text(" ")) for li in child.find_all("li", recursive=False)]
                emit("\n".join(f"- {i}" for i in items if i))
            elif name == "dl":
                emit(clean_text(child.get_text(" ")))
            elif name == "table":
                if is_hits_to_kill_table(child):
                    continue
                lines = table_to_lines(child)
                groups, cur = [], []
                for line in lines:
                    if cur and (len(cur) >= TABLE_ROWS_PER_CHUNK or sum(map(len, cur)) + len(line) > TABLE_CHARS_PER_CHUNK):
                        groups.append(cur); cur = []
                    cur.append(line)
                if cur:
                    groups.append(cur)
                for group in groups:
                    emit("\n".join(group))
            elif name == "aside" and any("portable-infobox" in c for c in classes):
                emit("\n".join(portable_infobox_lines(child)))
            elif name in ("div", "section", "span", "center", "blockquote"):
                walk(child)
            # anything else (images, etc.) is dropped

    walk(root)

    # Drop character examine quotes. They appear as "quote" + "–Name" pairs at the top of pages,
    # sometimes in one paragraph, sometimes split across two.
    kept = []
    for i, p in enumerate(paragraphs):
        if is_heading(p):
            kept.append(p)
            continue
        lines = [l for l in p.split("\n") if not is_quote_noise(l)]
        p = "\n".join(lines).strip()
        nxt = paragraphs[i + 1] if i + 1 < len(paragraphs) else ""
        if not p:
            continue
        if len(p) < 200 and nxt and QUOTE_LINE.match(nxt.split("\n")[0]):
            continue  # this paragraph is the quote whose attribution comes next
        if len(p) < 200 and re.search(r"[–—]\s*[A-Z][\w\-' ]{1,30}(,[^.]*)?$", p):
            continue  # quote and "–Name" in one paragraph
        kept.append(p)

    # drop duplicates (tabbers can repeat content) while keeping order
    seen, out = set(), []
    for p in kept:
        if is_heading(p):
            out.append(p)
        elif p not in seen:
            seen.add(p)
            out.append(p)
    # drop headings whose section ended up empty (next item is a heading of the same or higher level)
    final = []
    for i, p in enumerate(out):
        if is_heading(p):
            nxt = next((q for q in out[i + 1:]), None)
            if nxt is None or (is_heading(nxt) and heading_level(nxt) <= heading_level(p)):
                continue
        final.append(p)
    return final


# ---------- main ----------

def fetch_one(title: str) -> dict | None:
    # wiki.gg uses "<Title>/DST" (e.g. Pig/DST, Pig King/DST). The old Fandom wiki used
    # "<Title>/Don't Starve Together"; it's tried second in case some pages kept that name.
    for candidate in (f"{title}/DST", f"{title}/Don't Starve Together", title):
        parsed = api_parse(candidate)
        if parsed is None:
            continue
        resolved = parsed["title"]
        if candidate == title and resolved != title and "/" not in resolved:
            # e.g. "Spoilage" redirects to "Food": use "Food/DST" if it exists
            for dst in (f"{resolved}/DST", f"{resolved}/Don't Starve Together"):
                dst_parsed = api_parse(dst)
                if dst_parsed is not None:
                    return {"requested": title, "used": dst_parsed["title"], "parse": dst_parsed}
        return {"requested": title, "used": resolved, "parse": parsed}
    return None


def main():
    docs = OUT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    for old in docs.glob("*.txt"):  # start clean so pages dropped from PAGES don't linger
        old.unlink()
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest, missing, seen_pages, pages = [], [], set(), []

    for i, title in enumerate(PAGES, 1):
        print(f"[{i}/{len(PAGES)}] {title} ... ", end="", flush=True)
        result = fetch_one(title)
        if result is None:
            print("MISSING")
            missing.append(title)
            continue
        used = result["used"]
        if used in seen_pages:
            print(f"duplicate of {used}, skipped")
            continue
        seen_pages.add(used)

        paragraphs = html_to_paragraphs(result["parse"]["text"])
        display = title if used.endswith(("/DST", "/Don't Starve Together")) else used
        filename = slug(used) + ".txt"
        pages.append((filename, display, paragraphs))

        manifest.append({
            "doc_id": slug(used),
            "file": f"docs/{filename}",
            "requested_title": title,
            "wiki_page": used,
            "url": WIKI + urllib.parse.quote(used.replace(" ", "_")),
            "revid": result["parse"]["revid"],
            "fetched_at": fetched_at,
        })
        print(f"ok ({used}, rev {result['parse']['revid']})")

    # Boilerplate (recipe galleries, guide link lists) repeats across pages; drop any paragraph
    # that appears on BOILERPLATE_MIN_PAGES or more pages.
    counts = Counter(p for _, _, paras in pages for p in set(paras) if not is_heading(p))
    boilerplate = {p for p, c in counts.items() if c >= BOILERPLATE_MIN_PAGES}
    chars = {}
    for filename, display, paras in pages:
        kept = [p for p in paras if p not in boilerplate]
        body = f"{display} (Don't Starve Together)\n\n" + "\n\n".join(kept) + "\n"
        (docs / filename).write_text(body, encoding="utf-8")
        chars[filename] = len(body)
    for m in manifest:
        m["chars"] = chars[Path(m["file"]).name]
    print(f"\nRemoved {len(boilerplate)} boilerplate paragraphs repeated on {BOILERPLATE_MIN_PAGES}+ pages")

    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (OUT / "missing.txt").write_text("\n".join(missing) + ("\n" if missing else ""), encoding="utf-8")

    lines = [
        "# Attribution",
        "",
        "Text in `docs/` is adapted from the Don't Starve Wiki (https://dontstarve.wiki.gg),",
        "licensed under Creative Commons Attribution-ShareAlike 4.0",
        "(https://creativecommons.org/licenses/by-sa/4.0/). It was converted to plain text and",
        "sections such as quotes and galleries were removed. This adapted text is released",
        "under the same license.",
        "",
        f"Fetched: {fetched_at}",
        "",
        "| Page | Revision | URL |",
        "|---|---|---|",
    ]
    for m in manifest:
        lines.append(f"| {m['wiki_page']} | {m['revid']} | {m['url']}?oldid={m['revid']} |")
    (OUT / "ATTRIBUTION.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"\nSaved {len(manifest)} pages to {docs}")
    if missing:
        print(f"{len(missing)} titles not found (see {OUT/'missing.txt'}): {', '.join(missing)}")


if __name__ == "__main__":
    main()
