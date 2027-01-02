#! /usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TXT Browser - Lightweight Touch Web & Reader Browser for the 240x320 TXT display.

Features:
- Cleans modern HTML pages (strips scripts/styles/banners) into fast, readable HTML
- Automatically renders RSS/Atom feeds cleanly (e.g. Tagesschau, Heise)
- Built-in web search via DuckDuckGo Lite when entering search terms
- Clickable links, Back/Forward history, Home start page, editable bookmarks
- Optional inline image loading (resized on the fly to fit 240px width)
- Smooth touch scrolling (QScroller Fps30) + works with TouchKeyboard
"""

import html
import io
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from PyQt5.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPixmap, QTextDocument
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScroller,
    QScrollerProperties,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from TouchStyle import TouchApplication, TouchWindow
from touch_keyboard import TouchKeyboard

APP_DIR = os.path.dirname(os.path.realpath(__file__))
BOOKMARKS_FILE = os.path.join(APP_DIR, "bookmarks.json")
USER_AGENT = "Mozilla/5.0 (X11; Linux armv7l) TXTBrowser/1.0"

DEFAULT_BOOKMARKS = [
    {"title": "Wikipedia (DE)", "url": "https://de.m.wikipedia.org/wiki/Wikipedia:Hauptseite"},
    {"title": "Heise News", "url": "https://www.heise.de/rss/heise-top-atom.xml"},
    {"title": "TXT WebGUI (Lokal)", "url": "http://127.0.0.1/"},
    {"title": "Example.com", "url": "https://example.com/"},
]


# ---------------------------------------------------------------------------
# Lightweight HTML Sanitizer & Reader Converter
# ---------------------------------------------------------------------------
SKIP_TAGS = {
    "script", "style", "noscript", "svg", "canvas", "iframe",
    "object", "embed", "template", "head", "nav", "footer", "aside",
}
ALLOWED_TAGS = {
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "br", "hr", "div", "section", "article", "main",
    "b", "strong", "i", "em", "u", "code", "pre", "blockquote",
    "ul", "ol", "li", "a", "img", "table", "tr", "td", "th",
}


class ReaderHTMLCleaner(HTMLParser):
    def __init__(self, base_url, allow_images=False):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.allow_images = allow_images
        self.title = ""
        self._in_title = False
        self._skip_depth = 0
        self._out = []
        self.image_urls = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
            return
        if tag in SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if tag not in ALLOWED_TAGS:
            return

        attr_map = dict(attrs)
        if tag == "a":
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith(("javascript:", "mailto:", "tel:")):
                abs_url = urllib.parse.urljoin(self.base_url, href)
                self._out.append(f'<a href="{html.escape(abs_url, quote=True)}">')
            else:
                self._out.append("<span>")
        elif tag == "img":
            if self.allow_images and len(self.image_urls) < 10:
                src = (attr_map.get("src") or attr_map.get("data-src") or "").strip()
                if src and not src.startswith("data:"):
                    abs_url = urllib.parse.urljoin(self.base_url, src)
                    low = abs_url.lower().split("?", 1)[0]
                    if not low.endswith(".svg"):
                        if abs_url not in self.image_urls:
                            self.image_urls.append(abs_url)
                        self._out.append(f'<br><img src="{html.escape(abs_url, quote=True)}"><br>')
        elif tag in ("br", "hr"):
            self._out.append(f"<{tag}>")
        elif tag in ("div", "section", "article", "main"):
            self._out.append("<div>")
        else:
            self._out.append(f"<{tag}>")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
            return
        if tag in SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if tag in ALLOWED_TAGS and tag not in ("br", "hr", "img"):
            if tag in ("div", "section", "article", "main"):
                self._out.append("</div>")
            else:
                self._out.append(f"</{tag}>")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip_depth > 0:
            return
        text = re.sub(r"\s+", " ", data)
        if text.strip():
            self._out.append(html.escape(text))

    def get_html(self):
        return "".join(self._out)


def _try_parse_feed(raw_bytes, url):
    """Render RSS 2.0 or Atom XML feeds into clean readable HTML."""
    head = raw_bytes[:512].lstrip()
    if not (head.startswith(b"<?xml") or b"<rss" in head or b"<feed" in head):
        return None
    try:
        root = ET.fromstring(raw_bytes)
    except Exception:
        return None

    tag_low = root.tag.lower()
    items_html = []
    feed_title = url

    if "rss" in tag_low or root.find("channel") is not None:
        ch = root.find("channel")
        if ch is None:
            return None
        t = ch.findtext("title")
        if t:
            feed_title = t.strip()
        for item in ch.findall("item")[:25]:
            it_title = (item.findtext("title") or "Artikel").strip()
            it_link = (item.findtext("link") or "").strip()
            it_desc = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
            if len(it_desc) > 220:
                it_desc = it_desc[:217] + "…"
            link_html = (
                f'<a href="{html.escape(it_link, quote=True)}"><b>{html.escape(it_title)}</b></a>'
                if it_link else f"<b>{html.escape(it_title)}</b>"
            )
            items_html.append(f"<p>{link_html}<br><small>{html.escape(it_desc)}</small></p><hr>")
    elif "feed" in tag_low:
        ns = ""
        if root.tag.startswith("{"):
            ns = root.tag[: root.tag.find("}") + 1]
        t = root.findtext(ns + "title")
        if t:
            feed_title = t.strip()
        for entry in root.findall(ns + "entry")[:25]:
            it_title = (entry.findtext(ns + "title") or "Eintrag").strip()
            link_el = entry.find(ns + "link")
            it_link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            it_desc = re.sub(r"<[^>]+>", "", entry.findtext(ns + "summary") or "").strip()
            if len(it_desc) > 220:
                it_desc = it_desc[:217] + "…"
            link_html = (
                f'<a href="{html.escape(it_link, quote=True)}"><b>{html.escape(it_title)}</b></a>'
                if it_link else f"<b>{html.escape(it_title)}</b>"
            )
            items_html.append(f"<p>{link_html}<br><small>{html.escape(it_desc)}</small></p><hr>")
    else:
        return None

    body = f"<h3>{html.escape(feed_title)}</h3>" + "".join(items_html)
    return feed_title, body


# ---------------------------------------------------------------------------
# Background Page Loader Thread
# ---------------------------------------------------------------------------
class PageLoaderThread(QThread):
    loaded = pyqtSignal(str, str, str, dict)  # final_url, title, html_body, images_dict
    failed = pyqtSignal(str, str)             # url, error_msg

    def __init__(self, url, allow_images=False):
        super().__init__()
        self.url = url
        self.allow_images = allow_images

    def run(self):
        ctx = ssl.create_default_context()
        req = urllib.request.Request(
            self.url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "de,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=12, context=ctx) as resp:
                final_url = resp.geturl()
                ctype = (resp.headers.get("Content-Type") or "").lower()
                raw = resp.read(512 * 1024)  # cap at 512 KB for fast TXT rendering
        except Exception as exc:
            self.failed.emit(self.url, str(exc))
            return

        # 1. Direct image URL
        if ctype.startswith("image/"):
            img = self._decode_image(raw)
            imgs = {final_url: img} if img is not None else {}
            body = f'<p><img src="{html.escape(final_url, quote=True)}"></p>'
            self.loaded.emit(final_url, os.path.basename(final_url) or final_url, body, imgs)
            return

        # 2. RSS / Atom feed
        feed_res = _try_parse_feed(raw, final_url)
        if feed_res is not None:
            title, body = feed_res
            self.loaded.emit(final_url, title, body, {})
            return

        # 3. Plain text
        charset = "utf-8"
        m = re.search(r"charset=([\w-]+)", ctype)
        if m:
            charset = m.group(1)
        try:
            text = raw.decode(charset, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")

        if ctype.startswith("text/plain"):
            body = f"<pre>{html.escape(text)}</pre>"
            self.loaded.emit(final_url, final_url, body, {})
            return

        # 4. HTML -> Clean reader HTML
        cleaner = ReaderHTMLCleaner(final_url, allow_images=self.allow_images)
        try:
            cleaner.feed(text)
            cleaner.close()
        except Exception:
            pass

        title = cleaner.title.strip() or final_url
        body = cleaner.get_html()
        if not body.strip():
            body = "<p><i>(Diese Seite enthält keinen lesbaren Text oder benötigt JavaScript.)</i></p>"

        images = {}
        if self.allow_images and cleaner.image_urls:
            for img_url in cleaner.image_urls:
                if self.isInterruptionRequested():
                    break
                try:
                    ireq = urllib.request.Request(img_url, headers={"User-Agent": USER_AGENT})
                    with urllib.request.urlopen(ireq, timeout=4, context=ctx) as iresp:
                        iraw = iresp.read(256 * 1024)
                    qimg = self._decode_image(iraw)
                    if qimg is not None:
                        images[img_url] = qimg
                except Exception:
                    pass

        self.loaded.emit(final_url, title, body, images)

    def _decode_image(self, raw_bytes):
        img = QImage.fromData(raw_bytes)
        if img.isNull():
            try:
                from PIL import Image
                pil = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                if pil.width > 212:
                    nh = max(1, int(pil.height * (212.0 / pil.width)))
                    pil = pil.resize((212, nh))
                buf = io.BytesIO()
                pil.save(buf, format="PNG")
                img = QImage.fromData(buf.getvalue())
            except Exception:
                return None
        if img.isNull():
            return None
        # Skip tiny 1x1 tracking pixels / tiny icons
        if img.width() < 20 or img.height() < 20:
            return None
        if img.width() > 212:
            img = img.scaledToWidth(212, Qt.SmoothTransformation)
        return img


# ---------------------------------------------------------------------------
# Custom QTextBrowser that serves in-memory fetched images
# ---------------------------------------------------------------------------
class TxtTextBrowser(QTextBrowser):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._images = {}
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)

    def set_image_cache(self, images):
        self._images = images or {}
        doc = self.document()
        for url_str, qimg in self._images.items():
            doc.addResource(QTextDocument.ImageResource, QUrl(url_str), qimg)

    def loadResource(self, res_type, url):
        if res_type == QTextDocument.ImageResource:
            key = url.toString()
            if key in self._images:
                return self._images[key]
        return super().loadResource(res_type, url)


# ---------------------------------------------------------------------------
# Main Browser Window
# ---------------------------------------------------------------------------
class BrowserWindow(TouchWindow):
    FONT_SIZES = [11, 13, 16]

    def __init__(self):
        super().__init__("Browser")
        self.history = []
        self.history_idx = -1
        self.current_url = "about:home"
        self.current_title = "Startseite"
        self.allow_images = True
        self.font_size_idx = 1
        self.loader = None
        self.bookmarks = self._load_bookmarks()

        self._setup_menu()
        self._setup_ui()
        self.show_home()

    def _load_bookmarks(self):
        try:
            with open(BOOKMARKS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
        return list(DEFAULT_BOOKMARKS)

    def _save_bookmarks(self):
        try:
            with open(BOOKMARKS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.bookmarks, f, indent=2)
        except Exception:
            pass

    def _setup_menu(self):
        menu = self.addMenu()

        act_home = menu.addAction("Startseite")
        act_home.triggered.connect(self.show_home)

        self.act_images = menu.addAction("Bilder: AN")
        self.act_images.triggered.connect(self._toggle_images)

        self.act_font = menu.addAction("Schriftgröße: Mittel")
        self.act_font.triggered.connect(self._cycle_font_size)

        act_bm = menu.addAction("Lesezeichen speichern")
        act_bm.triggered.connect(self._add_current_bookmark)

        act_reload = menu.addAction("Neu laden")
        act_reload.triggered.connect(self.reload_page)

    def _setup_ui(self):
        root = QWidget()
        vbox = QVBoxLayout(root)
        vbox.setContentsMargins(3, 2, 3, 3)
        vbox.setSpacing(3)

        # Navigation + URL bar
        nav = QHBoxLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        nav.setSpacing(2)

        btn_style = (
            "QPushButton { font-size: 13px; font-weight: bold; padding: 0px;"
            " min-width: 26px; max-width: 26px; min-height: 28px; max-height: 28px; }"
        )
        self.btn_back = QPushButton("<")
        self.btn_back.setStyleSheet(btn_style)
        self.btn_back.clicked.connect(self.go_back)
        nav.addWidget(self.btn_back)

        self.btn_fwd = QPushButton(">")
        self.btn_fwd.setStyleSheet(btn_style)
        self.btn_fwd.clicked.connect(self.go_forward)
        nav.addWidget(self.btn_fwd)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Suche / URL...")
        self.url_edit.setFixedHeight(30)
        self.url_edit.setStyleSheet(
            "QLineEdit {"
            "  background-color: #ffffff;"
            "  color: #111111;"
            "  border: 2px solid #fcce04;"
            "  border-radius: 4px;"
            "  font-size: 13px;"
            "  padding: 1px 4px;"
            "}"
        )
        self.url_edit.returnPressed.connect(self._on_url_entered)
        nav.addWidget(self.url_edit, 1)

        self.btn_go = QPushButton("Go")
        self.btn_go.setStyleSheet(
            "QPushButton { font-size: 12px; font-weight: bold; padding: 0px;"
            " background-color: #2b8a3e; color: white; border-radius: 4px;"
            " min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px; }"
        )
        self.btn_go.clicked.connect(self._on_url_entered)
        nav.addWidget(self.btn_go)

        vbox.addLayout(nav)

        # Status bar line
        self.status_lbl = QLabel("Bereit")
        self.status_lbl.setStyleSheet("QLabel { font-size: 10px; color: #fcce04; }")
        self.status_lbl.setFixedHeight(14)
        vbox.addWidget(self.status_lbl)

        # Main HTML Reader View
        self.view = TxtTextBrowser()
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.view.setStyleSheet(
            "QTextBrowser {"
            "  background-color: #f8f9fa;"
            "  color: #1a1d21;"
            "  border: 1px solid #495057;"
            "  border-radius: 5px;"
            "  padding: 4px;"
            "}"
        )
        self.view.anchorClicked.connect(self._on_link_clicked)
        self._apply_font_size()

        # Touch scrolling (capped at Fps30 for smooth CPU usage on TXT)
        QScroller.grabGesture(self.view.viewport(), QScroller.LeftMouseButtonGesture)
        scroller = QScroller.scroller(self.view.viewport())
        props = scroller.scrollerProperties()
        props.setScrollMetric(QScrollerProperties.FrameRate, QScrollerProperties.Fps30)
        scroller.setScrollerProperties(props)

        vbox.addWidget(self.view, 1)
        self.setCentralWidget(root)

    def _apply_font_size(self):
        sz = self.FONT_SIZES[self.font_size_idx]
        f = QFont("Sans")
        f.setPixelSize(sz)
        self.view.setFont(f)
        names = ["Klein", "Mittel", "Groß"]
        self.act_font.setText(f"Schriftgröße: {names[self.font_size_idx]}")

    def _cycle_font_size(self):
        self.font_size_idx = (self.font_size_idx + 1) % len(self.FONT_SIZES)
        self._apply_font_size()

    def _toggle_images(self):
        self.allow_images = not self.allow_images
        self.act_images.setText("Bilder: AN" if self.allow_images else "Bilder: AUS")
        if self.current_url != "about:home":
            self.reload_page()

    def _add_current_bookmark(self):
        if self.current_url == "about:home":
            return
        if not any(b["url"] == self.current_url for b in self.bookmarks):
            self.bookmarks.append({
                "title": self.current_title[:28] or self.current_url,
                "url": self.current_url,
            })
            self._save_bookmarks()
            self.status_lbl.setText("Lesezeichen gespeichert!")

    def _update_nav_buttons(self):
        self.btn_back.setEnabled(self.history_idx > 0)
        self.btn_fwd.setEnabled(self.history_idx < len(self.history) - 1)

    def show_home(self):
        self._cancel_loader()
        self.current_url = "about:home"
        self.current_title = "Startseite"
        self.url_edit.setText("")
        self.status_lbl.setText("Startseite · Tippe oben für URL oder Suche")

        if self.history_idx < 0 or self.history[self.history_idx] != "about:home":
            self.history = self.history[: self.history_idx + 1]
            self.history.append("about:home")
            self.history_idx = len(self.history) - 1
        self._update_nav_buttons()

        bm_rows = []
        for idx, b in enumerate(self.bookmarks):
            t = html.escape(b.get("title", b.get("url", "")))
            u = html.escape(b.get("url", ""), quote=True)
            bm_rows.append(
                f'<p style="margin:6px 0;">&bull; <a href="{u}"><b>{t}</b></a>'
                f' &nbsp;<a href="about:delbm:{idx}" style="color:#c92a2a;">[x]</a></p>'
            )

        page_html = (
            "<h3 style='color:#1864ab;margin-top:2px;'>TXT Browser</h3>"
            "<p style='margin:6px 0;'>"
            "<a href='about:search' style='background-color:#228be6;color:white;text-decoration:none;'>"
            "&nbsp;<b>Web-Suche starten</b>&nbsp;</a></p>"
            "<p style='color:#495057;font-size:11px;'>Oder tippe oben ins weiße Feld eine Adresse oder ein Suchwort ein.</p>"
            "<hr>"
            "<h4 style='margin:4px 0;'>Lesezeichen</h4>"
            + "".join(bm_rows)
        )
        self.view.set_image_cache({})
        self.view.setHtml(page_html)

    def _normalize_input(self, text):
        text = text.strip()
        if not text:
            return "about:home"
        if text.startswith("about:"):
            return text
        if " " not in text and ("." in text or ":" in text or text.startswith("localhost")):
            if not text.startswith(("http://", "https://")):
                return "https://" + text if not text.startswith(("127.", "192.168.", "10.", "localhost")) else "http://" + text
            return text
        # Treat as web search via DuckDuckGo Lite
        q = urllib.parse.quote_plus(text)
        return f"https://lite.duckduckgo.com/lite/?q={q}"

    def _on_url_entered(self):
        target = self._normalize_input(self.url_edit.text())
        if target == "about:home":
            self.show_home()
        else:
            self.navigate(target)

    def _on_link_clicked(self, qurl):
        url = qurl.toString()
        if url.startswith("about:delbm:"):
            try:
                idx = int(url.split(":")[-1])
                if 0 <= idx < len(self.bookmarks):
                    self.bookmarks.pop(idx)
                    self._save_bookmarks()
                    self.show_home()
            except Exception:
                pass
            return
        if url == "about:home":
            self.show_home()
            return
        if url == "about:search":
            kb = TouchKeyboard(self)
            kb.set_text("")
            kb.exec_()
            query = kb.text().strip()
            if query:
                self.url_edit.setText(query)
                self.navigate(self._normalize_input(query))
            return
        self.navigate(url)

    def navigate(self, url, add_history=True):
        self._cancel_loader()
        self.current_url = url
        self.url_edit.setText(url)
        self.status_lbl.setText("Lade…")

        if add_history:
            self.history = self.history[: self.history_idx + 1]
            self.history.append(url)
            self.history_idx = len(self.history) - 1
        self._update_nav_buttons()

        self.loader = PageLoaderThread(url, allow_images=self.allow_images)
        self.loader.loaded.connect(self._on_page_loaded)
        self.loader.failed.connect(self._on_page_failed)
        self.loader.start()

    def reload_page(self):
        if self.current_url == "about:home":
            self.show_home()
        else:
            self.navigate(self.current_url, add_history=False)

    def go_back(self):
        if self.history_idx > 0:
            self.history_idx -= 1
            url = self.history[self.history_idx]
            if url == "about:home":
                self.show_home()
            else:
                self.navigate(url, add_history=False)

    def go_forward(self):
        if self.history_idx < len(self.history) - 1:
            self.history_idx += 1
            url = self.history[self.history_idx]
            if url == "about:home":
                self.show_home()
            else:
                self.navigate(url, add_history=False)

    def _on_page_loaded(self, final_url, title, body, images):
        self.current_url = final_url
        self.current_title = title
        self.url_edit.setText(final_url)
        short_title = (title[:32] + "…") if len(title) > 33 else title
        self.status_lbl.setText(short_title)

        styled = (
            "<style>"
            "body { margin: 2px; color: #1a1d21; }"
            "a { color: #1971c2; text-decoration: underline; }"
            "h1,h2,h3,h4 { color: #0c4a8a; margin: 6px 0 4px; }"
            "p { margin: 4px 0; }"
            "pre, code { background: #e9ecef; font-family: monospace; }"
            "</style>"
            + body
        )
        self.view.set_image_cache(images)
        self.view.setHtml(styled)
        # Re-register resources on the newly built document so inline images always render
        for img_url, qimg in (images or {}).items():
            self.view.document().addResource(QTextDocument.ImageResource, QUrl(img_url), qimg)
        self.view.verticalScrollBar().setValue(0)

    def _on_page_failed(self, url, err):
        self.status_lbl.setText("Fehler beim Laden")
        self.view.set_image_cache({})
        self.view.setHtml(
            f"<h3 style='color:#c92a2a;'>Seite nicht erreichbar</h3>"
            f"<p><b>URL:</b> {html.escape(url)}</p>"
            f"<p><b>Fehler:</b> {html.escape(err)}</p>"
            f"<p><a href='about:home'>&larr; Zurück zur Startseite</a></p>"
        )

    def _cancel_loader(self):
        if self.loader is not None and self.loader.isRunning():
            self.loader.requestInterruption()
            self.loader.quit()
            self.loader.wait(500)
        self.loader = None

    def closeEvent(self, event):
        self._cancel_loader()
        super().closeEvent(event)


def main():
    app = TouchApplication(sys.argv)
    win = BrowserWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
