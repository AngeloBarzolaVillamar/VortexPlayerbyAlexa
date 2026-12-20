# Configuración en Amazon Alexa Developer Console

Pasos para conectar la Skill en **Alexa Developer Console** con el backend de **Vortex Player** en dispositivos Echo con pantalla (**Echo Show / Vega OS**) y sin pantalla (**Echo Dot / Pop / Studio**).

---

## 1. Requisitos previos

- Cuenta en [Alexa Developer Console](https://developer.amazon.com/alexa/console/ask) bajo la misma cuenta de Amazon vinculada a tus dispositivos Echo (permite probar en modo *Development* sin publicar la skill).
- Backend desplegado con certificado HTTPS válido apuntando a `/api/alexa`, `/media` y `/health`.

---

## 2. Crear la Skill

1. En Alexa Developer Console pulsa **Create Skill**.
2. Configura **Skill name** (`Vortex Player`) y **Primary locale** (**Spanish (ES)** o la variante configurada en tu Echo).
3. En **Choose a model to add to your skill** selecciona **Custom**.
4. En **Choose a method to host your skill's backend resources** selecciona **Provision your own** (no *Alexa-hosted*).
5. Crea la skill y elige **Start from Scratch**.

---

## 3. Nombre de invocación

1. Ve a **Build** > **Invocations** > **Skill Invocation Name**.
2. Configura `vortex player` (coincide con `invocationName` en [`skill-package/interactionModels/custom/es-ES.json`](skill-package/interactionModels/custom/es-ES.json)) y guarda.

Si cambias el nombre de invocación, ajusta también los patrones en [`backend/app/query_optimizer.py`](backend/app/query_optimizer.py) si quieres limpiar esa frase de las búsquedas por voz.

---

## 4. Interfaces requeridas

En **Build** > **Interfaces**, activa únicamente estas **dos** interfaces y guarda:

- **Alexa Presentation Language (APL):** **ON** — renderiza la interfaz minimalista `2023.1` en Echo Show.
- **Audio Player:** **ON** — habilita reproducción en Echo sin pantalla y comandos de `PlaybackController`.

*(**Video App** no se utiliza: esta versión reproduce audio en ambos modos).*

---

## 5. Modelo de interacción

1. Ve a **Build** > **Interaction Model** > **JSON Editor**.
2. Pega el contenido completo de [`skill-package/interactionModels/custom/es-ES.json`](skill-package/interactionModels/custom/es-ES.json).
3. Intents incluidos:
   - `PlayVideoIntent` (47 frases, slot `{query}` `AMAZON.SearchQuery`) y `PlayAudioIntent` (5 frases), ambos atendidos por `PlayMusicIntentHandler` para capturar tanto *"pon..."* como *"pon el video de..."*.
   - `VortexNextIntent`, `WhatsUpNextIntent` (*"qué sigue"*) y `SelectRecommendationIntent` (*"pon la {number}"*).
   - Intents integrados: `AMAZON.PauseIntent`, `AMAZON.ResumeIntent`, `AMAZON.NextIntent`, `AMAZON.PreviousIntent`, `AMAZON.StartOverIntent`, `AMAZON.RepeatIntent`, `AMAZON.LoopOnIntent`, `AMAZON.LoopOffIntent`, `AMAZON.ShuffleOnIntent`, `AMAZON.ShuffleOffIntent`, `AMAZON.HelpIntent`, `AMAZON.StopIntent`, `AMAZON.CancelIntent`, `AMAZON.FallbackIntent` y `AMAZON.NavigateHomeIntent`.
4. Pulsa **Save Model** y **Build Model**.

---

## 6. Endpoint HTTPS

1. Ve a **Build** > **Endpoint** y elige **HTTPS**.
2. En **Default Region** introduce tu URL pública:
   ```text
   https://alexa.tu-dominio.com/api/alexa
   ```
   *(Si despliegas mediante ASK CLI, actualiza también `uri` en [`skill-package/skill.json`](skill-package/skill.json)).*
3. En **Select SSL Certificate Type**, elige *"My development endpoint is a sub-domain of a domain that has a wildcard certificate from a certificate authority"* si usas Cloudflare Tunnel o Let's Encrypt sobre subdominio.
4. Pulsa **Save Endpoints**.

---

## 7. Pruebas

1. En la pestaña **Test**, cambia **Skill testing is enabled in** de **Off** a **Development**.
2. Comandos de verificación:
   - *"Alexa, abre vortex player"* → responde *"Bienvenido a Vortex Player. ¿Qué canción o artista quieres escuchar?"*.
   - *"Alexa, pon Coldplay"* → en Echo Show muestra la pantalla de carga y luego el reproductor APL con carátula, controles siempre visibles, barra táctil de 20 segmentos y 3 tarjetas; en Echo sin pantalla inicia `AudioPlayer`.
   - *"Alexa, qué sigue"* → enumera las 3 próximas recomendaciones y permite elegir con *"pon la 1"* / *"pon la 2"* / *"pon la 3"*.

---

## 8. Solución de problemas

| Síntoma | Causa probable | Solución |
| :--- | :--- | :--- |
| **"No encuentro la skill vortex player"** | Modo `Off` en Test o Echo en otra cuenta Amazon. | Activa **Development** en Test y verifica la cuenta del dispositivo en la app Alexa. |
| **"Hubo un problema con la respuesta de la skill"** | Túnel/contenedor caído o fallo de validación de firma (`VERIFY_ALEXA_SIGNATURE=true`). | Comprueba `docker ps` (`alexa-youtube-backend`, `alexa-pot-provider`, `alexa-cloudflared-tunnel`) y `curl -s https://alexa.tu-dominio.com/health`. |
| **Error SSL en la consola** | Tipo de certificado incompatible en Endpoint. | Selecciona el certificado Wildcard/Trusted CA en **Build > Endpoint**. |
| **YouTube bloquea descargas (*bot / sign in*)** | IP bloqueada o cookies expiradas. | Verifica que `alexa-pot-provider` esté activo (`POT_PROVIDER_URL=http://pot-provider:4416`) y exporta cookies Netscape válidas en `backend/cookies.txt`. |
| **Se queda cargando o falla `/media/*.mp4`** | `MEDIA_PUBLIC_URL` incorrecto o caché `404` en proxy. | Verifica `MEDIA_PUBLIC_URL` en `backend/.env` y que `curl -I https://alexa.tu-dominio.com/health` responda `200`. |
