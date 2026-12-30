# -*- coding: utf-8 -*-
"""全知 v52 通用捕获执行器：本机直采 + 云端单任务代码生成。"""
import re, json, html, urllib.request, urllib.parse, time, ssl, sys, os



UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
BOT_UA = "OmniIntelResearch/1.0 (https://github.com/lixinyu-husn/ai-24x7-cloud-loop; research bot)"
CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE

def get_path(o, path):
    if not path: return o
    cur = o
    for part in path.split("."):
        if isinstance(cur, dict): cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            i = int(part); cur = cur[i] if i < len(cur) else None
        else: return None
        if cur is None: return None
    return cur

def flat(v, maxlen=600):
    if v is None: return ""
    if isinstance(v, str): s = html.unescape(re.sub(r"<[^>]+>", " ", v))
    elif isinstance(v, (int, float, bool)): s = str(v)
    elif isinstance(v, list):
        parts = []
        for x in v[:30]:
            if isinstance(x, dict): parts.append(str(x.get("name") or x.get("title") or x.get("value") or x.get("family") or ""))
            else: parts.append(str(x))
        s = " ".join(p for p in parts if p)
    elif isinstance(v, dict):
        if "abstract_inverted_index" in str(list(v.keys())[:3]):
            s = " ".join(list(v.keys())[:40])
        else:
            s = " ".join(str(x) for x in list(v.values())[:8] if not isinstance(x, (dict, list)))
    else: s = str(v)
    return re.sub(r"\s+", " ", s).strip()[:maxlen]

def norm_item(x, fields, prefix=""):
    if not isinstance(x, dict): return None
    ident = flat(x.get(fields.get("id")) if fields.get("id") else (x.get("id") or x.get("title") or x.get("name")), 240)
    title = flat(x.get(fields.get("title")) if fields.get("title") else (x.get("title") or x.get("name")), 380)
    summary = flat(x.get(fields.get("summary")) if fields.get("summary") else (x.get("description") or x.get("summary")), 600)
    url = flat(x.get(fields.get("url")) if fields.get("url") else (x.get("url") or x.get("link") or x.get("html_url")), 500)
    author = flat(x.get(fields.get("author")) if fields.get("author") else (x.get("author") or x.get("owner")), 150)
    if not ident: ident = title
    if not ident: return None
    if prefix and not url.startswith("http"):
        url = prefix + ("?curid=" + str(ident) if prefix.endswith("?curid=") else str(ident))
    if prefix.endswith("?curid=") and url.startswith("http") and "?curid=" not in url:
        url = prefix + str(ident)
    extra = {}
    for k in ("year","version","author","views","doi","date","category","countrycode"):
        if k in fields:
            val = flat(get_path(x, fields[k]), 120)
            if val: extra[k] = val
    return {"id": ident, "title": title or ident, "summary": summary, "url": url, "author": author, **extra}

def xml_blocks(t, tag):
    return re.findall(r"<" + tag + r"[^>]*>(.*?)</" + tag + r">", t, re.S | re.I)

def xml_field(b, *tags):
    for tg in tags:
        m = re.search(r"<" + tg + r"[^>]*>(.*?)</" + tg + r">", b, re.S | re.I)
        if m:
            v = html.unescape(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", m.group(1), flags=re.S)).strip()
            v = re.sub(r"<[^>]+>", " ", v)
            v = re.sub(r"\s+", " ", v)
            if v: return v
    return ""

def fetch(url, bot=False, timeout=25):
    hdr = {"User-Agent": BOT_UA if bot else UA, "Accept": "*/*", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        b = r.read(3000000)
    try: return b.decode("utf-8")
    except Exception: return b.decode("latin-1", "ignore")

def extract(spec, url, t):
    kind = spec["kind"]; fields = spec["fields"]; prefix = spec["prefix"]
    items = []
    if kind in ("json_list","json_path","json_index","json_multi","json_cdx","json_show"):
        try: J = json.loads(t)
        except Exception: return items
        pools = []
        paths = spec["path"].split(",") if kind == "json_multi" else [spec["path"]]
        for path in paths:
            v = get_path(J, path) if kind != "json_list" else J
            if isinstance(v, list): pools.append(v)
            elif isinstance(v, dict): pools.append([v])
        if kind == "json_index":
            pools = [get_path(J, spec["path"]) or []]
        if kind == "json_cdx":
            for row in (J[1:] if isinstance(J, list) else [])[:6000]:
                if isinstance(row, list) and len(row) >= 2:
                    items.append({"id": row[1], "title": row[1], "summary": row[0], "url": "https://web.archive.org/web/" + row[0] + "/" + row[1]})
            return items
        if kind == "json_show":
            pools = [[x.get("show", x) for x in (J if isinstance(J, list) else [])]]
        for pool in pools:
            if not isinstance(pool, list): continue
            for x in pool[:6000]:
                if kind == "json_show" or isinstance(x, dict):
                    it = norm_item(x, fields, prefix)
                    if it: items.append(it)
                elif isinstance(x, str) and x.strip():
                    items.append({"id": x.strip()[:240], "title": x.strip()[:380], "summary": "", "url": prefix + x.strip() if prefix else ""})
    elif kind in ("xml_item","xml_entry"):
        tag = "item" if kind == "xml_item" else "entry"
        blocks = xml_blocks(t, tag)
        if not blocks and "<html" in t[:600].lower():
            # HTML fallback: 抽取带标题的站内链接
            for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>([^<]{6,160})</a>', t, re.I):
                u, ti = html.unescape(m.group(1)), html.unescape(m.group(2)).strip()
                if u.startswith("http") and not any(x in u for x in ("bing.com/ck","microsoft.com","privacy","javascript:")):
                    items.append({"id": ti[:240], "title": ti[:380], "summary": "", "url": u[:500]})
            return items[:6000]
        for b in blocks[:6000]:
            ident = xml_field(b, "guid", "id", "title")
            title = xml_field(b, "title", "name")
            summary = xml_field(b, "description", "summary", "content", "content:encoded")
            url = xml_field(b, "link", "url")
            if not url:
                m = re.search(r'<link[^>]+href="([^"]+)"', b)
                if m: url = html.unescape(m.group(1))
            author = xml_field(b, "author", "dc:creator", "name")
            if not ident: ident = title
            if not ident: continue
            items.append({"id": ident[:240], "title": title or ident[:380], "summary": summary[:600],
                          "url": url[:500], "author": author[:150]})
    elif kind == "html_regex":
        pat = re.compile(spec["regex"], re.S | re.I)
        for m in pat.finditer(t):
            vals = [v for v in m.groups() if v]
            if not vals: continue
            ident = html.unescape(vals[0]).strip()[:240]
            if not ident or ident.startswith(".."): continue
            title = ident
            url = prefix + ident if prefix else (ident if ident.startswith("http") else "")
            items.append({"id": ident, "title": title, "summary": "", "url": url})
    elif kind == "pubmed":
        try:
            J = json.loads(t)
            ids = (J.get("esearchresult") or {}).get("idlist") or []
        except Exception: return items
        if not ids: return items
        try:
            s = fetch("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id=" + ",".join(ids[:100]) + "&retmode=json", True, 25)
            SJ = json.loads(s).get("result") or {}
            for pid in ids[:100]:
                r = SJ.get(pid) or {}
                items.append({"id": pid, "title": flat(r.get("title"),380), "summary": flat(r.get("pubdate"),200),
                              "url": "https://pubmed.ncbi.nlm.nih.gov/" + pid + "/", "author": flat((r.get("authors") or [{}])[0].get("name"),120)})
        except Exception:
            for pid in ids[:100]:
                items.append({"id": pid, "title": "PMID:" + pid, "url": "https://pubmed.ncbi.nlm.nih.gov/" + pid + "/"})
    elif kind == "eurostat":
        try: J = json.loads(t)
        except Exception: return items
        val = J.get("value") or {}
        for k, v in list(val.items())[:2000]:
            items.append({"id": str(k), "title": str(k), "summary": str(v), "url": url})
    return items

def run_spec(spec, lane=0, max_items=6000):
    """执行单源全量 (query x page) 采集，返回 shard dict。"""
    queries = spec["queries"]; pages = spec["pages"]
    if queries == ["hot"] or queries == ["world"] or queries == ["all"] or queries == ["tech"] or queries == ["debian"] or queries == ["mirror"] or queries == ["crawl"] or queries == ["models"] or queries == ["chocolatey"]:
        pages = 1
    seen = set(); out = []; errors = []; last_url = ""
    for qi, q in enumerate(queries):
        for p in range(1, pages + 1):
            url = spec["base"].format(
                q=urllib.parse.quote(str(q), safe=":+()*-_.'") if not str(q).startswith("subject%3A") and not str(q).startswith("mediatype%3A") and not str(q).startswith("collection%3A") else str(q),
                p=p, start=(p-1)*100, off=(p-1)*100, skip=(p-1)*100, d=q)
            last_url = url
            try:
                t = fetch(url, spec["bot"], 25)
                got = extract(spec, url, t)
            except Exception as e:
                errors.append(str(e)[:160]); got = []
            n = 0
            for x in got:
                k = str(x.get("id") or x.get("title") or "")
                if not k or k in seen: continue
                seen.add(k); out.append(x); n += 1
                if len(out) >= max_items: break
            if qi == 0 and p == 1 and not out and not errors:
                errors.append("empty_extract")
            if len(out) >= max_items: break
        if len(out) >= max_items: break
    return {"lane": lane, "domain": spec["domain"], "category": spec["category"],
            "url": last_url, "count": len(out), "error": "" if out else (errors[0] if errors else "zero_items"),
            "errors": errors[:5], "items": out}


SPEC = {"domain": "scholar_gutendex", "category": "text", "base": "https://gutendex.com/books/?search={q}&page={p}", "kind": "json_path", "path": "results", "regex": {"id": "id", "title": "title", "summary": "summaries", "url": "formats", "author": "authors"}, "fields": {}, "queries": ["artificial intelligence", "machine learning", "open source", "climate change", "quantum computing", "biotechnology", "robotics", "cybersecurity"], "pages": 2, "cloud": true, "bot": false, "prefix": "", "opts": {}, "note": ""}

R = run_spec(SPEC, lane=30)
json.dump(R, open("BLINDSPOT_SHARD.json", "w", encoding="utf-8"), ensure_ascii=False)
print("DOMAIN", R["domain"], "COUNT", R["count"], "ERR", R["error"][:120])
