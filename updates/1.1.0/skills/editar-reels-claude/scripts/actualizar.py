#!/usr/bin/env python3
"""Actualizador de Aceleradora (v1.1.0): solo stdlib; nunca descarga/instala código al comprobar.

Dos vías:
- Updates parciales (desde v1.1.0): `updates/catalogo.json` del repo público lista cada update con su
  versión base y su fecha de publicación; los archivos se descargan de `updates/<versión>/skills/…` y se
  verifican con el SHA-256 de su manifiesto. También se instalan desde un ZIP/carpeta local (--paquete).
- Kit completo (v1.0.2): ficha `actualizaciones.json` + ZIP privado (se conserva tal cual).
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone

URL = 'https://raw.githubusercontent.com/tumblster/recursos-aceleradora/main/actualizaciones.json'
RAW = 'https://raw.githubusercontent.com/tumblster/recursos-aceleradora/main/'
URL_PARCIAL = RAW + 'updates/catalogo.json'
SKILLS = Path(__file__).resolve().parents[2]
ESTADO = SKILLS.parent / 'aceleradora'
NOMBRES = {'configurar-marca', 'editor-reels', 'editar-reels-claude'}
VERSION_FILE = 'editar-reels-claude/version.json'
MAX_ZIP = 250 * 1024**2
MAX_TOTAL = 500 * 1024**2
HEX = re.compile(r'[0-9a-f]{64}\Z')
VER = re.compile(r'(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\Z')
REPO = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')


def version(v):
    if not isinstance(v, str) or not VER.fullmatch(v):
        raise ValueError('Versión inválida (se espera X.Y.Z)')
    return tuple(map(int, v.split('.')))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def hashfile(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read_json(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def relpath(s):
    if not isinstance(s, str) or '\\' in s or any(ord(c) < 32 for c in s):
        raise ValueError('Ruta inválida')
    p = PurePosixPath(s)
    if p.is_absolute() or str(p) != s or len(p.parts) < 2 or p.parts[0] not in NOMBRES:
        raise ValueError('Ruta fuera de las skills: ' + s)
    for x in p.parts:
        if (x in ('.', '..') or x.startswith('.') or x.casefold() in {'node_modules', '__pycache__', 'cache', 'tomas', 'reels', 'mi estilo'}
                or any(c in x for c in ':*?"<>|') or x.endswith((' ', '.'))
                or re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', x.split('.')[0])):
            raise ValueError('Ruta protegida o inválida: ' + s)
    return p


def target(root, s):
    p = relpath(s)
    if root.is_symlink():
        raise ValueError('Raíz de skills enlazada; no se modifica')
    dest = root
    for part in p.parts:
        dest = dest / part
        if dest.is_symlink():
            raise ValueError('Enlace simbólico en destino: ' + s)
    if not dest.resolve().is_relative_to(root.resolve()):
        raise ValueError('Destino fuera de las skills')
    return dest


def inventario(d):
    if not isinstance(d, dict) or d.get('schema') != 1:
        raise ValueError('Inventario no compatible')
    version(d.get('version'))
    files = d.get('archivos')
    if not isinstance(files, dict) or len(files) > 5000:
        raise ValueError('Inventario inválido')
    folded = set()
    for p, h in files.items():
        relpath(p)
        if p == VERSION_FILE or p.casefold() in folded or not isinstance(h, str) or not HEX.fullmatch(h):
            raise ValueError('Entrada de inventario inválida: ' + p)
        folded.add(p.casefold())
    if not {f'{n}/SKILL.md' for n in NOMBRES}.issubset(files) or 'editar-reels-claude/scripts/actualizar.py' not in files:
        raise ValueError('Paquete incompleto: faltan skills o actualizador')
    return d


def local(root=SKILLS):
    return inventario(read_json(target(root, VERSION_FILE)))


def ficha(d):
    if not isinstance(d, dict) or d.get('schema') != 1:
        raise ValueError('Catálogo de actualizaciones no compatible')
    v = d.get('version')
    version(v)
    n = d.get('novedades')
    if not isinstance(n, list) or len(n) > 20 or any(not isinstance(x, str) or len(x) > 300 for x in n):
        raise ValueError('Novedades inválidas')
    p = d.get('paquete')
    if not isinstance(p, dict) or not re.fullmatch(r'Kit-Edita-con-Claude-Aceleradora-v[0-9.]+\.zip', p.get('archivo', '')):
        raise ValueError('Nombre de paquete inválido')
    if p['archivo'] != f'Kit-Edita-con-Claude-Aceleradora-v{v}.zip' or p.get('tag') != 'v'+v or not isinstance(p.get('sha256'), str) or not HEX.fullmatch(p['sha256']):
        raise ValueError('Identidad o hash de paquete inválido')
    return {'schema': 1, 'version': v, 'novedades': n, 'paquete': {k:p[k] for k in ('archivo','sha256','tag')}}


def consultar():
    req = urllib.request.Request(URL, headers={'User-Agent':'Aceleradora-Actualizador/1','Accept':'application/json'})
    with urllib.request.urlopen(req, timeout=5) as r:
        if r.geturl() != URL:
            raise ValueError('Redirección no autorizada')
        data = r.read(65537)
    if len(data) > 65536:
        raise ValueError('Catálogo demasiado grande')
    return ficha(json.loads(data))


def entrega(state=ESTADO):
    p = state / 'entrega.json'
    if not p.is_file():
        return {}
    d = read_json(p)
    if not isinstance(d, dict):
        raise ValueError('Configuración de entrega inválida')
    repo = d.get('repositorio_privado')
    if repo and (not isinstance(repo,str) or not REPO.fullmatch(repo) or any(s in ('.','..') or s.startswith('-') for s in repo.split('/'))):
        raise ValueError('Repositorio privado inválido')
    # El portal es un enlace informativo local, no un origen de ejecución automática.
    portal = d.get('portal_privado')
    if portal and (not isinstance(portal,str) or not portal.startswith('https://') or any(ord(c)<32 for c in portal)):
        raise ValueError('Portal privado inválido')
    return {'repositorio_privado':repo, 'portal_privado':portal}


def comprobar(root=SKILLS, fetch=consultar):
    v = local(root)['version']
    try:
        m = ficha(fetch())
    except (OSError, ValueError, TypeError, KeyError) as e:
        return {'estado':'sin_conexion_o_catalogo_invalido','version_instalada':v,'detalle':str(e),'continuar':True}
    newer = version(m['version']) > version(v)
    return {'estado':'actualizacion_disponible' if newer else 'al_dia', 'version_instalada':v,
            'version_disponible':m['version'], 'novedades':m['novedades'] if newer else [],
            'paquete':m['paquete']['archivo'] if newer else None, 'continuar':True}


def paquete_valido(p, m):
    return p.is_file() and not p.is_symlink() and p.stat().st_size <= MAX_ZIP and hashfile(p) == m['paquete']['sha256']


def buscar_paquete(m, explicit, tmp, state=ESTADO):
    expected = m['paquete']['archivo']
    if explicit:
        p = Path(explicit).expanduser().absolute()
        if not paquete_valido(p,m):
            raise ValueError('El ZIP indicado no coincide con el SHA-256 publicado')
        return p
    for folder in (Path.home()/'Downloads', Path.home()/'Descargas'):
        if not folder.is_dir(): continue
        for p in [folder/expected, *sorted(folder.glob(Path(expected).stem+' (*).zip'))[:20]]:
            if paquete_valido(p,m): return p
    cfg = entrega(state)
    repo = cfg.get('repositorio_privado')
    if repo and shutil.which('gh'):
        # gh utiliza la sesión existente del alumno; no leemos ni enviamos credenciales.
        cmd = ['gh','release','download',m['paquete']['tag'],'--repo',repo,'--pattern',expected,'--dir',str(tmp)]
        env = dict(os.environ, GH_PROMPT_DISABLED='1')
        try:
            subprocess.run(cmd, check=True, timeout=180, capture_output=True, env=env)
            p = tmp/expected
            if not paquete_valido(p,m):
                raise ValueError('El archivo privado no coincide con el SHA-256 publicado')
            return p
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def leer_paquete(p, m):
    if not paquete_valido(p,m): raise ValueError('Hash o tamaño de ZIP incorrecto')
    data = {}; seen = set(); roots = set()
    with zipfile.ZipFile(p) as z:
        infos = z.infolist()
        if len(infos)>5500 or sum(i.file_size for i in infos)>MAX_TOTAL:
            raise ValueError('Paquete excede límites')
        for i in infos:
            name=i.filename.rstrip('/')
            pp=PurePosixPath(name)
            if (not name or '\\' in name or pp.is_absolute() or str(pp)!=name or '..' in pp.parts
                    or ':' in name or any(ord(c)<32 for c in name) or stat.S_ISLNK(i.external_attr >> 16)):
                raise ValueError('Ruta o enlace no permitido en ZIP')
            if name.casefold() in seen: raise ValueError('Ruta duplicada en ZIP')
            seen.add(name.casefold())
            if i.is_dir(): continue
            parts=pp.parts
            # Solo se admiten skills/ en la raíz o bajo una única carpeta del kit.
            if parts[0]=='skills': idx=0
            elif len(parts)>1 and parts[1]=='skills': idx=1
            else: continue
            roots.add(tuple(parts[:idx]))
            s='/'.join(parts[idx+1:]); relpath(s)
            if s in data: raise ValueError('Skill duplicada')
            data[s]=z.read(i)
    if len(roots)!=1 or VERSION_FILE not in data: raise ValueError('Paquete sin inventario único')
    inv=inventario(json.loads(data[VERSION_FILE]))
    if inv['version']!=m['version'] or set(inv['archivos'])!=set(data)-{VERSION_FILE}:
        raise ValueError('Inventario/versiones no coinciden con el ZIP')
    if any(sha(data[s])!=h for s,h in inv['archivos'].items()):
        raise ValueError('Contenido interno no coincide con inventario')
    return data, inv


def mutable(s):
    # Sonidos sincronizados independientemente del código; no sustituir los más recientes.
    return s.startswith('editar-reels-claude/sonidos/')


def planificar(root, data, old, new):
    actions={}; conflicts=[]; preserved=[]
    for s,h in new['archivos'].items():
        dest=target(root,s)
        if dest.exists() and not dest.is_file(): raise ValueError('Destino no es archivo: '+s)
        actual=hashfile(dest) if dest.exists() else None
        anterior=old['archivos'].get(s)
        if actual==h: continue
        if actual is not None and (mutable(s) or h==anterior):
            preserved.append(s); continue
        if actual is not None and actual!=anterior:
            conflicts.append(s)
        actions[s]=data[s]
    # Borrar exclusivamente archivos de fábrica obsoletos e intactos. Nada del alumno.
    for s,h in old['archivos'].items():
        if s in new['archivos']: continue
        dest=target(root,s)
        if dest.is_file() and not mutable(s) and hashfile(dest)==h:
            actions[s]=None
        elif dest.exists(): preserved.append(s)
    actions[VERSION_FILE]=data[VERSION_FILE]  # versión siempre al final
    return actions, conflicts, preserved


def atomic_write(dest, data):
    dest.parent.mkdir(parents=True, exist_ok=True)
    f=tempfile.NamedTemporaryFile(dir=dest.parent, delete=False)
    temp=Path(f.name)
    try:
        with f: f.write(data)
        os.replace(temp,dest)
    finally:
        temp.unlink(missing_ok=True)


def planificar_parcial(root, data, old, new, borrar=()):
    """Solo toca los archivos que trae el update y los que manda borrar; el resto queda como esté."""
    actions={}; conflicts=[]; preserved=[]
    for s,b in data.items():
        if s==VERSION_FILE: continue
        dest=target(root,s)
        if dest.exists() and not dest.is_file(): raise ValueError('Destino no es archivo: '+s)
        actual=hashfile(dest) if dest.exists() else None
        if actual==new['archivos'][s]: continue
        anterior=old['archivos'].get(s)
        if actual is not None and anterior is not None and actual!=anterior:
            conflicts.append(s)   # el alumno lo modificó a mano: se respalda antes de reemplazar
        actions[s]=b
    for s in borrar:
        dest=target(root,s)
        if dest.is_file() and hashfile(dest)==old['archivos'].get(s): actions[s]=None
        elif dest.exists(): preserved.append(s)
    actions[VERSION_FILE]=data[VERSION_FILE]
    return actions, conflicts, preserved


def aplicar(root, state, data, old, new, replace_modified=False, planner=None):
    state.mkdir(parents=True,exist_ok=True)
    lock=state/'actualizando.lock'
    try: lock.mkdir()
    except FileExistsError: raise ValueError('Hay otra actualización o una interrupción previa. No iniciar otra hasta revisar el respaldo.')
    try:
        if local(root)['version']!=old['version']:
            raise ValueError('La versión instalada cambió durante la actualización; comprueba de nuevo')
        actions,conflicts,preserved=(planner or planificar)(root,data,old,new)
        if conflicts and not replace_modified:
            return {'estado':'conflictos_locales','archivos':conflicts,'continuar':True}
        backup=state/'respaldos'/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-v'+old['version'])
        backup.mkdir(parents=True)
        existentes=[]; nuevos=[]
        for s in actions:
            d=target(root,s)
            if d.exists():
                dest=backup/'skills'/s; dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(d,dest); existentes.append(s)
            else: nuevos.append(s)
        (backup/'registro.json').write_text(json.dumps({'version_anterior':old['version'],'version_nueva':new['version'],'existentes':existentes,'nuevos':nuevos,'estado':'preparado'},ensure_ascii=False,indent=2),encoding='utf-8')
        hechos=[]
        try:
            for s,b in actions.items():
                d=target(root,s)
                if b is None: d.unlink()
                else: atomic_write(d,b)
                hechos.append(s)
        except BaseException:
            for s in reversed(hechos):
                d=target(root,s)
                if s in existentes: atomic_write(d,(backup/'skills'/s).read_bytes())
                else: d.unlink(missing_ok=True)
            (backup/'resultado.txt').write_text('Restaurado tras error de instalación',encoding='utf-8')
            raise
        (backup/'resultado.txt').write_text('Instalación completada',encoding='utf-8')
        return {'estado':'actualizado','version_instalada':new['version'],'archivos_modificados':len(actions)-1,
                'respaldo':str(backup),'personalizaciones_conservadas':preserved,'conflictos_respaldados':conflicts,
                'dependencias_cambiaron':any(s.endswith(('/package.json','/package-lock.json','/requirements.txt','/pyproject.toml')) for s in actions),
                'recargar_skills':True}
    finally:
        lock.rmdir()


def instalar(approved, explicit=None, replace_modified=False, root=SKILLS, state=ESTADO, fetch=consultar):
    old=local(root); m=ficha(fetch())
    if m['version']!=approved: raise ValueError('La versión publicada cambió. Solicita aprobación para la nueva versión.')
    if version(approved)<=version(old['version']): return {'estado':'al_dia','version_instalada':old['version']}
    with tempfile.TemporaryDirectory(prefix='aceleradora-update-') as tmp:
        p=buscar_paquete(m,explicit,Path(tmp),state)
        if p is None:
            return {'estado':'paquete_privado_pendiente','archivo':m['paquete']['archivo'],'portal_privado':entrega(state).get('portal_privado'),'continuar':True}
        data,new=leer_paquete(p,m)
        return aplicar(root,state,data,old,new,replace_modified)


# ---------------- updates parciales (v1.1.0) ----------------
FECHA = re.compile(r'20\d\d-[01]\d-[0-3]\d\Z')
MAX_ARCHIVO = 60 * 1024**2


def manifiesto(d):
    if not isinstance(d, dict) or d.get('schema') != 1:
        raise ValueError('Manifiesto de update no compatible')
    version(d.get('version')); version(d.get('base'))
    if version(d['version']) <= version(d['base']): raise ValueError('Versión de update inválida')
    if not isinstance(d.get('publicado'), str) or not FECHA.fullmatch(d['publicado']): raise ValueError('Fecha de publicación inválida')
    n = d.get('novedades')
    if not isinstance(n, list) or len(n) > 20 or any(not isinstance(x, str) or len(x) > 300 for x in n):
        raise ValueError('Novedades inválidas')
    files = d.get('archivos'); borrar = d.get('borrar', [])
    if not isinstance(files, dict) or not files or len(files) > 2000 or not isinstance(borrar, list):
        raise ValueError('Lista de archivos inválida')
    for p, h in files.items():
        relpath(p)
        if p == VERSION_FILE or not isinstance(h, str) or not HEX.fullmatch(h): raise ValueError('Archivo inválido: ' + p)
    for p in borrar:
        relpath(p)
        if p in files or p == VERSION_FILE: raise ValueError('Borrado inválido: ' + str(p))
    return {k: d[k] for k in ('schema', 'version', 'base', 'publicado', 'novedades', 'archivos')} | {'borrar': borrar}


def bajar(url, maximo):
    req = urllib.request.Request(url, headers={'User-Agent': 'Aceleradora-Actualizador/2'})
    with urllib.request.urlopen(req, timeout=20) as r:
        if r.geturl() != url: raise ValueError('Redirección no autorizada')
        data = r.read(maximo + 1)
    if len(data) > maximo: raise ValueError('Archivo demasiado grande')
    return data


def catalogo_parcial(fetch=None):
    d = json.loads(fetch() if fetch else bajar(URL_PARCIAL, 262144))
    if not isinstance(d, dict) or d.get('schema') != 1 or not isinstance(d.get('updates'), list) or len(d['updates']) > 500:
        raise ValueError('Catálogo de updates no compatible')
    out = []
    for u in d['updates']:
        if not isinstance(u, dict): raise ValueError('Entrada de catálogo inválida')
        version(u.get('version')); version(u.get('base'))
        if not FECHA.fullmatch(str(u.get('publicado', ''))) or not HEX.fullmatch(str(u.get('manifiesto_sha256', ''))):
            raise ValueError('Entrada de catálogo inválida: ' + str(u.get('version')))
        n = u.get('novedades', [])
        if not isinstance(n, list) or any(not isinstance(x, str) or len(x) > 300 for x in n[:20]): raise ValueError('Novedades inválidas')
        out.append({'version': u['version'], 'base': u['base'], 'publicado': u['publicado'], 'novedades': n[:20],
                    'manifiesto_sha256': u['manifiesto_sha256']})
    return out


def cadena(instalada, entradas, hoy=None):
    """Updates publicados (fecha <= hoy) que encadenan desde la versión instalada, en orden."""
    hoy = hoy or datetime.now().strftime('%Y-%m-%d'); cur = instalada; res = []
    while True:
        nxt = sorted((u for u in entradas if u['base'] == cur and u['publicado'] <= hoy), key=lambda u: version(u['version']))
        if not nxt: return res
        res.append(nxt[-1]); cur = nxt[-1]['version']


def comprobar_todo(root=SKILLS):
    v = local(root)['version']
    try:
        pend = cadena(v, catalogo_parcial())
    except (OSError, ValueError, TypeError, KeyError) as e:
        pend = None; err = str(e)
    if pend:
        return {'estado': 'actualizacion_disponible', 'via': 'parcial', 'version_instalada': v,
                'version_disponible': pend[-1]['version'], 'pasos': [u['version'] for u in pend],
                'novedades': [x for u in pend for x in u['novedades']], 'continuar': True}
    r = comprobar(root)   # vía del kit completo (v1.0.2), por compatibilidad
    if r['estado'] == 'actualizacion_disponible':
        return r
    if pend is not None:   # el catálogo de updates respondió y no hay nada publicado para esta versión
        return {'estado': 'al_dia', 'version_instalada': v, 'continuar': True}
    r['detalle_updates'] = err
    return r


def leer_parcial(src):
    """Lee un update parcial desde ZIP o carpeta: manifiesto.json + skills/… (+ claves.json opcional)."""
    src = Path(src).expanduser().absolute(); files = {}
    if src.is_file():
        if src.stat().st_size > MAX_ZIP: raise ValueError('Paquete demasiado grande')
        with zipfile.ZipFile(src) as z:
            for i in z.infolist():
                n = i.filename
                if i.is_dir(): continue
                pp = PurePosixPath(n)
                if '\\' in n or pp.is_absolute() or '..' in pp.parts or stat.S_ISLNK(i.external_attr >> 16): raise ValueError('Ruta no permitida en ZIP')
                files[n] = i
            leer = lambda n: z.read(files[n])
            return _parcial(list(files), leer)
    if src.is_dir():
        nombres = [p.relative_to(src).as_posix() for p in src.rglob('*') if p.is_file() and not p.is_symlink()]
        return _parcial(nombres, lambda n: (src / n).read_bytes())
    raise ValueError('No encuentro el paquete: ' + str(src))


def _parcial(nombres, leer):
    mans = [n for n in nombres if PurePosixPath(n).name == 'manifiesto.json' and len(PurePosixPath(n).parts) <= 2]
    if len(mans) != 1: raise ValueError('El paquete no tiene un único manifiesto.json')
    pre = str(PurePosixPath(mans[0]).parent); pre = '' if pre == '.' else pre + '/'
    man = manifiesto(json.loads(leer(mans[0])))
    data = {}
    for s, h in man['archivos'].items():
        n = pre + 'skills/' + s
        if n not in nombres: raise ValueError('Falta en el paquete: ' + s)
        b = leer(n)
        if sha(b) != h: raise ValueError('Archivo dañado en el paquete: ' + s)
        data[s] = b
    claves = None
    if pre + 'claves.json' in nombres:
        claves = json.loads(leer(pre + 'claves.json'))
        if not isinstance(claves, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in claves.items()):
            raise ValueError('claves.json inválido')
    return man, data, claves


def descargar_parcial(u):
    v = u['version']
    raw = bajar(RAW + f'updates/{v}/manifiesto.json', 1048576)
    if sha(raw) != u['manifiesto_sha256']: raise ValueError('El manifiesto publicado no coincide con el catálogo')
    man = manifiesto(json.loads(raw))
    if man['version'] != v or man['base'] != u['base']: raise ValueError('Manifiesto y catálogo no coinciden')
    data = {}
    for s, h in man['archivos'].items():
        b = bajar(RAW + f'updates/{v}/skills/' + urllib.parse.quote(s), MAX_ARCHIVO)
        if sha(b) != h: raise ValueError('Archivo descargado dañado: ' + s)
        data[s] = b
    return man, data


def instalar_parcial(man, data, claves, root, state, replace_modified=False):
    old = local(root)
    if version(old['version']) >= version(man['version']):
        return {'estado': 'al_dia', 'version_instalada': old['version']}
    if old['version'] != man['base']:
        raise ValueError(f"Este update es para la versión {man['base']} y tienes la {old['version']}")
    archivos = {k: h for k, h in old['archivos'].items() if k not in man['borrar']} | man['archivos']
    new = inventario({'schema': 1, 'version': man['version'], 'archivos': dict(sorted(archivos.items()))})
    data = dict(data); data[VERSION_FILE] = (json.dumps(new, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    r = aplicar(root, state, data, old, new, replace_modified,
                planner=lambda r_, d, o, n: planificar_parcial(r_, d, o, n, man['borrar']))
    if r.get('estado') == 'actualizado' and claves:
        p = state / 'claves.json'
        actuales = read_json(p) if p.is_file() else {}
        atomic_write(p, json.dumps(actuales | claves, indent=2).encode('utf-8'))
        r['claves_instaladas'] = sorted(claves)   # solo nombres; nunca el valor
    r['novedades'] = man['novedades']
    return r


def instalar_todo(approved, paquete=None, replace_modified=False, root=SKILLS, state=ESTADO):
    if paquete:
        try:
            man, data, claves = leer_parcial(paquete)
        except (ValueError, KeyError, zipfile.BadZipFile) as e:
            if 'manifiesto' not in str(e): raise
            man = None
        if man:
            if man['version'] != approved: raise ValueError(f"El paquete es la versión {man['version']}, no la {approved}")
            return instalar_parcial(man, data, claves, root, state, replace_modified)
    v = local(root)['version']
    try:
        pend = cadena(v, catalogo_parcial())
    except (OSError, ValueError, TypeError, KeyError):
        pend = []
    if any(u['version'] == approved for u in pend):
        hechos = []
        for u in pend:
            man, data = descargar_parcial(u)
            r = instalar_parcial(man, data, None, root, state, replace_modified)
            if r.get('estado') != 'actualizado':
                r['instalados_antes'] = hechos; return r
            hechos.append(u['version'])
            if u['version'] == approved: break
        r['pasos_instalados'] = hechos
        return r
    return instalar(approved, paquete, replace_modified, root, state)


def main():
    global SKILLS, ESTADO
    ap=argparse.ArgumentParser(description=__doc__)
    g=ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--comprobar',action='store_true'); g.add_argument('--instalar',action='store_true')
    ap.add_argument('--confirmar',action='store_true'); ap.add_argument('--version'); ap.add_argument('--paquete')
    ap.add_argument('--reemplazar-modificados',action='store_true')
    ap.add_argument('--skills', help='carpeta de skills instalada (solo al instalar desde un paquete descomprimido)')
    a=ap.parse_args()
    if a.instalar and (not a.confirmar or not a.version):
        ap.error('Instalar requiere consentimiento explícito: --confirmar --version X.Y.Z')
    if a.skills:
        SKILLS = Path(a.skills).expanduser().resolve(); ESTADO = SKILLS.parent / 'aceleradora'
    try:
        result=comprobar_todo(SKILLS) if a.comprobar else instalar_todo(a.version,a.paquete,a.reemplazar_modificados,SKILLS,ESTADO)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, RuntimeError) as e:
        print(json.dumps({'estado':'error','detalle':str(e),'continuar':True},ensure_ascii=False,indent=2)); return 1

if __name__=='__main__': sys.exit(main())
