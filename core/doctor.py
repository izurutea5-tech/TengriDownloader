"""Ажиллахгүй байгаа эх сурвалжийг автоматаар оношилж засах.

Өргөтгөл (Suwayomi, sw:…):
  1. repo-гийн жагсаалтыг шинэчилнэ → өргөтгөлд шинэ хувилбар гарсан бол суулгана (сайт өөрчлөгдсөний засвар ихэнхдээ ингэж ирдэг)
  2. repo-оос хасагдсан (obsolete) бол хэлнэ
  3. дахин шалгана
Өөрийн сайт (madara / mangathemesia / …):
  1. домэйн солигдсон эсэх (redirect) → base_url-ийг шинэчилнэ
  2. сайтын загвар, манга замыг (manga_path) дахин танина → өөрчлөгдсөн бол шинэчилнэ
  3. Cloudflare бол хэрэглэгчээр баталгаажуулуулна
  4. дахин шалгана
"""
import time
from urllib.parse import urlparse

from . import http, store
from . import sources as S
from .sources import suwayomi as SW

Q_SRC_EXT = "query($id: LongString!) { source(id: $id) { id baseUrl extension { pkgName name versionName hasUpdate isObsolete isInstalled } } }"

_last = {}  # sid -> time: нэг сайтыг минутад нэгээс олон удаа засахгүй


def _probe(src):
    """Сайт ажиллаж байгаа эсэхийг шалгана: жагсаалт ирж, хоосон биш байх."""
    r = src.popular(1)
    if not r.get("items"):
        raise http.HttpError("Жагсаалт хоосон ирлээ")
    return len(r["items"])


def _fix_suwayomi(sid, settings, steps):
    c = SW.client(settings)
    info = c.gql(Q_SRC_EXT, {"id": sid[len(SW.PREFIX):]})["source"] or {}
    ext = info.get("extension") or {}
    pkg = ext.get("pkgName")
    if not pkg:
        steps.append("Өргөтгөлийн мэдээлэл олдсонгүй")
        return False
    steps.append(f"Өргөтгөл: {ext.get('name') or pkg} v{ext.get('versionName') or '?'}")
    try:
        SW.extensions(settings, refresh=True)
        steps.append("Repo-гийн жагсаалтыг шинэчиллээ")
    except Exception as e:
        steps.append(f"Repo шинэчлэгдсэнгүй: {e}")
    ext = (c.gql(Q_SRC_EXT, {"id": sid[len(SW.PREFIX):]})["source"] or {}).get("extension") or ext
    changed = False
    if ext.get("hasUpdate"):
        e = SW.update_extension(settings, pkg, "update")
        steps.append(f"Өргөтгөлийг шинэ хувилбар руу шинэчиллээ → v{(e or {}).get('versionName') or '?'}")
        changed = True
    elif ext.get("isObsolete"):
        steps.append("Энэ өргөтгөлийг repo-оос хассан байна (сайт хаагдсан эсвэл нэр нь солигдсон байж магадгүй). "
                     "«Өргөтгөл» хэсгээс ижил нэртэй шинэ өргөтгөл байгаа эсэхийг шалгаарай.")
    else:
        steps.append("Өргөтгөл хамгийн сүүлийн хувилбартай байна")
    return changed


def _fix_own(sid, settings, steps):
    sites = store.load("sites")
    site = next((s for s in sites if s["id"] == sid), None)
    if not site:
        return False
    if site.get("type") in ("mangadex", "comix"):
        steps.append("Энэ сайт тусгай API ашигладаг — тохиргоо өөрчлөх шаардлагагүй")
        return False
    base = site["base_url"].rstrip("/")
    changed = False
    try:
        r = http.get(base + "/", retries=2)
        final = getattr(r, "url", "") or ""
        fp, bp = urlparse(final), urlparse(base)
        if fp.netloc and fp.netloc.replace("www.", "") != bp.netloc.replace("www.", ""):
            new = f"{fp.scheme}://{fp.netloc}"
            steps.append(f"Сайт шинэ хаяг руу нүүсэн байна: {bp.netloc} → {fp.netloc}")
            site["base_url"] = new
            base = new
            changed = True
    except http.HttpError as e:
        if "Cloudflare" in str(e):
            steps.append("Cloudflare хамгаалалт — «Баталгаажуулах» товчоор шалгалтыг нэг удаа давна уу")
            return False
        steps.append(f"Сайт руу холбогдож чадсангүй: {e}")
    try:
        d = S.detect(base + "/")
        upd = {}
        if d.get("type") and d["type"] != "generic" and d["type"] != site.get("type"):
            upd["type"] = d["type"]
        if d.get("manga_path") and d["manga_path"] != site.get("manga_path"):
            upd["manga_path"] = d["manga_path"]
        if upd:
            steps.append("Сайтын бүтэц өөрчлөгдсөн байна: " + ", ".join(f"{k}: {site.get(k) or '—'} → {v}" for k, v in upd.items()))
            site.update(upd)
            changed = True
        else:
            steps.append("Сайтын загвар өөрчлөгдөөгүй")
    except Exception as e:
        steps.append(f"Сайтыг дахин таньж чадсангүй: {e}")
    if changed:
        store.save("sites", sites)
    return changed


def fix(sid, build):
    """build(sid) -> Source. Буцаах: {"ok": bool, "steps": [...], "changed": bool}"""
    steps = []
    now = time.time()
    if now - _last.get(sid, 0) < 60:
        return {"ok": False, "changed": False, "steps": ["Саяхан засвар хийсэн — нэг минутын дараа дахин оролдоно уу"]}
    _last[sid] = now
    settings = store.load("settings")
    try:
        changed = _fix_suwayomi(sid, settings, steps) if sid.startswith(SW.PREFIX) else _fix_own(sid, settings, steps)
    except Exception as e:
        steps.append(f"Оношлох үед алдаа: {e}")
        changed = False
    try:
        n = _probe(build(sid))
        steps.append(f"Шалгалт: ажиллаж байна ✓ ({n} манга ирлээ)")
        return {"ok": True, "changed": changed, "steps": steps}
    except Exception as e:
        steps.append(f"Шалгалт: ажиллахгүй хэвээр — {e}")
        return {"ok": False, "changed": changed, "steps": steps}


def auto_update_extensions(settings):
    """Асах үед: суулгасан өргөтгөлүүдэд шинэ хувилбар байвал бүгдийг шинэчилнэ."""
    done = []
    for e in SW.extensions(settings, refresh=True):
        if e.get("isInstalled") and e.get("hasUpdate"):
            try:
                SW.update_extension(settings, e["pkgName"], "update")
                done.append(e.get("name") or e["pkgName"])
            except Exception as ex:
                print("ext update failed:", e.get("pkgName"), ex, flush=True)
    return done
