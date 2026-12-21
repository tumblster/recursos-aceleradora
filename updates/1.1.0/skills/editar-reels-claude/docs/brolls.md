# B-rolls de stock (v1.1.0)

Clips cortos a pantalla completa que muestran lo que la persona está diciendo. Se usan para dar ritmo
y para que se vea la acción que se narra. `PY` = el Python de la skill; `{SKILL}` = `editar-reels-claude`.

## Cuándo y cuántos
- **Lo ideal es la acción exacta que se narra.** «Comes mirando la televisión» = alguien comiendo frente a la tele, no
  solo alguien frente a la tele. Solo si no existe un clip así se usa la acción más cercana, y se avisa en la propuesta.
- **Un b-roll por acción.** Si la frase nombra varias acciones («mirando la televisión, manejando o mirando el celular»),
  va uno por acción, seguidos, de 1–2 s cada uno, cortando en la palabra que lo nombra. Si la frase no se presta,
  uno solo o ninguno. La idea es que el reel sea dinámico, no llenarlo.
- **Un concepto se muestra tal cual:** «fibra y proteína» = un plato balanceado y saludable; «gimnasio» = gente entrenando.
  Para conceptos del cuerpo (estómago, cerebro, saciedad) sirven animaciones 3D si existen y se reconocen.
- **Que no cambie el mensaje:** nada de comida chatarra si el tema no es ese, ni ingredientes crudos si se habla del plato,
  ni personas tristes si se habla de estar satisfecha.
- **Nunca** sobre el gancho (los primeros segundos con el título), cuando la persona le pregunta algo al público mirando a
  cámara, en el CTA o el cierre, ni sobre objetos PNG o fotos suyas ya colocados en ese tramo.
- El `Feedback.md` del alumno manda sobre estas reglas si las contradice.

## Flujo (siempre en este orden)
1. **Planifica los momentos** con `trabajo/words.json`: segundo de inicio (la palabra que nombra la acción), fin, frase,
   qué debería verse y por qué.
2. **Primero la biblioteca propia:** `PY {SKILL}/scripts/brolls.py buscar --carpeta "<raíz>" "comer tele sofá"`. Un clip
   que ya está y encaja se reutiliza sin buscar ni descargar.
3. **Pexels con el navegador de Claude** (la mejor calidad). Abre `https://www.pexels.com/search/videos/plato/` con
   `preview_start` (url) y define una vez este buscador con `javascript_tool`:

   ```js
   window.busca = async (q, o) => { const h = await (await fetch('/search/videos/' + encodeURIComponent(q) + '/' + (o ? '?orientation=' + o : ''))).text();
     const i = h.indexOf('__NEXT_DATA__'); const j = JSON.parse(h.slice(h.indexOf('>', i) + 1, h.indexOf('</script>', i)));
     return j.props.pageProps.initialData.data.filter(x => x.type == 'video').map(x => { const a = x.attributes;
       return { id: a.id, d: a.description || a.title, w: a.width, h: a.height, img: a.video && a.video.thumbnail && a.video.thumbnail.medium,
                url: 'https://www.pexels.com/video/' + a.slug + '-' + a.id + '/' } }); };
   ```

   Busca en inglés y con la acción completa («woman eating while watching tv», «eating in car»), con `'portrait'` primero
   y sin orientación después. **Mira las miniaturas** (una cuadrícula numerada en la misma pestaña) antes de elegir: la
   descripción sola engaña. Pocas búsquedas por tanda (unas 10 por reel); si Pexels pide verificar que eres humano, no la
   pases: sigue con Pixabay. Al navegar se pierde `window.busca`: vuelve a definirlo.
4. **Respaldo Pixabay** (sin navegador, o si Pexels no tiene la acción):
   `PY {SKILL}/scripts/brolls.py pixabay "woman eating watching tv" --vertical`. La clave la puso el distribuidor; nunca
   la pidas al alumno ni la muestres. La clave es compartida por todos los alumnos y tiene un límite por minuto: haz pocas
   búsquedas y precisas (los resultados se guardan 24 h). Si responde que está saturado, espera un minuto.
5. **Propón y espera aprobación.** Escribe `trabajo/brolls-propuesta.json` y genera la página:
   `PY {SKILL}/scripts/brolls.py propuesta --entrada trabajo/brolls-propuesta.json --salida trabajo/brolls-propuesta.html`.
   En una tanda de varios reels, **una sola página para toda la ronda** (un bloque por reel). Ábrela en el navegador de
   Claude y en el chat da también la lista: segundo · frase · qué se ve · fuente · calidad · link. Marca los clips que ya
   están en la biblioteca y las acciones que no encontraste exactas. **No descargues nada hasta que el alumno apruebe**;
   su aprobación de la lista autoriza descargar exactamente esos clips.

   ```json
   {"reels": [{"nombre": "Si comes arroz y no te llenas", "momentos": [
     {"segundo": 10.0, "frase": "mientras vas mirando la televisión", "por_que": "comer frente a la tele",
      "clips": [{"fuente": "pexels", "id": 6575900, "calidad": "4K vertical", "pagina": "https://www.pexels.com/video/…-6575900/",
                 "miniatura": "https://…jpg", "que_se_ve": "mujer comiendo en el sofá frente a la tele", "biblioteca": false}]}]}]}
   ```
6. **Descarga lo aprobado a la biblioteca** (`Reels con Claude/Biblioteca b-rolls/`), con etiquetas en español que
   describan la acción, para poder reutilizarlo:
   `PY {SKILL}/scripts/brolls.py descargar --carpeta "<raíz>" --fuente pexels --id 6575900 --ancho 2160 --alto 3840 --etiquetas "comer, televisión, sofá, noche" --descripcion "mujer comiendo frente a la tele"`
   (Pixabay: `--fuente pixabay --id N --url "<url del resultado>"`). Pexels da la versión de 1080 de ancho cuando existe.
7. **Prepara cada tramo** a 1080 × 1920, con el corte exacto y un zoom lento:
   `PY {SKILL}/scripts/brolls.py preparar --carpeta "<raíz>" --clip pexels-6575900 --duracion 1.44 --salida "<reel>/brolls/01-tele.mp4" --reel "<nombre del reel>"`
   `--desde S` elige el segundo del clip donde empieza la acción (míralo antes con una hoja de fotogramas).
8. **Al plan, antes de la revisión del hook**: cada b-roll es una pieza `{"archivo": "brolls/01-tele.mp4", "t": 10.0, "broll": true}`
   y va **al principio** de `piezas`, para que títulos, stickers y subtítulos queden encima. `montar.py` ya la superpone a
   pantalla completa en su segundo y la quita al terminar; no va en `lista.tsv`. Los títulos de ese tramo deben leerse
   sobre el clip (si no, muévelos o quita el b-roll). Sin sonido del clip: la voz sigue igual.
9. **Revisión:** en el contacto de fotogramas del FINAL comprueba que cada b-roll entra y sale en su palabra, no tapa el
   gancho, el CTA ni los objetos, y que se lee el subtítulo encima.

## Licencias
Pexels y Pixabay permiten uso comercial gratis y sin atribución obligatoria. La biblioteca guarda de dónde salió cada clip
(`biblioteca.json`: fuente, página, autor, licencia). No se usan clips con marcas o logos protagonistas, ni personas
reconocibles en situaciones que puedan ofenderlas. Nunca se descargan clips de otras webs ni de reels de referencia.
