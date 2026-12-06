"""Сайтуудыг жинхэнэ интернэт дээр шалгах (GitHub Actions → «Sites check» эсвэл гараар):
    python tools/check_sites.py "Comix,Akaza Scans,Asura Scans"
Хөдөлгүүрийг (Suwayomi) татаж асаагаад, Keiyoushi repo-оос нэрлэсэн өргөтгөлүүдийг суулгана. Дараа нь өргөтгөл бүр болон
програмд суулгасан сайт бүрийг: жагсаалт → хайлт → манга → бүлгийн зураг гэсэн дарааллаар шалгаж, алдаатай бол автомат
засвар (core/doctor.py) хийгээд дахин шалгана. Үр дүнг хүснэгтээр хэвлэнэ."""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import doctor, engine, store  # noqa: E402
from core.sources import build as build_own  # noqa: E402
from core.sources import suwayomi as SW  # noqa: E402

KEIYOUSHI = "https://raw.githubusercontent.com/keiyoushi/extensions/repo/index.min.json"


def log(*a):
    print(*a, flush=True)


def wait(cond, secs, what):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(2)
    raise RuntimeError(f"{what}: хугацаа дууслаа")


def start_engine():
    settings = store.load("settings")
    settings["engine_mode"] = "builtin"
    store.save("settings", settings)
    if not engine.find(settings)[1]:
        log("Хөдөлгүүр татаж байна…")
        engine.auto_download()
        wait(lambda: not engine.state["import"]["running"], 900, "татах")
        if not engine.state["import"].get("ok"):
            raise RuntimeError("Хөдөлгүүр татагдсангүй: " + str(engine.state["import"].get("error")))
    import threading
    threading.Thread(target=engine.start, daemon=True).start()
    wait(lambda: engine.state["status"] in ("running", "error", "missing"), 400, "асах")
    if engine.state["status"] != "running":
        raise RuntimeError("Хөдөлгүүр асаагүй: " + engine.state["message"])
    log("Хөдөлгүүр:", engine.state["message"])


def install(names):
    settings = store.load("settings")
    try:
        SW.add_store(settings, KEIYOUSHI)
    except Exception as e:
        log("repo нэмэх:", e)
    exts = SW.extensions(settings, refresh=True)
    log(f"Repo-д {len(exts)} өргөтгөл байна")
    for n in names:
        cand = [e for e in exts if e["name"].lower().replace("tachiyomi: ", "") == n.lower()] or \
               [e for e in exts if n.lower() in e["name"].lower()]
        cand.sort(key=lambda e: (e.get("lang") not in ("en", "all"), len(e["name"])))
        if not cand:
            log(f"  ✗ «{n}» өргөтгөл repo-д алга")
            continue
        e = cand[0]
        if not e.get("isInstalled"):
            try:
                SW.update_extension(settings, e["pkgName"], "install")
                log(f"  + {e['name']} ({e['lang']}) суулгалаа")
            except Exception as ex:
                log(f"  ✗ {e['name']} суулгагдсангүй: {ex}")


def check(src):
    """-> (алхам бүрийн үр дүн dict, алдааны мессеж эсвэл "")"""
    res = {}
    try:
        p = src.popular(1)
        items = p.get("items") or []
        res["жагсаалт"] = len(items)
        if not items:
            return res, "жагсаалт хоосон"
        word = next((w for w in items[0]["title"].split() if len(w) > 3), items[0]["title"].split()[0])
        try:
            res["хайлт"] = len(src.search(word, 1).get("items") or [])
        except Exception as e:
            res["хайлт"] = "✗ " + str(e)[:80]
        for it in items[:4]:  # зарим манга бүлэггүй (гадны сайт руу холбосон) байдаг — дараагийнхыг үзнэ
            d = src.details(it["id"])
            chs = [c for c in d.get("chapters") or [] if not c.get("locked")]
            res["бүлэг"] = len(d.get("chapters") or [])
            if chs:
                break
        if not chs:
            return res, "бүлэг олдсонгүй"
        pages = src.pages(chs[-1]["id"])
        res["зураг"] = len(pages)
        return res, "" if pages else "зураг олдсонгүй"
    except Exception as e:
        return res, str(e)[:200]


def main():
    names = [x.strip() for x in (sys.argv[1] if len(sys.argv) > 1 else "").split(",") if x.strip()]
    settings = store.load("settings")
    targets = []
    if names:
        start_engine()
        install(names)
        settings = store.load("settings")
        for s in SW.list_sources(settings, force=True):
            if any(n.lower() in s["name"].lower() for n in names):
                targets.append((s["id"], s["name"], lambda sid=s["id"]: SW.build(sid, store.load("settings"))))
    for s in store.load("sites"):
        targets.append((s["id"], s["name"], lambda sid=s["id"]: build_own(next(x for x in store.load("sites") if x["id"] == sid))))
    rows = []
    for sid, name, mk in targets:
        log(f"\n=== {name} ({sid})")
        res, errmsg = check(mk())
        fixed = ""
        if errmsg:
            log("  алдаа:", errmsg)
            r = doctor.fix(sid, lambda x: mk())
            for st in r["steps"]:
                log("  засвар:", st)
            if r["changed"] or r["ok"]:
                res, errmsg = check(mk())
                fixed = "засагдсан ✓" if not errmsg else "засвар хийсэн, гэхдээ ✗"
        log("  ", res, "OK" if not errmsg else "✗ " + errmsg)
        if errmsg and sid.startswith("sw:"):
            try:
                with open(os.path.join(store.DATA, "engine.log"), encoding="utf-8", errors="replace") as f:
                    tail = [x for x in f.read().splitlines() if "WARN" in x or "ERROR" in x or "Exception" in x][-6:]
                for x in tail:
                    log("   [engine]", x[:300])
            except OSError:
                pass
        rows.append((name, res, errmsg, fixed))
    out = ["| Сайт | Жагсаалт | Хайлт | Бүлэг | Зураг | Дүн |", "|---|---|---|---|---|---|"]
    for name, res, errmsg, fixed in rows:
        out.append(f"| {name} | {res.get('жагсаалт', '—')} | {res.get('хайлт', '—')} | {res.get('бүлэг', '—')} | "
                   f"{res.get('зураг', '—')} | {('✓ ' + fixed) if not errmsg else '✗ ' + errmsg.replace('|', '/')} |")
    table = "\n".join(out)
    log("\n" + table)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(table + "\n")
    ok = sum(1 for r in rows if not r[2])
    log(f"\n{ok}/{len(rows)} сайт ажиллаж байна")


if __name__ == "__main__":
    main()
