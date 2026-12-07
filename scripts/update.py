"""로또 6/45 당첨번호를 받아 data/draws.csv에 누적하고, data/lotto.json에 5개 조합을 계산해 저장한다.

- 데이터 출처: 동행복권 /lt645/selectPstLt645InfoNew.do (한 번 요청에 10개 회차)
- 이미 저장된 회차 다음부터만 받는다 (처음 실행 시 1회부터 전부).
- 보너스 번호는 통계에서 제외한다.
"""

import csv
import json
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "data" / "draws.csv"
JSON_PATH = ROOT / "data" / "lotto.json"
API = "https://www.dhlottery.co.kr/lt645/selectPstLt645InfoNew.do"
FIELDS = ["round", "date", "n1", "n2", "n3", "n4", "n5", "n6", "bonus"]
RECENT_MONTHS = 3


def fetch(params):
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (lotto-stats updater)",
        "Accept": "application/json",
    })
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                body = json.loads(res.read().decode("utf-8"))
            return (body.get("data") or {}).get("list") or []
        except Exception:
            if attempt == 2:
                raise
            time.sleep(3)


def to_row(item):
    ymd = str(item["ltRflYmd"])
    return {
        "round": int(item["ltEpsd"]),
        "date": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}",
        **{f"n{i}": int(item[f"tm{i}WnNo"]) for i in range(1, 7)},
        "bonus": int(item["bnsWnNo"]),
    }


def load_rows():
    if not CSV_PATH.exists():
        return {}
    with CSV_PATH.open(encoding="utf-8") as f:
        return {int(r["round"]): {k: (r[k] if k == "date" else int(r[k])) for k in FIELDS}
                for r in csv.DictReader(f)}


def update_rows(rows):
    if not rows:
        # 1~10회 (center 조회는 기준 회차 주변 10개를 준다)
        for item in fetch({"srchDir": "center", "srchLtEpsd": 1}):
            rows[int(item["ltEpsd"])] = to_row(item)
    added = 0
    while True:
        cursor = max(rows)
        items = [i for i in fetch({"srchDir": "latest", "srchCursorLtEpsd": cursor})
                 if int(i["ltEpsd"]) > cursor]
        if not items:
            break
        for item in items:
            rows[int(item["ltEpsd"])] = to_row(item)
            added += 1
        time.sleep(0.3)
    # 빠진 회차가 없는지 확인
    missing = [n for n in range(1, max(rows) + 1) if n not in rows]
    if missing:
        raise RuntimeError(f"빠진 회차가 있습니다: {missing[:20]}")
    return added


def save_rows(rows):
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CSV_PATH.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for n in sorted(rows):
            w.writerow(rows[n])


def nums(row):
    return [row[f"n{i}"] for i in range(1, 7)]


def months_before(d, months):
    y, m = d.year, d.month - months
    while m <= 0:
        m += 12
        y -= 1
    day = min(d.day, [31, 29 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return date(y, m, day)


def pick(counts, total, most):
    """6개 번호 선택. 횟수가 같으면 전체 누적 횟수로, 그래도 같으면 작은 번호 순."""
    if most:
        key = lambda n: (-counts[n], -total[n], n)
    else:
        key = lambda n: (counts[n], total[n], n)
    return sorted(sorted(range(1, 46), key=key)[:6])


def analyze(rows):
    ordered = [rows[n] for n in sorted(rows)]
    latest = ordered[-1]
    latest_date = date.fromisoformat(latest["date"])
    since = months_before(latest_date, RECENT_MONTHS)
    recent = [r for r in ordered if date.fromisoformat(r["date"]) > since]

    total = Counter(n for r in ordered for n in nums(r))
    recent_cnt = Counter(n for r in recent for n in nums(r))

    def combo(title, desc, numbers, counts):
        return {"title": title, "desc": desc, "numbers": numbers,
                "counts": [counts[n] for n in numbers] if counts is not None else None}

    combos = [
        combo("전체 최다 출현", f"1회~{latest['round']}회 전체에서 가장 많이 나온 번호 6개",
              pick(total, total, True), total),
        combo("전체 최소 출현", f"1회~{latest['round']}회 전체에서 가장 적게 나온 번호 6개",
              pick(total, total, False), total),
        combo("최근 3개월 최다 출현",
              f"{recent[0]['round']}회~{latest['round']}회 ({len(recent)}회)에서 가장 많이 나온 번호 6개",
              pick(recent_cnt, total, True), recent_cnt),
        combo("최근 3개월 최소 출현",
              f"{recent[0]['round']}회~{latest['round']}회 ({len(recent)}회)에서 가장 적게 나온 번호 6개",
              pick(recent_cnt, total, False), recent_cnt),
        {"title": "지난주 당첨번호", "desc": f"{latest['round']}회 ({latest['date']} 추첨)",
         "numbers": nums(latest), "bonus": latest["bonus"], "counts": None},
    ]

    kst = timezone(timedelta(hours=9))
    return {
        "updatedAt": datetime.now(kst).strftime("%Y-%m-%d %H:%M"),
        "latestRound": latest["round"],
        "latestDate": latest["date"],
        "totalDraws": len(ordered),
        "recent": {"from": recent[0]["round"], "to": latest["round"],
                   "fromDate": recent[0]["date"], "draws": len(recent)},
        "combos": combos,
        "frequency": {
            "total": [total[n] for n in range(1, 46)],
            "recent": [recent_cnt[n] for n in range(1, 46)],
        },
    }


def main():
    rows = load_rows()
    added = update_rows(rows)
    save_rows(rows)
    result = analyze(rows)
    JSON_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"새로 추가된 회차: {added}개, 최신 {result['latestRound']}회 ({result['latestDate']})")
    for c in result["combos"]:
        print(f"- {c['title']}: {c['numbers']}")


if __name__ == "__main__":
    main()
