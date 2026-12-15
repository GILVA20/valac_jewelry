---
name: valac-visual-review
description: "Criterios de Gil para revisar prompts, imágenes y copy de VALAC: hiperrealista, que no se vea IA, la emoción primero; Gemini 4 Neon revisa a Claude como marketero (Claude es analítico y frío, Gemini vende); videos = prompt de 1200+ palabras para Gemini chat, nunca se generan. Use when: revisar, curar o escribir prompts de imagen/video, evaluar imágenes generadas, revisar copy o briefs del Estudio, 'se ve muy IA', 'chafa', 'no vende'."
---

# Revisión visual y de marketing de VALAC (criterios de Gil)

Gil revisa cada prompt, imagen y copy con las mismas preguntas. Antes de entregar o aprobar algo, pásalo por ellas en este orden. La Biblia visual (`valac_estudio/knowledge/3_biblia.md`) manda en estilo; esta skill es el filtro de calidad encima de ella.

## 1. ¿Se ve IA? (si sí, se rehace)

| Se ve IA | Se ve foto real |
|---|---|
| Piel de plástico, poros borrados | Poros, vello fino, rubor, una peca, líneas de expresión |
| Todo nítido, perfecto, simétrico | Foco selectivo f/1.8–2.8: una cosa nítida, el resto en bokeh |
| Luz sin fuente, pareja en toda la escena | Una fuente nombrada dentro de la escena (lámpara ámbar, tablero, ventana) y sombras reales |
| Superficies impecables tipo render | Uso real: arruga en el lino, huella leve en el vidrio, polvo en el haz de luz, rayón fino en el estuche |
| Diamante enorme con destellos de estrella | 6.5–8 mm, destello pequeño solo donde pega la luz |
| HDR, saturado, teal & orange | Kodak Portra 400, negros levantados, grano fino |
| Pose de stock mirando a cámara | Momento cándido, cara parcial o fuera de cuadro |
| Texto inventado o mal escrito | Sin texto, o máximo 4 palabras impresas dentro de la escena |
| Manos raras, dedos de más | Una acción simple por mano, 5 dedos, anillo en anular izquierdo |

Lo que funciona en el prompt: cámara y película concretas ("35mm film still, Kodak Portra 400, 50mm at f/2"), la fuente de luz y su dirección, 2–3 imperfecciones físicas específicas, "candid, unposed, caught between moments", y negativos explícitos ("no CGI, no plastic skin, no star flares, no HDR").

## 2. ¿Se siente algo? (la emoción manda, la pieza la sirve)

Cada prompt y cada copy empieza por el momento humano, no por el objeto:

- **Qué siente** la persona (nervio antes de proponer, miedo a no llegar a tiempo, alivio, un secreto).
- **Qué acaba de pasar o está por pasar** (escribió la tarjeta tres veces; la caja sigue en el saco).
- **El microgesto** que lo delata (dedos fríos en la caja, la pluma detenida, el pulgar en el borde del estuche).
- **La pieza** aparece al servicio de ese momento, nítida y bien proporcionada, nunca como catálogo.

Malo: `"A 14k gold engagement ring on a velvet box, studio lighting, luxury."`
Bueno: `"Blue hour inside a parked car. A man's left hand rests on the leather seat beside two ivory cards, one face down, a cheap black pen still uncapped — he has rewritten the note three times. The amber dashboard glow is the only warm light…"`

## 3. ¿Vende? (Gemini revisa a Claude)

Claude escribe bien pero piensa analítico y frío; no vende como una persona. Por eso **uno de los revisores de marketing siempre es Gemini (`gemini-4-neon`)** y revisa lo que escribió Claude: la idea, el caption, las stories, el WhatsApp y los prompts. Neon responde como un vendedor de joyería de lujo:

- ¿A quién le habla y qué miedo o deseo toca?
- ¿Un cliente real escribiría la palabra clave después de leerlo?
- ¿Suena a persona o a informe?

Si Neon reprueba, se usan sus correcciones antes de generar las imágenes.

## 4. ¿Cumple la Biblia y el brief?

Self-check de la sección 13 de la Biblia: dedos, mano izquierda, tamaño del diamante, sin destellos, tono del oro, piel real, luz cálida + fría, sin texto ni logos, zona segura 9:16, "fotograma de campaña, no stock".

## Cómo reportar una revisión

Califica de 1 a 10 **realismo**, **emoción**, **venta** y **Biblia**; aprueba solo si todas son ≥ 8. No describas el problema en abstracto: entrega el prompt o el copy reescrito.

```
Realismo 6 · Emoción 9 · Venta 7 · Biblia 8 → NO PASA
Se ve IA: luz pareja sin fuente, cuero del asiento como render.
No vende: el caption explica en vez de hacer sentir; la palabra clave llega sin razón.
Prompt corregido: …
Caption corregido: …
```

## Videos: nunca se generan

Si la idea pide video (reel, clip, movimiento), **no se genera nada**. Se entrega un prompt de **más de 1,200 palabras** para que Gil lo pegue a mano en Gemini (gemini.google.com, Veo). Estructura mínima:

1. Emoción y momento (qué siente, qué pasó antes, qué pasa después).
2. Personajes: edad, manos, vestuario, sin cara identificable.
3. Locación y set, con imperfecciones reales.
4. Luz: fuente nombrada, dirección, temperatura y cómo cambia en el clip.
5. Cámara: lente, altura, movimiento lento (push-in, deriva de mano, rack focus).
6. Acción segundo a segundo (6–8 s, una sola acción).
7. La pieza: metal, tamaño, cómo la toca la luz.
8. Sonido y ambiente sugeridos.
9. Look de película (Portra 400, grano, negros levantados).
10. Formato 9:16 y zona segura de Instagram.
11. Negativos (secciones 10 y 12 de la Biblia: sin cortes rápidos, sin anillo girando, sin morphing, sin dedos de más, sin CGI).

Cuenta las palabras antes de entregar; si son menos de 1,200, amplía las secciones 1, 3, 4 y 6.

## Learnings

- 15 dic 2026: Gil vio imágenes de color sólido en la vista previa local y pensó que eran las reales; eran del `FakeProvider`. Al mostrar vistas previas sin IA real, avisa que son de relleno.
