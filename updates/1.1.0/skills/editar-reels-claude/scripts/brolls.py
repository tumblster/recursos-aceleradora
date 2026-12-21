#!/usr/bin/env python3
"""B-rolls de stock · Aceleradora (v1.1.0). Solo biblioteca estándar + ffmpeg.

Subcomandos:
  pixabay  "consulta" [--vertical] [--n 20]          busca en Pixabay (respaldo; caché de 24 h)
  buscar   --carpeta RAIZ "texto"                    busca en la biblioteca propia antes de ir a internet
  descargar --carpeta RAIZ --fuente pexels|pixabay --id N --etiquetas "a, b" [--url URL] [...]
  preparar --carpeta RAIZ --clip ID --duracion D --salida REEL/brolls/01.mp4 [--desde S] [--zoom 1.06] [--reel NOMBRE]
  propuesta --entrada propuesta.json --salida propuesta.html   página para aprobar una ronda entera

La búsqueda en Pexels se hace con el navegador de Claude (docs/brolls.md): Pexels bloquea
las búsquedas automáticas, pero permite descargar el archivo del clip elegido.
"""
import argparse, hashlib, html, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ESTADO = Path(__file__).resolve().parents[2].parent / "aceleradora"   # ~/.claude/aceleradora
CACHE = ESTADO / "cache" / "pixabay"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
MAX_CLIP = 400 * 1024**2
LICENCIAS = {"pexels": "Licencia de Pexels (uso comercial gratis, sin atribución obligatoria)",
             "pixabay": "Licencia de contenido de Pixabay (uso comercial gratis, sin atribución obligatoria)"}
HOSTS = {"pexels": ("www.pexels.com", "videos.pexels.com"), "pixabay": ("cdn.pixabay.com", "pixabay.com")}


def salir(msg, code=1):
    print(json.dumps({"estado": "error", "detalle": msg}, ensure_ascii=False)); sys.exit(code)


def clave(nombre):
    if os.environ.get(nombre.upper() + "_KEY"):
        return os.environ[nombre.upper() + "_KEY"]
    p = ESTADO / "claves.json"
    try:
        v = json.loads(p.read_text(encoding="utf-8-sig")).get(nombre)
    except (OSError, ValueError):
        v = None
    if not v or not isinstance(v, str) or "PEGA" in v:
        salir(f"Falta la clave de {nombre} en {p}. Pídele al distribuidor el paquete de actualización con la clave.")
    return v


# ---------- biblioteca ----------
def raiz_biblioteca(carpeta):
    r = Path(carpeta).expanduser().resolve()
    if not (r / "Mi estilo").is_dir():
        salir("--carpeta debe ser la raíz del proyecto (la que contiene «Mi estilo»)")
    b = r / "Biblioteca b-rolls"; (b / "clips").mkdir(parents=True, exist_ok=True)
    return b


def leer_bib(b):
    p = b / "biblioteca.json"
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8-sig"))
    return {"schema": 1, "clips": []}


def guardar_bib(b, d):
    tmp = b / "biblioteca.json.tmp"
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8"); os.replace(tmp, b / "biblioteca.json")


VACIAS = set("a al de del el en la las lo los o u y e un una unos unas con sin por para que se su sus mientras "
             "the of and or with in on at to an".split())


def norm(s):
    s = s.lower()
    for a, c in zip("áéíóúüñ", "aeiouun"): s = s.replace(a, c)
    return [w for w in re.findall(r"[a-z0-9]+", s) if w not in VACIAS]


def cmd_buscar(a):
    b = raiz_biblioteca(a.carpeta); q = {w[:4] for w in norm(a.texto)}; res = []
    for c in leer_bib(b)["clips"]:
        palabras = {w[:4] for w in norm(" ".join(c.get("etiquetas", [])) + " " + c.get("descripcion", ""))}   # raíz: comer ~ comiendo
        n = len(q & palabras)
        if n and (b / c["archivo"]).is_file():
            res.append({**c, "coincidencias": n, "ruta": str(b / c["archivo"])})
    res.sort(key=lambda c: (-c["coincidencias"], -len(c.get("usado_en", []))))
    print(json.dumps({"estado": "ok", "clips": res[:a.n]}, ensure_ascii=False, indent=2))


# ---------- Pixabay (respaldo) ----------
def cmd_pixabay(a):
    params = {"q": a.consulta[:100], "per_page": max(3, min(a.n, 50)), "safesearch": "true", "video_type": "film"}
    llave = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()[:24]
    cache = CACHE / f"{llave}.json"
    if cache.is_file() and time.time() - cache.stat().st_mtime < 24 * 3600:
        data = json.loads(cache.read_text(encoding="utf-8-sig"))
    else:
        url = "https://pixabay.com/api/videos/?" + urllib.parse.urlencode({**params, "key": clave("pixabay")})
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Aceleradora-brolls/1"}), timeout=15) as r:
                data = json.loads(r.read(2_000_000))
        except urllib.error.HTTPError as e:
            salir("Pixabay está saturado (límite por minuto); espera un minuto e intenta de nuevo" if e.code == 429 else f"Pixabay respondió {e.code}")
        except OSError as e:
            salir(f"Sin conexión con Pixabay: {e}")
        CACHE.mkdir(parents=True, exist_ok=True); cache.write_text(json.dumps(data), encoding="utf-8")
    out = []
    for h in data.get("hits", []):
        v = h.get("videos", {})
        mejor = next((v[k] for k in ("large", "medium", "small") if v.get(k, {}).get("url")), None)
        if not mejor: continue
        ancho, alto = mejor["width"], mejor["height"]
        if a.vertical and alto <= ancho: continue
        out.append({"fuente": "pixabay", "id": h["id"], "descripcion": h.get("tags", ""), "ancho": ancho, "alto": alto,
                    "duracion": h.get("duration"), "miniatura": mejor.get("thumbnail"), "pagina": h.get("pageURL"),
                    "autor": h.get("user"), "url": mejor["url"]})
    print(json.dumps({"estado": "ok", "fuente": "pixabay", "resultados": out}, ensure_ascii=False, indent=2))


# ---------- descarga ----------
class SoloHosts(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts): self.hosts = hosts
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).hostname not in self.hosts:
            raise urllib.error.URLError("Redirección a un sitio no permitido: " + newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def bajar(url, fuente, destino):
    host = urllib.parse.urlparse(url).hostname
    if urllib.parse.urlparse(url).scheme != "https" or host not in HOSTS[fuente]:
        salir("Solo se descargan clips de Pexels o Pixabay por https")
    op = urllib.request.build_opener(SoloHosts(HOSTS[fuente]))
    with op.open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as r:
        if not r.headers.get("Content-Type", "").startswith("video/"):
            salir("El enlace no devolvió un video")
        tmp = destino.with_suffix(".part"); total = 0
        with open(tmp, "wb") as f:
            while True:
                b = r.read(1 << 20)
                if not b: break
                total += len(b)
                if total > MAX_CLIP: f.close(); tmp.unlink(); salir("Clip demasiado grande")
                f.write(b)
    os.replace(tmp, destino)


def probe(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                        "-of", "json", str(p)], capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    s = (j.get("streams") or [{}])[0]
    return s.get("width"), s.get("height"), round(float(j.get("format", {}).get("duration", 0)), 2)


def cmd_descargar(a):
    b = raiz_biblioteca(a.carpeta); bib = leer_bib(b)
    cid = f"{a.fuente}-{int(a.id)}"
    previo = next((c for c in bib["clips"] if c["id"] == cid and (b / c["archivo"]).is_file()), None)
    if previo:
        print(json.dumps({"estado": "ya_en_biblioteca", "clip": previo, "ruta": str(b / previo["archivo"])}, ensure_ascii=False, indent=2)); return
    if a.fuente == "pexels":
        # Siempre el original: los nombres «hd_1080» de Pexels a veces son 720p. preparar lo reduce a 1080x1920.
        url = f"https://www.pexels.com/download/video/{int(a.id)}/"
        pagina = a.pagina or f"https://www.pexels.com/video/{int(a.id)}/"
    else:
        if not a.url: salir("Para Pixabay pasa --url (el campo url que devolvió la búsqueda)")
        url, pagina = a.url, a.pagina or f"https://pixabay.com/videos/id-{int(a.id)}/"
    archivo = Path("clips") / f"{cid}.mp4"
    try:
        bajar(url, a.fuente, b / archivo)
    except OSError as e:
        salir(f"No se pudo descargar: {e}")
    w, h, d = probe(b / archivo)
    clip = {"id": cid, "fuente": a.fuente, "pagina": pagina, "autor": a.autor or "", "licencia": LICENCIAS[a.fuente],
            "etiquetas": [e.strip() for e in a.etiquetas.split(",") if e.strip()], "descripcion": a.descripcion or "",
            "archivo": archivo.as_posix(), "ancho": w, "alto": h, "duracion": d,
            "descargado": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "usado_en": []}
    bib["clips"] = [c for c in bib["clips"] if c["id"] != cid] + [clip]; guardar_bib(b, bib)
    print(json.dumps({"estado": "descargado", "clip": clip, "ruta": str(b / archivo)}, ensure_ascii=False, indent=2))


# ---------- preparar para el reel ----------
def cmd_preparar(a):
    b = raiz_biblioteca(a.carpeta); bib = leer_bib(b)
    c = next((c for c in bib["clips"] if c["id"] == a.clip), None)
    if not c: salir("Ese clip no está en la biblioteca: " + a.clip)
    src = b / c["archivo"]; d = float(a.duracion)
    if d <= 0.2: salir("Duración demasiado corta")
    desde = float(a.desde if a.desde is not None else max(0.0, min(1.0, (c.get("duracion") or d) - d)))
    if c.get("duracion") and desde + d > c["duracion"] + 0.01:
        desde = max(0.0, c["duracion"] - d)
        if c["duracion"] < d: salir(f"El clip dura {c['duracion']} s y necesitas {d} s; elige otro o acorta el tramo")
    n = max(1, round(d * a.fps)); z = a.zoom
    vf = (f"scale=2160:3840:force_original_aspect_ratio=increase:flags=lanczos,crop=2160:3840,fps={a.fps},"
          f"zoompan=z='1+({z}-1)*on/{n}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d=1:s=1080x1920:fps={a.fps},setsar=1,format=yuv420p")
    out = Path(a.salida).expanduser().resolve(); out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{desde:.3f}", "-i", str(src), "-t", f"{d:.3f}", "-an", "-vf", vf,
                        "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-r", str(a.fps), str(out)], capture_output=True, text=True)
    if r.returncode: salir("ffmpeg no pudo preparar el clip: " + r.stderr[-400:])
    if a.reel and a.reel not in c["usado_en"]:
        c["usado_en"].append(a.reel); guardar_bib(b, bib)
    print(json.dumps({"estado": "ok", "salida": str(out), "duracion": d, "desde": round(desde, 3),
                      "pieza": {"archivo": str(out), "t": None, "broll": a.clip}}, ensure_ascii=False, indent=2))


# ---------- página de aprobación ----------
def cmd_propuesta(a):
    d = json.loads(Path(a.entrada).read_text(encoding="utf-8-sig")); e = html.escape
    bloques = []
    for reel in d.get("reels", []):
        filas = []
        for i, m in enumerate(reel.get("momentos", []), 1):
            clips = "".join(
                f'<a class="c" href="{e(c.get("pagina",""))}" target="_blank"><img src="{e(c.get("miniatura",""))}" loading="lazy">'
                f'<span>{e(c.get("fuente","").capitalize())} · {e(str(c.get("calidad","")))}{" · ya en tu biblioteca" if c.get("biblioteca") else ""}</span>'
                f'<small>{e(c.get("que_se_ve",""))}</small></a>' for c in m.get("clips", []))
            filas.append(f'<div class="m"><div class="t"><b>{i} · {e(str(m.get("segundo","")))} s</b><q>{e(m.get("frase",""))}</q>'
                         f'<em>{e(m.get("por_que",""))}</em></div><div class="cs">{clips}</div></div>')
        bloques.append(f'<section><h2>{e(reel.get("nombre",""))}</h2>{"".join(filas) or "<p>Sin b-rolls en este reel.</p>"}</section>')
    pagina = f"""<!doctype html><meta charset="utf-8"><title>B-rolls propuestos</title>
<style>body{{font:15px system-ui,sans-serif;margin:24px;background:#f6f4f0;color:#222}}h1{{margin:0 0 4px}}section{{background:#fff;border-radius:14px;padding:16px 20px;margin:18px 0}}
.m{{display:flex;gap:16px;border-top:1px solid #eee;padding:12px 0}}.t{{width:260px;flex:none}}.t q{{display:block;margin:6px 0;font-style:italic}}.t em{{color:#777;font-size:13px}}
.cs{{display:flex;gap:10px;flex-wrap:wrap}}.c{{width:150px;text-decoration:none;color:#222}}.c img{{width:150px;height:266px;object-fit:cover;border-radius:10px;background:#ddd}}
.c span{{display:block;font-size:12px;font-weight:600}}.c small{{color:#666;font-size:12px}}</style>
<h1>B-rolls propuestos</h1><p>Toca una miniatura para ver el clip completo. Responde en el chat qué cambiarías; si todo está bien, di «apruebo».</p>{"".join(bloques)}"""
    Path(a.salida).write_text(pagina, encoding="utf-8")
    print(json.dumps({"estado": "ok", "salida": str(Path(a.salida).resolve())}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("pixabay"); p.add_argument("consulta"); p.add_argument("--vertical", action="store_true"); p.add_argument("--n", type=int, default=20)
    p = sp.add_parser("buscar"); p.add_argument("--carpeta", required=True); p.add_argument("texto"); p.add_argument("--n", type=int, default=10)
    p = sp.add_parser("descargar"); p.add_argument("--carpeta", required=True); p.add_argument("--fuente", choices=["pexels", "pixabay"], required=True)
    p.add_argument("--id", required=True); p.add_argument("--etiquetas", required=True); p.add_argument("--descripcion"); p.add_argument("--url")
    p.add_argument("--pagina"); p.add_argument("--autor"); p.add_argument("--ancho", type=int); p.add_argument("--alto", type=int)
    p = sp.add_parser("preparar"); p.add_argument("--carpeta", required=True); p.add_argument("--clip", required=True); p.add_argument("--duracion", required=True)
    p.add_argument("--salida", required=True); p.add_argument("--desde"); p.add_argument("--zoom", type=float, default=1.06); p.add_argument("--fps", type=int, default=30); p.add_argument("--reel")
    p = sp.add_parser("propuesta"); p.add_argument("--entrada", required=True); p.add_argument("--salida", required=True)
    a = ap.parse_args()
    {"pixabay": cmd_pixabay, "buscar": cmd_buscar, "descargar": cmd_descargar, "preparar": cmd_preparar, "propuesta": cmd_propuesta}[a.cmd](a)


if __name__ == "__main__":
    main()
