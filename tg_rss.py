#!/usr/bin/env python3
"""Lê canais/grupos do Telegram pela SUA conta (Telethon) e gera feeds RSS.

Uso: python tg_rss.py [channels.txt] [pasta_de_saida]

Variáveis de ambiente (secrets do GitHub):
  TG_API_ID, TG_API_HASH, TG_SESSION  -> obrigatórias
  FEED_KEY                            -> opcional: coloca os feeds em /<FEED_KEY>/ (URL difícil de adivinhar)
"""
import asyncio
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path

from telethon import TelegramClient
from telethon.extensions import html as tghtml
from telethon.sessions import StringSession
from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl

LIMIT = 30  # mensagens lidas por canal a cada execução


# ---------- utilidades puras (testáveis sem Telegram) ----------
def slugify(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^A-Za-z0-9]+", "-", s).strip("-").lower()
    return s or "feed"


def parse_config(path):
    """Linhas: `nome_do_canal` | `grupo: parte do nome do grupo`."""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line:
            continue
        if line.lower().startswith("grupo:"):
            out.append(("group", line.split(":", 1)[1].strip()))
        else:
            name = line.replace("https://t.me/s/", "").replace("https://t.me/", "").lstrip("@")
            out.append(("channel", name.strip("/")))
    return out


def msg_link(entity, msg_id):
    user = getattr(entity, "username", None)
    if user:
        return f"https://t.me/{user}/{msg_id}"
    return f"https://t.me/c/{entity.id}/{msg_id}"


def find_urls(m):
    urls = []
    for e, t in m.get_entities_text() or []:
        if isinstance(e, MessageEntityTextUrl):
            urls.append(e.url)
        elif isinstance(e, MessageEntityUrl):
            urls.append(t if t.startswith("http") else "https://" + t)
    wp = getattr(getattr(m, "media", None), "webpage", None)
    wurl = getattr(wp, "url", None)
    if wurl:
        urls.insert(0, wurl)
    return [u for u in urls if "t.me/" not in u]


def build_item(m, entity, only_links):
    wp = getattr(getattr(m, "media", None), "webpage", None)
    wtitle = getattr(wp, "title", "") or ""
    wdesc = getattr(wp, "description", "") or ""
    urls = find_urls(m)
    ext = urls[0] if urls else ""
    link = msg_link(entity, m.id)
    text = (m.raw_text or "").strip()
    doc = getattr(m, "file", None)
    doc_name = (getattr(doc, "name", "") or "") if doc else ""

    if only_links:  # grupos: só artigos (sem conversa, sem remetente)
        if not ext:
            return None
        title = wtitle or ext
        html = f'<p><a href="{escape(ext)}">{escape(title)}</a></p>'
        if wdesc:
            html += f"<p>{escape(wdesc)}</p>"
    else:
        if text:
            first = text.splitlines()[0]
            fallback = first[:120] + ("…" if len(first) > 120 else "")
        else:
            fallback = ""
        title = wtitle or fallback or (f"[Arquivo] {doc_name}" if doc_name else "(mídia)")
        body = tghtml.unparse(m.raw_text or "", m.entities or []).replace("\n", "<br>")
        html = f"<p>{body}</p>" if body else ""
        if wtitle or wdesc:
            html += f"<p><b>{escape(wtitle)}</b><br>{escape(wdesc)}</p>"
        if doc_name:
            html += f"<p>📎 {escape(doc_name)}</p>"
        html += f'<p><a href="{escape(link)}">Ver no Telegram</a></p>'

    date = m.date if m.date.tzinfo else m.date.replace(tzinfo=timezone.utc)
    return {"title": title, "link": ext or link, "guid": link, "date": date, "html": html}


def build_rss(feed_title, feed_link, desc, items):
    now = format_datetime(datetime.now(timezone.utc))
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0"><channel>',
        f"<title>{escape(feed_title)}</title>",
        f"<link>{escape(feed_link)}</link>",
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


# ---------- parte que fala com o Telegram ----------
async def resolve(client, kind, name, dialogs):
    if kind == "channel":
        return await client.get_entity(name)
    q = name.casefold()
    exact = [d.entity for d in dialogs if (d.name or "").casefold() == q]
    part = [d.entity for d in dialogs if q in (d.name or "").casefold()]
    found = exact or part
    if not found:
        raise ValueError(f"grupo/canal '{name}' não encontrado entre as suas conversas")
    return found[0]


async def main():
    cfg = sys.argv[1] if len(sys.argv) > 1 else "channels.txt"
    outdir = Path(sys.argv[2] if len(sys.argv) > 2 else "public")
    outdir.mkdir(parents=True, exist_ok=True)

    api_id, api_hash = os.environ.get("TG_API_ID"), os.environ.get("TG_API_HASH")
    session = os.environ.get("TG_SESSION")
    key = os.environ.get("FEED_KEY", "").strip()
    if not (api_id and api_hash and session):
        (outdir / "index.html").write_text("<!doctype html><meta charset=utf-8>Aguardando configuração.")
        print("Secrets TG_API_ID / TG_API_HASH / TG_SESSION ainda não configurados.")
        return

    feeds_dir = outdir / key if key else outdir
    feeds_dir.mkdir(parents=True, exist_ok=True)

    client = TelegramClient(StringSession(session), int(api_id), api_hash)
    await client.connect()
    if not await client.is_user_authorized():
        sys.exit("Sessão do Telegram inválida ou expirada: gere uma nova.")

    dialogs = None
    ok = 0
    listing = []
    for kind, name in parse_config(cfg):
        try:
            if kind == "group" and dialogs is None:
                dialogs = await client.get_dialogs()
            entity = await resolve(client, kind, name, dialogs or [])
            only_links = kind == "group"
            items = []
            async for m in client.iter_messages(entity, limit=LIMIT):
                it = build_item(m, entity, only_links)
                if it:
                    items.append(it)
            title = getattr(entity, "title", None) or name
            slug = slugify(name if kind == "channel" else title)
            flink = f"https://t.me/{entity.username}" if getattr(entity, "username", None) else "https://t.me"
            desc = "Somente links de artigos" if only_links else f"Canal {title} no Telegram"
            (feeds_dir / f"{slug}.xml").write_text(build_rss(title, flink, desc, items), encoding="utf-8")
            listing.append((slug, title))
            ok += 1
            print(f"[ok] {title}: {len(items)} itens")  # sem imprimir URL/caminho
        except Exception as e:  # noqa: BLE001
            print(f"[erro] {name}: {type(e).__name__}: {e}")
    await client.disconnect()

    if key:  # com chave, não lista nada publicamente
        (outdir / "index.html").write_text("<!doctype html><meta charset=utf-8>ok")
    else:
        lis = "".join(f'<li><a href="{escape(s)}.xml">{escape(t)}</a></li>' for s, t in listing)
        (outdir / "index.html").write_text(f"<!doctype html><meta charset=utf-8><h1>Feeds</h1><ul>{lis}</ul>")
    if ok == 0:
        sys.exit("Nenhum feed gerado.")


if __name__ == "__main__":
    asyncio.run(main())
