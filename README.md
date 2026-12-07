# Bot de señales Telegram (Squeeze + Volumen + Breakout)

## Archivos
- fusion_squeeze_volume_breakout.pine: indicador para TradingView (Pine v5).
- bot.py: bot que escucha Binance y envía señales a Telegram.
- requirements.txt, Procfile: despliegue en Railway.
- .env.example: variables de entorno necesarias.

## Pasos
1. Crea el bot con @BotFather y obtén tu chat_id con getUpdates.
2. Sube esta carpeta a un repositorio de GitHub.
3. En Railway crea el proyecto desde el repo, tipo worker, y añade las variables del .env.example.
4. Para conservar weights.json entre redeploys, añade un volumen y apunta WEIGHTS_FILE a él.

## Aviso
Código sin probar en producción. Haz backtest y prueba en modo simulado antes de usar dinero real. No es asesoramiento financiero.

## Scanner de todas las criptos
scanner.py revisa todos los pares USDT de Binance con volumen 24h mínimo (MIN_VOL_USD), calcula el mismo score que el bot y envía a Telegram los TOP_N más fuertes en cada ciclo.

En Railway crea un segundo servicio desde el mismo repo con el comando de inicio: `python scanner.py`.

Aviso: el scanner no ofrece garantías; sirve para filtrar candidatos que luego revisas tú.
