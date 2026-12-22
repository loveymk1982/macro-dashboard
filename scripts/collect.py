#!/usr/bin/env python3
"""매일 실행되어 data.json 을 갱신합니다. 표준 라이브러리만 사용합니다."""
import os, io, csv, json, time, html as html_lib, datetime as dt
import urllib.request, urllib.error, urllib.parse
import xml.etree.ElementTree as ET

KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(KST)
TODAY = NOW.date()
START = TODAY - dt.timedelta(days=400)   # 화면은 최근 1년만 사용, 여유분 포함
OUT = "data.json"
UA = {"User-Agent": "macro-dashboard/1.0"}


def get(url, tries=3, timeout=25):
    err = None
    host = url.split("/")[2]
    for i in range(tries):
        try:
            t0 = time.time()
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                body = r.read().decode("utf-8")
            print(f"  요청 성공 {host} ({time.time() - t0:.1f}초)", flush=True)
            return body
        except Exception as e:  # URL(키 포함 가능)을 출력하지 않도록 유형만 기록
            err = e
            print(f"  요청 실패 {host}: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)
            time.sleep(5 * (i + 1))
    code = getattr(err, "code", "")
    raise RuntimeError(f"{type(err).__name__} {code}".strip())


def fx_rates():
    syms = "KRW,MXN,CNY,INR,EUR,GBP,JPY,CAD,SEK,CHF"
    out, s = {}, START
    while s <= TODAY:
        e = min(s + dt.timedelta(days=80), TODAY)
        a = min(s, TODAY - dt.timedelta(days=6)) if e == TODAY else s
        j = json.loads(get(f"https://api.frankfurter.dev/v1/{a}..{e}?base=USD&symbols={syms}"))
        out.update(j.get("rates", {}))
        s = e + dt.timedelta(days=1)
    return out


def fred(sid):
    rows = list(csv.reader(io.StringIO(get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={START}", tries=1, timeout=25))))
    return [[r[0], float(r[1])] for r in rows[1:] if len(r) > 1 and r[1] not in ("", ".")]


_TR = {}


def treasury(col):
    """미 재무부 일별 국채수익률(공식, 키 불필요)."""
    pts = []
    for y in range(START.year, TODAY.year + 1):
        if y not in _TR:
            url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                   f"daily-treasury-rates.csv/{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
            _TR[y] = list(csv.DictReader(io.StringIO(get(url, tries=2, timeout=25))))
        for r in _TR[y]:
            v = (r.get(col) or "").strip()
            if v and v.upper() != "N/A":
                m, d, yy = r["Date"].split("/")
                pts.append([f"{yy}-{m}-{d}", float(v)])
    return sorted(pts)


def nyfed_target():
    """뉴욕연은 EFFR 응답의 연방기금금리 목표 상단."""
    j = json.loads(get(f"https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json?startDate={START}&endDate={TODAY}", tries=2, timeout=25))
    return sorted([r["effectiveDate"], float(r["targetRateTo"])] for r in j["refRates"] if r.get("targetRateTo") is not None)


def first_ok(*pairs):
    def run():
        errs = []
        for label, fn in pairs:
            try:
                p = fn()
                if p:
                    run.used = label
                    return p
            except Exception as e:
                errs.append(f"{label}: {e}")
        raise RuntimeError(" | ".join(errs))
    return run


def ecos_item(key, stat, must):
    j = json.loads(get(f"https://ecos.bok.or.kr/api/StatisticItemList/{key}/json/kr/1/200/{stat}/"))
    if "StatisticItemList" not in j:
        raise RuntimeError("ECOS 항목조회 실패: " + str(j.get("RESULT", {}).get("CODE", "")))
    rows = j["StatisticItemList"]["row"]
    for r in rows:
        if must in r["ITEM_NAME"]:
            return r["ITEM_CODE"]
    raise RuntimeError(f"ECOS 항목 없음({must}); 목록: " + ", ".join(r["ITEM_NAME"] for r in rows[:15]))


def ecos(key, stat, must, cycle="D", item_code=None):
    code = item_code or ecos_item(key, stat, must)
    s, e = START.strftime("%Y%m%d"), TODAY.strftime("%Y%m%d")
    j = json.loads(get(f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/1000/{stat}/{cycle}/{s}/{e}/{code}"))
    if "StatisticSearch" not in j:
        raise RuntimeError("ECOS 조회 실패: " + str(j.get("RESULT", {}).get("CODE", "")))
    return [[f"{r['TIME'][:4]}-{r['TIME'][4:6]}-{r['TIME'][6:8]}", float(r["DATA_VALUE"])]
            for r in j["StatisticSearch"]["row"] if r.get("DATA_VALUE") not in (None, "")]


def ecos_usdkrw(key, ecb_latest=None):
    """한국은행 ECOS 731Y003 원/달러 서울 외환시장 종가(15:30)."""
    try:
        pts = ecos(key, "731Y003", "종가", item_code="0000003")
    except Exception:
        pts = ecos(key, "731Y003", "종가")
    if not pts:
        raise RuntimeError("ECOS 원/달러 종가 데이터 없음")
    if ecb_latest:
        d_ecos = dt.date.fromisoformat(pts[-1][0])
        d_ecb = dt.date.fromisoformat(ecb_latest)
        if (d_ecb - d_ecos).days > 2:
            raise RuntimeError(f"ECOS 원/달러 지연({pts[-1][0]} < ECB {ecb_latest})")
    return pts


DIRECT_RSS_FEEDS = (
    ("연합뉴스", "https://www.yna.co.kr/rss/economy.xml"),
    ("연합뉴스", "https://www.yna.co.kr/rss/market.xml"),
    ("연합뉴스", "https://www.yna.co.kr/rss/industry.xml"),
    ("한국경제", "https://www.hankyung.com/feed/economy"),
    ("한국경제", "https://www.hankyung.com/feed/finance"),
    ("한국경제", "https://www.hankyung.com/feed/international"),
    ("뉴시스", "https://www.newsis.com/RSS/economy.xml"),
    ("뉴시스", "https://www.newsis.com/RSS/industry.xml"),
    ("파이낸셜뉴스", "https://www.fnnews.com/rss/r20/fn_realnews_economy.xml"),
    ("파이낸셜뉴스", "https://www.fnnews.com/rss/r20/fn_realnews_industry.xml"),
    ("조선비즈", "https://biz.chosun.com/arc/outboundfeeds/rss/category/economy/?outputType=xml"),
    ("머니투데이", "https://rss.mt.co.kr/mt_news.xml"),
)
GROUP_KEYWORDS = {
    "macro": ("원/달러", "원·달러", "원달러", "환율", "달러", "연준", "기준금리", "금리", "외환", "물가", "국채"),
    "auto": ("자동차", "부품", "현대차", "기아", "완성차", "전기차", "하이브리드", "모빌리티", "차부품", "자동차 관세"),
    "us": ("미 국채", "미국 국채", "연준", "fed", "파월", "미국 금리", "미 금리", "국채금리", "미국", "달러"),
    "kr": ("국고채", "한국은행", "한은", "금통위", "기준금리", "국내 채권", "채권", "대출금리", "국채"),
    "gap": ("금리차", "한미", "원/달러", "원·달러", "원달러", "환율", "외환", "스왑", "달러"),
}
RATE_NEWS_QUERIES = {
    "us": '"미국 국채금리" OR "미 국채 10년물" OR "연준 금리" when:7d',
    "kr": '"한국 국고채 금리" OR "국고채 10년물" OR "한국은행 기준금리" when:7d',
    "gap": '"한미 금리차" OR "원달러 환율 금리" when:7d',
}
WEEKLY_NEWS_QUERIES = {
    "macro": '"원달러 환율" OR "달러 환율" OR "연준 금리" OR "한국은행 기준금리" when:4d',
    "auto": '"자동차 부품" OR "자동차 산업" OR "완성차 수출" OR "현대차 기아" OR "자동차 관세" when:7d',
}
TRUSTED_MEDIA = (
    "연합뉴스", "연합인포맥스", "한국경제", "매일경제", "서울경제",
    "머니투데이", "이데일리", "조선비즈", "파이낸셜뉴스", "아시아경제", "뉴스1", "뉴시스",
)
GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-2.5-flash", "gemini-3.5-flash-lite")
_DIRECT_CACHE = None


def load_direct_rss_articles():
    """연합뉴스·한국경제 공식 RSS에서 원본 직통 URL 기사 목록을 1회 수집·캐싱."""
    global _DIRECT_CACHE
    if _DIRECT_CACHE is not None:
        return _DIRECT_CACHE
    items, seen = [], set()
    for source, url in DIRECT_RSS_FEEDS:
        try:
            xml_text = get(url, tries=2, timeout=15)
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item")[:40]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                desc = (item.findtext("description") or "").strip()
                if not title or not link.startswith("http") or link in seen:
                    continue
                seen.add(link)
                items.append({"title": title[:80], "source": source, "url": link, "pub": pub[:16], "blob": f"{title} {desc[:120]}".lower()})
        except Exception as e:
            print(f"  [direct_rss:{source}] 조회 생략: {e}", flush=True)
    _DIRECT_CACHE = items
    return items


def fetch_direct_candidates(group, limit=6):
    """공식 언론사 직통 RSS 기사 중 해당 주제 키워드 매칭 상위 기사 반환(언론사 분산 우선)."""
    kws = GROUP_KEYWORDS.get(group) or ()
    if not kws:
        return []
    scored = []
    for idx, it in enumerate(load_direct_rss_articles()):
        t_low = it["title"].lower()
        hits = sum(2 for k in kws if k.lower() in t_low) + sum(1 for k in kws if k.lower() in it["blob"])
        if hits > 0:
            scored.append((-hits, idx, it))
    scored.sort(key=lambda x: (x[0], x[1]))
    picked, rest, used_src = [], [], set()
    for _, _, it in scored:
        row = {"title": it["title"], "source": it["source"], "url": it["url"], "pub": it["pub"]}
        if it["source"] not in used_src:
            used_src.add(it["source"])
            picked.append(row)
        else:
            rest.append(row)
    return (picked + rest)[:limit]


def fetch_news_candidates(query, limit=4, group=None):
    """1순위: 언론사 공식 직통 RSS(원본 URL) → 부족할 때만 2순위: Google News KR RSS 폴백."""
    direct = fetch_direct_candidates(group, limit=limit) if group else []
    if len(direct) >= min(2, limit):
        return direct[:limit]
    q = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
    try:
        xml_text = get(url, tries=2, timeout=15)
        root = ET.fromstring(xml_text)
    except Exception:
        return direct
    cands, seen = [], {c["title"] for c in direct}
    for item in root.findall(".//item")[:16]:
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        src_el = item.find("source")
        source = (src_el.text or "").strip() if src_el is not None else ""
        if " - " in raw_title:
            head, tail = raw_title.rsplit(" - ", 1)
            raw_title = head.strip()
            if not source:
                source = tail.strip()
        if not raw_title or not link.startswith("http") or raw_title in seen:
            continue
        seen.add(raw_title)
        trusted = any(m in source for m in TRUSTED_MEDIA)
        cands.append((0 if trusted else 1, raw_title[:80], (source or "뉴스")[:20], link, pub_date[:16]))
    cands.sort(key=lambda x: x[0])
    extra = [{"title": t, "source": s, "url": u, "pub": p} for _, t, s, u, p in cands]
    return (direct + extra)[:limit]


def fetch_rate_news_one(query, group=None):
    """언론사 직통 RSS 우선 최신 기사 1건 추출."""
    cands = fetch_news_candidates(query, limit=1, group=group)
    if not cands:
        return None
    c = cands[0]
    return {"title": c["title"][:72], "source": c["source"], "url": c["url"]}


def _link_html(text, source, url):
    t = html_lib.escape((text or "").strip())
    s = html_lib.escape((source or "뉴스").strip())
    u = html_lib.escape((url or "").strip(), quote=True)
    return f"{t} <a href='{u}' target='_blank' rel='noopener noreferrer'>[{s}]</a>" if u else t


def _metrics_summary(series, plan):
    lines = []
    labels = [
        ("usdkrw", "달러/원", "원", False), ("mxnkrw", "페소/원", "원", False),
        ("cnykrw", "위안/원", "원", False), ("inrkrw", "루피/원", "원", False),
        ("eurkrw", "유로/원", "원", False), ("usdeur", "달러/유로", "EUR", False),
        ("dxy", "달러인덱스", "pt", False), ("us2y", "미국 2년물", "%", True),
        ("us10y", "미국 10년물", "%", True), ("usbase", "미국 기준금리", "%", True),
        ("kr2y", "한국 2년물", "%", True), ("kr10y", "한국 10년물", "%", True),
        ("krbase", "한국 기준금리", "%", True),
    ]
    for k, name, unit, is_rate in labels:
        pts = (series.get(k) or {}).get("points") or []
        if not pts:
            continue
        d_cur, cur = pts[-1]
        prev = pts[-2][1] if len(pts) >= 2 else cur
        wk = pts[-6][1] if len(pts) >= 6 else pts[0][1]
        if is_rate:
            dc = f"{(cur - prev) * 100:+.0f}bp"
            dw = f"1주 {(cur - wk) * 100:+.0f}bp"
        else:
            dc = f"{(cur / prev - 1) * 100:+.2f}%" if prev else "0%"
            dw = f"1주 {(cur / wk - 1) * 100:+.2f}%" if wk else "0%"
        p_txt = ""
        if plan and plan.get(k) is not None:
            pv = plan[k]
            p_txt = f", 27년 사업계획 {pv} 대비 {cur - pv:+.2f}"
        lines.append(f"- {name}({d_cur}): {cur}{unit} (직전대비 {dc}, {dw}{p_txt})")
    if series.get("us10y") and series.get("kr10y"):
        u10 = series["us10y"]["points"][-1][1]
        k10 = series["kr10y"]["points"][-1][1]
        lines.append(f"- 미−한 10년 금리차: {u10 - k10:+.2f}%p")
    return "\n".join(lines)


def _call_gemini_json(api_key, prompt):
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }).encode("utf-8")
    last_err = None
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json", **UA}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=35) as r:
                body = json.loads(r.read().decode("utf-8"))
            txt = body["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(txt)
        except Exception as e:
            last_err = e
            print(f"  [Gemini:{model}] 실패 → 다음 모델 시도: {type(e).__name__} {getattr(e, 'code', '')}", flush=True)
    raise RuntimeError(f"Gemini 호출 실패: {last_err}")


def generate_weekly_ai_brief(api_key, series, plan, pool):
    """그래프 최신 수치 + 최근 금~월 뉴스 후보로 특이사항 1줄·시사점 1줄·금리 3섹션 1줄 JSON 생성."""
    news_lines = [f"[{i}] ({c['group']}) {c['title']} | {c['source']} | {c['pub']}" for i, c in enumerate(pool)]
    prompt = (
        f"오늘 날짜(KST): {TODAY.isoformat()} ({['월','화','수','목','금','토','일'][TODAY.weekday()]}요일)\n"
        "역할: 자동차 부품회사 경영진·임직원용 '주요 경제지표 동향' 대시보드 주간 편집자.\n\n"
        "[최신 그래프 수치]\n"
        f"{_metrics_summary(series, plan)}\n\n"
        "[수집된 최신 뉴스 후보 (번호로만 선택)]\n"
        + "\n".join(news_lines) + "\n\n"
        "[작성 규칙]\n"
        "1. note_text(특이사항): 반드시 [최신 그래프 수치]의 실제 값·방향과 모순 없이 매칭되는 (macro) 그룹 기사를 골라 1문장 요약한다.\n"
        "   (그래프와 직접 연결되는 기사가 약하면 직전 금·토·일~당일 월요일 핵심 거시경제 특이사항 반영)\n"
        "2. imp_text(자동차 부품산업 시사점): 당사·사업계획 환율 같은 회사 내부 기준은 언급하지 말고, 반드시 (auto) 그룹 뉴스에서\n"
        "   자동차산업·자동차부품산업 전반의 주요 이슈·시사점·특이사항(수출·관세·전동화·현지화·원가·환율 영향 등)을 1문장으로 정리한다.\n"
        "   반드시 note_idx와 다른 별도 기사(imp_idx != note_idx)를 선택한다.\n"
        "3. rate_us_text / rate_kr_text / rate_gap_text: 각각 (us)/(kr)/(gap) 그룹 기사 중 그래프 수치와 가장 잘 맞는 기사를 골라 1문장 요약한다.\n"
        "4. 문체·분량 엄수: 모든 문장은 공백 포함 35~52자 이내의 간결한 한국어 1문장. '~함/~됨/~미침' 대신 자연스러운 명사형 종결(예: '~하락 마감', '~확대 전망', '~부담 가중'). 기사 원문 복사·투자 권유 금지.\n"
        "5. URL은 직접 쓰지 말고 반드시 위 후보 목록의 정수 인덱스(0~" + str(len(pool) - 1) + ")만 선택한다.\n"
        "6. 아래 JSON 스키마로만 응답한다:\n"
        '{"note_text":"특이사항 1문장(매크로·환율·금리)","note_idx":0,'
        '"imp_text":"자동차·부품산업 주요 시사점·특이사항 1문장(업계 뉴스 기반, 당사 언급 금지)","imp_idx":0,'
        '"rate_us_text":"미국 국채금리 그래프와 연결된 핵심 1문장","rate_us_idx":0,'
        '"rate_kr_text":"한국 국채금리 그래프와 연결된 핵심 1문장","rate_kr_idx":0,'
        '"rate_gap_text":"미-한 금리차·환율 그래프와 연결된 핵심 1문장","rate_gap_idx":0}'
    )
    res = _call_gemini_json(api_key, prompt)

    def pick(idx_key, text_key, fallback_group, *, require_group=False, exclude_urls=None):
        excl = exclude_urls or set()
        idx = res.get(idx_key)
        valid = isinstance(idx, int) and 0 <= idx < len(pool)
        if valid and require_group and pool[idx]["group"] != fallback_group:
            valid = False
        if valid and pool[idx]["url"] in excl:
            valid = False
        if not valid:
            idx = next(
                (i for i, c in enumerate(pool) if c["group"] == fallback_group and c["url"] not in excl),
                next((i for i, c in enumerate(pool) if c["url"] not in excl), 0),
            )
            cand = pool[idx]
            text = cand["title"][:62]
        else:
            cand = pool[idx]
            text = str(res.get(text_key) or cand["title"]).strip().replace("\n", " ")[:68]
        return text, cand["source"], cand["url"]

    nt, ns, nu = pick("note_idx", "note_text", "macro", require_group=True)
    it, isrc, iu = pick("imp_idx", "imp_text", "auto", require_group=True, exclude_urls={nu})
    ut, usrc, uu = pick("rate_us_idx", "rate_us_text", "us", require_group=True)
    kt, ksrc, ku = pick("rate_kr_idx", "rate_kr_text", "kr", require_group=True)
    gt, gsrc, gu = pick("rate_gap_idx", "rate_gap_text", "gap", require_group=True)
    return {
        "notes": [_link_html(nt, ns, nu)],
        "implications": [_link_html(it, isrc, iu)],
        "rate_news": {
            "us": {"title": ut, "source": usrc, "url": uu},
            "kr": {"title": kt, "source": ksrc, "url": ku},
            "gap": {"title": gt, "source": gsrc, "url": gu},
        },
    }


def collect_rate_news(cfg_rate_news, prev_rate_news, ai_rate_news=None):
    """주 1회 통일: 수동 config → 이번 주 AI 생성분 → 기존 주간 유지(prev) → 비어 있을 때만 직통 RSS 폴백."""
    out = {}
    manual = cfg_rate_news if isinstance(cfg_rate_news, dict) else {}
    ai = ai_rate_news if isinstance(ai_rate_news, dict) else {}
    prev = prev_rate_news if isinstance(prev_rate_news, dict) else {}
    for k, q in RATE_NEWS_QUERIES.items():
        if manual.get(k):
            out[k] = manual[k]
            continue
        if ai.get(k):
            out[k] = ai[k]
            continue
        if prev.get(k):
            out[k] = prev[k]
            continue
        try:
            got = fetch_rate_news_one(q, group=k)
            if got:
                out[k] = got
        except Exception as e:
            print(f"  [rate_news:{k}] RSS 조회 생략: {e}", flush=True)
    return out


def main():
    prev, prev_doc = {}, {}
    if os.path.exists(OUT):
        try:
            prev_doc = json.load(open(OUT, encoding="utf-8"))
            prev = prev_doc.get("series", {})
        except Exception:
            prev, prev_doc = {}, {}
    prev_rate_news = prev_doc.get("rate_news", {})
    series, errors = {}, []
    try:
        cfg = json.load(open("config.json", encoding="utf-8"))
    except Exception as e:  # config.json 문법 오류가 있어도 수집은 계속
        cfg = {}
        errors.append("config.json 형식 오류(따옴표·쉼표 확인): " + type(e).__name__)

    def put(key, name, unit, source, fn):
        print(f"[{key}] 수집 시작", flush=True)
        try:
            pts = [p for p in fn() if p[0] >= str(START)]
            source = getattr(fn, "used", source)
            if not pts:
                raise RuntimeError("데이터 없음")
            series[key] = {"name": name, "unit": unit, "source": source, "asof": pts[-1][0], "points": pts}
        except Exception as e:
            errors.append(f"{key}: {e}")
            if key in prev:
                series[key] = dict(prev[key], stale=True)

    print("수집 시작", NOW.isoformat(timespec="minutes"), flush=True)
    R = {}
    try:
        R = fx_rates()
    except Exception as e:
        errors.append(f"환율(Frankfurter): {e}")

    def from_rates(f):
        def run():
            pts = []
            for d, r in sorted(R.items()):
                try:
                    pts.append([d, round(f(r), 4)])
                except Exception:
                    pass
            return pts
        return run

    key = os.environ.get("ECOS_API_KEY", "").strip()
    ecb = "ECB 기준환율(Frankfurter API)"
    ecb_latest = max(R.keys()) if R else None
    usdkrw_fn = (
        first_ok(
            ("한국은행 ECOS 731Y003 (서울 외환시장 15:30 종가)", lambda: ecos_usdkrw(key, ecb_latest)),
            (ecb, from_rates(lambda r: r["KRW"])),
        )
        if key
        else from_rates(lambda r: r["KRW"])
    )
    put("usdkrw", "달러/원", "원", ecb, usdkrw_fn)
    put("usdmxn", "달러/페소", "MXN", ecb, from_rates(lambda r: r["MXN"]))
    put("mxnkrw", "페소/원", "원", ecb + ", USD 환율로 교차 계산", from_rates(lambda r: r["KRW"] / r["MXN"]))
    put("usdcny", "달러/위안", "CNY", ecb, from_rates(lambda r: r["CNY"]))
    put("cnykrw", "위안/원", "원", ecb + ", USD 환율로 교차 계산", from_rates(lambda r: r["KRW"] / r["CNY"]))
    put("usdinr", "달러/루피", "INR", ecb, from_rates(lambda r: r["INR"]))
    put("inrkrw", "루피/원", "원", ecb + ", USD 환율로 교차 계산", from_rates(lambda r: r["KRW"] / r["INR"]))
    put("usdeur", "달러/유로", "EUR", ecb, from_rates(lambda r: r["EUR"]))
    put("eurkrw", "유로/원", "원", ecb + ", USD 환율로 교차 계산", from_rates(lambda r: r["KRW"] / r["EUR"]))
    put("dxy", "달러인덱스(산식 산출)", "pt", "ECB 기준환율에 DXY 공식 산식 적용(ICE 공식 지수 아님, 소폭 차이 가능)",
        from_rates(lambda r: 50.14348112 * r["EUR"] ** 0.576 * r["JPY"] ** 0.136 * r["GBP"] ** 0.119
                   * r["CAD"] ** 0.091 * r["SEK"] ** 0.042 * r["CHF"] ** 0.036))

    TRL = "미 재무부 일별 국채수익률(Daily Treasury Par Yield Curve)"
    put("us2y", "미국 국채 2년", "%", TRL, first_ok((TRL, lambda: treasury("2 Yr")), ("FRED DGS2", lambda: fred("DGS2"))))
    put("us10y", "미국 국채 10년", "%", TRL, first_ok((TRL, lambda: treasury("10 Yr")), ("FRED DGS10", lambda: fred("DGS10"))))
    put("usbase", "미국 기준금리(상단)", "%", "연방기금금리 목표 상단",
        first_ok(("뉴욕연은 EFFR 목표금리 상단", nyfed_target), ("FRED DFEDTARU(목표 상단)", lambda: fred("DFEDTARU"))))

    if key:
        put("kr2y", "한국 국채 2년", "%", "한국은행 ECOS 817Y002", lambda: ecos(key, "817Y002", "국고채(2년)"))
        put("kr3y", "한국 국채 3년", "%", "한국은행 ECOS 817Y002", lambda: ecos(key, "817Y002", "국고채(3년)"))
        put("kr5y", "한국 국채 5년", "%", "한국은행 ECOS 817Y002", lambda: ecos(key, "817Y002", "국고채(5년)"))
        put("kr10y", "한국 국채 10년", "%", "한국은행 ECOS 817Y002", lambda: ecos(key, "817Y002", "국고채(10년)"))
        put("krbase", "한국 기준금리", "%", "한국은행 ECOS 722Y001", lambda: ecos(key, "722Y001", "기준금리"))
    else:
        errors.append("ECOS_API_KEY 가 설정되지 않았습니다(저장소 Secrets 확인).")
        for k in ("kr2y", "kr3y", "kr5y", "kr10y", "krbase"):
            if k in prev:
                series[k] = dict(prev[k], stale=True)

    # 매주 월요일 08:00(또는 최초 1회 / 수동 refresh_weekly) 주간 특이사항·시사점·금리 뉴스 자동 생성
    iso_week = f"{TODAY.isocalendar().year}-W{TODAY.isocalendar().week:02d}"
    force_brief = os.environ.get("FORCE_WEEKLY_BRIEF", "").strip().lower() in ("1", "true", "yes")
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    auto_notes = prev_doc.get("auto_notes") or []
    auto_imp = prev_doc.get("auto_implications") or []
    auto_week = prev_doc.get("auto_brief_week") or ""
    auto_src = prev_doc.get("auto_brief_source") or ""
    ai_rate_news = None

    need_weekly = (
        force_brief
        or (not auto_notes)
        or (TODAY.weekday() == 0 and auto_week != iso_week)
        or (bool(gemini_key) and auto_src != "gemini")
    )
    if need_weekly:
        pool = []
        for grp, q in list(WEEKLY_NEWS_QUERIES.items()) + list(RATE_NEWS_QUERIES.items()):
            try:
                for c in fetch_news_candidates(q, limit=6, group=grp):
                    pool.append({"group": grp, **c})
            except Exception as e:
                print(f"  [weekly_rss:{grp}] 조회 생략: {e}", flush=True)
        if gemini_key and pool:
            try:
                print(f"[weekly_ai] Gemini 주간 브리핑 생성 시작 ({iso_week}, 후보 {len(pool)}건)", flush=True)
                ai = generate_weekly_ai_brief(gemini_key, series, cfg.get("plan", {}), pool)
                auto_notes = ai["notes"]
                auto_imp = ai["implications"]
                ai_rate_news = ai["rate_news"]
                auto_week = iso_week
                auto_src = "gemini"
                print("[weekly_ai] 주간 브리핑 생성 완료", flush=True)
            except Exception as e:
                print(f"  [weekly_ai] Gemini 실패 → RSS 폴백: {e}", flush=True)
        # GEMINI_API_KEY 미설정 또는 호출 실패 시에도 빈 화면 없이 RSS 1건 자동 폴백
        if not auto_notes and pool:
            m = next((c for c in pool if c["group"] == "macro"), pool[0])
            auto_notes = [_link_html(m["title"][:58], m["source"], m["url"])]
            auto_week = iso_week
            auto_src = "rss"
        if not auto_imp and pool:
            a = next((c for c in pool if c["group"] == "auto"), None)
            if a:
                auto_imp = [_link_html(a["title"][:58], a["source"], a["url"])]

    rate_news = collect_rate_news(cfg.get("rate_news"), prev_rate_news, ai_rate_news=ai_rate_news)
    final_notes = cfg.get("notes") if cfg.get("notes") else auto_notes
    final_imp = cfg.get("implications") if cfg.get("implications") else auto_imp
    out = {
        "generated_at": NOW.isoformat(timespec="minutes"),
        "plan": cfg.get("plan", {}),
        "notes": final_notes,
        "implications": final_imp,
        "auto_notes": auto_notes,
        "auto_implications": auto_imp,
        "auto_brief_week": auto_week,
        "auto_brief_source": auto_src,
        "rate_news": rate_news,
        "errors": errors,
        "series": series,
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"수집 완료: 시리즈 {len(series)}개, 오류 {len(errors)}건")
    for e in errors:
        print(" -", e)


if __name__ == "__main__":
    main()
