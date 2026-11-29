#!/usr/bin/env python3
"""Gera feeds RSS a partir de canais PÚBLICOS do Telegram (via t.me/s/<canal>).

Uso: python tg2rss.py [channels.txt] [pasta_de_saida]
"""
import sys
import time
import urllib.request
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path

from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (compatible; tg2rss/1.0)"


def fetch(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise last


def parse_channel(html, channel):
    soup = BeautifulSoup(html, "html.parser")
    title_el = soup.select_one(".tgme_channel_info_header_title")
    title = title_el.get_text(strip=True) if title_el else channel
    desc_el = soup.select_one(".tgme_channel_info_description")
    desc = desc_el.get_text(" ", strip=True) if desc_el else f"Canal {channel} no Telegram"

    items = []
    for msg in soup.select("div.tgme_widget_message"):
        post = msg.get("data-post")  # ex.: ICUreview/123
        if not post:
            continue
        post_url = f"https://t.me/{post}"

        time_el = msg.select_one("a.tgme_widget_message_date time")
        try:
            dt = datetime.fromisoformat(time_el["datetime"])
        except Exception:  # noqa: BLE001
            dt = datetime.now(timezone.utc)

        text_el = msg.select_one(".tgme_widget_message_text")
        text = text_el.get_text(" ", strip=True) if text_el else ""
        body_html = text_el.decode_contents() if text_el else ""

        preview = msg.select_one("a.tgme_widget_message_link_preview")
        prev_url = prev_title = prev_desc = ""
        if preview:
            prev_url = preview.get("href", "")
            t = preview.select_one(".link_preview_title")
            d = preview.select_one(".link_preview_description")
            prev_title = t.get_text(" ", strip=True) if t else ""
            prev_desc = d.get_text(" ", strip=True) if d else ""

        doc_el = msg.select_one(".tgme_widget_message_document_title")
        doc_title = doc_el.get_text(" ", strip=True) if doc_el else ""

        # primeiro link externo do texto (se não houver preview)
        ext_url = prev_url
        if not ext_url and text_el:
            for a in text_el.find_all("a", href=True):
                if a["href"].startswith("http") and "t.me/" not in a["href"]:
                    ext_url = a["href"]
                    break

        # título do item
        if prev_title:
            item_title = prev_title
        elif text:
            item_title = text[:120] + ("…" if len(text) > 120 else "")
        elif doc_title:
            item_title = f"[Documento] {doc_title}"
        else:
            item_title = "(mídia)"

        parts = []
        if body_html:
            parts.append(f"<p>{body_html}</p>")
        if prev_title or prev_desc:
            parts.append(f"<p><b>{escape(prev_title)}</b><br>{escape(prev_desc)}</p>")
        if doc_title:
            parts.append(f"<p>📎 {escape(doc_title)}</p>")
        parts.append(f'<p><a href="{escape(post_url)}">Ver no Telegram</a></p>')

        items.append(
            {
                "title": item_title,
                "link": ext_url or post_url,
                "guid": post_url,
                "date": dt,
                "html": "".join(parts),
            }
        )
    items.sort(key=lambda x: x["date"], reverse=True)
    return title, desc, items


def build_rss(channel, title, desc, items):
    now = format_datetime(datetime.now(timezone.utc))
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0"><channel>',
        f"<title>{escape(title)}</title>",
        f"<link>https://t.me/{escape(channel)}</link>",
        f"<description>{escape(desc)}</description>",
        f"<lastBuildDate>{now}</lastBuildDate>",
    ]
    for it in items:
        out.append(
            "<item>"
            f"<title>{escape(it['title'])}</title>"
            f"<link>{escape(it['link'])}</link>"
            f'<guid isPermaLink="true">{escape(it["guid"])}</guid>'
            f"<pubDate>{format_datetime(it['date'])}</pubDate>"
            f"<description><![CDATA[{it['html'].replace(']]>', ']]&gt;')}]]></description>"
            "</item>"
        )
    out.append("</channel></rss>")
    return "\n".join(out)


def read_channels(path):
    chans = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        line = line.replace("https://t.me/s/", "").replace("https://t.me/", "").lstrip("@")
        chans.append(line.strip("/"))
    return chans


def main():
    cfg = sys.argv[1] if len(sys.argv) > 1 else "channels.txt"
    outdir = Path(sys.argv[2] if len(sys.argv) > 2 else "public")
    outdir.mkdir(parents=True, exist_ok=True)

    ok, links = 0, []
    for ch in read_channels(cfg):
        try:
            html = fetch(f"https://t.me/s/{ch}")
            title, desc, items = parse_channel(html, ch)
            if not items:
                print(f"[aviso] {ch}: nenhum post encontrado (canal privado ou sem preview?)")
                continue
            (outdir / f"{ch}.xml").write_text(build_rss(ch, title, desc, items), encoding="utf-8")
            links.append((ch, title, len(items)))
            ok += 1
            print(f"[ok] {ch}: {len(items)} posts")
        except Exception as e:  # noqa: BLE001
            print(f"[erro] {ch}: {e}")

    lis = "".join(
        f'<li><a href="{escape(c)}.xml">{escape(c)}.xml</a> — {escape(t)} ({n} posts)</li>'
        for c, t, n in links
    )
    (outdir / "index.html").write_text(
        f"<!doctype html><meta charset=utf-8><title>Feeds</title><h1>Feeds</h1><ul>{lis}</ul>",
        encoding="utf-8",
    )
    if ok == 0:
        sys.exit("Nenhum feed gerado.")


if __name__ == "__main__":
    main()
