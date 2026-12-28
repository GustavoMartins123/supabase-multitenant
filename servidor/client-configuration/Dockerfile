FROM python:3.12.16-slim
WORKDIR /app
COPY client-configuration/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY client-configuration/app.py ./app.py
COPY client-configuration/start.py ./start.py
USER 65532:65532
EXPOSE 18011
CMD ["python", "start.py"]
