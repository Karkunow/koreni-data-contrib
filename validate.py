#!/usr/bin/env python3
"""Перевірка файлів людей для «Коренів» (koreni.karkunow.com). Один файл, лише стандартна бібліотека Python 3.8+.

  python3 validate.py ШЛЯХ [ШЛЯХ…]          тека (усі *.jsonl рекурсивно + manifest.json) або файли
     --report звіт.md     записати звіт (інакше лише в консоль)
     --clean чисте.jsonl  записати рядки, що пройшли (для db/load.py)
     --known ФАЙЛ|ТЕКА    уже прийняті дані (csv бази або *.jsonl) для пошуку дублів
     --links N            перевірити HEAD-запитом N випадкових посилань (потрібен інтернет)
     --sample N           скільки випадкових рядків показати для звірки зі сканом (типово 5)
     --contributor ІМʼЯ   якщо немає в manifest.json
Код виходу: 0 пройдено / попередження, 1 відхилено. Ті самі правила діють у GitHub Actions."""
import argparse, csv, datetime as dt, json, random, re, sys, urllib.request
from collections import Counter
from pathlib import Path

VERSION = "1.0"
CUTOFF = 1960                      # народжених після цього року без дати смерті не приймаємо
MAX_FILE_MB, MAX_ROWS = 20, 50000  # на один PR / одну передачу
NOW = dt.date.today().year
F = ["surname", "surname_raw", "given", "patronymic", "maiden", "role", "event", "event_date", "birth_date", "birth_year",
     "age", "place", "council", "district", "work", "archive", "act", "frames", "reading", "verified", "family", "note", "agent"]
KEY = ["archive", "frames", "act", "role", "surname", "given", "patronymic"]
REQ = ["surname", "role", "event", "archive", "reading", "verified", "agent"]
ROLE_OK = re.compile(r"дитин|батьк|мат[иі]|наречен|подруж|чоловік|дружин|помер|заявник|свідок|хреще|особа|загибл|жертв|репрес|"
                     r"фільтр|голова|глава|член|двор|госп|робітни|службов|військов|власник|одноосіб|депортов|вивезен|остарбайтер|"
                     r"священ|учень|вчител|опікун|родич|дід|баб|син|доч|донь|брат|сестр|вдов|солдат|рядов|селянин|козак|міщан", re.I)
EVENT_OK = re.compile(r"народж|шлюб|смерт|похов|хрещ|фільтр|війн|військ|загин|голод|репрес|розкурк|перепис|ревізі|сповід|список|"
                      r"погосп|подвірн|документ|довідк|вивезен|депорт|евакуац|нагород|мобіліз|полон|інш", re.I)
DEATH = re.compile(r"смерт|помер|загин|жертв|розстр|страч|похов|убит|вбит|death|burial", re.I)
ARCHIVE_OK = re.compile(r"\b[А-ЯҐЄІЇA-Z]{0,3}-?\d{1,5}[-/ ,.]+(?:оп\.?\s*)?\d{1,4}[а-я]?[-/ ,.]+(?:спр\.?\s*)?\d{1,6}|"
                        r"(?:с\.|стор\.?|p\.|т\.|том)\s*\d|familysearch|FS\b|DGS", re.I)
URL = re.compile(r"https?://[^\s;,)]+")
ARK = re.compile(r"\b(?:ark:/61903/)?(?:1|3):1:[0-9A-Z]{4}-[0-9A-Z]{3,5}(?:-[0-9A-Z]{2,4})?\b")
DOMAINS = ("familysearch.org", "wikimedia.org", "wikipedia.org", "archive.org", "archives.gov.ua", "arch.gov.ua", "tsdavo.gov.ua",
           "cdiak.archives.gov.ua", "pamyat-naroda.ru", "obd-memorial.ru", "podvignaroda.ru", "arolsen-archives.org",
           "collections.arolsen-archives.org", "uinp.gov.ua", "reabit.org.ua", "histpol.pl.ua", "geneteka.genealodzy.pl",
           "szukajwarchiwach.gov.pl", "pra.in.ua", "forum.vgd.ru", "vgd.ru", "drive.google.com", "docs.google.com")
HTML = re.compile(r"<\s*/?\s*[a-zA-Z][^>]*>|&[a-z]{2,6};|javascript:|\{\{|\$\{", re.I)
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮﻿]")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I)
PHONE = re.compile(r"(?<![\d-])(?:\+?380|0)\d{9}(?!\d)|\+\d[\d\s()-]{9,16}\d")
NAME_OK = re.compile(r"^[А-ЯҐЄІЇЁЪЫЭа-яґєіїёъыэA-Za-zÀ-žĄ-ż'’ʼ\- ().?/]+$")
YEAR = re.compile(r"(?<!\d)(1[4-9]\d\d|20\d\d)(?!\d)")


def yrs(*v):
    return [int(y) for x in v for y in YEAR.findall(str(x or ""))]


def check_row(r):
    """-> (помилки, попередження); помилка = рядок не приймається."""
    e, w = [], []
    if not isinstance(r, dict):
        return ["не JSON-об'єкт"], w
    bad = set(r) - set(F)
    if bad: e.append(f"невідомі поля {sorted(bad)}")
    for k in REQ:
        if not str(r.get(k) or "").strip(): e.append(f"порожнє {k}")
    if not str(r.get("given") or "").strip(): w.append("немає імені")
    for k, v in r.items():
        if v is not None and not isinstance(v, (str, int)): e.append(f"{k}: має бути текст"); continue
        s = str(v or "")
        if HTML.search(s): e.append(f"{k}: HTML/код")
        if CTRL.search(s): w.append(f"невидимі символи ({k})")
        if len(s) > (2000 if k == "note" else 300): e.append(f"{k}: задовге")
        if EMAIL.search(s) or PHONE.search(s): e.append(f"{k}: e-mail/телефон (персональні дані)")
    for k in ("surname", "given", "patronymic", "maiden"):
        s = str(r.get(k) or "")
        if s and not NAME_OK.match(s): e.append(f"{k}: недопустимі символи «{s[:30]}»")
        if re.search(r"(.)\1\1\1", s): w.append(f"підозріле ім'я ({k})")
    if r.get("role") and not ROLE_OK.search(str(r["role"])): w.append(f"незвична роль «{str(r['role'])[:30]}»")
    if r.get("event") and not EVENT_OK.search(str(r["event"])): w.append(f"незвична подія «{str(r['event'])[:30]}»")
    for k in ("event_date", "birth_date", "birth_year"):
        for y in yrs(r.get(k)):
            if y < 1500 or y > NOW: e.append(f"{k}: неможливий рік {y}")
    ed = str(r.get("event_date") or "")
    if ed and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?([–-]\d{4})?", ed): w.append("event_date не у форматі РРРР-ММ-ДД")
    by, ey = yrs(r.get("birth_year"), r.get("birth_date")), yrs(r.get("event_date"))
    if by and ey and min(by) > max(ey) + 1 and not re.search(r"поновл|пізн|запізн", str(r.get("event"))): e.append(f"народж. {min(by)} пізніше події {max(ey)}")
    a = re.match(r"\s*(\d{1,3})\s*$", str(r.get("age") or ""))
    if a:
        if int(a.group(1)) > 115: e.append(f"вік {a.group(1)}")
        elif by and ey and abs(max(ey) - int(a.group(1)) - min(by)) > 3: w.append("вік не узгоджується з роками")
    if by and ey and max(ey) - min(by) > 115: e.append("між народженням і подією понад 115 років")
    # джерело
    arch, note, fr = str(r.get("archive") or ""), str(r.get("note") or ""), str(r.get("frames") or "")
    if arch and not ARCHIVE_OK.search(arch): e.append("archive: не схоже на фонд-опис-справу чи книгу зі сторінкою")
    urls = URL.findall(arch + " " + note)
    for u in urls:
        host = re.sub(r"^https?://([^/:]+).*", r"\1", u).lower()
        if not any(host == d or host.endswith("." + d) for d in DOMAINS): w.append(f"посилання на незвичний сайт {host}")
    if not (fr.strip() or urls or ARK.search(arch + " " + note) or re.search(r"(?:с\.|стор\.?)\s*\d", arch)):
        e.append("немає кадрів, сторінки чи посилання (ark/URL)")
    if str(r.get("verified") or "").lower()[:3] not in ("так", "ні", ""): w.append("verified не так/ні")
    if str(r.get("family") or "").strip() not in ("", "не встановлено", "не наш"): w.append("family має бути порожнім (скинуто)")
    # живі
    died = bool(DEATH.search(f"{r.get('event')} {r.get('role')}"))
    if not died:
        if by and max(by) > CUTOFF: e.append(f"ЖИВІ: народж. {max(by)} > {CUTOFF} без дати смерті")
        elif not by and ey and min(ey) > CUTOFF: e.append(f"ЖИВІ: подія {min(ey)} > {CUTOFF}, рік народження невідомий")
    return e, w


def clean_row(r, contributor):
    c = {k: re.sub(r"\s+", " ", CTRL.sub("", str(r.get(k) if r.get(k) is not None else ""))).strip() for k in F}
    c["family"] = ""
    if contributor and contributor not in c["agent"]: c["agent"] = f"внесок: {contributor}; {c['agent']}"
    return c


def check_manifest(m, public=False):
    e, w = [], []
    if not m: return ["немає manifest.json"], w
    if public and EMAIL.search(json.dumps(m, ensure_ascii=False)):
        e.append("manifest: e-mail у публічному репозиторії не можна: видаліть contact_email і надішліть адресу Славі окремо")
    if not str(m.get("contributor") or "").strip(): e.append("manifest: немає contributor")
    src = m.get("sources")
    if not isinstance(src, list) or not src: e.append("manifest: немає sources"); src = []
    for i, s in enumerate(src, 1):
        for k in ("title", "url", "method", "terms"):
            if not str((s or {}).get(k) or "").strip(): (e if k in ("title", "method") else w).append(f"manifest: джерело {i} без «{k}»")
        if str((s or {}).get("method") or "") and not re.search(r"індекс|index|OCR|AI|ШІ|модель|очима|вручну|text|текст", str(s.get("method")), re.I):
            w.append(f"manifest: джерело {i}: method має бути індекс / OCR / AI зі скану / очима")
        if re.search(r"AI|ШІ|Claude|GPT|Gemini|модель", str(s.get("method") or ""), re.I) and not s.get("model"):
            w.append(f"manifest: джерело {i}: читав AI, але не вказано model")
    return e, w


def quality(rows):
    """Ознаки сміття/галюцинацій на рівні файлу -> (бал 0–100, зауваги, відхилити?)"""
    n = len(rows) or 1; z = []; score = 100
    unc = sum(1 for r in rows if "?" in f"{r.get('surname')}{r.get('given')}{r.get('patronymic')}" or "нечітк" in str(r.get("reading")).lower()) / n
    if unc > .3: z.append(f"нечітких / «?»: {unc:.0%}"); score -= 20
    empty_note = sum(1 for r in rows if not str(r.get("note") or "").strip()) / n
    if empty_note > .9 and n > 20: z.append(f"порожній note у {empty_note:.0%} рядків"); score -= 5
    names = Counter((r.get("surname"), r.get("given"), r.get("patronymic")) for r in rows)
    top, cnt = names.most_common(1)[0] if names else ((), 0)
    reject = False
    if n >= 50 and cnt / n > .05 and cnt > 20: z.append(f"та сама людина {cnt} разів: {' '.join(map(str, top))}"); score -= 40; reject = cnt / n > .2
    for k in ("given", "event_date", "birth_year", "place"):
        vals = Counter(str(r.get(k) or "") for r in rows if r.get(k))
        if n >= 100 and vals:
            v, c = vals.most_common(1)[0]
            if c / n > .8 and k in ("given", "birth_year"): z.append(f"{k} однакове в {c / n:.0%} рядків («{v}»)"); score -= 30; reject = True
    ver = sum(1 for r in rows if str(r.get("verified")).lower().startswith("так")) / n
    if ver > .5 and n > 200: z.append(f"verified=так у {ver:.0%}: точно звіряла людина?"); score -= 10
    return max(score, 0), z, reject


def scan_link(r):
    t = f"{r.get('archive')} {r.get('note')}"
    u = URL.search(t)
    if u: return u.group(0)
    a = ARK.search(t)
    return f"https://www.familysearch.org/ark:/61903/{a.group(0).split('61903/')[-1]}" if a else ""


def head_ok(u):
    try:
        req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "koreni-validate"})
        return urllib.request.urlopen(req, timeout=10).status < 400
    except Exception as ex:
        return getattr(ex, "code", 0) in (401, 403, 405, 429)  # FS/капча: сайт живий, але не пускає роботів


def load_known(p):
    ks = set()
    if not p: return ks
    P = Path(p)
    for f in ([P] if P.is_file() else sorted(P.rglob("*.jsonl")) + sorted(P.rglob("*.csv"))):
        if f.suffix == ".csv":
            with f.open(encoding="utf-8-sig", newline="") as fh:
                ks |= {tuple(r.get(k) or "" for k in KEY) for r in csv.DictReader(fh)}
        else:
            for l in f.open(encoding="utf-8", errors="replace"):
                try: r = json.loads(l); ks.add(tuple(str(r.get(k) or "") for k in KEY))
                except Exception: pass
    return ks


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+"); ap.add_argument("--report"); ap.add_argument("--clean"); ap.add_argument("--known")
    ap.add_argument("--links", type=int, default=0); ap.add_argument("--sample", type=int, default=5); ap.add_argument("--contributor")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--public", action="store_true", help="публічний репозиторій: e-mail у manifest заборонено")
    a = ap.parse_args(argv)
    files, mans = [], []
    for p in map(Path, a.paths):
        if p.is_dir():
            files += [f for f in sorted(p.rglob("*.jsonl")) if "_import" not in f.parts]; mans += sorted(p.rglob("manifest.json"))
        elif p.suffix == ".jsonl": files.append(p)
        elif p.name == "manifest.json": mans.append(p)
    if not mans and files and (files[0].parent / "manifest.json").exists(): mans.append(files[0].parent / "manifest.json")
    fatal, warn = [], Counter()
    man = {}
    for mp in mans:
        try: man = json.loads(mp.read_text(encoding="utf-8")); break
        except Exception as ex: fatal.append(f"{mp}: manifest не JSON ({ex})")
    me, mw = check_manifest(man, a.public)
    fatal += me; warn.update(mw)
    contributor = a.contributor or man.get("contributor") or ""
    known = load_known(a.known)
    total = sum(f.stat().st_size for f in files)
    if total > MAX_FILE_MB * 1e6: fatal.append(f"разом {total / 1e6:.1f} МБ > {MAX_FILE_MB} МБ: розбийте на кілька передач")
    if not files: fatal.append("немає жодного .jsonl")
    good, bad_rows, live, dup, seen, nrows = [], [], 0, Counter(), set(), 0
    for f in files:
        for i, line in enumerate(f.open(encoding="utf-8", errors="replace"), 1):
            if not line.strip(): continue
            nrows += 1
            try: r = json.loads(line)
            except Exception: bad_rows.append((f.name, i, ["не JSON"])); continue
            e, w = check_row(r)
            warn.update(x.split("«")[0].strip() for x in w)
            if e:
                live += any(x.startswith("ЖИВІ") for x in e); bad_rows.append((f.name, i, e)); continue
            c = clean_row(r, contributor); k = tuple(c[x] for x in KEY)
            if k in seen: dup["у файлах"] += 1; continue
            if k in known: dup["уже прийнято"] += 1; continue
            seen.add(k); good.append((f.name, i, c))
    if nrows > MAX_ROWS: fatal.append(f"{nrows} рядків > {MAX_ROWS}: розбийте")
    score, qz, qrej = quality([c for _, _, c in good])
    if qrej: fatal.append("якість: " + "; ".join(qz))
    err_share = (len(bad_rows) - live) / (nrows or 1)
    if err_share > .1: fatal.append(f"помилкових рядків {err_share:.0%} (> 10 %): виправте й надішліть знову")
    score = max(0, score - int(err_share * 100))
    status = "відхилено" if fatal or not good else ("попередження" if bad_rows or warn or qz else "пройдено")
    rnd = random.Random(a.seed if a.seed is not None else nrows)
    sample = rnd.sample(good, min(a.sample, len(good)))
    dead = []
    if a.links:
        urls = list({scan_link(c) for _, _, c in good if scan_link(c)})
        for u in rnd.sample(urls, min(a.links, len(urls))):
            if not head_ok(u): dead.append(u)
        if dead: warn[f"мертві посилання ({len(dead)} з {min(a.links, len(urls))})"] += 1
    R = [f"## Перевірка «Коренів» v{VERSION}: **{status.upper()}**", "",
         f"Дописувач: {contributor or '—'} · файлів {len(files)} · рядків {nrows} · прийнято {len(good)} · "
         f"відкинуто {len(bad_rows)} (з них живі {live}) · дублі {sum(dup.values())} ({', '.join(f'{k} {v}' for k, v in dup.items()) or '0'}) · **якість {score}/100**", ""]
    if fatal: R += ["### Чому відхилено"] + [f"- {x}" for x in fatal] + [""]
    if man.get("sources"):
        R += ["### Джерела (manifest.json)"] + [f"- {s.get('title')} — {s.get('url', '')}; читано: {s.get('method', '?')}"
                                                 f"{' (' + s['model'] + ')' if s.get('model') else ''}; умови: {s.get('terms') or 'НЕ ВКАЗАНО'}"
                                                 for s in man["sources"]] + [""]
    if qz: R += ["### Якість"] + [f"- {x}" for x in qz] + [""]
    if warn: R += ["### Попередження"] + [f"- {k}: {v}" for k, v in warn.most_common(25)] + [""]
    if dead: R += ["### Мертві посилання"] + [f"- {u}" for u in dead] + [""]
    if bad_rows: R += ["### Відкинуті рядки (перші 40)"] + [f"- {f}:{i}: {'; '.join(e)}" for f, i, e in bad_rows[:40]] + [""]
    if sample:
        R += ["### Вибірка для звірки зі сканом (відкрити й порівняти очима, ≈2 хв)", "",
              "| # | файл:рядок | людина | роль, подія | джерело | скан |", "|---|---|---|---|---|---|"]
        for j, (f, i, c) in enumerate(sample, 1):
            nm = " ".join(x for x in (c["surname"], c["given"], c["patronymic"]) if x)
            u = scan_link(c)
            R.append(f"| {j} | {f}:{i} | {nm} {c['birth_year'] or c['birth_date']} | {c['role']}, {c['event']} {c['event_date']} | "
                     f"{c['archive'][:70]} {('кадр ' + c['frames']) if c['frames'] else ''} | {('[відкрити](' + u + ')') if u else '—'} |")
        R += ["", "Злиття лише після звірки цієї вибірки людиною."]
    txt = "\n".join(R)
    print(txt)
    if a.report: Path(a.report).write_text(txt + "\n", encoding="utf-8")
    if a.clean and good and status != "відхилено":
        with open(a.clean, "w", encoding="utf-8") as fh:
            for _, _, c in good: fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    return 1 if status == "відхилено" else 0


if __name__ == "__main__":
    sys.exit(main())
