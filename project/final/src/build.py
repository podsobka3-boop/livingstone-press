"""Сборка: python build.py → ../Livingstone press - финальный проект.pdf, ../images/*.jpg, ../текст-по-блокам.md"""
import html, re
from pathlib import Path
import yaml
from playwright.sync_api import sync_playwright
from content import make
HERE = Path(__file__).resolve().parent; OUT = HERE.parent; ROOT = OUT.parent.parent
D = yaml.safe_load((HERE/"values.yaml").read_text(encoding="utf-8"))
def _fix(x):  # «да/нет» в YAML — строки
    if isinstance(x, dict):
        if "прогноз" in x: x["прогноз"] = str(x["прогноз"]).lower() in ("да", "true")
        for y in x.values(): _fix(y)
_fix(D)
# итоги считаются из таблиц ниже, вручную их не вписываем
_p, _q = D["просмотры"].values(), D["викторины"].values()
_fp, _fq = any(x["прогноз"] for x in _p), any(x["прогноз"] for x in _q)
D["просмотров"] = {"v": sum(x["v"] for x in _p), "прогноз": _fp}
D["голосов"] = {"v": sum(x["голосов"] for x in _q), "прогноз": _fq}
D["доля"] = {"v": f"{100*sum(x['голосов']/x['просмотров'] for x in _q)/len(_q):.0f}%", "прогноз": _fq}
D["выпусков"] = {"v": len(_p), "прогноз": _fp}
D["викторин"] = {"v": len(_q), "прогноз": _fq}
def V(k):
    x = D[k]; return f'<span class="f">{x["v"]}</span>' if x["прогноз"] else str(x["v"])
def cover(kind, name):
    p = ROOT/("images" if kind == "raw" else "project/final/src/covers")/name
    assert p.exists(), p
    return p.as_uri()
IM, BL = make(V, D, cover)
css = (HERE/"base.css").read_text(encoding="utf-8").replace("FONTS", (ROOT/"fonts").as_uri())
(OUT/"images").mkdir(exist_ok=True)
strip = lambda s: html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</(p|li|ul)>", "\n", re.sub(r'<span class="f">(.*?)</span>', r'\1 [ПРОГНОЗ]', s).replace("<li>", "• ")))).strip()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox","--allow-file-access-from-files"])
    pg = b.new_page(viewport={"width":1242,"height":800}, device_scale_factor=2)
    bad = 0
    for k, h in IM.items():
        t = HERE/"_t.html"; t.write_text(f'<meta charset=utf-8><style>{css}</style>{h}', encoding="utf-8")
        pg.goto(t.as_uri()); pg.wait_for_function("document.fonts.ready.then(()=>true)")
        o = pg.evaluate("""()=>{const r=[];const b=document.querySelector('.bd');if(b){if(b.scrollHeight>b.clientHeight+1)r.push('высота +'+(b.scrollHeight-b.clientHeight));
          const R=b.getBoundingClientRect();b.querySelectorAll('*').forEach(e=>{const q=e.getBoundingClientRect();if(q.right>R.right+2||q.top<R.top-2||q.bottom>R.bottom+2)r.push(e.tagName+' '+e.textContent.slice(0,25))})}
          document.querySelectorAll('img').forEach(i=>{if(!i.naturalWidth)r.push('нет картинки '+i.src)});return r.slice(0,3)}""")
        if o: print("!!", k, o); bad += 1
        pg.locator(".im").screenshot(path=str(OUT/"images"/f"{k}.jpg"), type="jpeg", quality=88)
    pages, md, n = [], ["# Текст по блокам", "", "Порядок блоков совпадает с PDF. Текст копируется в текстовые блоки платформы, картинки лежат в папке `images`.", ""], 0
    for x in BL:
        n += 1
        if x[0] == "cover":
            pages.append(f'<div class="pg cv"><img src="{(OUT/"images"/(x[1]+".jpg")).as_uri()}"><div class="n">Николай Голубев</div><div class="tg"><b>ии-медиа</b><i>презентация</i></div></div>')
            md += [f"## {n}. Обложка", f"Картинка: `images/{x[1]}.jpg`  ", "Тег: **ИИ-медиа**", ""]
        elif x[0] == "sec":
            pages.append(f'<div class="pg sec">{x[1]}</div>'); md += [f"## {n}. РАЗДЕЛ: {x[1]}", ""]
        elif x[0] == "text":
            pages.append(f'<div class="pg tx{" sm" if x[3] else ""}">{f"<h3>{x[1]}</h3>" if x[1] else ""}{x[2]}</div>')
            md += [f"## {n}. Текст{': ' + x[1] if x[1] else ''}", strip(x[2]), ""]
        else:
            pages.append(f'<div class="pg ip"><img src="{(OUT/"images"/(x[1]+".jpg")).as_uri()}"><span>{x[2]}</span></div>')
            md += [f"## {n}. Картинка", f"Файл: `images/{x[1]}.jpg`  ", f"Подпись: {x[2]}", ""]
    t = HERE/"_t.html"; t.write_text(f'<meta charset=utf-8><title>Livingstone press</title><style>{css}</style>'+"".join(pages), encoding="utf-8")
    pg.goto(t.as_uri()); pg.wait_for_function("document.fonts.ready.then(()=>true)")
    for i, o in enumerate(pg.evaluate("[...document.querySelectorAll('.tx')].map(e=>e.scrollHeight-e.clientHeight)")):
        if o > 1: print("!! текстовый блок", i, o)
    pg.pdf(path=str(OUT/"Livingstone press - финальный проект.pdf"), width="1123px", height="794px", print_background=True, prefer_css_page_size=True)
    b.close(); t.unlink()
(OUT/"текст-по-блокам.md").write_text("\n".join(md), encoding="utf-8")
print("страниц:", len(pages), "картинок:", len(IM), "проблем:", bad)
print("прогнозных значений:", sum(1 for k,x in D.items() if isinstance(x,dict) and x.get("прогноз"))+sum(x["прогноз"] for g in ("просмотры","викторины") for x in D[g].values()))
