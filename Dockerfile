FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
RUN mkdir -p /data
# База и корзины живут в /data — подключи туда постоянный диск (на Railway: Volume, путь /data)
ENV DB_PATH=/data/orders.db STATE_PATH=/data/bot_state.pickle PYTHONUNBUFFERED=1
CMD ["python", "Bot.py"]
